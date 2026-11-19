"""Figure 6.2 + 6.3: 宝可梦重要性评分分析（原论文样式复刻）

数据：snapshots/*/attention_table.jsonl 中每个 lt1 玩家对宝可梦的重要性评分
（our_mon_weights + opp_mon_weights 合并），按玩家×物种取均值。
6.2: 10 个 lt1 玩家两两 Lin's CCC 下三角热图
6.3: (a) 平均评分 vs TBSV 散点+回归线+离群标注；(b) 最大残差棒棒糖图
"""
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).parent
import os as _os
SNAP = Path(_os.environ.get("PORIMON_RUN_DIR", "/Users/zhuodongyin/Desktop/thesisproject/battle_log/multistage_tournament/20260810-221623")) / "snapshots"
# 注意：必须用 20260810-221623（干净重跑）。20260808-082940 是 08-10 合并后的目录，
# 混入了 08-09 标记为 polluted 的早期对局，用它聚合会得到错误的评分（ICC 0.60 vs 正确 0.70）。
DEX = Path("/Users/zhuodongyin/Desktop/thesisproject/repos/PokeLLMon/src/data/static/pokedex/gen8pokedex.json")
DATA_DIR = OUT.parent / "data"
DATA_DIR.mkdir(exist_ok=True)

PLAYERS = [
    "lt1_uniform_a03", "lt1_uniform_a05", "lt1_uniform_a07", "lt1_uniform_a07_t3", "lt1_uniform_a07_t10",
    "lt1_weighted_a03", "lt1_weighted_a05", "lt1_weighted_a07", "lt1_weighted_a03_t3", "lt1_weighted_a03_t10",
]
DISPLAY = {
    "lt1_uniform_a07_t3": "w1_T3", "lt1_uniform_a07_t10": "w1_T10",
    "lt1_weighted_a03_t3": "w2_T3", "lt1_weighted_a03_t10": "w2_T10",
}


def aggregate():
    """player -> {species_id: [weights]}"""
    acc = {p: defaultdict(list) for p in PLAYERS}
    for matchup_dir in sorted(SNAP.iterdir()):
        if not matchup_dir.is_dir():
            continue
        for player_dir in matchup_dir.iterdir():
            pname = player_dir.name
            if pname not in acc:
                continue
            f = player_dir / "attention_table.jsonl"
            if not f.exists():
                continue
            for line in open(f):
                if not line.strip():
                    continue
                r = json.loads(line)
                for side in ("our_mon_weights", "opp_mon_weights"):
                    for sp, w in (r.get(side) or {}).items():
                        acc[pname][sp].append(float(w))
    means = {p: {sp: float(np.mean(ws)) for sp, ws in d.items()} for p, d in acc.items()}
    return means


def lins_ccc(x, y):
    x, y = np.asarray(x), np.asarray(y)
    mx, my = x.mean(), y.mean()
    vx, vy = x.var(ddof=1), y.var(ddof=1)
    cov = ((x - mx) * (y - my)).sum() / (len(x) - 1)
    return 2 * cov / (vx + vy + (mx - my) ** 2)


