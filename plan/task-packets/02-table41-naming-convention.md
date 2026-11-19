# Task Packet 02 — Table 4.1 命名约定段落

- **Scope**：§4.1 Player Configuration，Table 4.1 之前新增命名约定段落；Table 4.1 caption 微调
- **Files to read**：Porimon.pdf 第 28–30 页（Table 4.1 + §4.4.1 定义）
- **Files allowed to edit**：论文 LaTeX 源码 §4.1 对应文件（用户侧操作）
- **Required artifacts**：用户英文初稿 → 两阶段 review
- **Rejection checks**：读者在 §4.1 仍需翻到 §4.4 才能理解命名 / 定义顺序混乱 / 与 §4.4.1 既有定义矛盾
- **Validation commands**：用户编译后核对交叉引用

---

## 问题诊断

Advisor 原话："table 4.1 你没有介绍仔细，我不知道比如 w1_T3 什么意思"。
根因：Table 4.1 出现在 p.20，但 w1/w2/p 的定义在 §4.4.1（p.21）和 Figure 4.1——**定义在使用之后**。

## 正文内容要点（中文，用户据此写英文）

**位置**：§4.1 内、Table 4.1 之前。

**写作顺序（定义链按依赖关系展开，不要按字母序）：**

1. 先交代实验者分三个实现族：rule-based heuristic（强基线）、PokéLLMon 实现（前作复现）、Porimon 实现（本文）
2. Porimon 族的命名按 hyperparameter 优化阶段递进：
   - `lt1_uniform_a03` 等：α 搜索阶段的候选（uniform/weighted × α∈{0.3,0.5,0.7}），命名编码了 scoring 策略和 α 值
   - `w1` / `w2`：α 优化的赢家（uniform → w1，weighted → w2），此时 T 暂固定为 5
   - `w1_T3` / `w1_T10`：w1 的 T 变体（T=3 / T=10，用于 T 优化阶段）
   - `wa` / `wb`：T 优化后的最终玩家（w1 → wa，w2 → wb）
3. PokéLLMon 族：`pokellmon_T3/T5/T10` 为 T 变体，`p` 为 T 优化后的最终基线
4. `lt0` / `lt0_v`：无 Long-Term KAG 的 Porimon 消融变体（Extended / Regular game information retrieval）
5. 一句收束：α 与 T 的完整优化流程见 §4.4.1 与 Figure 4.1；Unknown 单元格表示该玩家的最终配置由 §5.2 的优化结果确定

**Table 4.1 caption 调整要点**：
- 保留原意（所有受评估玩家及配置）
- 改为指向 §4.1 的命名约定（而非只指向 §4.4/Figure 4.1）
- 补一句 α、T 的定义位置（§3.5 / §3.4）

## 术语检查清单

- [ ] 命名符号用 \texttt{} 或保持正文默认（全文统一即可）
- [ ] Long-Term KAG 定稿形式
- [ ] 与 §4.4.1 既有定义文字不冲突（§4.4.1 可保留详细过程，§4.1 只做命名导览）
