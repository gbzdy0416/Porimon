"""
Thesis project: Python wrapper around ./damage_oracle.js (@smogon/calc).

PokeLLMon fork under repos/ stays upstream-shaped; thesis-only code lives here.

Usage (from repo root):

    python -c "import sys; sys.path.insert(0,'scripts'); from damage_oracle import DamageOracle; ..."

Or run smoke:

    python scripts/damage_oracle.py

Requires: npm install in repos/pokemon-showdown (for @smogon/calc).

Optional long-lived server (avoids spawning Node each call):

    ./scripts/start_damage_oracle_server.sh
    export DAMAGE_ORACLE_URL=http://127.0.0.1:8090/

Default port **8090** (override with DAMAGE_ORACLE_PORT). If DAMAGE_ORACLE_URL
is unset, falls back to ``node scripts/damage_oracle.js`` per request.
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def _repo_root() -> Path:
    env = os.environ.get("THESISPROJECT_ROOT", "").strip()
    if env:
        root = Path(env).expanduser().resolve()
        js = root / "scripts" / "damage_oracle.js"
        if not js.is_file():
            raise FileNotFoundError(f"THESISPROJECT_ROOT={root}: missing {js}")
        return root
    # This file: thesisproject/scripts/damage_oracle.py → root is parent
    here = Path(__file__).resolve()
    root = here.parent.parent
    js = root / "scripts" / "damage_oracle.js"
    ps = root / "repos" / "pokemon-showdown"
    if not js.is_file():
        raise FileNotFoundError(f"Expected {js} (run from thesis project layout)")
    if not ps.is_dir():
        raise FileNotFoundError(f"Expected {ps}")
    return root


_REPO_ROOT = _repo_root()
_ORACLE_JS = _REPO_ROOT / "scripts" / "damage_oracle.js"
_ORACLE_SERVER_JS = _REPO_ROOT / "scripts" / "damage_oracle_server.js"
_PS_DIR = _REPO_ROOT / "repos" / "pokemon-showdown"

# Track auto-started server processes so we can clean them up on exit.
_AUTO_SERVER_PROCS: List[subprocess.Popen] = []
_AUTO_SERVER_STARTED: bool = False


def _find_free_port(preferred: int = 8090) -> int:
    """Return *preferred* if available, else let the OS pick a free port."""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_server(url: str, timeout: float = 15.0) -> bool:
    """Poll the health endpoint until it responds or timeout expires."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            req = urllib.request.Request(url.rstrip("/") + "/health", method="GET")
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data.get("ok"):
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def ensure_oracle_server() -> str:
    """Start a background damage-oracle HTTP server if one isn't already running.

    Returns the ``DAMAGE_ORACLE_URL`` to use (and sets the env var as a side effect
    so subsequent ``DamageOracle`` instances pick it up automatically).

    If ``DAMAGE_ORACLE_URL`` is already set, or the server JS file is missing,
    this is a no-op.
    """
    global _AUTO_SERVER_STARTED

    existing = os.environ.get("DAMAGE_ORACLE_URL", "").strip().rstrip("/")
    if existing:
        return existing
    if not _ORACLE_SERVER_JS.is_file():
        return ""

    if _AUTO_SERVER_STARTED:
        return os.environ.get("DAMAGE_ORACLE_URL", "").strip().rstrip("/")

    port = _find_free_port(int(os.environ.get("DAMAGE_ORACLE_PORT", "8090")))
    url = f"http://127.0.0.1:{port}/"

    proc = subprocess.Popen(
        ["node", str(_ORACLE_SERVER_JS)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        cwd=str(_PS_DIR),
        env={**os.environ, "DAMAGE_ORACLE_PORT": str(port), "DAMAGE_ORACLE_HOST": "127.0.0.1"},
    )
    _AUTO_SERVER_PROCS.append(proc)

    if _wait_for_server(url, timeout=15.0):
        os.environ["DAMAGE_ORACLE_URL"] = url
        _AUTO_SERVER_STARTED = True
        print(f"[damage_oracle] auto-started HTTP server at {url}", flush=True)
        return url

    # Server didn't start in time — kill the process and fall back to subprocess mode.
    proc.kill()
    _AUTO_SERVER_PROCS.remove(proc)
    print(
        "[damage_oracle] WARNING: auto-start of HTTP server failed; "
        "falling back to per-call Node subprocess (slow). "
        "Start it manually: ./scripts/start_damage_oracle_server.sh",
        flush=True,
    )
    return ""


def cleanup_auto_servers() -> None:
    """Terminate any auto-started damage-oracle server processes."""
    for proc in _AUTO_SERVER_PROCS:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
    _AUTO_SERVER_PROCS.clear()


import atexit

atexit.register(cleanup_auto_servers)


@dataclass
class ScenarioResult:
    label: str
    damage: Tuple[int, int]
    crit_damage: Tuple[int, int]
    pct: Tuple[float, float]
    crit_pct: Tuple[float, float]
    desc: str
    crit_desc: str
    immune: bool
    error: Optional[str] = None


@dataclass
class MoveResult:
    move: str
    scenarios: List[ScenarioResult]


def _atk_max_scenario(physical: bool) -> dict:
    stat = "atk" if physical else "spa"
    nature = "Adamant" if physical else "Modest"
    return {
        "label": "atk_max",
        "attacker": {"nature": nature, "evs": {stat: 252}},
        "defender": {"nature": "Hardy", "evs": {}},
    }


def _atk_min_scenario(physical: bool) -> dict:
    def_stat = "def" if physical else "spd"
    nature_def = "Impish" if physical else "Calm"
    return {
        "label": "atk_min",
        "attacker": {"nature": "Hardy", "evs": {}},
        "defender": {"nature": nature_def, "evs": {def_stat: 252}},
    }


class DamageOracle:
    """@smogon/calc via HTTP server (DAMAGE_ORACLE_URL) or Node subprocess."""

    def __init__(self, timeout: float = 5.0, gen: int = 8) -> None:
        self.timeout = timeout
        self.gen = gen
        # Auto-start a background HTTP server if DAMAGE_ORACLE_URL is not set.
        # This avoids spawning a fresh Node subprocess on every calculate() call.
        if not os.environ.get("DAMAGE_ORACLE_URL", "").strip():
            ensure_oracle_server()
        self._http_base = os.environ.get("DAMAGE_ORACLE_URL", "").strip().rstrip("/")
        if not self._http_base and not _ORACLE_JS.exists():
            raise FileNotFoundError(f"damage_oracle.js not found at {_ORACLE_JS}")
    def _call_http(self, request: dict) -> dict:
        url = self._http_base + "/"
        data = json.dumps(request, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"damage oracle HTTP {e.code}: {body}") from e

    def _call(self, request: dict) -> dict:
        if self._http_base:
            return self._call_http(request)
        payload = json.dumps(request, ensure_ascii=False)
        result = subprocess.run(
            ["node", str(_ORACLE_JS)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            cwd=str(_PS_DIR),
        )
        if result.returncode != 0:
            raise RuntimeError(f"damage_oracle.js error: {result.stderr.strip()}")
        return json.loads(result.stdout.strip())

    def calculate(
        self,
        attacker_species: str,
        defender_species: str,
        move_name: str,
        *,
        gen: Optional[int] = None,
        attacker_level: int = 50,
        defender_level: int = 50,
        attacker_item: Optional[str] = None,
        attacker_ability: Optional[str] = None,
        attacker_nature: Optional[str] = None,
        attacker_evs: Optional[Dict[str, int]] = None,
        attacker_ivs: Optional[Dict[str, int]] = None,
        attacker_boosts: Optional[Dict[str, int]] = None,
        attacker_status: Optional[str] = None,
        defender_item: Optional[str] = None,
        defender_ability: Optional[str] = None,
        defender_nature: Optional[str] = None,
        defender_evs: Optional[Dict[str, int]] = None,
        defender_ivs: Optional[Dict[str, int]] = None,
        defender_boosts: Optional[Dict[str, int]] = None,
        defender_status: Optional[str] = None,
        defender_hp_fraction: float = 1.0,
        weather: Optional[str] = None,
        terrain: Optional[str] = None,
        attacker_side: Optional[dict] = None,
        defender_side: Optional[dict] = None,
        extreme_corners: bool = True,
        extra_scenarios: Optional[List[dict]] = None,
    ) -> MoveResult:
        gen_num = gen or self.gen

        attacker_base: dict = {"species": attacker_species, "level": attacker_level}
        defender_base: dict = {"species": defender_species, "level": defender_level}

        for key, val in [
            ("item", attacker_item),
            ("ability", attacker_ability),
            ("nature", attacker_nature),
            ("evs", attacker_evs),
            ("ivs", attacker_ivs),
            ("boosts", attacker_boosts),
            ("status", attacker_status),
        ]:
            if val is not None:
                attacker_base[key] = val

        for key, val in [
            ("item", defender_item),
            ("ability", defender_ability),
            ("nature", defender_nature),
            ("evs", defender_evs),
            ("ivs", defender_ivs),
            ("boosts", defender_boosts),
            ("status", defender_status),
        ]:
            if val is not None:
                defender_base[key] = val

        if defender_hp_fraction < 1.0:
            defender_base["currentHp"] = round(defender_hp_fraction * 100)

        field: dict = {}
        if weather:
            field["weather"] = weather
        if terrain:
            field["terrain"] = terrain
        if attacker_side:
            field["attackerSide"] = attacker_side
        if defender_side:
            field["defenderSide"] = defender_side

        scenarios: List[dict] = []
        if extreme_corners:
            for physical in (True, False):
                scenarios.append(_atk_max_scenario(physical))
                scenarios.append(_atk_min_scenario(physical))
        if extra_scenarios:
            scenarios.extend(extra_scenarios)
        if not scenarios:
            scenarios = [{"label": "default"}]

        request = {
            "gen": gen_num,
            "attacker": attacker_base,
            "defender": defender_base,
            "move": move_name,
            "field": field or None,
            "scenarios": scenarios,
        }

        response = self._call(request)
        if response.get("error"):
            raise RuntimeError(response["error"])

        results = []
        for r in response["results"]:
            if "error" in r and r["error"]:
                results.append(
                    ScenarioResult(
                        label=r["label"],
                        damage=(0, 0),
                        crit_damage=(0, 0),
                        pct=(0.0, 0.0),
                        crit_pct=(0.0, 0.0),
                        desc="",
                        crit_desc="",
                        immune=False,
                        error=r["error"],
                    )
                )
            else:
                results.append(
                    ScenarioResult(
                        label=r["label"],
                        damage=tuple(r["damage"]),
                        crit_damage=tuple(r["crit_damage"]),
                        pct=tuple(r["pct"]),
                        crit_pct=tuple(r["crit_pct"]),
                        desc=r["desc"],
                        crit_desc=r["crit_desc"],
                        immune=r["immune"],
                    )
                )
        return MoveResult(move=move_name, scenarios=results)

    def calculate_moves(
        self,
        attacker_species: str,
        defender_species: str,
        move_names: List[str],
        **kwargs,
    ) -> List[MoveResult]:
        return [self.calculate(attacker_species, defender_species, m, **kwargs) for m in move_names]

    def prompt_block(
        self,
        attacker_species: str,
        defender_species: str,
        move_names: List[str],
        **kwargs,
    ) -> str:
        results = self.calculate_moves(attacker_species, defender_species, move_names, **kwargs)

        lines = [
            f"## Damage check  (gen{self.gen} / {attacker_species} → {defender_species})",
            "Assumptions: unknown EVs/IVs; range = [min-investment corner, max-investment corner].",
            "",
            f"| {'Move':<18} | {'Normal dmg':>14} | {'Normal %':>14} | {'Crit dmg':>14} | {'Crit %':>14} |",
            f"|{'-'*20}|{'-'*16}|{'-'*16}|{'-'*16}|{'-'*16}|",
        ]

        for mr in results:
            valid = [s for s in mr.scenarios if not s.error and not s.immune]
            immune_all = all(s.immune for s in mr.scenarios if not s.error)

            if immune_all:
                lines.append(
                    f"| {mr.move:<18} | {'immune':>14} | {'–':>14} | {'immune':>14} | {'–':>14} |"
                )
                continue

            if not valid:
                lines.append(
                    f"| {mr.move:<18} | {'error':>14} | {'–':>14} | {'error':>14} | {'–':>14} |"
                )
                continue

            dmg_lo = min(s.damage[0] for s in valid)
            dmg_hi = max(s.damage[1] for s in valid)
            pct_lo = min(s.pct[0] for s in valid)
            pct_hi = max(s.pct[1] for s in valid)
            crit_lo = min(s.crit_damage[0] for s in valid)
            crit_hi = max(s.crit_damage[1] for s in valid)
            cpct_lo = min(s.crit_pct[0] for s in valid)
            cpct_hi = max(s.crit_pct[1] for s in valid)

            dmg_str = f"{dmg_lo}–{dmg_hi} HP"
            pct_str = f"{pct_lo:.1f}–{pct_hi:.1f} %"
            cdmg_str = f"{crit_lo}–{crit_hi} HP"
            cpct_str = f"{cpct_lo:.1f}–{cpct_hi:.1f} %"

            lines.append(
                f"| {mr.move:<18} | {dmg_str:>14} | {pct_str:>14} | {cdmg_str:>14} | {cpct_str:>14} |"
            )

        return "\n".join(lines) + "\n"


def _smoke() -> None:
    o = DamageOracle(gen=8, timeout=10.0)
    r = o.calculate("Garchomp", "Azumarill", "Earthquake", extreme_corners=False)
    print("smoke:", r.move, r.scenarios[0].damage)


if __name__ == "__main__":
    _smoke()
