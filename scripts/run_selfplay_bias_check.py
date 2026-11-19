#!/usr/bin/env python3
"""
Self-play seat-bias check: pit a config against ITSELF to test whether the
harness's fixed p1/p2 seat assignment introduces any systematic advantage.

Why this matters: in this harness, ``player_a`` always issues the Showdown
challenge (``send_challenges``) and ``player_b`` always accepts
(``accept_challenges``). Tracing through Showdown's server code
(``Ladders.match([challenger, accepter])`` -> ``rooms.ts`` where
``p1 = players[0]``), the CHALLENGER is always assigned p1 and the ACCEPTER
is always p2 — for every single game in a matchup, never alternated. Pokemon
battles don't have a true "who moves first" advantage (both sides choose
simultaneously each turn, ties broken by speed/priority), but any hidden
asymmetry in the protocol/harness (team-preview message ordering, an
implementation quirk in speed-tie resolution, subtle client-side parsing
differences between the p1 vs p2 perspective, etc.) would NOT average out
with more games — it's a systematic bias, not noise.

Self-play is the standard control: since both sides run the IDENTICAL
policy/config, any consistent deviation from a 50% win rate over many games
must come from the seat assignment (or other harness asymmetry), not from a
real skill difference. If the mirror win rate is statistically
indistinguishable from 50%, that confound is ruled out.

Note: only "kind"-level identity is required (both sides load the exact same
PlayerSpec), so this works out of the box for stateless configs (heuristic,
pokellmon, thesis_lt0-style with long_term_kag=False) because usernames are
already made unique per side via ``account_index`` in ``_make_player``. For
long-term-KAG-enabled ("lt1_*") specs, self-play would currently make BOTH
sides read/write the SAME memory JSONL (path keyed by matchup+spec.name only)
— that needs a separate fix before mirror-testing those; not addressed here.

Usage:

  python scripts/run_selfplay_bias_check.py --battles 500 --env-file configs/gpt_paper.env
  python scripts/run_selfplay_bias_check.py --resume

Output: ``battle_log/selfplay_bias_check/<run_id>/`` (separate from every other run).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))

import run_agent_ablation_pool as pool  # noqa: E402

DEFAULT_OUT = pool.ROOT / "battle_log" / "selfplay_bias_check"

# Config to mirror-test. Change this (or add more entries) to check other
# stateless (long_term_kag=False) specs the same way.
SPEC_NAME = "heuristic"


def _binomial_z_and_p(wins: int, n: int) -> tuple[float, float]:
    """Two-tailed z-test of wins/n against the null hypothesis p=0.5."""
    if n == 0:
        return 0.0, 1.0
    se = math.sqrt(n * 0.25)
    z = (wins - n / 2) / se
    # Two-tailed p-value from the standard normal survival function.
    p = math.erfc(abs(z) / math.sqrt(2))
    return z, p


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--battles", type=int, default=500)
    parser.add_argument("--model", default=None)
    parser.add_argument(
        "--battle-format", default=os.environ.get("BATTLE_FORMAT", "gen8randombattle")
    )
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--env-file", type=Path, default=pool._default_env_file())
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--checkpoint-every", type=int, default=1)
    parser.add_argument("--no-tqdm", action="store_true")
    parser.add_argument(
        "--result-file",
        type=Path,
        default=None,
        help="Where to write this run's JSON result (default: <out_dir>/result.json). "
        "Also always appended as one line to <base_out_dir>/bias_check_summary.jsonl "
        "so repeated/other-config runs accumulate in one place.",
    )
    args = parser.parse_args()

    import random

    random.seed(args.seed)
    pool._load_env_file(args.env_file)
    if args.model:
        os.environ["OPENAI_MODEL"] = args.model.strip()
    pool._prepare_imports()
    os.chdir(pool.POKELLMON)

    spec_a = pool.ALL_SPECS[SPEC_NAME]
    spec_b = pool.ALL_SPECS[SPEC_NAME]
    # run_matchup() derives its own on-disk matchup label as
    # f"{spec_a.name}_vs_{spec_b.name}" -> "heuristic_vs_heuristic" here. That's
    # fine since this whole run lives under its own out_dir, isolated from
    # every other experiment.

    if args.resume:
        if args.run_dir is not None:
            out_dir = args.run_dir.expanduser().resolve()
        else:
            latest = args.out_dir / "latest_run.txt"
            if not latest.is_file():
                raise RuntimeError("No latest_run.txt found; pass --run-dir or start fresh.")
            out_dir = Path(latest.read_text(encoding="utf-8").strip()).expanduser().resolve()
        if not out_dir.is_dir():
            raise RuntimeError(f"Cannot resume missing run directory: {out_dir}")
    else:
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        out_dir = args.out_dir / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    run_tag = pool._username_run_tag(out_dir)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "latest_run.txt").write_text(str(out_dir) + "\n", encoding="utf-8")

    checkpoint = pool._load_checkpoint(out_dir)
    checkpoint.update(
        {
            "run_dir": str(out_dir),
            "experiment": "selfplay_bias_check",
            "spec": spec_a.name,
            "matchup": f"{spec_a.name}_vs_{spec_b.name}",
            "battle_format": args.battle_format,
            "battles": args.battles,
        }
    )
    checkpoint.setdefault("completed_matchups", {})
    checkpoint.setdefault("summaries", [])
    pool._normalize_checkpoint(checkpoint)
    pool._write_checkpoint(out_dir, checkpoint)

    disable_tqdm = args.no_tqdm or not sys.stderr.isatty()
    sync_lock = threading.Lock()

    print(
        f"[selfplay bias check] {spec_a.name} vs itself, {args.battles} battles, "
        f"out_dir={out_dir}",
        flush=True,
    )
    print(
        "[selfplay bias check] player_a is always the Showdown p1 (challenger); "
        "player_b is always p2 (accepter). Expect ~50% win rate if the harness "
        "has no seat bias.",
        flush=True,
    )
    print("[selfplay bias check] Showdown must be running: ./scripts/start_showdown.sh", flush=True)

    _rows, summary = await pool.run_matchup(
        spec_a,
        spec_b,
        battles=args.battles,
        battle_format=args.battle_format,
        out_dir=out_dir,
        base_out_dir=args.out_dir,
        account_seed=0,
        run_tag=run_tag,
        pair_index=0,
        total_pairs=1,
        checkpoint=checkpoint,
        checkpoint_every=args.checkpoint_every,
        disable_tqdm=disable_tqdm,
        sync_lock=sync_lock,
    )

    checkpoint["summaries"] = [summary]
    pool._write_checkpoint(out_dir, checkpoint)

    wins_a = int(summary["a_wins"])
    n = int(summary["battles"])
    z, p = _binomial_z_and_p(wins_a, n)
    wr_a = wins_a / n if n else 0.0

    significant = p < 0.05
    print(f"[selfplay bias check] done. {wins_a}/{n} for the p1 seat ({wr_a:.1%})", flush=True)
    print(f"[selfplay bias check] z={z:+.2f}  p={p:.3f} (two-tailed vs. p=0.5)", flush=True)
    if significant:
        print(
            "[selfplay bias check] SIGNIFICANT deviation from 50% — there IS a "
            "measurable p1/p2 seat bias in the harness; investigate before trusting "
            "any close head-to-head result.",
            flush=True,
        )
    else:
        print(
            "[selfplay bias check] no significant deviation from 50% — seat "
            "assignment does not appear to be a confound.",
            flush=True,
        )

    se = math.sqrt(n * 0.25) / n if n else 0.0
    result: Dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "run_dir": str(out_dir),
        "spec": spec_a.name,
        "matchup": f"{spec_a.name}_vs_{spec_b.name}",
        "battles": n,
        "p1_wins": wins_a,
        "p2_wins": int(summary.get("b_wins", n - wins_a)),
        "ties": int(summary.get("ties", 0)),
        "p1_win_rate": wr_a,
        "ci95_low": max(0.0, wr_a - 1.96 * se),
        "ci95_high": min(1.0, wr_a + 1.96 * se),
        "z": z,
        "p_value": p,
        "significant_p_lt_0.05": significant,
    }

    result_file = args.result_file or (out_dir / "result.json")
    result_file.parent.mkdir(parents=True, exist_ok=True)
    result_file.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"[selfplay bias check] wrote result: {result_file}", flush=True)

    summary_file = args.out_dir / "bias_check_summary.jsonl"
    summary_file.parent.mkdir(parents=True, exist_ok=True)
    with summary_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps(result) + "\n")
    print(f"[selfplay bias check] appended to: {summary_file}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
