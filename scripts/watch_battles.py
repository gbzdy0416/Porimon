#!/usr/bin/env python3
"""Run a few battles between two pool players with FULL replay recording.

Two artifacts per battle, per player:

  * **HTML replay** (poke-env native, ``_save_replays``) — open in any browser,
    animated turn-by-turn battle playback.
  * **LLM transcript** (``output.jsonl``, GPTPlayer ``save_replay_dir``) — every
    turn's full user prompt (state + KAG blocks) and raw LLM output. This is the
    file to inspect when asking *why* a player made a decision — e.g. whether
    lt0_w's choices are informed by ability/item blurbs alone.

The main pool run does NOT save replays (``save_replay_dir=""``), so use this
script to record a handful of fresh games for qualitative analysis.

Prerequisites (same as the pool):
  * Showdown server running on :8000 (scripts/start_showdown.sh)
  * damage oracle on :8090 + ``export DAMAGE_ORACLE_URL=http://127.0.0.1:8090/``
  * OPENAI_API_KEY / OPENAI_MODEL (via configs/gpt_paper.env or --env-file)

Usage (from repo root, venv active):

  python scripts/watch_battles.py                                # lt0 vs lt0_w, 3 battles
  python scripts/watch_battles.py --player-b thesis_lt0_v -n 5
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_agent_ablation_pool as pool  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--player-a", default="thesis_lt0")
    parser.add_argument("--player-b", default="thesis_lt0_w")
    parser.add_argument("-n", "--battles", type=int, default=3)
    parser.add_argument("--battle-format", default="gen8randombattle")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=ROOT / "battle_log" / "watch",
        help="Replay root (a timestamped subfolder is created inside).",
    )
    parser.add_argument("--env-file", type=Path, default=pool._default_env_file())
    args = parser.parse_args()

    pool._load_env_file(args.env_file)
    pool._prepare_imports()
    os.chdir(pool.POKELLMON)  # GPTPlayer static JSON uses cwd-relative paths

    for name in (args.player_a, args.player_b):
        if name not in pool.ALL_SPECS:
            raise SystemExit(
                f"Unknown player {name!r}. Choices: {sorted(pool.ALL_SPECS)}"
            )

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = args.out_dir.resolve() / f"{stamp}_{args.player_a}_vs_{args.player_b}"
    dir_a = out_dir / args.player_a
    dir_b = out_dir / args.player_b
    dir_a.mkdir(parents=True, exist_ok=True)
    dir_b.mkdir(parents=True, exist_ok=True)

    run_tag = pool._username_run_tag(out_dir)
    spec_a, spec_b = pool.ALL_SPECS[args.player_a], pool.ALL_SPECS[args.player_b]
    player_a = pool._make_player(
        spec_a, battle_format=args.battle_format, out_dir=out_dir,
        matchup="watch", account_index=90, run_tag=run_tag,
    )
    player_b = pool._make_player(
        spec_b, battle_format=args.battle_format, out_dir=out_dir,
        matchup="watch", account_index=91, run_tag=run_tag,
    )

    # Enable both replay layers (pool runs disable them via save_replay_dir="").
    for player, folder in ((player_a, dir_a), (player_b, dir_b)):
        player.save_replay_dir = str(folder)  # GPTPlayer: per-turn LLM jsonl
        player._save_replays = str(folder)    # poke-env: self-contained HTML replay

    print(f"[watch] {args.player_a} vs {args.player_b}, {args.battles} battle(s)")
    print(f"[watch] replays → {out_dir}")
    await player_a.battle_against(player_b, n_battles=args.battles)

    html_a = sorted(dir_a.glob("*.html"))
    html_b = sorted(dir_b.glob("*.html"))
    print(f"[watch] done. {len(html_a) + len(html_b)} HTML replay(s):")
    for f in [*html_a, *html_b]:
        print(f"  {f}")
    print(f"[watch] LLM transcripts: {dir_a}/output.jsonl | {dir_b}/output.jsonl")


if __name__ == "__main__":
    asyncio.run(main())
