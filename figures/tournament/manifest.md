# 主实验图表 Data Manifest（2026-08-10，12000 局干净数据版）

数据源：`battle_log/multistage_tournament/20260808-082940/`（合并后，24 matchup × 500 局，全部通过时长/记忆覆盖质检）
分析脚本目录：`figures/tournament/`

| Figure | 脚本 | 内容 | 状态 |
|---|---|---|---|
| Fig 5.1/5.2（seat bias） | — | **缺数据**：5000 局 heuristic 自对弈数据不在本地 | ⏳ 需重跑（无 LLM，纯引擎，可本地跑） |
| Fig 5.3（α 热图） | fig5_3_alpha_heatmap.py | uniform/weighted 两组 3×3 配对胜率 | ✅ |
| Fig 5.4（T 热图） | fig5_4_t_heatmap.py | uniform/weighted/pokellmon 三组 T=3/5/10 | ✅ |
| Fig 5.5（BT 排名） | fig5_5_bt_ranking.py | 16 玩家 β + 95% CI，heuristic=0 参照 | ✅ |
| Fig 5.6（Wald 矩阵） | fig5_6_wald_matrix.py | 8 个关键玩家 28 对 Holm 校正 p 值 | ✅ |
| Fig 5.7（Elo 洗牌） | fig5_7_elo_shuffle.py | 500 次 matchup 内置换，K=32 | ✅ |
| Fig 6.1（滚动胜率） | fig6_1_rolling_winrate.py | 6 个关键 matchup，窗口 50 | ✅ |
| Table 6.1（对局长度） | 见下方结果 | 按 KAG 玩家数分组 | ✅（趋势与原文不同，见报告） |
| Fig 6.2/6.3（宝可梦评分） | — | **缺数据**：LLM 评分数据不在本地 | ⏳ 需找原始数据或重跑评分 |

## 关键数字（新数据）

- BT 排名：heuristic(0) > wb(-0.138) > wa(-0.256) > w2(-0.320) > w1(-0.339) > … > p(-0.406) > lt0_v(-0.551) > lt0(-0.600)
- 全配对 Holm（28 对）：wb>p <.001✅ / wa>lt0 0.005✅ / wa>lt0_v 0.026✅ / wa vs p 0.265✗ / wb vs heuristic 0.359✗（即 wb≈heuristic 成立）/ heuristic>wa <.001 / w1 vs lt0 0.334✗ / w2 vs lt0 0.274✗ / lt0 vs lt0_v 1.0✗
- Table 6.1：nP=0: 24.41±7.42 / nP=1: 22.55±6.09 / nP=2: 23.97±8.75（**原文单调递减趋势未复现**）
