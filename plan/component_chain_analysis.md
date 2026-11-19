# 组件传递链分析（Component Chain Analysis）· 定稿

数据：最终锦标赛 27 matchup / 13500 局（RunPod 净数据，20260810-221623）+ lt0 finals（lt0 vs wa/wb/p）
方法脚本：`figures/tournament/trend_test_components.py`、`fig_chain_staircase.py`（复现：`PORIMON_RUN_DIR=<run_dir> python <script>`）

## 1. 链结构

```
p (PokéLLMon baseline)
  → lt0_v   (+ Regular GIR，Porimon 检索框架)
  → lt0     (+ Extended GIR：特性/道具描述 + 伤害区间附录)
  → wa / wb (+ Long-Term KAG；注意末步同时 T=5→10)
对照链：末端换 w1/w2（T=5 恒定，排除 T 混杂）
```

## 2. BT 线性趋势检验（主分析）

对比向量 c = (−3, −1, +1, +3)（等级去均值），L = cᵀβ̂，SE = √(cᵀΣc)，单侧。

| 链 | L | SE | z | 单侧 p | Holm (m=2) |
|---|---|---|---|---|---|
| A（→wa） | 0.650 | 0.192 | 3.38 | **0.0004** | ✅ |
| B（→wb） | 0.601 | 0.192 | 3.13 | **0.0009** | ✅ |
| C（→w1，T=5 对照） | 0.610 | 0.291 | 2.09 | **0.018** | 敏感性 |
| D（→w2，T=5 对照） | 0.473 | 0.291 | 1.62 | 0.052 | 敏感性（边缘） |

逐环 Δβ：lt0_v−p = +0.054，lt0−lt0_v = +0.062，wa−lt0 = +0.080（均 n.s.，总和≈总效应）。

## 3. Battle 级逻辑回归（稳健性）

win ~ 组件等级差（无截距），每条链 2500 局：

| 链 | β/级 | z | 单侧 p | 每级 OR |
|---|---|---|---|---|
| wa | 0.064 | 2.84 | **0.0023** | 1.066 |
| wb | 0.059 | 2.61 | **0.0045** | 1.060 |

## 4. GIR 信息链（官方 roundrobin 消融，独立 1500 局）

lt0_v(Regular-only) → lt0_w(Extension-only) → lt0(Regular+Extension)，等级 0/1/2：

- **β=0.143/级，z=3.90，单侧 p=0.00005，每级 OR=1.154**
- 结构：增益几乎全在 Extension（0→1 级）；Regular 叠加零增益（lt0≈lt0_w 50.8%）
- 逐对：lt0_w>lt0_v 53.4%｜lt0>lt0_v 58.6%（p<0.0001）｜lt0≈lt0_w 50.8%

## 5. 写作口径

1. 主报 BT 趋势检验（链 A/B，Holm m=2 存活）；逻辑回归作稳健性一句带过
2. 末步捆绑 T=5→10 的 caveat 必须写；链 C/D 作敏感性（C 显著、D 边缘）
3. 措辞用 "consistent with small genuine contributions"，不写"证实"
4. GIR 链独立成段：信息质量（伤害数值）重于数量（VGC 定性描述）
5. 图：fig_chain_staircase（主链 + T=5 对照虚线 + 检验标注框）

## 6. Caveats（limitations 对应）

- 趋势检验利用 BT 全网络信息，功效高于逐对——但链环相关性来自同一拟合
- 逻辑回归假定同 matchup 内对局独立（lt1 玩家记忆在 500 局内累积，SE 略乐观）
- GIR 链等级划分假定 Extension 信息量 ≥ Regular（由设计意图决定，非嵌套结构）

---

---

## 定稿：五级主链版（2026-08-12 晚，以此为准）

**设计修正**：lt0_w 不进主链——它是"换一种信息"而非"加一层"，属于 GIR 组合问题，独立成节。
主链每步纯增量：p → lt0_v → lt0 → w1/w2 → wa/wb（c = −2,−1,0,+1,+2，单侧，纯锦标赛 27 matchup 联合 BT）

**趋势检验**：
- uniform 链：L=0.521, SE=0.185, **z=2.82, p=0.0024**
- weighted 链：L=0.442, SE=0.185, **z=2.39, p=0.0084**
- 五级点估计严格单调：0.499 < 0.553 < 0.615 < 0.682 < 0.695（uniform）

**逐环 Δβ**：p→lt0_v +0.054（复现校验≈0 之外的微小框架增益）→ +Extended GIR +0.062 → +LT-KAG +0.067 → +T=10 +0.013

**lt0 三方 Wald（官方 roundrobin，Holm m=3）**：
| 对比 | 比分 | p | Holm |
|---|---|---|---|
| lt0 vs lt0_v | 293–207 | 0.00012 | **0.0004 ✅** |
| lt0_w vs lt0_v | 267–233 | 0.128 | 0.257 ✗ |
| lt0 vs lt0_w | 254–246 | 0.721 | 0.721 ✗ |

主组件链逻辑回归（稳健性）：wa p=0.0023 / wb p=0.0045；GIR 信息链逻辑回归：β=0.143/级，p=0.00005。
六级链旧数字全部作废。图：fig_chain_staircase（五级版）。
