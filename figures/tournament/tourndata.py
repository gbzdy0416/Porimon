"""共享数据加载：12000 局主实验（合并后干净数据）"""
import json
from pathlib import Path

import os as _os
RUN = Path(_os.environ.get("PORIMON_RUN_DIR", "/Users/zhuodongyin/Desktop/thesisproject/battle_log/multistage_tournament/20260808-082940")) / "matchups"

LABELS = {
    "heuristic": "heuristic",
    "pokellmon_t3": "pokellmon_T3",
    "pokellmon_t5": "pokellmon_T5",
    "pokellmon_t10": "p",
    "thesis_lt0": "lt0",
    "thesis_lt0_v": "lt0_v",
    "lt1_uniform_a03": "lt1_uniform_a03",
    "lt1_uniform_a05": "lt1_uniform_a05",
    "lt1_uniform_a07": "w1",
    "lt1_weighted_a03": "w2",
    "lt1_weighted_a05": "lt1_weighted_a05",
    "lt1_weighted_a07": "lt1_weighted_a07",
    "lt1_uniform_a07_t3": "w1_T3",
    "lt1_uniform_a07_t10": "wa",
    "lt1_weighted_a03_t3": "w2_T3",
    "lt1_weighted_a07_t3": "lt1_weighted_a07_t3",
    "lt1_weighted_a03_t10": "wb",
    "lt1_weighted_a07_t10": "lt1_weighted_a07_t10",
}


def load_all():
    """返回 {matchup_stem: [row, ...]}，行内 player_a/player_b/result/turns/duration_s"""
    out = {}
    for f in sorted(RUN.glob("*.jsonl")):
        rows = [json.loads(l) for l in open(f) if l.strip()]
        out[f.stem] = rows
    return out


def winrate_matrix(rows_by_matchup, players):
    """players×players 的胜率矩阵（行胜列），无对局为 None"""
    import numpy as np
    n = len(players)
    w = np.full((n, n), np.nan)
    for rows in rows_by_matchup.values():
        if not rows:
            continue
        a_name, b_name = rows[0]["player_a"], rows[0]["player_b"]
        if a_name not in players or b_name not in players:
            continue
        i, j = players.index(a_name), players.index(b_name)
        a_w = sum(1 for r in rows if r["result"] == "a_win")
        b_w = sum(1 for r in rows if r["result"] == "b_win")
        tot = a_w + b_w
        if tot:
            w[i, j] = a_w / tot
            w[j, i] = b_w / tot
    return w
