"""Figure 5.4: Memory Size (T) Optimization: Win Rate Matrix（原论文样式复刻）
三个竖直堆叠的下三角热图：Uniform / Weighted / PokéLLMon。"""
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from tourndata import load_all, winrate_matrix

OUT = Path(__file__).parent


def panel(ax, w, labels, title):
    n = len(labels)
    mask = np.triu(np.ones((n, n), dtype=bool), k=0)
    shown = np.ma.masked_array(w, mask=mask)
    im = ax.imshow(shown, cmap="RdBu_r", vmin=0.0, vmax=1.0, aspect="equal")
    for i in range(n):
        for j in range(n):
            if i > j and not np.isnan(w[i, j]):
                ax.text(j, i, f"{w[i, j]:.3f}", ha="center", va="center", fontsize=9,
                        color="white" if (w[i, j] > 0.78 or w[i, j] < 0.22) else "#333333")
    ax.plot([-0.5, n - 0.5], [-0.5, n - 0.5], color="#aaaaaa", linewidth=1, linestyle="--")
    ax.set_xticks(range(n)); ax.set_xticklabels(labels, fontsize=9)
    ax.set_yticks(range(n)); ax.set_yticklabels(labels, fontsize=9)
    ax.set_xlabel("Opponent T", fontsize=9)
    ax.set_ylabel("Agent T", fontsize=9)
    ax.set_title(title, fontsize=9.5)
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    return im


def main():
    data = load_all()
    plt.rcParams.update({"font.size": 9, "savefig.dpi": 450, "savefig.bbox": "tight"})
    fig, axes = plt.subplots(3, 1, figsize=(3.6, 9.2))
    groups = [
        (["lt1_uniform_a07_t3", "lt1_uniform_a07", "lt1_uniform_a07_t10"], ["T=3", "T=5", "T=10"], "Uniform"),
        (["lt1_weighted_a03_t3", "lt1_weighted_a03", "lt1_weighted_a03_t10"], ["T=3", "T=5", "T=10"], "Weighted"),
        (["pokellmon_t3", "pokellmon_t5", "pokellmon_t10"], ["T=3", "T=5", "T=10"], "PokéLLMon"),
    ]
    for ax, (players, labels, title) in zip(axes, groups):
        w = winrate_matrix(data, players)
        im = panel(ax, w, labels, title)
    fig.suptitle("Memory Size (T) Optimization: Win Rate Matrix", fontsize=11, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 0.9, 0.97])
    cbar_ax = fig.add_axes([0.92, 0.15, 0.02, 0.7])
    fig.colorbar(im, cax=cbar_ax, label="Win Rate")
    fig.savefig(OUT / "fig5_4_t_heatmap.png", dpi=450)
    fig.savefig(OUT / "fig5_4_t_heatmap.pdf")
    print("fig5_4 (original style) done")


if __name__ == "__main__":
    main()