def main():
    means = aggregate()
    # 导出聚合数据
    all_sp = sorted({sp for d in means.values() for sp in d})
    with open(DATA_DIR / "pokemon_importance_ratings.csv", "w") as f:
        f.write("species," + ",".join(PLAYERS) + "\n")
        for sp in all_sp:
            row = [f"{means[p][sp]:.4f}" if sp in means[p] else "" for p in PLAYERS]
            f.write(sp + "," + ",".join(row) + "\n")
    print(f"聚合物种数: {len(all_sp)}")

    # ---------- Fig 6.2: CCC 热图 ----------
    n = len(PLAYERS)
    M = np.full((n, n), np.nan)
    for i in range(n):
        for j in range(i):
            common = sorted(set(means[PLAYERS[i]]) & set(means[PLAYERS[j]]))
            if len(common) < 20:
                continue
            x = [means[PLAYERS[i]][sp] for sp in common]
            y = [means[PLAYERS[j]][sp] for sp in common]
            M[i, j] = lins_ccc(x, y)

    plt.rcParams.update({"font.size": 9, "savefig.dpi": 450, "savefig.bbox": "tight"})
    fig, ax = plt.subplots(figsize=(6.2, 5.2))
    mask = np.triu(np.ones((n, n), dtype=bool), k=0)
    im = ax.imshow(np.ma.masked_array(M, mask=mask), cmap="RdBu_r", vmin=0.5, vmax=0.9, aspect="equal")
    for i in range(n):
        for j in range(i):
            if not np.isnan(M[i, j]):
                v = M[i, j]
                ax.text(j, i, f"{v:.2f}", ha="center", va="center", fontsize=8,
                        color="white" if (v > 0.8 or v < 0.56) else "#333333")
    labels = [DISPLAY.get(p, p) for p in PLAYERS]

    # CCC 矩阵导出（csv + 终端表格）
    with open(DATA_DIR / "ccc_matrix.csv", "w") as f:
        f.write("player," + ",".join(labels) + "\n")
        for i in range(n):
            row = ["" if (j >= i or np.isnan(M[i, j])) else f"{M[i, j]:.3f}" for j in range(n)]
            f.write(labels[i] + "," + ",".join(row) + "\n")
    print("\nCCC 矩阵（下三角）：")
    print(f"{'':<22}" + "".join(f"{l[:10]:>11}" for l in labels))
    for i in range(n):
        cells = "".join((f"{M[i, j]:>11.3f}" if (j < i and not np.isnan(M[i, j])) else f"{'':>11}") for j in range(n))
        print(f"{labels[i]:<22}{cells}")
    ax.set_xticks(range(n)); ax.set_xticklabels(labels, fontsize=8, rotation=45, ha="right")
    ax.set_yticks(range(n)); ax.set_yticklabels(labels, fontsize=8)
    ax.grid(False)
    for s in ax.spines.values():
        s.set_visible(False)
    fig.colorbar(im, ax=ax, shrink=0.75, label="Lin's concordance correlation coefficient")
    fig.savefig(OUT / "fig6_2_ccc_heatmap.png", dpi=450)
    fig.savefig(OUT / "fig6_2_ccc_heatmap.pdf")
    print("fig6_2 done")

    # ---------- Fig 6.3: 评分 vs TBSV ----------
    dex = json.load(open(DEX))

    def dex_entry(sp):
        # Wishiwashi 在 HP>25% 时为鱼群形态（随机对战等级下常态），用 School 形态种族值
        if sp == "wishiwashi":
            return dex.get("wishiwashischool")
        # Gastrodon-East 与默认（West）形态种族值相同（475），静态图鉴未单列
        if sp == "gastrodoneast":
            return dex.get("gastrodon")
        return dex.get(sp)

    tbsv, rating, display = {}, {}, {}
    for sp in all_sp:
        entry = dex_entry(sp)
        if not entry or "baseStats" not in entry:
            continue
        bs = entry["baseStats"]
        tbsv[sp] = sum(bs[k] for k in ("hp", "atk", "def", "spa", "spd", "spe"))
        per_player = [means[p][sp] for p in PLAYERS if sp in means[p]]
        rating[sp] = float(np.mean(per_player))
        display[sp] = "Gastrodon-East" if sp == "gastrodoneast" else entry.get("name", sp)
    xs = np.array([tbsv[sp] for sp in tbsv])
    ys = np.array([rating[sp] for sp in tbsv])
    names = list(tbsv)
    # 回归与相关
    slope, intercept = np.polyfit(xs, ys, 1)
    r = float(np.corrcoef(xs, ys)[0, 1])
    r2 = r ** 2
    xr = np.argsort(xs)
    rho = float(np.corrcoef(np.argsort(xr), np.argsort(np.argsort(ys)))[0, 1])  # Spearman 近似
    resid = ys - (slope * xs + intercept)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(9.6, 4.2), gridspec_kw={"width_ratios": [1.5, 1]})
    ax1.scatter(xs, ys, s=6, alpha=0.35, color="#4E79A7", edgecolors="none")
    xline = np.linspace(xs.min(), xs.max(), 50)
    ax1.plot(xline, slope * xline + intercept, color="#333333", linewidth=1.2)
    ax1.text(0.03, 0.97, f"r = {r:.2f}  R² = {r2:.2f}\nρ = {rho:.2f}  n = {len(xs)}",
             transform=ax1.transAxes, va="top", fontsize=9,
             bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor="#cccccc"))
    ax1.set_xlabel("Total Base Stat Value")
    ax1.set_ylabel("Mean Importance Rating")
    ax1.set_title("(a)", fontsize=10)
    ax1.grid(alpha=0.3)

    # 残差最大的离群（上下各 4 + Gastrodon-East，共 9 个）。
    # zoroark / wishiwashi 等机制性 artifact 不排除，正文 §6.2 专门讨论
    order = np.argsort(-np.abs(resid))
    top = np.array(order[:9])
    top_sorted = top[np.argsort(-resid[top])]
    ylab = []
    for k, i in enumerate(top_sorted):
        sp = names[i]
        ylab.append(display[sp])
        ax2.plot([0, resid[i]], [k, k], color="#999999", linewidth=1)
        ax2.plot(resid[i], k, "o", color="#C73E1D" if resid[i] > 0 else "#4E79A7", markersize=5)
    # 离群点标签：手工指定位置（自动避让在这簇高分点上不可靠）
    LABEL_POS = {
        "dracovish": (458, 8.38), "ditto": (255, 6.72), "zygarde10": (528, 7.98),
        "aegislash": (558, 7.72), "wobbuffet": (352, 7.02), "mimikyubusted": (352, 7.45),
        "arctovish": (562, 6.98), "silvallybug": (598, 4.64), "gastrodoneast": (310, 8.42),
    }
    for i in top_sorted:
        sp = names[i]
        tx, ty = LABEL_POS.get(sp, (xs[i] + 8, ys[i] + 0.12))
        ax1.annotate(display[sp], xy=(xs[i], ys[i]), xytext=(tx, ty), fontsize=7,
                     color="#333333",
                     arrowprops=dict(arrowstyle="-", color="#999999", lw=0.6))
    ax2.axvline(0, color="#888780", linewidth=0.8)
    ax2.set_yticks(range(len(ylab)))
    ax2.set_yticklabels(ylab, fontsize=8)
    ax2.invert_yaxis()
    ax2.set_xlabel("Residual (rating points)")
    ax2.set_title("(b)", fontsize=10)
    ax2.grid(axis="x", alpha=0.3)
    fig.tight_layout()
    fig.savefig(OUT / "fig6_3_rating_vs_tbsv.png", dpi=450)
    fig.savefig(OUT / "fig6_3_rating_vs_tbsv.pdf")
    print(f"fig6_3 done (n={len(xs)}, r={r:.2f}, rho={rho:.2f})")


if __name__ == "__main__":
    main()
