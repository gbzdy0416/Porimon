"""Figure 6.1: Rolling Win Rate（原论文样式复刻：3×2 子图网格，每 panel 独立标题）"""
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from tourndata import load_all

OUT = Path(__file__).parent
WINDOW = 50

# (matchup stem, 标题, 关注侧)
PANELS = [
    ("pokellmon_t10_vs_lt1_uniform_a07_t10", "w1_T10 (wa) vs pokellmon_T10 (p)", "b"),
    ("pokellmon_t10_vs_lt1_weighted_a03_t10", "w2_T10 (wb) vs pokellmon_T10 (p)", "b"),
    ("lt1_uniform_a07_t10_vs_heuristic", "w1_T10 (wa) vs heuristic", "a"),
    ("lt1_weighted_a03_t10_vs_heuristic", "w2_T10 (wb) vs heuristic", "a"),
    ("lt1_uniform_a07_t10_vs_lt1_weighted_a03_t10", "w1_T10 (wa) vs w2_T10 (wb)", "a"),
    ("thesis_lt0_vs_thesis_lt0_v", "lt0 vs lt0_v", "a"),
]


def rolling(rows, side):
    wins = []
    for r in rows:
        if r["result"] == "tie":
            wins.append(0.5)
        elif (r["result"] == "a_win") == (side == "a"):
            wins.append(1.0)
        else:
            wins.append(0.0)
    cum = np.convolve(wins, np.ones(WINDOW) / WINDOW, mode="valid")
    return np.arange(WINDOW, len(wins) + 1), cum


def main():
    data = load_all()
    plt.rcParams.update({
        "font.size": 8.5, "axes.spines.top": True, "axes.spines.right": True,
        "savefig.dpi": 450, "savefig.bbox": "tight",
    })
    fig, axes = plt.subplots(3, 2, figsize=(7.2, 6.4))
    for ax, (stem, title, side) in zip(axes.flat, PANELS):
        rows = data.get(stem)
        x, y = rolling(rows, side)
        ax.plot(x, y, color="#4E79A7", linewidth=1.1)
        ax.axhline(0.5, color="#C73E1D", linestyle="--", linewidth=0.8, alpha=0.7)
        ax.set_ylim(0, 1)
        ax.set_title(title, fontsize=8.5)
        ax.set_xlabel("Battle Number", fontsize=8)
        ax.set_ylabel("Rolling Win Rate", fontsize=8)
        ax.grid(alpha=0.25)
    fig.suptitle(f"Rolling Win Rate (window={WINDOW}, from battle {WINDOW + 1})",
                 fontsize=11, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(OUT / "fig6_1_rolling_winrate.png", dpi=450)
    fig.savefig(OUT / "fig6_1_rolling_winrate.pdf")
    print("fig6_1 (original style) done")


if __name__ == "__main__":
    main()
