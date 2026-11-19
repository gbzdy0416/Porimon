#!/usr/bin/env python3
"""High-parallelism round-robin for STATELESS players (lt0-class, no long-term KAG).

Why this exists alongside run_agent_ablation_pool.py:

  * The pool runs each matchup as ONE player pair, and poke-env's
    ``battle_against`` plays that pair's games sequentially — throughput per
    matchup is capped at one battle's wall-clock duration.
  * lt0-class players keep no cross-battle state (no long-term memory file),
    so games are fully independent and can be sharded across MANY player pairs.
    This script splits each matchup's N battles into shards and runs shards
    concurrently under a global semaphore.

All shards of a matchup append into the same per-matchup JSONL via the pool's
MatchupProgress (dedup by battle_tag, checkpoint after every game), so
Ctrl+C + --resume is safe and data layout matches the pool exactly.

Usage (from repo root, venv active, Showdown + damage oracle running):

  python scripts/run_lt0_roundrobin.py --dry-run                 # 只看分片计划
  python scripts/run_lt0_roundrobin.py --battles 5000            # 3 matchup × 5000
  python scripts/run_lt0_roundrobin.py --resume                  # 接着上次跑
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import math
import os
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_agent_ablation_pool as pool  # noqa: E402

DEFAULT_OUT = ROOT / "battle_log" / "lt0_roundrobin"
DEFAULT_PLAYERS = ["thesis_lt0", "thesis_lt0_v", "thesis_lt0_w"]


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--players", nargs="+", default=DEFAULT_PLAYERS)
    parser.add_argument("--battles", type=int, default=500, help="battles per matchup")
    parser.add_argument("--shard-size", type=int, default=100,
                        help="battles per player-pair shard (default 100)")
    parser.add_argument("--concurrency", type=int, default=5,
                        help="max shards (battle pairs) running at once")
    parser.add_argument("--battle-format", default="gen8randombattle")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--env-file", type=Path, default=pool._default_env_file())
    parser.add_argument("--model", default=None)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--run-dir", type=Path, default=None)
    parser.add_argument("--checkpoint-every", type=int, default=5)
    parser.add_argument("--no-tqdm", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="print sharding plan and exit")
    args = parser.parse_args()

    pool._load_env_file(args.env_file)
    if args.model:
        os.environ["OPENAI_MODEL"] = args.model.strip()
    pool._prepare_imports()
    os.chdir(pool.POKELLMON)

    specs = []
    for name in args.players:
        if name not in pool.ALL_SPECS:
            parser.error(f"Unknown player {name!r}. Choices: {sorted(pool.ALL_SPECS)}")
        spec = pool.ALL_SPECS[name]
        if spec.long_term_kag:
            parser.error(
                f"{name} uses long-term KAG — sharded parallelism breaks memory "
                "ordering; use run_agent_ablation_pool.py instead."
            )
        specs.append(spec)

    pairs = list(itertools.combinations(specs, 2))

    if args.resume:
        if args.run_dir is not None:
            out_dir = args.run_dir.expanduser().resolve()
        else:
            latest = args.out_dir / "latest_run.txt"
            if not latest.is_file():
                raise RuntimeError("No latest_run.txt found; pass --run-dir.")
            out_dir = Path(latest.read_text(encoding="utf-8").strip()).expanduser().resolve()
        if not out_dir.is_dir():
            raise RuntimeError(f"Cannot resume missing run directory: {out_dir}")
    else:
        out_dir = args.out_dir / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "latest_run.txt").write_text(str(out_dir) + "\n", encoding="utf-8")
    run_tag = pool._username_run_tag(out_dir)

    # ---- sharding plan ------------------------------------------------------
    plan: List[Dict[str, Any]] = []
    for spec_a, spec_b in pairs:
        matchup = f"{spec_a.name}_vs_{spec_b.name}"
        existing = pool._read_jsonl(out_dir / "matchups" / f"{matchup}.jsonl")
        remaining = max(0, args.battles - len(existing))
        n_shards = math.ceil(remaining / args.shard_size) if remaining else 0
        plan.append({
            "matchup": matchup, "spec_a": spec_a, "spec_b": spec_b,
            "existing": len(existing), "remaining": remaining, "n_shards": n_shards,
        })

    print(f"[lt0-rr] out_dir={out_dir}", flush=True)
    for p in plan:
        print(f"[lt0-rr] {p['matchup']}: {p['existing']} done, "
              f"{p['remaining']} to go, {p['n_shards']} shard(s)", flush=True)
    total_shards = sum(p["n_shards"] for p in plan)
    print(f"[lt0-rr] total shards={total_shards}, concurrency={args.concurrency}", flush=True)
    if args.dry_run:
        return

    checkpoint = pool._load_checkpoint(out_dir)
    checkpoint.update({
        "run_dir": str(out_dir),
        "players": [s.name for s in specs],
        "battle_format": args.battle_format,
        "battles_per_pair": args.battles,
        "shard_size": args.shard_size,
        "concurrency": args.concurrency,
    })
    checkpoint.setdefault("completed_matchups", {})
    checkpoint.setdefault("summaries", [])
    pool._normalize_checkpoint(checkpoint)
    pool._write_checkpoint(out_dir, checkpoint)

    sync_lock = threading.Lock()
    sem = asyncio.Semaphore(args.concurrency)
    account = itertools.count(0)
    disable_tqdm = args.no_tqdm or not sys.stderr.isatty()

    async def run_shard(spec_a, spec_b, n_battles: int, progress: "pool.MatchupProgress") -> None:
        async with sem:
            ia, ib = next(account), next(account)
            player_a = pool._make_player(
                spec_a, battle_format=args.battle_format, out_dir=out_dir,
                matchup=progress.matchup, account_index=ia, run_tag=run_tag,
                reset_long_term_memory=False,
            )
            player_b = pool._make_player(
                spec_b, battle_format=args.battle_format, out_dir=out_dir,
                matchup=progress.matchup, account_index=ib, run_tag=run_tag,
                reset_long_term_memory=False,
            )
            pool._install_battle_start_tracking(player_a, progress)
            pool._chain_battle_finished_callback(player_a, progress.on_battle_finished)
            try:
                await player_a.battle_against(player_b, n_battles=n_battles)
            finally:
                progress.reconcile(
                    b for b in player_a.battles.values() if getattr(b, "finished", False)
                )

    tasks = []
    for pair_idx, p in enumerate(plan, start=1):
        if p["remaining"] <= 0:
            continue
        progress = pool.MatchupProgress(
            matchup=p["matchup"], spec_a=p["spec_a"], spec_b=p["spec_b"],
            battles=args.battles, out_dir=out_dir, base_out_dir=args.out_dir,
            checkpoint=checkpoint, pair_index=pair_idx, total_pairs=len(pairs),
            checkpoint_every=max(1, args.checkpoint_every),
            disable_tqdm=disable_tqdm, sync_lock=sync_lock,
            rows=pool._read_jsonl(out_dir / "matchups" / f"{p['matchup']}.jsonl"),
        )
        progress.start()
        p["progress"] = progress
        left = p["remaining"]
        while left > 0:
            chunk = min(args.shard_size, left)
            tasks.append(run_shard(p["spec_a"], p["spec_b"], chunk, progress))
            left -= chunk

    if tasks:
        await asyncio.gather(*tasks)

    # ---- final summary ------------------------------------------------------
    summaries = []
    for p in plan:
        progress = p.get("progress")
        if progress is not None:
            progress.close()
            summaries.append(progress.finalize())
        else:
            rows = pool._read_jsonl(out_dir / "matchups" / f"{p['matchup']}.jsonl")
            summaries.append(pool._summary_from_rows(
                rows, matchup=p["matchup"], spec_a=p["spec_a"], spec_b=p["spec_b"],
            ))
    if summaries:
        fieldnames = sorted({k for s in summaries for k in s})
        pool._write_rows_csv(out_dir / "matchup_summary.csv", summaries, fieldnames)
        for s in summaries:
            print(f"[lt0-rr] {s.get('matchup')}: {s.get('a_wins')}-{s.get('b_wins')} "
                  f"(ties {s.get('ties')})", flush=True)
        print(f"[lt0-rr] summary: {out_dir / 'matchup_summary.csv'}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
