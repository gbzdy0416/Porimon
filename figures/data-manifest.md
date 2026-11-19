# Data Manifest — Porimon 修订图表

| Figure | Data file | Real/mock | Source | Script | Outputs |
|---|---|---|---|---|---|
| fig_bt_retrieval_ablation | bt_results.csv | **real** | 4 个 run 目录（见下） | figures/ablation/fig_bt_retrieval_ablation.py | figures/ablation/fig_bt_retrieval_ablation.{png,svg} |

## 数据源（探索性消融专用数据集，全部修复后实现）

| Run | 路径 | 贡献 |
|---|---|---|
| pool 轮1 | battle_log/agent_ablation_pool/20260808-082611 | 500/matchup |
| pool 轮2 | battle_log/agent_ablation_pool/20260808-190058 | 500/matchup |
| roundrobin | battle_log/lt0_roundrobin/20260809-000945 | 500/matchup |

合计 **4500 局**，平衡设计（每对 1500）。multistage 锦标赛的 lt0_vs_lt0_v 500 局刻意不纳入（主实验数据集与探索性分析 provenance 分开）；其与探索性合并无显著异质性（p=0.21），纳入后 Holm p=0.079（敏感性说明）。

## 结果摘要（2026-08-09，4500 局版）

- β: lt0 +0.113 (quasi-SE 0.030), lt0_w +0.023 (0.030), lt0_v 0（参照，0.030）
- Wald + Holm：**lt0 vs lt0_v p_holm=0.022（显著）**；lt0 vs lt0_w p_holm=0.067；lt0_v vs lt0_w p_holm=0.583
- 解读：Extended 显著优于 Regular（效应量 ≈3 个百分点胜率）；Extension-only 居中与两者均不显著；纳入锦标赛 500 局的敏感性分析则不显著——真实效应处于边界量级
