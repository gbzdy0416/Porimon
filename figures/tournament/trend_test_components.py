"""组件链式趋势检验（linear contrast / trend test on BT strengths）

方法：对 Bradley–Terry 拟合的 β̂ 与协方差矩阵 Σ（由 bt_tournament_analysis 产出）
做线性对比。组件链 p → lt0_v → lt0 → wa/wb 赋等级 0..3，对比向量 c=(−3,−1,+1,+3)
（等级去均值×2）。L = cᵀβ̂，SE = √(cᵀΣc)，z = L/SE，有向假设取单侧 p。

链 C/D 用 w1/w2（T=5 恒定）替代 wa/wb，排除末步捆绑 T=5→10 的混杂。

用法：PORIMON_RUN_DIR=<run_dir> python trend_test_components.py
"""
import math
import sys
from pathlib import Path

import numpy as np
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).parent))
import bt_tournament_analysis as bt

CHAINS = [
    ("A: p -> lt0_v -> lt0 -> wa", ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0", "lt1_uniform_a07_t10"]),
    ("B: p -> lt0_v -> lt0 -> wb", ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0", "lt1_weighted_a03_t10"]),
    ("C: ... -> w1 (T=5 constant)", ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0", "lt1_uniform_a07"]),
    ("D: ... -> w2 (T=5 constant)", ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0", "lt1_weighted_a03"]),
]


def main():
    wins, games = bt.load_win_matrix()
    players, beta, idx, cov = bt.fit_bt(wins, games)
    # 前置校验：缺玩家时给出可读错误（常见原因：PORIMON_RUN_DIR 指向旧数据集）
    need = {p for _, chain in CHAINS for p in chain}
    missing = need - set(players)
    if missing:
        raise SystemExit(f"数据集中缺少玩家 {missing}——"
                         f"请检查 PORIMON_RUN_DIR 是否指向最终锦标赛数据"
                         f"（当前: {bt.MATCHUPS}）")
    c = np.array([-3.0, -1.0, 1.0, 3.0])
    print(f"{'chain':<34}{'L':>8}{'SE':>8}{'z':>8}{'p(1-sided)':>12}")
    for label, chain in CHAINS:
        b = np.array([beta[p] for p in chain])
        sub = cov[np.ix_([idx[p] for p in chain], [idx[p] for p in chain])]
        L = float(c @ b)
        se = math.sqrt(float(c @ sub @ c))
        z = L / se
        print(f"{label:<34}{L:>8.3f}{se:>8.3f}{z:>8.3f}{1 - norm.cdf(z):>12.4f}")


if __name__ == "__main__":
    main()
