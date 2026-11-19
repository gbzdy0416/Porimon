# Project Overview — Porimon 毕业论文修订

## 基本信息

- **论文**：Porimon: A Large Language Model-Based Pokémon Battle Agent Enhanced by Long/Short-Term Knowledge Augmented Generation
- **类型**：TUM 本科毕业论文（英文，Krcmar Lab 模板），已提交（2026-08-05）
- **当前阶段**：Advisor 反馈后的修订期；远期目标：精简改写投会议
- **Advisor**：Fengjunjie Pan, M.Sc.；Supervisor：Prof. Dr.-Ing. Alois Knoll
- **论文 PDF**：/Users/zhuodongyin/Downloads/Porimon.pdf（正文约 40 页）
- **新 Figure 3.1**：/Users/zhuodongyin/Desktop/agentplayer_workflow.pdf（v2 已定稿结构）

## 协作方针（最高优先级，用户明确要求）

- **AI 给中文内容要点，用户自己写英文正文**
- 例外：专业术语、LaTeX 代码、数学公式可直接给英文
- 目的：降低 AIGC 检测率/查重风险；保证用户写作声音；为会议版本打基础
- 推论：task packet 只放中文要点 + 英文术语，不放英文成稿；review 用中文反馈

## Advisor 修改意见（2026-08-06 收到，微信截图）

1. 论文写得不够详细、感觉有点短 → 实质是**信息密度不足**，非页数问题
2. 每个图/设计都可展开讲，**Figure 3.1 可以讲很多东西**
3. 宝可梦特殊术语建议换字体（如斜体）
4. **Table 4.1 介绍不清**，w1_T3 等命名看不懂
5. 每张图/表都要有详细介绍

## 已定规则

- **术语排版**：所有游戏术语首次出现斜体、之后正体；清单见 ../pokemon_terms_checklist.md
- **术语大小写定稿**：Short-Term KAG / Long-Term KAG（T 大写带连字符，以 Figure 3.1 v2 为准，正文全局统一）
- **玩家命名约定**：w1=uniform 最优、w2=weighted 最优、w1_T3/T10=T 变体、wa/wb=T 优化后最终版、p=PokéLLMon 基线、lt0/lt0_v=无 Long-Term KAG
- **LaTeX 宏**：\poke \move \itemname \ability \gterm（见术语清单）

## 修订范围

仅改写与扩写，不改实验、不改结论、不改章节大结构。引用只增不减，新增引用必须可追溯（用户确认来源）。
