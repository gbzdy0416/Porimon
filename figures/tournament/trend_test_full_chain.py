"""组件传递链趋势检验 v2：六级全链 p → lt0_v → lt0_w → lt0 → w1/w2 → wa/wb

数据：锦标赛 27 matchup（PORIMON_RUN_DIR）+ 官方 roundrobin 3 matchup
（ABLATION_RR_DIR，lt0 系三方对决；lt0_vs_lt0_v 与锦标赛合并为 1000 局）。
两数据集同为 RunPod 净环境、同代码，可联合 BT。

等级：p=0, lt0_v=1, lt0_w=2, lt0=3, w1/w2=4, wa/wb=5
对比向量 = 等级去均值 ×2：c = (−5,−3,−1,+1,+3,+5)

注意：w1/w2 vs lt0 锦标赛直接对局存在（w1 vs lt0, w2 vs lt0 各 500 局）。
"""
import math
import sys
from pathlib import Path

import numpy as np
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).parent))
import bt_tournament_analysis as bt
import os

RR_DIR = os.environ.get("ABLATION_RR_DIR",
                        "/Users/zhuodongyin/Desktop/thesisproject/battle_log/lt0_roundrobin/20260811-155022")

CHAIN_U = ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0_w", "thesis_lt0", "lt1_uniform_a07", "lt1_uniform_a07_t10"]
CHAIN_W = ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0_w", "thesis_lt0", "lt1_weighted_a03", "lt1_weighted_a03_t10"]


def load_wins_merged():
    wins, games = bt.load_win_matrix()
    for f in (Path(RR_DIR) / "matchups").glob("*.jsonl"):
        for line in open(f):
            if not line.strip():
                continue
            import json
            r = json.loads(line)
            a, b = r["player_a"], r["player_b"]
            games[a][b] += 1  # 有向存储，与 load_win_matrix 一致（否则双计）
            if r["result"] == "a_win":
                wins[a][b] += 1
            elif r["result"] == "b_win":
                wins[b][a] += 1
    return wins, games


def main():
    wins, games = load_wins_merged()
    players, beta, idx, cov = bt.fit_bt(wins, games)
    c = np.array([-5.0, -3.0, -1.0, 1.0, 3.0, 5.0])
    for label, chain in [("uniform: p->lt0_v->lt0_w->lt0->w1->wa", CHAIN_U),
                         ("weighted: ...->w2->wb", CHAIN_W)]:
        missing = [p for p in chain if p not in beta]
        if missing:
            print(f"{label}: 缺玩家 {missing}")
            continue
        b = np.array([beta[p] for p in chain])
        sub = cov[np.ix_([idx[p] for p in chain], [idx[p] for p in chain])]
        L = float(c @ b)
        se = math.sqrt(float(c @ sub @ c))
        z = L / se
        print(f"{label}")
        print(f"  β: {[f'{x:.3f}' for x in b]}")
        print(f"  L={L:.3f}  SE={se:.3f}  z={z:.3f}  单侧 p={1 - norm.cdf(z):.5f}")
        # 逐环 Δβ
        deltas = [b[i + 1] - b[i] for i in range(len(b) - 1)]
        print(f"  逐环 Δβ: {[f'{d:+.3f}' for d in deltas]}")


if __name__ == "__main__":
    main()
