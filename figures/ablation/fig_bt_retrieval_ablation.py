"""
Figure: Bradley-Terry strength estimates for the retrieval-information ablation
(lt0 / lt0_v / lt0_w), merged over the two 2026-08-08 pool runs (1000 battles per matchup).

论文章节: §5.3 ablation（探索性分析）

输出: results CSV + PNG (450 DPI) + SVG
"""

import json
import math
from pathlib import Path

import numpy as np
import matplotlib.pyplot as plt

# ---- 数据源 ----
# 默认（历史版）：本地/中转站时代的三轮 round-robin（pool×2 + roundrobin，
# 各 500/matchup → 每对 1500 局，共 4500 局平衡设计）。
# 若设了 ABLATION_RR_DIR（RunPod 官方对照组的新 roundrobin run 目录），
# 则以新数据为主数据集；锦标赛新净数据里的 lt0 系 matchup 也可并入——
# 由 regenerate_all.py 传入，具体划分在数据分析时定稿。
import os as _os

_RR_ENV = _os.environ.get("ABLATION_RR_DIR", "").strip()
if _RR_ENV:
    RUNS = [Path(_RR_ENV) / "matchups"]
else:
    RUNS = [
        Path("/Users/zhuodongyin/Desktop/thesisproject/battle_log/agent_ablation_pool/20260808-082611/matchups"),
        Path("/Users/zhuodongyin/Desktop/thesisproject/battle_log/agent_ablation_pool/20260808-190058/matchups"),
        Path("/Users/zhuodongyin/Desktop/thesisproject/battle_log/lt0_roundrobin/20260809-000945/matchups"),
    ]
PLAYERS = ["thesis_lt0", "thesis_lt0_v", "thesis_lt0_w"]
LABELS = {"thesis_lt0": "lt0 (Extended)", "thesis_lt0_v": "lt0_v (Regular)", "thesis_lt0_w": "lt0_w (Extension-only)"}
REF = "thesis_lt0_v"  # β = 0 参照

# 色盲友好配色（顶刊规范）
COLORS = {"thesis_lt0": "#0077BB", "thesis_lt0_v": "#009988", "thesis_lt0_w": "#EE7733"}

OUT_DIR = Path(__file__).parent


def load_win_matrix():
    wins = {p: {q: 0 for q in PLAYERS} for p in PLAYERS}
    games = {p: {q: 0 for q in PLAYERS} for p in PLAYERS}
    for run in RUNS:
        for f in run.glob("*.jsonl"):
            for line in f.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                a, b = r["player_a"], r["player_b"]
                if a not in wins or b not in wins:
                    continue
                games[a][b] += 1
                games[b][a] += 1
                if r["result"] == "a_win":
                    wins[a][b] += 1
                elif r["result"] == "b_win":
                    wins[b][a] += 1
    return wins, games


def fit_bt(wins, games):
    """Newton-Raphson for Bradley-Terry with beta[REF] = 0."""
    free = [p for p in PLAYERS if p != REF]
    idx = {p: i for i, p in enumerate(free)}
    beta = {p: 0.0 for p in PLAYERS}

    pairs = [(i, j) for i in PLAYERS for j in PLAYERS if i < j and games[i][j] > 0]

    for _ in range(200):
        grad = np.zeros(len(free))
        info = np.zeros((len(free), len(free)))
        for i, j in pairs:
            n = games[i][j]
            ei, ej = math.exp(beta[i]), math.exp(beta[j])
            pij = ei / (ei + ej)
            w_i = wins[i][j]  # i 胜场
            # 梯度：胜场 - 期望
            gi = w_i - n * pij
            gj = (n - w_i) - n * (1 - pij)
            v = n * pij * (1 - pij)  # 信息贡献
            for pi, g in ((i, gi), (j, gj)):
                if pi in idx:
                    grad[idx[pi]] += g
            # 信息矩阵（观测信息 = -Hessian）
            for x, sx in ((i, +1.0), (j, -1.0)):
                if x not in idx:
                    continue
                for y, sy in ((i, +1.0), (j, -1.0)):
                    if y not in idx:
                        continue
                    info[idx[x], idx[y]] += v * sx * sy
        step = np.linalg.solve(info, grad)
        for p, i in idx.items():
            beta[p] += step[i]
        if np.max(np.abs(step)) < 1e-10:
            break

    cov = np.linalg.inv(info)
    return beta, free, idx, cov


def pairwise_tests(beta, free, idx, cov):
    """Wald 检验（两两 β 差）+ Holm 校正。"""
    pairs = [(PLAYERS[i], PLAYERS[j]) for i in range(3) for j in range(i + 1, 3)]

    def var_diff(a, b):
        va = cov[idx[a], idx[a]] if a in idx else 0.0
        vb = cov[idx[b], idx[b]] if b in idx else 0.0
        cab = cov[idx[a], idx[b]] if (a in idx and b in idx) else 0.0
        return va + vb - 2 * cab

    rows = []
    for a, b in pairs:
        diff = beta[a] - beta[b]
        se = math.sqrt(var_diff(a, b))
        z = diff / se
        p = math.erfc(abs(z) / math.sqrt(2))
        rows.append({"pair": f"{LABELS[a]} vs {LABELS[b]}", "diff": diff, "se": se, "z": z, "p": p})
    # Holm
    order = sorted(range(len(rows)), key=lambda i: rows[i]["p"])
    m = len(rows)
    adj = [0.0] * m
    running_max = 0.0
    for rank, i in enumerate(order):
        val = min(1.0, rows[i]["p"] * (m - rank))
        running_max = max(running_max, val)
        adj[i] = running_max
    for i, r in enumerate(rows):
        r["p_holm"] = adj[i]
    return rows


