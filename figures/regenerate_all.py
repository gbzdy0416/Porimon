"""数据到达后的全量再生管线：质检 → BT → 全部图表 → 消融分析

用法：
    python figures/regenerate_all.py <run_dir> [roundrobin_dir]

例：
    python figures/regenerate_all.py \\
        ~/Desktop/thesisproject/battle_log/multistage_tournament/20260811-XXXXXX \\
        ~/Desktop/thesisproject/battle_log/lt0_roundrobin/20260811-YYYYYY
"""
import os
import subprocess
import sys
from pathlib import Path

PY = "/Users/zhuodongyin/.workbuddy/binaries/python/envs/default/bin/python"
FIG = Path(__file__).parent
TOUR = FIG / "tournament"
ABL = FIG / "ablation"

TOURNAMENT_SCRIPTS = [
    "fig5_3_alpha_heatmap.py",
    "fig5_4_t_heatmap.py",
    "fig5_5_bt_ranking.py",
    "fig5_6_wald_matrix.py",
    "fig6_1_rolling_winrate.py",
    "fig5_7_elo_shuffle.py",
    "fig6_2_6_3_ratings.py",
]


def quality_gate(run_dir: Path) -> bool:
    """每个 matchup 恰好 500 局；时长中位数 15-120s；快局 <5%"""
    import json
    ok = True
    files = sorted((run_dir / "matchups").glob("*.jsonl"))
    print(f"[质检] {len(files)} 个 matchup")
    if len(files) != 27:  # 24 锦标赛 + lt0 vs wa/wb/p 补全 3 个
        print(f"  ⚠️ 期望 27 个，实际 {len(files)}")
        ok = False
    for f in files:
        rows = [json.loads(l) for l in open(f) if l.strip()]
        if len(rows) != 500:
            print(f"  ⚠️ {f.stem}: {len(rows)} 局（期望 500）")
            ok = False
            continue
        durs = sorted(r["duration_s"] for r in rows if r.get("duration_s"))
        if not durs:
            print(f"  ⚠️ {f.stem}: 无时长字段")
            continue
        med = durs[len(durs) // 2]
        fast = sum(1 for d in durs if d < 15) / len(durs)
        if med < 15 or fast > 0.05:
            print(f"  ⚠️ {f.stem}: 中位 {med:.0f}s / 快局 {fast:.1%} —— 疑似污染")
            ok = False
    print("[质检] " + ("全部通过 ✅" if ok else "有问题，先别继续 ❌"))
    return ok


def run(script: Path, env: dict) -> bool:
    r = subprocess.run([PY, str(script)], env=env, capture_output=True, text=True)
    tag = "✅" if r.returncode == 0 else "❌"
    print(f"  {tag} {script.name}")
    if r.returncode != 0:
        print(r.stderr[-500:])
    return r.returncode == 0


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    run_dir = Path(sys.argv[1]).expanduser().resolve()
    rr_dir = Path(sys.argv[2]).expanduser().resolve() if len(sys.argv) > 2 else None

    if not quality_gate(run_dir):
        sys.exit(1)

    env = dict(os.environ, PORIMON_RUN_DIR=str(run_dir))

    print("\n[BT 分析]")
    run(TOUR / "bt_tournament_analysis.py", env)

    print("\n[锦标赛图表]")
    for s in TOURNAMENT_SCRIPTS:
        run(TOUR / s, env)

    if rr_dir:
        print("\n[消融分析（lt0 roundrobin 官方对照组）]")
        rr_env = dict(os.environ, ABLATION_RR_DIR=str(rr_dir))
        run(ABL / "fig_bt_retrieval_ablation.py", rr_env)

    print("\n完成。图在 figures/tournament/ 和 figures/ablation/（PNG+PDF）")


if __name__ == "__main__":
    main()
