"""新主实验（20260808-082940 重跑，12000 局）的 BT 分析。

与论文 §4.5 一致：以 heuristic 为参照玩家拟合 Bradley-Terry，
对论文 §5.3/§5.4 的关键对比做 Wald 检验 + Holm 校正。
输出：bt_tournament_results.csv + 终端报告。
"""
import json
import math
from collections import defaultdict
from pathlib import Path

import numpy as np

import os as _os
MATCHUPS = Path(_os.environ.get("PORIMON_RUN_DIR", "/Users/zhuodongyin/Desktop/thesisproject/battle_log/multistage_tournament/20260808-082940")) / "matchups"
OUT_CSV = Path(__file__).parent / "bt_tournament_results.csv"

REF = "heuristic"

# 展示名（与论文 Table 4.1 命名约定对齐）
LABELS = {
    "heuristic": "heuristic",
    "pokellmon_t3": "pokellmon_T3",
    "pokellmon_t5": "pokellmon_T5",
    "pokellmon_t10": "p (pokellmon_T10)",
    "thesis_lt0": "lt0",
    "thesis_lt0_v": "lt0_v",
    "lt1_uniform_a03": "lt1_uniform_a03",
    "lt1_uniform_a05": "lt1_uniform_a05",
    "lt1_uniform_a07": "w1 (lt1_uniform_a07)",
    "lt1_weighted_a03": "w2 (lt1_weighted_a03)",
    "lt1_weighted_a05": "lt1_weighted_a05",
    "lt1_weighted_a07": "lt1_weighted_a07",
    "lt1_uniform_a07_t3": "w1_T3",
    "lt1_uniform_a07_t10": "wa (w1_T10)",
    "lt1_weighted_a03_t3": "w2_T3",
    "lt1_weighted_a03_t10": "wb (w2_T10)",
}

# 论文关键对比（Wald + Holm）
KEY_PAIRS = [
    ("thesis_lt0", "thesis_lt0_v"),                # §5.3 扩展信息消融
    ("lt1_uniform_a07", "thesis_lt0"),             # §5.3 长期记忆贡献（uniform）
    ("lt1_weighted_a03", "thesis_lt0"),            # §5.3 长期记忆贡献（weighted）
    ("lt1_uniform_a07", "lt1_weighted_a03"),       # §5.3 检索策略对比
    ("lt1_uniform_a07_t10", "heuristic"),          # §5.4 wa vs heuristic
    ("lt1_weighted_a03_t10", "heuristic"),         # §5.4 wb vs heuristic
    ("lt1_uniform_a07_t10", "pokellmon_t10"),       # §5.4 wa vs p
    ("lt1_weighted_a03_t10", "pokellmon_t10"),      # §5.4 wb vs p
]


def load_win_matrix():
    wins = defaultdict(lambda: defaultdict(int))
    games = defaultdict(lambda: defaultdict(int))
    for f in sorted(MATCHUPS.glob("*.jsonl")):
        for line in open(f):
            if not line.strip():
                continue
            r = json.loads(line)
            a, b = r["player_a"], r["player_b"]
            games[a][b] += 1
            if r["result"] == "a_win":
                wins[a][b] += 1
            elif r["result"] == "b_win":
                wins[b][a] += 1
    return wins, games


def fit_bt(wins, games):
    players = sorted({p for p in games} | {p for g in games.values() for p in g})
    free = [p for p in players if p != REF]
    idx = {p: i for i, p in enumerate(free)}
    beta = {p: 0.0 for p in players}

    for _ in range(300):
        grad = np.zeros(len(free))
        info = np.zeros((len(free), len(free)))
        for a in players:
            for b, n in games[a].items():  # 每局只在 a 侧记录一次，直接遍历即有向覆盖全部对局
                ep, eq = math.exp(beta[a]), math.exp(beta[b])
                pi = ep / (ep + eq)
                if a in idx:
                    grad[idx[a]] += wins[a][b] - n * pi
                if b in idx:
                    grad[idx[b]] += wins[b][a] - n * (1 - pi)
                v = n * pi * (1 - pi)
                if a in idx:
                    info[idx[a], idx[a]] += v
                if b in idx:
                    info[idx[b], idx[b]] += v
                if a in idx and b in idx:
                    info[idx[a], idx[b]] -= v
                    info[idx[b], idx[a]] -= v
        step = np.linalg.solve(info + 1e-9 * np.eye(len(free)), grad)
        for p, i in idx.items():
            beta[p] += step[i]
        if np.max(np.abs(step)) < 1e-10:
            break
    cov = np.linalg.pinv(info)
    return players, beta, idx, cov


def main():
    wins, games = load_win_matrix()
    players, beta, idx, cov = fit_bt(wins, games)

    se = {}
    for p in players:
        se[p] = math.sqrt(cov[idx[p], idx[p]]) if p in idx else 0.0

    lines = ["player,label,beta,se,ci95_lo,ci95_hi,total_wins,total_games,win_rate"]
    print(f"{'player':<28} {'β':>7} {'SE':>6} {'95% CI':>18} {'胜/局':>10} {'胜率':>7}")
    for p in sorted(players, key=lambda x: -beta[x]):
        w = sum(wins[p].values())
        n = sum(games[p][q] + games[q][p] for q in set(list(games[p]) + [q2 for q2 in players if p in games[q2]]))
        lo, hi = beta[p] - 1.96 * se[p], beta[p] + 1.96 * se[p]
        wr = w / n if n else float("nan")
        print(f"{LABELS.get(p,p):<28} {beta[p]:>7.3f} {se[p]:>6.3f} [{lo:>6.3f},{hi:>6.3f}] {w:>5}/{n:<4} {wr:>7.1%}")
        lines.append(f"{p},{LABELS.get(p,p)},{beta[p]:.4f},{se[p]:.4f},{lo:.4f},{hi:.4f},{w},{n},{wr:.4f}")

    # Wald + Holm
    tests = []
    for a, b in KEY_PAIRS:
        d = beta[a] - beta[b]
        va = cov[idx[a], idx[a]] if a in idx else 0.0
        vb = cov[idx[b], idx[b]] if b in idx else 0.0
        vab = cov[idx[a], idx[b]] if (a in idx and b in idx) else 0.0
        s = math.sqrt(va + vb - 2 * vab)
        z = d / s
        pval = math.erfc(abs(z) / math.sqrt(2))
        tests.append({"a": a, "b": b, "diff": d, "se": s, "z": z, "p": pval})
    order = sorted(range(len(tests)), key=lambda i: tests[i]["p"])
    m = len(tests)
    for rank, i in enumerate(order):
        tests[i]["p_holm"] = min(1.0, tests[i]["p"] * (m - rank))
    print("\n关键对比（Wald + Holm，对照论文 §5.3/§5.4）：")
    for t in tests:
        print(f"  {LABELS.get(t['a'],t['a']):>22} vs {LABELS.get(t['b'],t['b']):<22} "
              f"Δβ={t['diff']:+.3f} (SE {t['se']:.3f}) z={t['z']:+.2f} p={t['p']:.4f} p_holm={t['p_holm']:.4f}")

    OUT_CSV.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nCSV → {OUT_CSV}")


if __name__ == "__main__":
    main()