def main():
    wins, games = load_win_matrix()
    beta, free, idx, cov = fit_bt(wins, games)
    tests = pairwise_tests(beta, free, idx, cov)

    # ---- 结果表（CSV + 终端输出） ----
    se_beta = {p: (math.sqrt(cov[idx[p], idx[p]]) if p in idx else 0.0) for p in PLAYERS}
    # Quasi-standard errors (Firth & de Menezes)：从模型协方差算两两差方差 v_ij，
    # 再解 q_i+q_j = v_ij（三玩家有精确解），让参照玩家也有误差棒。
    # 对局数不等（2000/1500/1500）时此方法依然严格成立。
    def _var_diff(a, b):
        va = cov[idx[a], idx[a]] if a in idx else 0.0
        vb = cov[idx[b], idx[b]] if b in idx else 0.0
        cab = cov[idx[a], idx[b]] if (a in idx and b in idx) else 0.0
        return va + vb - 2 * cab

    v = {}
    for i in range(3):
        for j in range(i + 1, 3):
            v[(PLAYERS[i], PLAYERS[j])] = _var_diff(PLAYERS[i], PLAYERS[j])

    def _v(a, b):
        return v.get((a, b), v.get((b, a)))

    q_var = {}
    for a, b, c in [(PLAYERS[0], PLAYERS[1], PLAYERS[2])]:
        q_var[a] = (_v(a, b) + _v(a, c) - _v(b, c)) / 2
        q_var[b] = (_v(a, b) + _v(b, c) - _v(a, c)) / 2
        q_var[c] = (_v(a, c) + _v(b, c) - _v(a, b)) / 2
    q_se = {p: math.sqrt(max(q_var[p], 0.0)) for p in PLAYERS}
    lines = ["player,label,beta,quasi_se,ci95_lo,ci95_hi,total_wins,total_games,win_rate"]
    for p in sorted(PLAYERS, key=lambda x: -beta[x]):
        w = sum(wins[p].values())
        n = sum(games[p].values())  # games[p][q] 每局只给 p 侧计一次
        lo, hi = beta[p] - 1.96 * q_se[p], beta[p] + 1.96 * q_se[p]
        lines.append(f"{p},{LABELS[p]},{beta[p]:.4f},{q_se[p]:.4f},{lo:.4f},{hi:.4f},{w},{n},{w/n:.4f}")
    (OUT_DIR / "bt_results.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))

    print("\nWald pairwise tests (Holm-corrected):")
    for r in tests:
        print(f"  {r['pair']}: Δβ={r['diff']:+.4f} (SE {r['se']:.4f}), z={r['z']:+.2f}, p={r['p']:.4f}, p_holm={r['p_holm']:.4f}")

    # ---- 图 ----
    plt.rcParams.update({
        "font.size": 10, "axes.labelsize": 10,
        "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.alpha": 0.3, "axes.grid.axis": "x",
        "savefig.dpi": 450, "savefig.bbox": "tight",
    })
    ordered = sorted(PLAYERS, key=lambda x: beta[x])  # 从下到上递增
    fig, ax = plt.subplots(figsize=(5.5, 2.6))
    y_pos = np.arange(len(ordered))
    for y, p in zip(y_pos, ordered):
        lo = beta[p] - 1.96 * q_se[p]
        hi = beta[p] + 1.96 * q_se[p]
        ax.plot([lo, hi], [y, y], color=COLORS[p], linewidth=1.8, solid_capstyle="round")
        ax.plot(beta[p], y, "o", color=COLORS[p], markersize=7, markeredgecolor="white", markeredgewidth=0.8)
        ax.text(hi + 0.012, y, f"β = {beta[p]:+.3f}   [{lo:+.3f}, {hi:+.3f}]",
                va="center", fontsize=9, color=COLORS[p])
    mean_beta = float(np.mean([beta[p] for p in PLAYERS]))
    ax.axvline(mean_beta, color="#888780", linestyle="--", linewidth=1)
    ax.text(mean_beta, len(ordered) - 0.28, f" mean = {mean_beta:.3f}", fontsize=8.5, color="#5F5E5A")
    ax.set_yticks(y_pos)
    ax.set_yticklabels([LABELS[p] for p in ordered])
    ax.set_xlabel("Bradley–Terry strength estimate (β, 95% CI)")
    ax.set_ylim(-0.6, len(ordered) - 0.4)
    ax.set_xlim(left=min(0, min(beta[p] - 1.96 * q_se[p] for p in PLAYERS) - 0.05))

    fig.savefig(OUT_DIR / "fig_bt_retrieval_ablation.png", dpi=450)
    fig.savefig(OUT_DIR / "fig_bt_retrieval_ablation.pdf")
    print(f"\nfigure → {OUT_DIR}/fig_bt_retrieval_ablation.{{png,svg}}")


if __name__ == "__main__":
    main()
