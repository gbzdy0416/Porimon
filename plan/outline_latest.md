# Porimon 论文修订版 Outline（2026-08-09 最新）

总叙事线：**系统有效（主结论稳）→ 组件分解（消融）→ 诚实的不确定性处理（探索性分析）**

---

## §1 Introduction
- [ ] 新增 Pokémon 规则入门段（150–250 词）：回合、招式、属性、特性、道具、换宠、击倒、胜负——奶奶原则，读者零背景也能跟上
- [ ] 贡献列表微调：新增 lt0_w 消融作为"质疑→分解→修正"的故事线卖点

## §2 Background & Related Work
- [ ] §2.4/2.5 扩写（细节密度不足是 advisor 主诉）
- [ ] 可选：引 Liu et al. 2023 *Lost in the Middle*（arXiv:2307.03172，用前自核）支撑长 context 讨论

## §3 Method
- [ ] §3.1 配合新 Figure 3.1 重写：5 个信息源逐个讲设计动机（任务包 01 有逐段中文要点）
- [ ] Figure 3.1 内 "Prompt About Background" → Background/Basic Prompt
- [ ] §3.3 检索内容列举处加半句：*"opponent-side entries are included once revealed during play"*（防"文实不符"追问）
- [ ] §3.5 补 walkthrough 例子 + λ 定义
- [ ] 术语规范全章执行：Short-Term KAG / Long-Term KAG 大小写统一；游戏术语首现斜体（pokemon_terms_checklist.md）；Unburden 大写

## §4 Experimental Setup
- [ ] §4.1 加命名约定段（任务包 02）：定义链 w1/w2 → w1_T3/T10 → wa/wb → p → lt0/lt0_v → **lt0_w（Extension-only，Table 4.1 新增行）**
- [ ] §4.4.1 T 扫描：如实写 T=3/5/10 是我们引入的扫描（PokéLLMon 原论文未做 T 对比，仓库默认 T=0）
- [ ] §4.5 统计方法展开：BT 模型、Wald、Holm、quasi-variance 误差棒
- [ ] **实现说明（新）**：一句话交代最终实验使用修正后的 Extended 实现（伤害附录启用）；原始运行因配置缺陷作废——放 reproducibility 或 limitation

## §5 Results（等 multistage 重跑完成后动）
- [ ] 全部数字/图表用新主数据集重生
- [ ] 核对两个关键数：
  - wa/wb vs p（主线，预期稳或大改善——原始 Extended 是缺伤害表的"残血版"）
  - lt1 vs lt0（唯一悬念：原文 β 差 0.376、p≈0.013 贴边）
- [ ] §5.2 扫描结果措辞软化：组内差异处于噪声范围（p 的 T 扫描 50.1/49.8/50.1 为现成证据），"按总胜场选择代表配置"
- [ ] §5.3 消融（锦标赛内 lt0_vs_lt0_v 500 局）：如实报，不与探索性数据集混用
- [ ] 图表引入段：每张图/表前加"这是什么、怎么读、结论是什么"

## §6 Discussion
- [ ] §6.1.1 第 2 点改写：原"扩展信息有害"→ 复现未确认 → 稀释假说降级为未证实的解释候选
- [ ] §6.1.2 探索性消融（lt0_w 线，**数据已齐**）：
  - 图：fig_bt_retrieval_ablation.png（4500 局版，BT + quasi-SE 误差棒）
  - 核心结论（按保守度排序）：
    1. 效应量表述：Extended 相对 Regular ≈ +2.4~2.8 pp 胜率，方向在 4500/5000 两种数据划分下一致
    2. 显著性分层：探索性 4500 局 Holm 后 p=0.022；纳入锦标赛 500 局的敏感性分析 p=0.079
    3. lt0_w 居中，与两边均不显著
    4. 设计含义：无注意力稀释证据，Extended 作为默认配置安全
  - 限定语：样本量分辨边界 ±6 pp（单轮）/ ±3 pp（合并）
- [ ] 扩展信息覆盖率（可选素材）：prompt 长度对比（Extended 长 36%）、对手侧 blurb 实测覆盖率 0/20
- [ ] Reproducibility/limitation：异步记忆总结在 API 故障期间可能延迟入库（一句话）

## 附录 / 杂项
- [ ] 模型与配置一致性声明：gpt-5.6-luna + effort none + tier（README 里 terra/medium 是过时文档，以 env 文件为准）
- [ ] 数据可用性：battle_log 结构、BT 分析脚本、data-manifest.md

---

## 数据资产现状（速查）

| 资产 | 状态 | 位置 |
|------|------|------|
| lt0_w 探索性消融（4500 局 + 分析 + 图） | ✅ 完成 | figures/ablation/ |
| multistage 主实验重跑 | 🔄 运行中（lt1 α 扫描重跑中） | battle_log/multistage_tournament/20260808-082940 |
| 5000 局大计（15000 局） | ⏳ 等主实验完成，命令就绪 | scripts/run_lt0_roundrobin.py --battles 5000 |
| 健康守卫 | ✅ 运行中 | scripts/start_when_healthy.sh, /tmp/guard.log |

## 写作顺序建议
1. §3.1（任务包 01 现成）→ 2. Table 4.1 命名段（任务包 02）→ 3. §6.1.2 探索性消融（数据齐，趁热写）→ 4. 术语/图表引入段等机械化任务 → 5. 等重跑完动 §5
