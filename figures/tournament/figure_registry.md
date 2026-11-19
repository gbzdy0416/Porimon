# 原论文图表逐张登记表 + 复刻状态（2026-08-10）

数据源：12000 局干净数据 + snapshots 评分聚合。目录 `figures/tournament/`，全部 PNG+SVG 450DPI。

| 原图 | 内容/版式 | 复刻 | 新数据要点 |
|---|---|---|---|
| Fig 5.1 | seat bias 累计胜率折线 | ⏭️ 用户说不改 | — |
| Fig 5.2 | seat bias 柱状+CI | ⏭️ 用户说不改 | — |
| Fig 5.3 | α 优化：2 并排下三角热图（Uniform/Weighted），3 位小数，0-1 colorbar，Agent/Opponent 轴 | ✅ | 组内差异 0.46-0.53，噪声级；"α=0.7 最优"仍只是按胜场 |
| Fig 5.4 | T 优化：3 竖堆下三角热图（Uniform/Weighted/PokéLLMon） | ✅ | Porimon 两组 T10 占优（0.51-0.57）；PokéLLMon 组 0.48-0.52 无趋势——**原文"higher T better"对 PokéLLMon 不再成立** |
| Fig 5.5 | BT 排名：水平条形+发散配色+误差须+数值标注，heuristic 置顶=0 | ✅ | heuristic > wb > wa > … > p > lt0_v > lt0 |
| Fig 5.6 | **森林图**（不是矩阵！）：11 个 focused 对比，Holm m=11，β_diff+CI+p_adj 标注 | ✅ | 显著：wb>p（0.0002）、heuristic>lt0/p/wa；不显著：wb≈heuristic（0.138）、w1/w2 vs lt0（0.11）、wa vs p（0.116）、wa vs wb（0.123）、lt0 vs lt0_v（0.519）、lt0_v vs p（0.170） |
| Fig 5.7 | Elo 置换检验（n=500, seed=42）：蓝点+黑区间+红均值方块+数值标注 | ✅ | 结论同原文：区间全重叠，Elo 不稳 |
| Fig 6.1 | 3×2 子图网格滚动胜率（window=50），每 panel 标题 | ✅ | 无趋势，与原文一致 |
| Table 6.1 | 按 KAG 玩家数分组的对局长度 | ✅ 数字 | 24.41/22.55/23.97——**单调递减未复现** |
| Fig 6.2 | 10 个 lt1 玩家两两 Lin's CCC 下三角热图 | ✅ | CCC 0.36-0.86（原 0.53-0.87）；w1_T10×w2_T10 最高 0.86 |
| Fig 6.3 | (a) 评分 vs TBSV 散点+回归+离群标注 (b) 残差棒棒糖 | ✅ | n=457、r=0.68、ρ=0.63（原 n=458、r=0.69、ρ=0.62——**几乎完美复现**）；新高估离群：Wishiwashi/Ditto/Wobbuffet/Corsola-Galar/Dracovish/Zygarde-Complete；低估：Silvally-Grass |

## ⚠️ 两个需要你拍板的问题

1. **p 的身份变了**：原文 p=pokellmon_T10；本次 T 扫描 t3 与 t10 总胜场并列 501，tiebreak 决出 t3 → 本次 p=pokellmon_T3，且所有 p 参与的对局都是 t3 打的。要么接受 p=T3（推荐，数据如此），要么重打 p 相关对局
2. **Fig 6.3 物种名是原始 id**（wishiwashi、mimikyu busted…），进论文前需美化（Wishi-Washi 等）——小活，定稿时处理

## 版式微调记录

- 5.6 从矩阵改为森林图（复刻原版），检验族 m=11（与原文一致）——比 28 对全配对的口径宽松，数字以森林图为准
- 5.5 从点区间图改为水平条形图（复刻原版）
- 6.1 从单图多线改为 3×2 子图（复刻原版）
