#!/usr/bin/env python3
"""lt0 补全最终 round-robin：lt0 vs wa / wb / p 各 N 局。

为什么单独一个脚本：
  * run_agent_ablation_pool.py 只内置三个 lt1 spec，不认识 T 变体（wa/wb）。
  * run_lt0_roundrobin.py 的分片并行对带长期记忆的玩家不安全（wa/wb 是 lt1 系）。
  * 本脚本复用 run_multistage_tournament 的 spec 构造器（含 T/full_kag overrides），
    三个 matchup 并行、每个 matchup 内部串行——与锦标赛数据的行为完全一致。

用法：
  python scripts/run_lt0_finals.py --battles 500
"""
import argparse
import asyncio
import threading
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import run_agent_ablation_pool as pool
import run_multistage_tournament as tour  # noqa: F401  导入即安装 _make_player overrides


def build_specs():
    """wa/wb/p 身份与锦标赛 resolved_players.json 一致。"""
    lt0 = tour.LT0
    wa = tour.t_variant_spec(tour.UNIFORM_SPECS[0.7], 10)   # lt1_uniform_a07_t10
    wb = tour.t_variant_spec(tour.WEIGHTED_SPECS[0.3], 10)  # lt1_weighted_a03_t10
    p = tour.POKELLMON_T10                                  # pokellmon_t10
    return lt0, wa, wb, p


async def run_matchup(spec_a, spec_b, n_battles, out_dir, account_a, account_b, run_tag,
                      checkpoint, sync_lock, idx, total):
    matchup = f"{spec_a.name}_vs_{spec_b.name}"
    progress = pool.MatchupProgress(
        matchup=matchup, spec_a=spec_a, spec_b=spec_b,
        battles=n_battles, out_dir=out_dir, base_out_dir=out_dir,
        checkpoint=checkpoint, pair_index=idx, total_pairs=total,
        checkpoint_every=5, disable_tqdm=False, sync_lock=sync_lock,
        rows=pool._read_jsonl(out_dir / "matchups" / f"{matchup}.jsonl"),
    )
    progress.start()
    player_a = pool._make_player(spec_a, battle_format="gen8randombattle", out_dir=out_dir,
                                 matchup=matchup, account_index=account_a, run_tag=run_tag,
                                 reset_long_term_memory=False)
    player_b = pool._make_player(spec_b, battle_format="gen8randombattle", out_dir=out_dir,
                                 matchup=matchup, account_index=account_b, run_tag=run_tag,
                                 reset_long_term_memory=False)
    pool._install_battle_start_tracking(player_a, progress)
    pool._chain_battle_finished_callback(player_a, progress.on_battle_finished)
    try:
        await player_a.battle_against(player_b, n_battles=n_battles)
    finally:
        progress.reconcile(b for b in player_a.battles.values() if getattr(b, "finished", False))


async def amain(args):
    pool._load_env_file(args.env_file)
    out_dir = args.out_dir or (Path("battle_log/lt0_finals") / datetime.now().strftime("%Y%m%d-%H%M%S"))
    out_dir = out_dir.resolve()  # chdir 前转成绝对路径
    (out_dir / "matchups").mkdir(parents=True, exist_ok=True)
    run_tag = pool._username_run_tag(out_dir)
    import os
    os.chdir(pool.POKELLMON)  # 与 run_multistage_tournament 一致：相对路径资源以 PokeLLMon 为根

    lt0, wa, wb, p = build_specs()
    pairs = [(lt0, wa), (lt0, wb), (lt0, p)]
    print(f"[lt0-finals] out_dir={out_dir}", flush=True)
    for a, b in pairs:
        print(f"[lt0-finals] {a.name} vs {b.name}: {args.battles} 局", flush=True)

    acct = iter(range(0, 1000, 2))
    checkpoint = pool._load_checkpoint(out_dir)
    sync_lock = threading.Lock()
    tasks = [run_matchup(a, b, args.battles, out_dir, next(acct), next(acct), run_tag,
                         checkpoint, sync_lock, i + 1, len(pairs))
             for i, (a, b) in enumerate(pairs)]
    await asyncio.gather(*tasks)
    print("[lt0-finals] 全部完成", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--battles", type=int, default=500)
    ap.add_argument("--out-dir", type=Path, default=None)
    ap.add_argument("--env-file", type=Path, default=pool._default_env_file())
    args = ap.parse_args()
    asyncio.run(amain(args))


if __name__ == "__main__":
    main()
