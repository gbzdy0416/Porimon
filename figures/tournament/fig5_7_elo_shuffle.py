"""Figure 5.7: Elo 排名的洗牌检验（500 次置换）

复现原论文方法：只在同一 matchup 内置换对局顺序，跑完整 Elo 序列，
记录每个玩家的最终 Elo。红方块=均值，黑棒=中心 95% 经验区间，蓝点=单次运行。
"""
import random
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from tourndata import load_all, LABELS

OUT = Path(__file__).parent
K = 32.0
ELO0 = 1000.0
N_PERM = 500
rng = random.Random(42)


def elo_run(games):
    """games: [(a, b, result)]，result ∈ a_win/b_win/tie"""
    elo = {}
    for a, b, res in games:
        ea = elo.get(a, ELO0)
        eb = elo.get(b, ELO0)
        qa = 10 ** (ea / 400)
        qb = 10 ** (eb / 400)
        pa = qa / (qa + qb)
        sa = 1.0 if res == "a_win" else (0.0 if res == "b_win" else 0.5)
        elo[a] = ea + K * (sa - pa)
        elo[b] = eb + K * ((1 - sa) - (1 - pa))
    return elo


def main():
    data = load_all()
    # 每个 matchup 的对局序列（保持行序 = 完成序）
    per_matchup = []
    players = set()
    for stem, rows in sorted(data.items()):
        seq = []
        for r in rows:
            seq.append((r["player_a"], r["player_b"], r["result"]))
            players.update([r["player_a"], r["player_b"]])
        per_matchup.append(seq)
    players = sorted(players)

    finals = {p: [] for p in players}
    for _ in range(N_PERM):
        games = []
        for seq in per_matchup:
            s = seq[:]
            rng.shuffle(s)
            games.extend(s)
        elo = elo_run(games)
        for p in players:
            finals[p].append(elo.get(p, ELO0))

    ordered = sorted(players, key=lambda p: np.mean(finals[p]))
    plt.rcParams.update({
        "font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
        "savefig.dpi": 450, "savefig.bbox": "tight",
    })
    fig, ax = plt.subplots(figsize=(7.2, 4.6))
    xmax = 0
    for y, p in enumerate(ordered):
        vals = np.array(finals[p])
        lo, hi = np.percentile(vals, 2.5), np.percentile(vals, 97.5)
        mean = np.mean(vals)
        ax.scatter(vals, np.full_like(vals, y) + np.linspace(-0.3, 0.3, len(vals)),
                   s=2, alpha=0.25, color="#4E79A7", rasterized=True)
        ax.plot([lo, hi], [y, y], color="black", linewidth=2.2, solid_capstyle="round")
        ax.plot(mean, y, "s", color="#C73E1D", markersize=7)
        ax.text(hi + 12, y, f"{mean:.0f} [{lo:.0f}, {hi:.0f}]", va="center", fontsize=8, color="#333333")
        xmax = max(xmax, hi)
    ax.set_yticks(range(len(ordered)))
    ax.set_yticklabels([LABELS.get(p, p) for p in ordered])
    ax.set_xlabel("Elo Rating (mean, central 95% empirical interval)")
    ax.set_title(f"Elo Permutation (n={N_PERM}, seed=42)", fontsize=11, fontweight="bold")
    ax.set_xlim(right=xmax + 130)
    ax.grid(axis="x", alpha=0.3)
    fig.savefig(OUT / "fig5_7_elo_shuffle.png", dpi=450)
    fig.savefig(OUT / "fig5_7_elo_shuffle.pdf")
    print("fig5_7 done")


if __name__ == "__main__":
    main()
