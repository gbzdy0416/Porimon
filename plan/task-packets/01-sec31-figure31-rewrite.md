# Task Packet 01 — §3.1 Overview 改写（配合 Figure 3.1 新图）

- **Scope**：§3.1 Overview 正文 + Figure 3.1 caption
- **Files to read**：Porimon.pdf 第 18–19 页（旧 §3.1）；agentplayer_workflow.pdf v2（新图）
- **Files allowed to edit**：论文 LaTeX 源码中 §3.1 对应文件（用户侧操作）
- **Required skills**：writing-chapters（流程参考）；本包只产中文要点
- **Evidence/data inputs**：新图节点结构（下方）；旧正文 5-component 列表
- **Required artifacts**：用户英文初稿 → 两阶段 review（规范合规 + 质量）
- **Rejection checks**：正文与新图节点对不上 / caption 与正文重复 / 术语未用定稿形式
- **Validation commands**：用户编译 PDF 后核对图引用、术语、页码

---

## 新图节点结构（v2 定稿）

```
Retrieve Battle State
  → Prompt Assembly，输入为 5 个信息源：
    1. Prompt About Background（建议改名 Background Prompt / Basic Prompt）
    2. Game Information Retrieval
    3. Previous Turns Information —— 图中标注 Short-Term KAG
    4. Experience Retrieval —— 图中标注 Long-Term KAG
    5. Damage Calculation via External API
  → LLM Inference
  → 失败分支（解析失败/推理错误）：
      Any Available Move? —Yes→ 选 base power 最高招式
                          —No → Randomly Switch Pokémon
  → Execute Action → Battle Status Update
  → Save Turn Information in RAM / Record Current Turn
  → Battle Finished? —No→ 回到 Retrieve Battle State
                    —Yes→ LLM-based Battle Evaluation
                        → Save Experience Item Into External File
```

## 正文内容要点（中文，用户据此写英文）

**第一段：图的功能定位 + 阅读导引**
- 一句话：Figure 3.1 展示 Porimon player 在单场比赛期间与赛后的完整工作流
- 说明图中两个标注（Short-Term KAG / Long-Term KAG）对应 LSTKAG 的两个组件
- 提醒读者：本节先讲 in-battle 流程，赛后流程（evaluation + experience 存储）在 §3.5 详述

**第二段：Prompt Assembly 的 5 个信息源（每个 2–3 句，讲"为什么"不讲"是什么"）**
1. Background prompt：问题定义、输入输出格式约束——为什么需要：固定 LLM 输出 schema，便于解析
2. Game Information Retrieval：从外部数据库取精确游戏规则——为什么：缓解 hallucination（引用 §1 的动机）
3. Previous Turns Information（Short-Term KAG）：本场开局到当前的文本记录——为什么：有些信息只能从自然语言状态推出（前向引用 §3.4 的 Ninjask/Drifblim 例子）
4. Experience Retrieval（Long-Term KAG）：相似历史对局的经验摘要——为什么：跨局知识积累是本文核心贡献（前向引用 §3.5）
5. Damage Calculation via External API：精确伤害估计——为什么：LLM 不擅长精确计算（引用 §1 动机 + §3.3 详述）

**第三段：推理与 fallback**
- LLM 基于 prompt 给出 action；解析失败/超时/非法 action 的处理链
- fallback 两层：有可用招式 → 最高 base power；无可用招式 → 随机换宠
- 为什么这么设计：保证 agent 永不卡死；弱 fallback 让评估反映 LSTKAG 本身贡献（前向引用 §3.2 design decisions）

**第四段（可选，1–2 句）：赛后阶段**
- 比赛结束后 LLM 总结本场记录，经验存入外部文件供未来检索——细节见 §3.5

## Caption 内容要点

- 第一句：这是什么图（单场比赛期间与赛后的 workflow）
- 第二句：图中 Short-Term KAG / Long-Term KAG 标注与 LSTKAG 组件的对应关系
- （可选）第三句：fallback 分支一句话
- 注意与正文不重复：caption 讲"图里有什么"，正文讲"为什么这么设计"

## 术语检查清单（写完必过）

- [ ] Short-Term KAG / Long-Term KAG（T 大写带连字符）
- [ ] base power（两个词，正文叙述）；图中保留 Base Power 可接受
- [ ] Background Prompt / Basic Prompt 与图最终措辞一致
- [ ] Pokémon / move / ability 等首次出现斜体（若 §3.1 是该词首次出现处）
