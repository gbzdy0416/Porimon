"""Figure 5.3: Alpha Optimization: Pairwise Win Rate Matrix（原论文样式复刻）
两个并排下三角热图（Uniform/Weighted Retrieval），3 位小数标注，0-1 colorbar。"""
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from tourndata import load_all, winrate_matrix

OUT = Path(__file__).parent


def panel(ax, w, labels, title):
    n = len(labels)
    # 只保留下三角（不含对角线）
    mask = np.triu(np.ones((n, n), dtype=bool), k=0)
    shown = np.ma.masked_array(w, mask=mask)
    im = ax.imshow(shown, cmap="RdBu_r", vmin=0.0, vmax=1.0, aspect="equal")
    for i in range(n):
        for j in range(n):
            if i > j and not np.isnan(w[i, j]):
                ax.text(j, i, f"{w[i, j]:.3f}", ha="center", va="center", fontsize=9,
                        color="white" if (w[i, j] > 0.78 or w[i, j] < 0.22) else "#333333")
    # 对角分割线
    ax.plot([-0.5, n - 0.5], [-0.5, n - 0.5], color="#aaaaaa", linewidth=1, linestyle="--")
    ax.set_xticks(range(n)); ax.set_xticklabels(labels, fontsize=9)
    ax.set_yticks(range(n)); ax.set_yticklabels(labels, fontsize=9)
    ax.set_xlabel("Opponent", fontsize=9)
    ax.set_ylabel("Agent", fontsize=9)
    ax.set_title(title, fontsize=9.5)
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    return im


def main():
    data = load_all()
    plt.rcParams.update({"font.size": 9, "savefig.dpi": 450, "savefig.bbox": "tight"})
    fig, axes = plt.subplots(1, 2, figsize=(7.0, 3.3))
    groups = [
        (["lt1_uniform_a03", "lt1_uniform_a05", "lt1_uniform_a07"], ["a=0.3", "a=0.5", "a=0.7"], "Uniform Retrieval"),
        (["lt1_weighted_a03", "lt1_weighted_a05", "lt1_weighted_a07"], ["a=0.3", "a=0.5", "a=0.7"], "Weighted Retrieval"),
    ]
    for ax, (players, labels, title) in zip(axes, groups):
        w = winrate_matrix(data, players)
        im = panel(ax, w, labels, title)
    fig.suptitle("Alpha Optimization: Pairwise Win Rate Matrix", fontsize=11, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 0.92, 0.93])
    cbar_ax = fig.add_axes([0.94, 0.15, 0.015, 0.7])
    fig.colorbar(im, cax=cbar_ax, label="Win Rate")
    fig.savefig(OUT / "fig5_3_alpha_heatmap.png", dpi=450)
    fig.savefig(OUT / "fig5_3_alpha_heatmap.pdf")
    print("fig5_3 (original style) done")


if __name__ == "__main__":
    main()
