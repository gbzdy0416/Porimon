"""Figure 5.5: Bradley-Terry Ranking（原论文样式复刻）
水平条形图：发散配色（红弱蓝强）、末端误差须、右侧数值标注、heuristic 置顶。"""
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from bt_tournament_analysis import load_win_matrix, fit_bt  # noqa

OUT = Path(__file__).parent

DISPLAY = {
    "heuristic": "heuristic",
    "lt1_weighted_a03_t10": "w2_T10 (wb)",
    "lt1_uniform_a07_t10": "w1_T10 (wa)",
    "lt1_uniform_a07": "lt1_uniform_a07 (w1)",
    "lt1_weighted_a03": "lt1_weighted_a03 (w2)",
    "pokellmon_t10": "pokellmon_T10 (p)",
    "pokellmon_t5": "pokellmon_T5",
    "pokellmon_t10": "pokellmon_T10",
    "lt1_uniform_a07_t3": "w1_T3",
    "lt1_weighted_a07_t3": "w2_T3",
    "lt1_uniform_a03": "lt1_uniform_a03",
    "lt1_uniform_a05": "lt1_uniform_a05",
    "lt1_weighted_a03": "lt1_weighted_a03",
    "lt1_weighted_a05": "lt1_weighted_a05",
    "thesis_lt0": "lt0",
    "thesis_lt0_v": "lt0_v",
}


def main():
    wins, games = load_win_matrix()
    players, beta, idx, cov = fit_bt(wins, games)
    se = {p: (float(np.sqrt(cov[idx[p], idx[p]])) if p in idx else 0.0) for p in players}

    ordered = sorted(players, key=lambda x: -beta[x])  # 从上到下递减
    vals = np.array([beta[p] for p in ordered])
    ses = np.array([se[p] for p in ordered])

    plt.rcParams.update({"font.size": 9, "savefig.dpi": 450, "savefig.bbox": "tight"})
    fig, ax = plt.subplots(figsize=(6.4, 4.8))
    y = np.arange(len(ordered))[::-1]
    # 色带只用中段，避免最深蓝压住标注
    norm = plt.Normalize(vmin=-vals.max() * 0.13, vmax=vals.max())
    colors = plt.cm.RdBu(norm(vals))
    ax.barh(y, vals, color=colors, height=0.62, zorder=2)
    ax.errorbar(vals, y, xerr=1.96 * ses, fmt="none", ecolor="#555555",
                elinewidth=1.0, capsize=2, zorder=3)
    # 数值与 95% CI 统一放零线左侧固定列（新数据 β 全为正，左侧是空的）
    for yi, v, s in zip(y, vals, ses):
        lo, hi = v - 1.96 * s, v + 1.96 * s
        ax.text(-0.03, yi, f"{v:.3f}  [{lo:.3f}, {hi:.3f}]", va="center", ha="right",
                fontsize=7, color="#333333")
    ax.axvline(0, color="#888780", linewidth=0.8)
    ax.set_yticks(y)
    ax.set_yticklabels([DISPLAY.get(p, p) for p in ordered], fontsize=8.5)
    ax.set_xlabel("Bradley-Terry log-strength (95% CI)")
    ax.set_title("Bradley-Terry Ranking", fontsize=11, fontweight="bold")
    ax.set_xlim(-0.62, vals.max() * 1.12 + 0.05)
    ax.grid(axis="x", alpha=0.3)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.savefig(OUT / "fig5_5_bt_ranking.png", dpi=450)
    fig.savefig(OUT / "fig5_5_bt_ranking.pdf")
    print("fig5_5 (original style) done")


if __name__ == "__main__":
    main()
