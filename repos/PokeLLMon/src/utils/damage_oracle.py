"""
damage_oracle.py

Python wrapper around scripts/damage_oracle.js (@smogon/calc).

Typical usage inside GPTPlayer.state_translate():

    oracle = DamageOracle()          # reusable across turns
    block  = oracle.prompt_block(
        attacker_species="Garchomp",
        defender_species="Azumarill",
        move_names=["Earthquake", "Dragon Claw", "Poison Jab"],
        attacker_level=50,
        defender_level=50,
        defender_hp_fraction=1.0,
        # optional known info
        attacker_item="Choice Band",
        attacker_nature="Jolly",
        attacker_evs={"atk": 252},
        # unknown EV/IV → leave out → oracle uses 0 EV (conservative)
    )
    state_prompt += block

The oracle always computes two extreme scenarios per move:
  • "atk_max"  – attacker at offensive ceiling vs defender with no investment
  • "atk_min"  – attacker with no investment vs defender at defensive ceiling

This gives the LLM an honest range without requiring EV/IV priors.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# ── locate the Node script ─────────────────────────────────────────────────────

_REPO_ROOT = Path(__file__).resolve().parents[4]   # /workspace
_ORACLE_JS  = _REPO_ROOT / "scripts" / "damage_oracle.js"
_PS_DIR     = _REPO_ROOT / "repos" / "pokemon-showdown"  # has node_modules/@smogon/calc


# ── public data types ──────────────────────────────────────────────────────────

@dataclass
class ScenarioResult:
    label:       str
    damage:      Tuple[int, int]
    crit_damage: Tuple[int, int]
    pct:         Tuple[float, float]   # % of defender max HP
    crit_pct:    Tuple[float, float]
    desc:        str
    crit_desc:   str
    immune:      bool
    error:       Optional[str] = None


@dataclass
class MoveResult:
    move:      str
    scenarios: List[ScenarioResult]


# ── extreme-corner scenario definitions ───────────────────────────────────────

def _atk_max_scenario(physical: bool) -> dict:
    """Offensive ceiling: max attacking EV + boosting nature."""
    stat = "atk" if physical else "spa"
    nature = "Adamant" if physical else "Modest"
    return {
        "label": "atk_max",
        "attacker": {"nature": nature, "evs": {stat: 252}},
        "defender": {"nature": "Hardy",  "evs": {}},
    }


def _atk_min_scenario(physical: bool) -> dict:
    """Offensive floor: no investment, vs defensive ceiling."""
    def_stat = "def" if physical else "spd"
    nature_atk = "Modest" if physical else "Adamant"   # wrong stat boosted → neutral for attack
    nature_atk = "Hardy"                                # truly neutral
    nature_def = "Impish" if physical else "Calm"
    return {
        "label": "atk_min",
        "attacker": {"nature": "Hardy", "evs": {}},
        "defender": {"nature": nature_def, "evs": {def_stat: 252}},
    }


# ── oracle class ───────────────────────────────────────────────────────────────

class DamageOracle:
    """
    Calls the Node.js @smogon/calc bridge and returns structured damage results.

    Parameters
    ----------
    timeout : float
        Seconds to wait for the Node subprocess (default 5 s).
    gen : int
        Pokémon generation (default 8).
    """

    def __init__(self, timeout: float = 5.0, gen: int = 8) -> None:
        self.timeout = timeout
        self.gen     = gen
        if not _ORACLE_JS.exists():
            raise FileNotFoundError(f"damage_oracle.js not found at {_ORACLE_JS}")

    # ── low-level call ────────────────────────────────────────────────────────

    def _call(self, request: dict) -> dict:
        payload = json.dumps(request, ensure_ascii=False)
        result  = subprocess.run(
            ["node", str(_ORACLE_JS)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=self.timeout,
            cwd=str(_PS_DIR),   # ensures node_modules/@smogon/calc is on path
        )
        if result.returncode != 0:
            raise RuntimeError(f"damage_oracle.js error: {result.stderr.strip()}")
        return json.loads(result.stdout.strip())

    # ── single move ───────────────────────────────────────────────────────────

    def calculate(
        self,
        attacker_species: str,
        defender_species: str,
        move_name: str,
        *,
        gen: Optional[int] = None,
        attacker_level: int = 50,
        defender_level: int = 50,
        # known attacker info (may be partial)
        attacker_item:    Optional[str] = None,
        attacker_ability: Optional[str] = None,
        attacker_nature:  Optional[str] = None,
        attacker_evs:     Optional[Dict[str, int]] = None,
        attacker_ivs:     Optional[Dict[str, int]] = None,
        attacker_boosts:  Optional[Dict[str, int]] = None,
        attacker_status:  Optional[str] = None,
        # known defender info (may be partial)
        defender_item:    Optional[str] = None,
        defender_ability: Optional[str] = None,
        defender_nature:  Optional[str] = None,
        defender_evs:     Optional[Dict[str, int]] = None,
        defender_ivs:     Optional[Dict[str, int]] = None,
        defender_boosts:  Optional[Dict[str, int]] = None,
        defender_status:  Optional[str] = None,
        defender_hp_fraction: float = 1.0,
        # field
        weather:  Optional[str] = None,
        terrain:  Optional[str] = None,
        attacker_side: Optional[dict] = None,
        defender_side: Optional[dict] = None,
        # whether to add extreme-corner scenarios on top of base
        extreme_corners: bool = True,
        # explicit extra scenarios (merged with base attacker/defender)
        extra_scenarios: Optional[List[dict]] = None,
    ) -> MoveResult:
        """
        Compute damage for one move, optionally across extreme-corner scenarios.

        Returns
        -------
        MoveResult
            Contains one ScenarioResult per scenario computed.
        """
        gen_num = gen or self.gen

        attacker_base: dict = {"species": attacker_species, "level": attacker_level}
        defender_base: dict = {"species": defender_species, "level": defender_level}

        # inject known info into base (so it propagates to every scenario)
        for key, val in [
            ("item",    attacker_item),
            ("ability", attacker_ability),
            ("nature",  attacker_nature),
            ("evs",     attacker_evs),
            ("ivs",     attacker_ivs),
            ("boosts",  attacker_boosts),
            ("status",  attacker_status),
        ]:
            if val is not None:
                attacker_base[key] = val

        for key, val in [
            ("item",    defender_item),
            ("ability", defender_ability),
            ("nature",  defender_nature),
            ("evs",     defender_evs),
            ("ivs",     defender_ivs),
            ("boosts",  defender_boosts),
            ("status",  defender_status),
        ]:
            if val is not None:
                defender_base[key] = val

        if defender_hp_fraction < 1.0:
            defender_base["currentHp"] = round(defender_hp_fraction * 100)

        field: dict = {}
        if weather:       field["weather"]       = weather
        if terrain:       field["terrain"]       = terrain
        if attacker_side: field["attackerSide"]  = attacker_side
        if defender_side: field["defenderSide"]  = defender_side

        # build scenario list
        scenarios: List[dict] = []

        if extreme_corners:
            # determine physical vs special from a quick heuristic; the calc
            # will override anyway, but we pick plausible corner stats.
            # We just add both physical and special corners so the LLM always
            # sees the widest reasonable range.
            for physical in (True, False):
                scenarios.append(_atk_max_scenario(physical))
                scenarios.append(_atk_min_scenario(physical))

        if extra_scenarios:
            scenarios.extend(extra_scenarios)

        # if no scenarios at all, use a bare "default" run
        if not scenarios:
            scenarios = [{"label": "default"}]

        request = {
            "gen":       gen_num,
            "attacker":  attacker_base,
            "defender":  defender_base,
            "move":      move_name,
            "field":     field or None,
            "scenarios": scenarios,
        }

        response = self._call(request)
        if response.get("error"):
            raise RuntimeError(response["error"])

        results = []
        for r in response["results"]:
            if "error" in r and r["error"]:
                results.append(ScenarioResult(
                    label=r["label"], damage=(0, 0), crit_damage=(0, 0),
                    pct=(0.0, 0.0), crit_pct=(0.0, 0.0),
                    desc="", crit_desc="", immune=False, error=r["error"],
                ))
            else:
                results.append(ScenarioResult(
                    label=r["label"],
                    damage=tuple(r["damage"]),
                    crit_damage=tuple(r["crit_damage"]),
                    pct=tuple(r["pct"]),
                    crit_pct=tuple(r["crit_pct"]),
                    desc=r["desc"],
                    crit_desc=r["crit_desc"],
                    immune=r["immune"],
                ))
        return MoveResult(move=move_name, scenarios=results)

    # ── multi-move convenience ────────────────────────────────────────────────

    def calculate_moves(
        self,
        attacker_species: str,
        defender_species: str,
        move_names: List[str],
        **kwargs,
    ) -> List[MoveResult]:
        """Calculate damage for multiple moves (one subprocess call per move)."""
        return [
            self.calculate(attacker_species, defender_species, m, **kwargs)
            for m in move_names
        ]

    # ── prompt block ──────────────────────────────────────────────────────────

    def prompt_block(
        self,
        attacker_species: str,
        defender_species: str,
        move_names: List[str],
        **kwargs,
    ) -> str:
        """
        Return a compact, LLM-readable damage summary block.

        Example output:
        ──────────────────────────────────────────────────────
        ## Damage check  (gen8 / Garchomp → Azumarill)
        Assumptions: unknown EVs/IVs; ranges show min-investment to max-investment corners.
        HP reference: Azumarill 341 HP (100%).

        | Move         | Normal dmg    | Normal %       | Crit dmg      | Crit %         |
        |--------------|---------------|----------------|---------------|----------------|
        | Earthquake   | 196–348 HP    | 57.5–102.1 %   | 294–522 HP    | 86.2–153.1 %   |
        | Dragon Claw  | 128–213 HP    | 37.5–62.5 %    | 192–320 HP    | 56.3–93.8 %    |
        ...
        ──────────────────────────────────────────────────────
        """
        results = self.calculate_moves(
            attacker_species, defender_species, move_names, **kwargs
        )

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

            dmg_lo  = min(s.damage[0]      for s in valid)
            dmg_hi  = max(s.damage[1]      for s in valid)
            pct_lo  = min(s.pct[0]         for s in valid)
            pct_hi  = max(s.pct[1]         for s in valid)
            crit_lo = min(s.crit_damage[0] for s in valid)
            crit_hi = max(s.crit_damage[1] for s in valid)
            cpct_lo = min(s.crit_pct[0]    for s in valid)
            cpct_hi = max(s.crit_pct[1]    for s in valid)

            dmg_str  = f"{dmg_lo}–{dmg_hi} HP"
            pct_str  = f"{pct_lo:.1f}–{pct_hi:.1f} %"
            cdmg_str = f"{crit_lo}–{crit_hi} HP"
            cpct_str = f"{cpct_lo:.1f}–{cpct_hi:.1f} %"

            lines.append(
                f"| {mr.move:<18} | {dmg_str:>14} | {pct_str:>14} | {cdmg_str:>14} | {cpct_str:>14} |"
            )

        return "\n".join(lines) + "\n"
