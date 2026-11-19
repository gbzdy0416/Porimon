#!/usr/bin/env python3
"""
Round-robin evaluation pool for thesis agent ablations.

Default pool (8 players → C(8,2)=28 matchups):

  heuristic, pokellmon
  thesis_lt0               Extended game info (ability/item + damage oracle appendix)
  thesis_lt0_v             Regular game info (PokeLLMon-style move effects + type chart)
  thesis_lt0_w             Extension-only game info (Extended minus Regular)
  thesis_lt1_uniform_a03   uniform retrieval (alpha=0.3, opp_weight=0.7, no per-mon weights)
  thesis_lt1_weighted_a03  per-mon LLM weights (alpha=0.3)
  thesis_lt1_weighted_a07  per-mon LLM weights (alpha=0.7)

(`random` is supported as a player kind in _make_player but not registered by default.)

All thesis variants: same per-turn LLM + short-term KAG as pokellmon; max-damage fallback.
Game-info profiles per player are set via PlayerSpec.game_info_profile ("extended" /
"regular" / "extension_only"); specs without a profile keep the legacy pool default
(ablation_mode=True, no damage ranges).

Each pair plays --battles games (default 100). For matchups involving a thesis
agent, its long-term memory JSONL is reset only when that pair starts from 0 games
(not on --resume). Memory accumulates across all battles within the same pair.

Usage:

  python scripts/run_agent_ablation_pool.py --battles 100 --env-file configs/gpt_paper.env
  python scripts/run_agent_ablation_pool.py --resume
  python scripts/run_agent_ablation_pool.py --parallel-matchups 3 --battles 100
  python scripts/run_agent_ablation_pool.py --players random heuristic thesis_lt1_weighted_a03 --battles 20

Retrieval-information ablation (lt0 / lt0_v / lt0_w, 3 matchups × 500 battles):

  python scripts/run_agent_ablation_pool.py \
      --players thesis_lt0 thesis_lt0_v thesis_lt0_w \
      --battles 500 --parallel-matchups 3

Progress: tqdm bars for the full pool and each matchup. Checkpoints are written after
every game (or every --checkpoint-every N games), including partial matchups, so --resume
can continue mid-matchup from matchups/<name>.jsonl.

For pokellmon / long-term summarization, provide OPENAI_API_KEY and OPENAI_MODEL
(or LONG_TERM_KAG_MODEL for long-term KAG summaries). OPENAI_BASE_URL is optional.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import csv
import itertools
import json
import os
import random
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple


class MatchupZeroGameTimeout(Exception):
    """Raised when a matchup records no finished games within the startup timeout."""

    def __init__(self, matchup: str, *, timeout_s: float) -> None:
        self.matchup = matchup
        self.timeout_s = timeout_s
        super().__init__(f"{matchup}: 0 games after {timeout_s:.0f}s")

from tqdm import tqdm

ROOT = Path(__file__).resolve().parents[1]
POKELLMON = ROOT / "repos" / "PokeLLMon"
SCRIPTS = ROOT / "scripts"
DEFAULT_OUT = ROOT / "battle_log" / "agent_ablation_pool"
CHECKPOINT_NAME = "checkpoint.json"


def _load_env_file(path: Optional[Path]) -> None:
    if path is None or not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        os.environ.setdefault(key, value)


def _default_env_file() -> Optional[Path]:
    for candidate in (ROOT / "configs" / "gpt_paper.env", ROOT / ".env"):
        if candidate.is_file():
            return candidate
    return None


def _prepare_imports() -> None:
    for p in (str(SCRIPTS), str(POKELLMON)):
        if p not in sys.path:
            sys.path.insert(0, p)


@dataclass(frozen=True)
class PlayerSpec:
    name: str
    kind: str
    long_term_kag: bool = False
    retrieval_alpha: Optional[float] = None
    retrieval_opp_weight: Optional[float] = None
    # None → ThesisAgentPlayer default (env LONG_TERM_KAG_USE_MON_WEIGHTS, default on).
    use_mon_weights: Optional[bool] = None
    # Game-information-retrieval profile (thesis players only):
    #   None            → legacy pool behavior (ablation_mode=True, no damage ranges);
    #                     run_multistage_tournament.py re-overrides flags post-construction.
    #   "extended"      → Regular + thesis extension blocks + damage-oracle appendix
    #                     (paper "Extended", e.g. lt0).
    #   "regular"       → PokeLLMon-regular knowledge only (paper "Regular", e.g. lt0_v).
    #   "extension_only"→ Extended minus Regular: ability/item blurbs + damage-oracle
    #                     appendix, WITHOUT move effects / type matchup (lt0_w).
    game_info_profile: Optional[str] = None


def _base_specs() -> Dict[str, PlayerSpec]:
    return {
        "heuristic": PlayerSpec("heuristic", "heuristic"),
        "pokellmon": PlayerSpec("pokellmon", "pokellmon"),
        # Paper semantics: lt0 = Extended game information retrieval. The multistage
        # tournament already forced this via its full_kag override; the profile makes
        # pool-only runs match the paper definition.
        "thesis_lt0": PlayerSpec("thesis_lt0", "thesis", False, game_info_profile="extended"),
        # Retrieval-information ablation trio (lt0 / lt0_v / lt0_w):
        "thesis_lt0_v": PlayerSpec("thesis_lt0_v", "thesis", False, game_info_profile="regular"),
        "thesis_lt0_w": PlayerSpec("thesis_lt0_w", "thesis", False, game_info_profile="extension_only"),
    }


def _build_all_specs() -> Dict[str, PlayerSpec]:
    specs = _base_specs()
    specs["thesis_lt1_uniform_a03"] = PlayerSpec(
        "thesis_lt1_uniform_a03",
        "thesis",
        True,
        retrieval_alpha=0.3,
        retrieval_opp_weight=0.7,
        use_mon_weights=False,
    )
    specs["thesis_lt1_weighted_a03"] = PlayerSpec(
        "thesis_lt1_weighted_a03",
        "thesis",
        True,
        retrieval_alpha=0.3,
        use_mon_weights=True,
    )
    specs["thesis_lt1_weighted_a07"] = PlayerSpec(
        "thesis_lt1_weighted_a07",
        "thesis",
        True,
        retrieval_alpha=0.7,
        use_mon_weights=True,
    )
    return specs


ALL_SPECS: Dict[str, PlayerSpec] = _build_all_specs()


def _username_run_tag(out_dir: Path) -> str:
    """Stable per-run tag from output folder name (unique across fresh runs)."""
    digits = re.sub(r"\D", "", out_dir.name)
    if len(digits) >= 4:
        return digits[-4:]
    return datetime.now().strftime("%H%M")


def _short_username(prefix: str, idx: int, run_tag: str) -> str:
    # Showdown usernames max 18 chars. Suffix = run tag (4) + account index (4).
    clean = "".join(ch for ch in prefix if ch.isalnum()) or "P"
    suffix = f"{run_tag}{(idx % 10000):04d}"
    return f"{clean[: max(1, 18 - len(suffix))]}{suffix}"[:18]


def _showdown_server_configuration():
    from src.client.server_configuration import LocalhostServerConfiguration

    return LocalhostServerConfiguration


def _showdown_ws_kwargs() -> Dict[str, float]:
    """WebSocket keepalive; raise timeouts when running parallel LLM matchups."""
    return {
        "ping_interval": float(os.environ.get("SHOWDOWN_PING_INTERVAL", "30")),
        "ping_timeout": float(os.environ.get("SHOWDOWN_PING_TIMEOUT", "120")),
    }


def _zero_game_timeout_seconds(cli_value: Optional[float] = None) -> float:
    """Seconds to wait for the first finished game when starting from 0 on disk."""
    if cli_value is not None:
        return max(0.0, float(cli_value))
    return max(0.0, float(os.environ.get("MATCHUP_ZERO_GAME_TIMEOUT", "3600")))


async def _battle_against_with_zero_game_timeout(
    player_a: Any,
    player_b: Any,
    *,
    n_battles: int,
    progress: "MatchupProgress",
    timeout_s: float,
    poll_s: float = 60.0,
) -> None:
    """Run battles; abort if still 0 finished games after timeout_s (releases parallel slot)."""
    if timeout_s <= 0 or len(progress.rows) > 0:
        await player_a.battle_against(player_b, n_battles=n_battles)
        return

    battle_task = asyncio.create_task(
        player_a.battle_against(player_b, n_battles=n_battles),
        name=f"battle-{progress.matchup}",
    )
    started = time.monotonic()
    try:
        while not battle_task.done():
            if len(progress.rows) > 0:
                await battle_task
                return
            elapsed = time.monotonic() - started
            if elapsed >= timeout_s:
                battle_task.cancel()
                try:
                    await battle_task
                except asyncio.CancelledError:
                    pass
                raise MatchupZeroGameTimeout(progress.matchup, timeout_s=timeout_s)
            await asyncio.sleep(min(poll_s, max(1.0, timeout_s - elapsed)))
        await battle_task
    except asyncio.CancelledError:
        battle_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await battle_task
        raise


def _normalize_checkpoint(checkpoint: Dict[str, Any]) -> None:
    """Ensure ``in_progress_matchups`` exists; migrate legacy single ``in_progress``."""
    if "in_progress_matchups" not in checkpoint:
        checkpoint["in_progress_matchups"] = {}
    legacy = checkpoint.pop("in_progress", None)
    if isinstance(legacy, dict) and legacy.get("matchup"):
        checkpoint["in_progress_matchups"].setdefault(str(legacy["matchup"]), legacy)


def _load_paper_config(battle_format: str):
    from omegaconf import OmegaConf

    cfg = OmegaConf.load(ROOT / "configs" / "baseline_paper.yaml")
    cfg.battle_format = battle_format
    cfg.temperature = float(os.environ.get("POKELLMON_TEMPERATURE", "1"))
    if os.environ.get("POKELLMON_LLM_MAX_ATTEMPTS", "").strip():
        cfg.llm_max_attempts = int(os.environ["POKELLMON_LLM_MAX_ATTEMPTS"])
    if os.environ.get("KNOWLEDGE") is not None:
        cfg.knowledge = os.environ["KNOWLEDGE"].lower() in ("1", "true", "yes")
    if os.environ.get("OPENAI_MODEL"):
        # GPTPlayer receives the actual model via backend; keep config unchanged otherwise.
        pass
    return cfg


def _make_player(
    spec: PlayerSpec,
    *,
    battle_format: str,
    out_dir: Path,
    matchup: str,
    account_index: int,
    run_tag: str,
    reset_long_term_memory: bool = True,
):
    from agent_player import ThesisAgentPlayer
    from src.client.account_configuration import AccountConfiguration
    from src.player.baselines import HeuristicsPlayer, RandomPlayer
    from src.player.gpt_player import GPTPlayer

    server_configuration = _showdown_server_configuration()
    ws = _showdown_ws_kwargs()
    if spec.kind == "random":
        player = RandomPlayer(
            battle_format=battle_format,
            server_configuration=server_configuration,
            account_configuration=AccountConfiguration(_short_username("Rnd", account_index, run_tag), ""),
            **ws,
        )
    elif spec.kind == "heuristic":
        player = HeuristicsPlayer(
            battle_format=battle_format,
            server_configuration=server_configuration,
            account_configuration=AccountConfiguration(_short_username("Heur", account_index, run_tag), ""),
            **ws,
        )
    elif spec.kind == "pokellmon":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        model = os.environ.get("OPENAI_MODEL", "").strip()
        if not api_key or not model:
            raise RuntimeError("pokellmon player requires OPENAI_API_KEY and OPENAI_MODEL")
        cfg = _load_paper_config(battle_format)
        player = GPTPlayer(
            config=cfg,
            api_key=api_key,
            backend=model,
            reason_algo=str(cfg.reason_algo),
            save_replay_dir="",
            server_configuration=server_configuration,
            account_configuration=AccountConfiguration(_short_username("PokeLLM", account_index, run_tag), ""),
            **ws,
        )
    elif spec.kind == "thesis":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        model = os.environ.get("OPENAI_MODEL", "").strip()
        if not api_key or not model:
            raise RuntimeError("thesis player requires OPENAI_API_KEY and OPENAI_MODEL")
        cfg = _load_paper_config(battle_format)
        memory_path = out_dir / "memories" / f"{matchup}__{spec.name}.jsonl"
        if reset_long_term_memory and memory_path.exists():
            memory_path.unlink()
        thesis_kwargs: Dict[str, Any] = {
            "config": cfg,
            "api_key": api_key,
            "backend": model,
            "reason_algo": str(cfg.reason_algo),
            "save_replay_dir": "",
            "server_configuration": server_configuration,
            "account_configuration": AccountConfiguration(
                _short_username(spec.name, account_index, run_tag), ""
            ),
            "ablation_mode": True,
            "include_damage_ranges": False,
            "long_term_kag_enabled": spec.long_term_kag,
            "long_term_kag_path": memory_path,
            "long_term_kag_model": model,
            "long_term_kag_async": True,
            "long_term_kag_temperature": float(
                os.environ.get("LONG_TERM_KAG_TEMPERATURE", "0.2")
            ),
            "heuristic_fallback_enabled": False,
        }
        if spec.retrieval_alpha is not None:
            thesis_kwargs["long_term_kag_alpha"] = spec.retrieval_alpha
        if spec.retrieval_opp_weight is not None:
            thesis_kwargs["long_term_kag_opp_weight"] = spec.retrieval_opp_weight
        if spec.use_mon_weights is not None:
            thesis_kwargs["long_term_kag_use_mon_weights"] = spec.use_mon_weights
        if spec.game_info_profile is not None:
            if spec.game_info_profile == "extended":
                thesis_kwargs["ablation_mode"] = False
                thesis_kwargs["include_damage_ranges"] = True
            elif spec.game_info_profile == "regular":
                thesis_kwargs["ablation_mode"] = True
                thesis_kwargs["include_damage_ranges"] = False
            elif spec.game_info_profile == "extension_only":
                # Extended minus Regular: keep thesis extension blocks + damage
                # oracle appendix, strip PokeLLMon-regular knowledge from
                # state_translate (config.knowledge=False). kag_knowledge=True
                # re-enables the thesis-side knowledge block explicitly, and
                # kag_extension_only restricts it to ability/item blurbs.
                thesis_kwargs["ablation_mode"] = False
                thesis_kwargs["include_damage_ranges"] = True
                thesis_kwargs["kag_knowledge"] = True
                thesis_kwargs["kag_extension_only"] = True
                cfg.knowledge = False
            else:
                raise ValueError(
                    f"Unknown game_info_profile: {spec.game_info_profile!r} "
                    f"(player {spec.name})"
                )
        player = ThesisAgentPlayer(**thesis_kwargs, **ws)
    else:
        raise ValueError(f"Unknown player kind: {spec.kind}")

    player._dynamax_disable = True
    return player


def _write_rows_csv(path: Path, rows: Iterable[Dict[str, Any]], fieldnames: List[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _write_jsonl(path: Path, rows: Iterable[Dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    rows: List[Dict[str, Any]] = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _load_checkpoint(out_dir: Path) -> Dict[str, Any]:
    path = out_dir / CHECKPOINT_NAME
    if not path.is_file():
        return {"completed_matchups": {}, "summaries": []}
    checkpoint = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(checkpoint.get("completed_matchups"), dict):
        checkpoint["completed_matchups"] = {}
    if not isinstance(checkpoint.get("summaries"), list):
        checkpoint["summaries"] = []
    _normalize_checkpoint(checkpoint)
    return checkpoint


def _write_checkpoint(out_dir: Path, checkpoint: Dict[str, Any]) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    row = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        **checkpoint,
    }
    (out_dir / CHECKPOINT_NAME).write_text(
        json.dumps(row, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _row_float(row: Dict[str, Any], key: str) -> Optional[float]:
    if key not in row or row[key] is None or row[key] == "":
        return None
    try:
        return float(row[key])
    except (TypeError, ValueError):
        return None


def _cumulative_mean(values: List[Optional[float]]) -> float:
    seen = [v for v in values if v is not None]
    return sum(seen) / len(seen) if seen else 0.0


def _battle_turns(battle: Any) -> int:
    try:
        return max(0, int(getattr(battle, "turn", 0) or 0))
    except (TypeError, ValueError):
        return 0


def _row_from_battle(
    *,
    matchup: str,
    game: int,
    spec_a: PlayerSpec,
    spec_b: PlayerSpec,
    battle: Any,
    a_wins: int,
    b_wins: int,
    ties: int,
    prior_rows: List[Dict[str, Any]],
    duration_s: Optional[float] = None,
) -> Dict[str, Any]:
    if battle.won:
        result = "a_win"
    elif battle.lost:
        result = "b_win"
    else:
        result = "tie"

    turns = _battle_turns(battle)
    prior_turns = [_row_float(r, "turns") for r in prior_rows]
    prior_durations = [_row_float(r, "duration_s") for r in prior_rows]
    cum_mean_turns = _cumulative_mean(prior_turns + [float(turns)])
    dur_values = prior_durations + ([duration_s] if duration_s is not None else [])
    cum_mean_duration_s = _cumulative_mean(dur_values)

    row: Dict[str, Any] = {
        "matchup": matchup,
        "game": game,
        "player_a": spec_a.name,
        "player_b": spec_b.name,
        "result": result,
        "battle_tag": battle.battle_tag,
        "turns": turns,
        "a_cum_wins": a_wins,
        "b_cum_wins": b_wins,
        "ties": ties,
        "a_cum_win_rate": a_wins / game,
        "b_cum_win_rate": b_wins / game,
        "cum_mean_turns": round(cum_mean_turns, 2),
        "cum_mean_duration_s": round(cum_mean_duration_s, 2) if dur_values else "",
    }
    if duration_s is not None:
        row["duration_s"] = round(duration_s, 2)
    return row


def _summary_from_rows(
    rows: List[Dict[str, Any]],
    *,
    matchup: str,
    spec_a: PlayerSpec,
    spec_b: PlayerSpec,
) -> Dict[str, Any]:
    if not rows:
        return {
            "matchup": matchup,
            "player_a": spec_a.name,
            "player_b": spec_b.name,
            "battles": 0,
            "a_wins": 0,
            "b_wins": 0,
            "ties": 0,
            "a_win_rate": 0.0,
            "b_win_rate": 0.0,
        }
    last = rows[-1]
    battles = len(rows)
    a_wins = int(last["a_cum_wins"])
    b_wins = int(last["b_cum_wins"])
    ties = int(last["ties"])
    turns_vals = [_row_float(r, "turns") for r in rows]
    turns_seen = [v for v in turns_vals if v is not None]
    dur_vals = [_row_float(r, "duration_s") for r in rows]
    dur_seen = [v for v in dur_vals if v is not None]
    summary: Dict[str, Any] = {
        "matchup": matchup,
        "player_a": spec_a.name,
        "player_b": spec_b.name,
        "battles": battles,
        "a_wins": a_wins,
        "b_wins": b_wins,
        "ties": ties,
        "a_win_rate": a_wins / battles,
        "b_win_rate": b_wins / battles,
    }
    if turns_seen:
        summary["avg_turns"] = round(sum(turns_seen) / len(turns_seen), 2)
        summary["median_turns"] = round(sorted(turns_seen)[len(turns_seen) // 2], 2)
    if dur_seen:
        summary["avg_duration_s"] = round(sum(dur_seen) / len(dur_seen), 2)
        summary["median_duration_s"] = round(sorted(dur_seen)[len(dur_seen) // 2], 2)
    return summary


@dataclass
class MatchupProgress:
    matchup: str
    spec_a: PlayerSpec
    spec_b: PlayerSpec
    battles: int
    out_dir: Path
    base_out_dir: Path
    checkpoint: Dict[str, Any]
    pair_index: int
    total_pairs: int
    checkpoint_every: int
    disable_tqdm: bool
    sync_lock: threading.Lock
    rows: List[Dict[str, Any]] = field(default_factory=list)
    _battle_started_at: Dict[str, float] = field(default_factory=dict)
    seen_tags: Set[str] = field(default_factory=set)
    a_wins: int = 0
    b_wins: int = 0
    ties: int = 0
    pbar: Optional[tqdm] = None

    def __post_init__(self) -> None:
        if self.rows:
            self.rows = _rebuild_row_cumulatives(self.rows)
        for row in self.rows:
            tag = row.get("battle_tag")
            if tag:
                self.seen_tags.add(str(tag))
        if self.rows:
            last = self.rows[-1]
            self.a_wins = int(last.get("a_cum_wins", 0))
            self.b_wins = int(last.get("b_cum_wins", 0))
            self.ties = int(last.get("ties", 0))

    def start(self) -> None:
        self.pbar = tqdm(
            total=self.battles,
            initial=len(self.rows),
            desc=self.matchup,
            unit="game",
            dynamic_ncols=True,
            disable=self.disable_tqdm,
        )
        self._persist(in_progress=True)

    def close(self) -> None:
        if self.pbar is not None:
            self.pbar.close()
            self.pbar = None

    def _record_battle(self, battle: Any) -> None:
        tag = str(battle.battle_tag)
        if tag in self.seen_tags:
            return
        self.seen_tags.add(tag)

        if battle.won:
            self.a_wins += 1
        elif battle.lost:
            self.b_wins += 1
        else:
            self.ties += 1

        game = len(self.rows) + 1
        tag = str(battle.battle_tag)
        start = self._battle_started_at.pop(tag, None)
        duration_s = (
            round(time.perf_counter() - start, 2) if start is not None else None
        )
        row = _row_from_battle(
            matchup=self.matchup,
            game=game,
            spec_a=self.spec_a,
            spec_b=self.spec_b,
            battle=battle,
            a_wins=self.a_wins,
            b_wins=self.b_wins,
            ties=self.ties,
            prior_rows=self.rows,
            duration_s=duration_s,
        )
        self.rows.append(row)

        if self.pbar is not None:
            self.pbar.update(1)
            self.pbar.set_postfix(
                wr=f"{row['a_cum_win_rate']:.3f}",
                record=f"{self.a_wins}-{self.b_wins}-{self.ties}",
                refresh=False,
            )

        if game == 1 or game % self.checkpoint_every == 0 or game == self.battles:
            self._persist(in_progress=True)

    def on_battle_finished(self, battle: Any) -> None:
        if not getattr(battle, "finished", False):
            return
        self._record_battle(battle)

    def reconcile(self, battles: Iterable[Any]) -> None:
        for battle in battles:
            if getattr(battle, "finished", False):
                self._record_battle(battle)

    def _persist(self, *, in_progress: bool) -> None:
        jsonl_path = self.out_dir / "matchups" / f"{self.matchup}.jsonl"
        _write_jsonl(jsonl_path, self.rows)

        fieldnames = [
            "matchup",
            "game",
            "player_a",
            "player_b",
            "result",
            "battle_tag",
            "turns",
            "duration_s",
            "a_cum_wins",
            "b_cum_wins",
            "ties",
            "a_cum_win_rate",
            "b_cum_win_rate",
            "cum_mean_turns",
            "cum_mean_duration_s",
        ]
        _write_rows_csv(self.out_dir / "matchups" / f"{self.matchup}.csv", self.rows, fieldnames)

        summary = _summary_from_rows(
            self.rows,
            matchup=self.matchup,
            spec_a=self.spec_a,
            spec_b=self.spec_b,
        )
        with self.sync_lock:
            in_prog = self.checkpoint.setdefault("in_progress_matchups", {})
            if in_progress:
                in_prog[self.matchup] = {
                    "matchup": self.matchup,
                    "player_a": self.spec_a.name,
                    "player_b": self.spec_b.name,
                    "games_done": len(self.rows),
                    "battles_target": self.battles,
                    "a_wins": self.a_wins,
                    "b_wins": self.b_wins,
                    "ties": self.ties,
                    "jsonl": str(jsonl_path),
                    "csv": str(self.out_dir / "matchups" / f"{self.matchup}.csv"),
                }
            else:
                in_prog.pop(self.matchup, None)
            _write_checkpoint(self.out_dir, self.checkpoint)
            active = sorted(in_prog.keys())
            _write_status(
                self.base_out_dir,
                {
                    "status": "running",
                    "run_dir": str(self.out_dir),
                    "current_matchup": self.matchup,
                    "active_matchups": active,
                    "pair_index": self.pair_index,
                    "total_pairs": self.total_pairs,
                    "battles_per_pair": self.battles,
                    "games_done": len(self.rows),
                    "games_target": self.battles,
                    "checkpoint": str(self.out_dir / CHECKPOINT_NAME),
                    "last_summary": summary,
                    "message": (
                        f"Running {self.matchup} ({len(self.rows)}/{self.battles})"
                        if in_progress
                        else f"Finished {self.matchup}"
                    ),
                },
            )

    def finalize(self) -> Dict[str, Any]:
        self._persist(in_progress=False)
        with self.sync_lock:
            self.checkpoint.setdefault("in_progress_matchups", {}).pop(self.matchup, None)
            _write_checkpoint(self.out_dir, self.checkpoint)
        return _summary_from_rows(
            self.rows,
            matchup=self.matchup,
            spec_a=self.spec_a,
            spec_b=self.spec_b,
        )


def _chain_battle_finished_callback(player: Any, extra: Callable[[Any], None]) -> None:
    previous = player._battle_finished_callback

    def wrapped(battle: Any) -> None:
        previous(battle)
        extra(battle)

    player._battle_finished_callback = wrapped


def _thesis_snapshot_meta(spec: PlayerSpec) -> Dict[str, Any]:
    meta: Dict[str, Any] = {"player_spec": spec.name}
    if spec.retrieval_alpha is not None:
        meta["long_term_kag_alpha"] = spec.retrieval_alpha
    if spec.retrieval_opp_weight is not None:
        meta["long_term_kag_opp_weight"] = spec.retrieval_opp_weight
    if spec.use_mon_weights is not None:
        meta["long_term_kag_use_mon_weights"] = spec.use_mon_weights
    return meta


def _snapshot_thesis_from_disk(
    spec_a: PlayerSpec,
    spec_b: PlayerSpec,
    *,
    matchup: str,
    out_dir: Path,
    battles_completed: int,
) -> Dict[str, Dict[str, str]]:
    """Snapshot thesis memory/attention using on-disk paths (resume / skip path)."""
    from agent_player import archive_long_term_kag_matchup_snapshot

    all_paths: Dict[str, Dict[str, str]] = {}
    for spec in (spec_a, spec_b):
        if spec.kind != "thesis" or not spec.long_term_kag:
            continue
        memory_path = out_dir / "memories" / f"{matchup}__{spec.name}.jsonl"
        snap_memory = out_dir / "snapshots" / matchup / spec.name / "memory.jsonl"
        if snap_memory.is_file():
            continue
        paths = archive_long_term_kag_matchup_snapshot(
            memory_path=memory_path,
            archive_root=out_dir / "snapshots",
            matchup=matchup,
            player_name=spec.name,
            battles_completed=battles_completed,
            meta=_thesis_snapshot_meta(spec),
        )
        if paths:
            all_paths[spec.name] = paths
            tqdm.write(
                f"[snapshot] {matchup} {spec.name} -> {snap_memory.parent}",
                file=sys.stderr,
            )
    return all_paths


def _snapshot_thesis_players(
    spec_a: PlayerSpec,
    spec_b: PlayerSpec,
    player_a: Any,
    player_b: Any,
    *,
    matchup: str,
    out_dir: Path,
    battles_completed: int,
) -> Dict[str, Dict[str, str]]:
    from agent_player import ThesisAgentPlayer

    all_paths: Dict[str, Dict[str, str]] = {}
    for spec, player in ((spec_a, player_a), (spec_b, player_b)):
        if spec.kind != "thesis" or not spec.long_term_kag:
            continue
        if not isinstance(player, ThesisAgentPlayer):
            continue
        snap_memory = out_dir / "snapshots" / matchup / spec.name / "memory.jsonl"
        if snap_memory.is_file():
            continue
        paths = player.archive_matchup_snapshot(
            matchup=matchup,
            out_dir=out_dir,
            battles_completed=battles_completed,
        )
        if paths:
            all_paths[spec.name] = paths
            tqdm.write(
                f"[snapshot] {matchup} {spec.name} -> {snap_memory.parent}",
                file=sys.stderr,
            )
    return all_paths


def _install_battle_start_tracking(player: Any, progress: MatchupProgress) -> None:
    """Record wall-clock start when Showdown creates a battle (for duration_s)."""
    if getattr(player, "_thesis_battle_start_wrapped", False):
        return
    original = player._create_battle

    async def wrapped(split_message: List[str]) -> Any:
        battle = await original(split_message)
        progress._battle_started_at[str(battle.battle_tag)] = time.perf_counter()
        return battle

    player._create_battle = wrapped  # type: ignore[method-assign]
    player._thesis_battle_start_wrapped = True


def _write_status(base_out_dir: Path, payload: Dict[str, Any]) -> None:
    base_out_dir.mkdir(parents=True, exist_ok=True)
    row = {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        **payload,
    }
    (base_out_dir / "latest_status.json").write_text(
        json.dumps(row, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _svg_polyline(points: List[Tuple[float, float]]) -> str:
    return " ".join(f"{x:.2f},{y:.2f}" for x, y in points)


def write_cumulative_series_svg(
    path: Path,
    *,
    title: str,
    rows: List[Dict[str, Any]],
    y_key: str,
    y_label: str,
    y_min: float,
    y_max: float,
    stroke: str = "#2563eb",
    invert_y: bool = False,
) -> None:
    """Pure-stdlib line chart: metric in ``y_key`` vs battle count (same layout as win-rate plots)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        path.write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="900" height="520">'
            f'<text x="450" y="260" text-anchor="middle" font-size="16">{title} (no data)</text></svg>',
            encoding="utf-8",
        )
        return

    width, height = 900, 520
    left, right, top, bottom = 70, 25, 45, 70
    plot_w = width - left - right
    plot_h = height - top - bottom
    n = max(1, len(rows))
    span = max(y_max - y_min, 1e-9)

    pts: List[Tuple[float, float]] = []
    for row in rows:
        raw = _row_float(row, y_key)
        if raw is None:
            continue
        x = left + (int(row["game"]) - 1) / max(1, n - 1) * plot_w
        frac = (raw - y_min) / span
        if invert_y:
            frac = 1.0 - frac
        y = top + frac * plot_h
        pts.append((x, y))

    grid = []
    for i in range(5):
        frac = i / 4.0
        val = y_min + (1.0 - frac if invert_y else frac) * span
        y = top + frac * plot_h
        grid.append(
            f'<line x1="{left}" y1="{y:.2f}" x2="{width-right}" y2="{y:.2f}" '
            'stroke="#ddd" stroke-width="1"/>'
        )
        grid.append(
            f'<text x="{left-10}" y="{y+4:.2f}" text-anchor="end" '
            f'font-size="12">{val:.1f}</text>'
        )

    final_raw = _row_float(rows[-1], y_key)
    final_txt = f"{final_raw:.2f}" if final_raw is not None else "n/a"
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <rect width="100%" height="100%" fill="white"/>
  <text x="{width/2}" y="25" text-anchor="middle" font-size="18" font-family="sans-serif">{title}</text>
  {''.join(grid)}
  <line x1="{left}" y1="{top}" x2="{left}" y2="{height-bottom}" stroke="#333"/>
  <line x1="{left}" y1="{height-bottom}" x2="{width-right}" y2="{height-bottom}" stroke="#333"/>
  <polyline fill="none" stroke="{stroke}" stroke-width="2.5" points="{_svg_polyline(pts)}"/>
  <text x="{width/2}" y="{height-25}" text-anchor="middle" font-size="13" font-family="sans-serif">Battle count</text>
  <text x="20" y="{height/2}" transform="rotate(-90 20,{height/2})" text-anchor="middle" font-size="13" font-family="sans-serif">{y_label}</text>
  <text x="{width-right}" y="{top+18}" text-anchor="end" font-size="13" font-family="sans-serif">final={final_txt}</text>
