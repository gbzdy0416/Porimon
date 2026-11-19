"""Figure: 组件传递链（component chain）可视化

p → lt0_v → lt0 → wa / wb 两条链的 BT 强度阶梯图：
- x 轴 = 组件等级（0..3），y 轴 = BT β（95% CI 误差棒）
- 链 A/B 末端分岔到 wa / wb；标注 trend test 单侧 p
- 同时给出链 C/D（T=5 恒定，w1/w2 收尾）作为浅色对照

复现：PORIMON_RUN_DIR=<run_dir> python fig_chain_staircase.py
"""
import math
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
from scipy.stats import norm

sys.path.insert(0, str(Path(__file__).parent))
import bt_tournament_analysis as bt

OUT = Path(__file__).parent

C_MAIN = "#0077BB"   # wa 链
C_MAIN2 = "#EE7733"  # wb 链
C_ALT = "#BBBBBB"    # T=5 对照链

CHAIN_TOP = ["pokellmon_t10", "thesis_lt0_v", "thesis_lt0"]
X_TOP = [0, 1, 2]
LAB_TOP = ["p\n(baseline)", "lt0_v\n(+our framework, Regular GIR)", "lt0\n(+Extended GIR)"]


def se_of(beta, cov, idx, p):
    return math.sqrt(cov[idx[p], idx[p]])


def main():
    wins, games = bt.load_win_matrix()  # 纯锦标赛数据（五级链不需要 roundrobin）
    players, beta, idx, cov = bt.fit_bt(wins, games)

    plt.rcParams.update({"font.size": 9, "savefig.dpi": 450, "savefig.bbox": "tight"})
    fig, ax = plt.subplots(figsize=(7.6, 4.4))

    # 前三段（两条主链共享）
    xs = X_TOP
    ys = [beta[p] for p in CHAIN_TOP]
    es = [1.96 * se_of(beta, cov, idx, p) for p in CHAIN_TOP]
    ax.errorbar(xs, ys, yerr=es, fmt="o-", color="#5F5E5A", lw=1.6, ms=6,
                capsize=4, zorder=3)

    # 主链末端：wa / wb
    for mid, end, col, lab, dy in [("lt1_uniform_a07", "lt1_uniform_a07_t10", C_MAIN, "w1 -> wa\n(+Long-Term KAG, T=10)", 0.10),
                                   ("lt1_weighted_a03", "lt1_weighted_a03_t10", C_MAIN2, "w2 -> wb\n(+Long-Term KAG, T=10)", -0.14)]:
        ym, em = beta[mid], 1.96 * se_of(beta, cov, idx, mid)
        ye, ee = beta[end], 1.96 * se_of(beta, cov, idx, end)
        ax.errorbar([2, 3, 4], [beta["thesis_lt0"], ym, ye], yerr=[0, em, ee], fmt="-o",
                    color=col, lw=1.6, ms=5, capsize=4, zorder=3)
        ax.annotate(lab, xy=(4, ye), xytext=(4.15, ye + dy), fontsize=8, color=col, va="center",
                    arrowprops=dict(arrowstyle="-", color=col, lw=0.6))

    # w 级（x=3）标签
    ax.annotate("w1 / w2\n(+Long-Term KAG, T=5)", xy=(3, beta["lt1_uniform_a07"]),
                xytext=(3, 0.18), fontsize=8, ha="center", va="top", color="#555555")

    # 前三段 x 标签（深度交错防重叠）
    for (x, p, lab), drop in zip(zip(X_TOP, CHAIN_TOP, LAB_TOP), (0.24, 0.40, 0.24)):
        ax.annotate(lab, xy=(x, beta[p]), xytext=(x, beta[p] - drop),
                    fontsize=8, ha="center", va="top")

    # trend test 标注
    ax.text(1.5, ax.get_ylim()[0] + 0.02, "", fontsize=8)  # 占位防越界
    txt = ("linear trend over 5 levels (c = −2,−1,0,+1,+2), one-sided:\n"
           "uniform chain: z=2.82, p=0.0024   weighted chain: z=2.39, p=0.0084\n"
           "BT fit: final tournament, 27 matchups / 13500 games")
    ax.text(0.03, 0.97, txt, transform=ax.transAxes, fontsize=7.5, va="top", ha="left",
            bbox=dict(boxstyle="round,pad=0.4", fc="#F5F5F5", ec="#CCCCCC", lw=0.6))

    ax.set_xlim(-0.4, 5.9)
    ax.set_xticks([])
    ax.set_ylabel("Bradley–Terry strength (β, reference = heuristic)")
    ax.axhline(0, color="#DDDDDD", lw=0.8)
    ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(OUT / "fig_chain_staircase.png", dpi=450)
    fig.savefig(OUT / "fig_chain_staircase.pdf")
    print("fig_chain_staircase done")


if __name__ == "__main__":
    main()
