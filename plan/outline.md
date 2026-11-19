# Outline — Porimon 论文结构与修订点标注

> 结构锁定（已提交版本），本文件只标注修订动作，不重排章节。

## 1 Introduction (p.1)
- 无需结构性修改
- 【新增·P1】奶奶原则入门段：简要介绍 Pokémon Battle 基本规则（回合、招式、属性、特性、道具、换宠、击倒、胜负条件），放 §1 末尾或 §2.4 开头——advisor"把读者当奶奶"原则的直接回应

## 2 Related Work (p.3)
- §2.2 LLM-Based Agents：可补 Chain-of-Thought 引用（Wei et al. 2022，需用户确认来源）【P2】
- §2.4 Games for Agent Evaluation：薄，扩写 Pokémon 作为 benchmark 的独特性（对比 Chess/Go/StarCraft）【P1】
- §2.5 Similar Approaches：薄，明确写出 Research Gap（现有 LLM game agent 缺跨局经验积累）【P1】
- Figure 2.1 / 2.2 / Table 2.1 / 2.2：补图前引入段【P1】

## 3 Methodology (p.10)
- §3.1 Overview + **Figure 3.1（新图 v2）**：正文改写配合新图 5 信息源；展开每个信息源的设计动机【P0，进行中】
- §3.2 Design Decisions：扩写 justification（弱 fallback 为什么让评估更 clean）【P1】
- §3.4 Short-Term KAG：明确 sliding window T 的语义（含不含当前 turn）【P1】
- §3.5 Long-Term KAG：补 concrete walkthrough 例子；补 λ 定义（§6.2 提到 λ=0.7 但 §3.5 未定义）【P1】
- §3.6 Exception Handling：展开 fallback 细节（regenerate 次数、失败后逻辑）【P1】
- Figure 3.2：补详细引入与解读【P1】

## 4 Experiment Design (p.19)
- §4.1 + **Table 4.1**：表前加命名约定段落（w1/w2/wa/wb/p/lt0/lt0_v/后缀规则）【P0】
- 【条件项】若 lt0_w 实验落地：Table 4.1 加行（Extension-only）、命名段落补 lt0_w、§4.4.2 加消融 bullet、§5.3 加结果、§6.1.1 第 2 点改写、§6.1.2 深化（见任务包 03）
- §4.2 Environment Configuration：扩写 Gen8 Random Battle / 禁 Dynamax 的动机【P2】
- §4.3 Seat Bias Check：扩写实验设计依据【P2】
- Figure 4.1 Tournament 流程图：补解读【P1】
- §4.5 Statistical Methods：展开 Bradley-Terry / Wald+Holm-Bonferroni / Elo 的方法解释【P1】

## 5 Results (p.26)
- Figure 5.1/5.2 Seat Bias：补坐标轴与结论解读【P1】
- Figure 5.3/5.4 Hyperparameter heatmaps：补读图指导 + 结果解释【P1】
- Figure 5.5 Bradley-Terry ranking：补模型说明与 CI 解读【P1】
- Figure 5.6 Wald test：补图格式说明【P1】
- Figure 5.7 Shuffling test：补解读【P1】

## 6 Discussion (p.33)
- §6.1.1：4 点观察深化（negative result 讨论、attention 稀释解释需证据或引用）【P1】
- §6.1.2 Exploratory Analysis：Figure 6.1 / Table 6.1 / Table 6.2 / Figure 6.2/6.3 补解读与 implication【P1】
- §6.2 Limitation：9 点已较全，可选深化第 1、9 点【P2】

## 7 Conclusion (p.40)
- 检查是否回应 Introduction 的 research question【P2】

## 全文性任务
- 术语斜体替换（按 ../pokemon_terms_checklist.md，首次斜体）【P0】
- Short-Term / Long-Term KAG 大小写连字符全局统一【P0】
- Unburden 首字母大写修正（§3.4）【P0】
- 参考文献格式统一、缺页码检查【P2】