</svg>
'''
    path.write_text(svg, encoding="utf-8")


def write_winrate_svg(path: Path, *, title: str, rows: List[Dict[str, Any]]) -> None:
    write_cumulative_series_svg(
        path,
        title=title,
        rows=rows,
        y_key="a_cum_win_rate",
        y_label="Cumulative win rate of player A",
        y_min=0.0,
        y_max=1.0,
        stroke="#2563eb",
        invert_y=True,
    )


def _rebuild_row_cumulatives(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Recompute cum_mean_turns / cum_mean_duration_s after resume or schema upgrade."""
    rebuilt: List[Dict[str, Any]] = []
    for row in rows:
        prior = rebuilt
        turns = _row_float(row, "turns")
        duration_s = _row_float(row, "duration_s")
        new_row = dict(row)
        if turns is not None:
            new_row["cum_mean_turns"] = round(
                _cumulative_mean([_row_float(r, "turns") for r in prior] + [turns]),
                2,
            )
        dur_values = [_row_float(r, "duration_s") for r in prior]
        if duration_s is not None:
            dur_values.append(duration_s)
        if dur_values:
            new_row["cum_mean_duration_s"] = round(_cumulative_mean(dur_values), 2)
        rebuilt.append(new_row)
    return rebuilt


def write_matchup_metric_plots(
    out_dir: Path,
    *,
    matchup: str,
    title_prefix: str,
    rows: List[Dict[str, Any]],
) -> Dict[str, str]:
    """Win rate + cumulative mean turns/duration SVGs for one matchup."""
    plot_dir = out_dir / "plots"
    plot_dir.mkdir(parents=True, exist_ok=True)
    paths: Dict[str, str] = {}

    wr_path = plot_dir / f"{matchup}.svg"
    write_winrate_svg(wr_path, title=f"{title_prefix} — win rate", rows=rows)
    paths["plot"] = str(wr_path)

    turns_vals = [_row_float(r, "turns") for r in rows]
    turns_seen = [v for v in turns_vals if v is not None]
    if turns_seen:
        turns_path = plot_dir / f"{matchup}_turns.svg"
        y_max = max(turns_seen) * 1.1
        write_cumulative_series_svg(
            turns_path,
            title=f"{title_prefix} — battle length (turns)",
            rows=rows,
            y_key="cum_mean_turns",
            y_label="Cumulative mean turns per game",
            y_min=0.0,
            y_max=max(y_max, 1.0),
            stroke="#059669",
        )
        paths["plot_turns"] = str(turns_path)

    dur_vals = [_row_float(r, "duration_s") for r in rows]
    dur_seen = [v for v in dur_vals if v is not None]
    if dur_seen:
        dur_path = plot_dir / f"{matchup}_duration.svg"
        y_max = max(dur_seen) * 1.1
        write_cumulative_series_svg(
            dur_path,
            title=f"{title_prefix} — wall-clock duration",
            rows=rows,
            y_key="cum_mean_duration_s",
            y_label="Cumulative mean seconds per game",
            y_min=0.0,
            y_max=max(y_max, 1.0),
            stroke="#d97706",
        )
        paths["plot_duration"] = str(dur_path)

    return paths


async def run_matchup(
    spec_a: PlayerSpec,
    spec_b: PlayerSpec,
    *,
    battles: int,
    battle_format: str,
    out_dir: Path,
    base_out_dir: Path,
    account_seed: int,
    run_tag: str,
    pair_index: int,
    total_pairs: int,
    checkpoint: Dict[str, Any],
    checkpoint_every: int,
    disable_tqdm: bool,
    sync_lock: threading.Lock,
    zero_game_timeout_s: float = 3600.0,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    matchup = f"{spec_a.name}_vs_{spec_b.name}"
    jsonl_path = out_dir / "matchups" / f"{matchup}.jsonl"
    initial_rows = _read_jsonl(jsonl_path)

    if len(initial_rows) >= battles:
        summary = _summary_from_rows(initial_rows, matchup=matchup, spec_a=spec_a, spec_b=spec_b)
        snaps = _snapshot_thesis_from_disk(
            spec_a,
            spec_b,
            matchup=matchup,
            out_dir=out_dir,
            battles_completed=len(initial_rows),
        )
        if snaps:
            summary["thesis_snapshots"] = snaps
        tqdm.write(
            f"[matchup] {matchup} already has {len(initial_rows)} games on disk; skipping battles",
            file=sys.stderr,
        )
        return initial_rows, summary

    remaining = battles - len(initial_rows)
    if initial_rows:
        tqdm.write(
            f"[matchup] {matchup} resume {len(initial_rows)}/{battles} (+{remaining} games)",
            file=sys.stderr,
        )
    else:
        tqdm.write(f"[matchup] {matchup} battles={battles}", file=sys.stderr)

    fresh_matchup = len(initial_rows) == 0
    player_a = _make_player(
        spec_a,
        battle_format=battle_format,
        out_dir=out_dir,
        matchup=matchup,
        account_index=account_seed,
        run_tag=run_tag,
        reset_long_term_memory=fresh_matchup,
    )
    player_b = _make_player(
        spec_b,
        battle_format=battle_format,
        out_dir=out_dir,
        matchup=matchup,
        account_index=account_seed + 1,
        run_tag=run_tag,
        reset_long_term_memory=fresh_matchup,
    )

    progress = MatchupProgress(
        matchup=matchup,
        spec_a=spec_a,
        spec_b=spec_b,
        battles=battles,
        out_dir=out_dir,
        base_out_dir=base_out_dir,
        checkpoint=checkpoint,
        pair_index=pair_index,
        total_pairs=total_pairs,
        checkpoint_every=checkpoint_every,
        disable_tqdm=disable_tqdm,
        sync_lock=sync_lock,
        rows=list(initial_rows),
    )
    progress.start()
    _install_battle_start_tracking(player_a, progress)
    _chain_battle_finished_callback(player_a, progress.on_battle_finished)

    try:
        await _battle_against_with_zero_game_timeout(
            player_a,
            player_b,
            n_battles=remaining,
            progress=progress,
            timeout_s=zero_game_timeout_s if len(initial_rows) == 0 else 0.0,
        )
        progress.reconcile(b for b in player_a.battles.values() if b.finished)
    except MatchupZeroGameTimeout:
        with sync_lock:
            checkpoint.setdefault("in_progress_matchups", {}).pop(matchup, None)
            _write_checkpoint(out_dir, checkpoint)
        raise
    finally:
        progress.close()

    if len(progress.rows) != battles:
        tqdm.write(
            f"  warning: expected {battles} finished battles, got {len(progress.rows)}",
            file=sys.stderr,
        )

    summary = progress.finalize()
    if len(progress.rows) >= battles:
        snaps = _snapshot_thesis_players(
            spec_a,
            spec_b,
            player_a,
            player_b,
            matchup=matchup,
            out_dir=out_dir,
            battles_completed=len(progress.rows),
        )
        if snaps:
            summary["thesis_snapshots"] = snaps
    return progress.rows, summary


def _selected_specs(names: List[str]) -> List[PlayerSpec]:
    unknown = [n for n in names if n not in ALL_SPECS]
    if unknown:
        raise ValueError(f"Unknown players: {unknown}. Choices: {sorted(ALL_SPECS)}")
    return [ALL_SPECS[n] for n in names]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--battles", type=int, default=100)
    parser.add_argument(
        "--model",
        default=None,
        help="Override OPENAI_MODEL for pokellmon (and long-term KAG if unset). "
        "Otherwise use env / --env-file.",
    )
    parser.add_argument("--battle-format", default=os.environ.get("BATTLE_FORMAT", "gen8randombattle"))
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument(
        "--players",
        nargs="+",
        default=None,
        help=f"Subset of players (default: all). Choices: {', '.join(ALL_SPECS)}",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=_default_env_file(),
        help="Optional env file for OPENAI_API_KEY / OPENAI_MODEL / OPENAI_BASE_URL.",
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Resume from --run-dir, or from battle_log/agent_ablation_pool/latest_run.txt.",
    )
    parser.add_argument(
        "--run-dir",
        type=Path,
        default=None,
        help="Existing run directory to resume; used only with --resume.",
    )
    parser.add_argument(
        "--checkpoint-every",
        type=int,
        default=1,
        help="Write partial matchup checkpoint every N finished games (default: 1).",
    )
    parser.add_argument(
        "--no-tqdm",
        action="store_true",
        help="Disable tqdm progress bars (still writes checkpoint/status).",
    )
    parser.add_argument(
        "--parallel-matchups",
        type=int,
        default=1,
        metavar="N",
        help="Max matchups to run concurrently (default: 1). Each pair uses unique Showdown usernames.",
    )
    parser.add_argument(
        "--matchup-zero-game-timeout",
        type=float,
        default=None,
        metavar="SECS",
        help=(
            "When a matchup starts from 0 games on disk, release its parallel slot if no "
            "game finishes within SECS (default: env MATCHUP_ZERO_GAME_TIMEOUT or 3600). "
            "0 disables."
        ),
    )
    args = parser.parse_args()
    if args.parallel_matchups < 1:
        parser.error("--parallel-matchups must be >= 1")

    random.seed(args.seed)
    _load_env_file(args.env_file)
    if args.model:
        os.environ["OPENAI_MODEL"] = args.model.strip()
    _prepare_imports()
    os.chdir(POKELLMON)

    if args.resume:
        if args.run_dir is not None:
            out_dir = args.run_dir.expanduser().resolve()
        else:
            latest = args.out_dir / "latest_run.txt"
            if not latest.is_file():
                raise RuntimeError("No latest_run.txt found; pass --run-dir or start a fresh run.")
            out_dir = Path(latest.read_text(encoding="utf-8").strip()).expanduser().resolve()
        if not out_dir.is_dir():
            raise RuntimeError(f"Cannot resume missing run directory: {out_dir}")
    else:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = args.out_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    run_tag = _username_run_tag(out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "latest_run.txt").write_text(str(out_dir) + "\n", encoding="utf-8")
    player_names = args.players if args.players is not None else list(ALL_SPECS.keys())
    specs = _selected_specs(player_names)
    pairs = list(itertools.combinations(specs, 2))
    checkpoint = _load_checkpoint(out_dir)
    checkpoint.update(
        {
            "run_dir": str(out_dir),
            "players": [s.name for s in specs],
            "battle_format": args.battle_format,
            "battles_per_pair": args.battles,
            "total_pairs": len(pairs),
        }
    )
    checkpoint.setdefault("completed_matchups", {})
    checkpoint.setdefault("summaries", [])
    _normalize_checkpoint(checkpoint)
    checkpoint["parallel_matchups"] = args.parallel_matchups
    _write_checkpoint(out_dir, checkpoint)

    all_rows: List[Dict[str, Any]] = []
    summaries: List[Dict[str, Any]] = list(checkpoint.get("summaries", []))
    completed = checkpoint["completed_matchups"]
    disable_tqdm = args.no_tqdm or not sys.stderr.isatty()

    print(f"[pool] players={[s.name for s in specs]}", flush=True)
    print(f"[pool] format={args.battle_format} battles_per_pair={args.battles}", flush=True)
    openai_model = os.environ.get("OPENAI_MODEL", "").strip()
    if openai_model:
        print(f"[pool] OPENAI_MODEL={openai_model}", flush=True)
    elif "pokellmon" in player_names:
        print("[pool] warning: pokellmon in pool but OPENAI_MODEL is empty", flush=True)
    print(f"[pool] username_run_tag={run_tag}", flush=True)
    print(
        "[pool] Showdown must be running: node pokemon-showdown start --no-security "
        "(scripts/start_showdown.sh)",
        flush=True,
    )
    print(f"[pool] out_dir={out_dir}", flush=True)
    zero_game_timeout_s = _zero_game_timeout_seconds(args.matchup_zero_game_timeout)
    print(
        f"[pool] parallel_matchups={args.parallel_matchups} "
        f"ping_timeout={_showdown_ws_kwargs()['ping_timeout']:.0f}s "
        f"zero_game_timeout={zero_game_timeout_s:.0f}s",
        flush=True,
    )
    print(f"[pool] checkpoint_every={args.checkpoint_every} tqdm={not disable_tqdm}", flush=True)
    if args.parallel_matchups > 1:
        print(
            "[pool] parallel mode: multiple LLM matchups share one Showdown client loop; "
            "increase SHOWDOWN_PING_TIMEOUT if you see 1011 disconnects.",
            flush=True,
        )
    _write_status(
        args.out_dir,
        {
            "status": "starting",
            "run_dir": str(out_dir),
            "players": [s.name for s in specs],
            "total_pairs": len(pairs),
            "parallel_matchups": args.parallel_matchups,
            "battles_per_pair": args.battles,
            "checkpoint": str(out_dir / CHECKPOINT_NAME),
            "message": "Resuming ablation pool" if args.resume else "Starting ablation pool",
        },
    )

    pool_pbar = tqdm(
        total=len(pairs),
        initial=len(completed),
        desc="ablation pool",
        unit="matchup",
        dynamic_ncols=True,
        disable=disable_tqdm,
    )
    sync_lock = threading.Lock()
    matchup_sem = asyncio.Semaphore(args.parallel_matchups)

    for idx, (spec_a, spec_b) in enumerate(pairs, start=1):
        matchup = f"{spec_a.name}_vs_{spec_b.name}"
        if matchup in completed:
            all_rows.extend(_read_jsonl(out_dir / "matchups" / f"{matchup}.jsonl"))

    pending: List[Tuple[int, PlayerSpec, PlayerSpec]] = []
    for idx, (spec_a, spec_b) in enumerate(pairs, start=1):
        matchup = f"{spec_a.name}_vs_{spec_b.name}"
        if matchup not in completed:
            pending.append((idx, spec_a, spec_b))

    max_zero_game_retries = max(1, int(os.environ.get("MATCHUP_ZERO_GAME_MAX_RETRIES", "12")))

    async def _run_one(idx: int, spec_a: PlayerSpec, spec_b: PlayerSpec) -> None:
        matchup = f"{spec_a.name}_vs_{spec_b.name}"
        zero_timeouts = 0
        while True:
            try:
                async with matchup_sem:
                    rows, summary = await run_matchup(
                        spec_a,
                        spec_b,
                        battles=args.battles,
                        battle_format=args.battle_format,
                        out_dir=out_dir,
                        base_out_dir=args.out_dir,
                        account_seed=args.seed * 1000 + idx * 10,
                        run_tag=run_tag,
                        pair_index=idx,
                        total_pairs=len(pairs),
                        checkpoint=checkpoint,
                        checkpoint_every=max(1, args.checkpoint_every),
                        disable_tqdm=disable_tqdm,
                        sync_lock=sync_lock,
                        zero_game_timeout_s=zero_game_timeout_s,
                    )
                break
            except MatchupZeroGameTimeout as exc:
                zero_timeouts += 1
                tqdm.write(
                    f"[pool] {matchup}: 0 games after {exc.timeout_s:.0f}s; "
                    f"releasing parallel slot (retry {zero_timeouts}/{max_zero_game_retries})",
                    file=sys.stderr,
                )
                if zero_timeouts >= max_zero_game_retries:
                    tqdm.write(
                        f"[pool] {matchup}: giving up after {zero_timeouts} zero-game timeouts "
                        "(will remain pending for a future --resume)",
                        file=sys.stderr,
                    )
                    return
                await asyncio.sleep(10.0)

        with sync_lock:
            all_rows.extend(rows)
            summaries[:] = [s for s in summaries if s.get("matchup") != summary["matchup"]]
            summaries.append(summary)
            plot_paths = write_matchup_metric_plots(
                out_dir,
                matchup=matchup,
                title_prefix=f"{summary['player_a']} vs {summary['player_b']}",
                rows=rows,
            )
            completed_entry: Dict[str, Any] = {
                "summary": summary,
                "csv": str(out_dir / "matchups" / f"{matchup}.csv"),
                "jsonl": str(out_dir / "matchups" / f"{matchup}.jsonl"),
                **plot_paths,
            }
            if summary.get("thesis_snapshots"):
                completed_entry["thesis_snapshots"] = summary["thesis_snapshots"]
            checkpoint["completed_matchups"][matchup] = completed_entry
            checkpoint["summaries"] = summaries
            checkpoint.setdefault("in_progress_matchups", {}).pop(matchup, None)
            _write_checkpoint(out_dir, checkpoint)

            pool_pbar.update(1)
            pool_pbar.set_postfix(
                last=matchup,
                wr=f"{summary['a_win_rate']:.3f}",
                active=len(checkpoint.get("in_progress_matchups", {})),
                refresh=True,
            )
            tqdm.write(
                f"[done] {matchup}: {summary['player_a']} wr={summary['a_win_rate']:.3f} "
                f"({summary['a_wins']}-{summary['b_wins']}-{summary['ties']})",
                file=sys.stderr,
            )

    try:
        if pending:
            await asyncio.gather(*[_run_one(idx, a, b) for idx, a, b in pending])
    finally:
        pool_pbar.close()

    _write_rows_csv(
        out_dir / "matchup_summary.csv",
        summaries,
        [
            "matchup",
            "player_a",
            "player_b",
            "battles",
            "a_wins",
            "b_wins",
            "ties",
            "a_win_rate",
            "b_win_rate",
            "avg_turns",
            "median_turns",
            "avg_duration_s",
            "median_duration_s",
        ],
    )
    _write_jsonl(out_dir / "all_games.jsonl", all_rows)
    _write_status(
        args.out_dir,
        {
            "status": "done",
            "run_dir": str(out_dir),
            "players": [s.name for s in specs],
            "total_pairs": len(pairs),
            "completed_matchups": len(summaries),
            "battles_per_pair": args.battles,
            "summary_csv": str(out_dir / "matchup_summary.csv"),
            "message": "Ablation pool finished",
        },
    )

    print("\n[summary]", flush=True)
    for s in summaries:
        extra = ""
        if "avg_turns" in s:
            extra += f" turns≈{s['avg_turns']}"
        if "avg_duration_s" in s:
            extra += f" dur≈{s['avg_duration_s']}s"
        print(
            f"  {s['matchup']}: {s['player_a']} wr={s['a_win_rate']:.3f} "
            f"({s['a_wins']}-{s['b_wins']}-{s['ties']}){extra}",
            flush=True,
        )
    print(f"\n[done] results: {out_dir}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
