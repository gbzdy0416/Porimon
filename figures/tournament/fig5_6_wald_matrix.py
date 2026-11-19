"""Figure 5.6: Wald Test — Focused Pairwise Comparisons (Holm-Bonferroni, m=11)
（原论文样式复刻：森林图，11 个指定对比，β_diff + CI + p_adj 标注）"""
import math
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from bt_tournament_analysis import load_win_matrix, fit_bt  # noqa

OUT = Path(__file__).parent

# 原论文的 11 个 focused 对比（顺序照搬原图）
PAIRS = [
    ("thesis_lt0", "heuristic", "lt0 vs heuristic"),
    ("pokellmon_t10", "heuristic", "pokellmon_T10 (p) vs heuristic"),
    ("lt1_uniform_a07_t10", "heuristic", "w1_T10 (wa) vs heuristic"),
    ("lt1_weighted_a03_t10", "heuristic", "w2_T10 (wb) vs heuristic"),
    ("lt1_uniform_a07_t10", "thesis_lt0", "w1_T10 (wa) vs lt0"),
    ("lt1_weighted_a03_t10", "thesis_lt0", "w2_T10 (wb) vs lt0"),
    ("lt1_uniform_a07_t10", "pokellmon_t10", "w1_T10 (wa) vs pokellmon_T10 (p)"),
    ("lt1_weighted_a03_t10", "pokellmon_t10", "w2_T10 (wb) vs pokellmon_T10 (p)"),
    ("thesis_lt0_v", "pokellmon_t10", "lt0_v vs pokellmon_T10 (p)"),
    ("thesis_lt0", "thesis_lt0_v", "lt0 vs lt0_v"),
    ("lt1_uniform_a07_t10", "lt1_weighted_a03_t10", "w1_T10 (wa) vs w2_T10 (wb)"),
]


def main():
    wins, games = load_win_matrix()
    players, beta, idx, cov = fit_bt(wins, games)

    rows = []
    for a, b, label in PAIRS:
        d = beta[a] - beta[b]
        va = cov[idx[a], idx[a]] if a in idx else 0.0
        vb = cov[idx[b], idx[b]] if b in idx else 0.0
        vab = cov[idx[a], idx[b]] if (a in idx and b in idx) else 0.0
        s = math.sqrt(va + vb - 2 * vab)
        z = d / s
        p = math.erfc(abs(z) / math.sqrt(2))
        rows.append({"label": label, "diff": d, "se": s, "p": p})
    m = len(rows)
    order = sorted(range(m), key=lambda i: rows[i]["p"])
    for rank, i in enumerate(order):
        rows[i]["p_adj"] = min(1.0, rows[i]["p"] * (m - rank))

    plt.rcParams.update({"font.size": 9, "savefig.dpi": 450, "savefig.bbox": "tight"})
    fig, ax = plt.subplots(figsize=(7.0, 4.2))
    y = np.arange(len(rows))[::-1]
    for yi, r in zip(y, rows):
        lo, hi = r["diff"] - 1.96 * r["se"], r["diff"] + 1.96 * r["se"]
        sig = r["p_adj"] < 0.05
        color = "#0077BB" if sig else "#555555"
        ax.plot([lo, hi], [yi, yi], color=color, linewidth=1.6, solid_capstyle="round")
        ax.plot(r["diff"], yi, "o", color=color, markersize=6,
                markeredgecolor="white", markeredgewidth=0.7)
        ax.text(hi + 0.03, yi, f"{r['diff']:+.3f}  (p_adj={r['p_adj']:.4f})",
                va="center", fontsize=8, color=color)
    ax.axvline(0, color="#888780", linestyle="--", linewidth=1)
    ax.set_yticks(y)
    ax.set_yticklabels([r["label"] for r in rows], fontsize=8.5)
    ax.set_xlabel(r"$\beta_{diff}$ ($\hat{\beta_i} - \hat{\beta_j}$)")
    ax.set_title("Wald Test: Focused Pairwise Comparisons (Holm-Bonferroni, m=11)",
                 fontsize=10.5, fontweight="bold")
    ax.grid(axis="x", alpha=0.3)
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    fig.savefig(OUT / "fig5_6_wald_matrix.png", dpi=450)
    fig.savefig(OUT / "fig5_6_wald_matrix.pdf")
    print("fig5_6 (original style) done")
    for r in rows:
        print(f"  {r['label']:<42} Δβ={r['diff']:+.3f} p_adj={r['p_adj']:.4f}")


if __name__ == "__main__":
    main()
