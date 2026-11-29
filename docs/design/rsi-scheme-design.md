# RSI 全链路设计方案（口径 · 信号 · 策略 · 集成 · 验证）

| 字段 | 值 |
| --- | --- |
| 状态 | **Q1–Q11 已拍板；P0–P3 已实施；T+1 事件研究与评分门槛 T+1 回测均通过，评分门槛已默认开启（可回滚）** |
| 日期 | 2026-11-29 |
| 基线 | stock-analyzer-skill v1.33.1 |
| 关联文档 | [指标 × 环境回测报告 2026-10-29](../archive/reviews/indicator-env-backtest-2026-10-29.md)（5 股，**结论已被本次 33 股复检部分推翻**）· [ADR-004 回测偏差防护](../adr/ADR-004-回测偏差防护.md) · [策略 OOS 验证状态机](../strategy-validation.md) · [情绪因子设计方案](sentiment-factor-design.md)（分期/决策点写法参考） |
| 相关模块 | `scripts/technical/rsi.py`、`signals.py`、`scoring.py`、`pipeline.py`、`report.py`、`analyzer.py`；`scripts/backtest/engine.py`；`scripts/strategies/factors/momentum.py`；`experts/scoring/_utils.py`；`scripts/classifier.py`；`skills/_shared/contracts/`；`scripts/indicator_env_backtest.py` |
| 本次工作产物（未提交） | `reports/rsi-empirical-2026-11-29.md`（33 股实证，t 收盘口径上界）· `reports/rsi-t1-study-2026-11-29.md`（33 股 **T+1 开盘入场**复跑 + BH-FDR）· `reports/rsi-research-2026-11-29.md`（外部口径/文献/工程实践调研）· `reports/rsi-design-review-2026-11-29.md`（独立红队评审）· `reports/rsi-impl-review-2026-11-29.md`（P1–P3 实施评审，未产出）· `reports/rsi-self-iteration-2026-11-29.md`（本轮自我迭代记录） |
| 一句话 | RSI **算得对，但用得散**：5 套阈值、2 套实现、多周期只展示不决策、无背离、状态当事件用；而 **33 股复检推翻了"超卖即买点"的既有结论**。本方案按「指标层 / 信号层 / 策略层」三层收敛口径，并把"改不改默认行为"交给证据分级与 OOS 门禁。 |

---

## 一、背景与问题定义

### 1.1 RSI 在本项目里的真实角色

RSI 不是一个孤立指标，它同时被 6 个消费方使用，且每个消费方对它的期待并不相同：

| 消费方 | 用途 | 期望语义 | 当前实现位置 |
| --- | --- | --- | --- |
| `/stock-technical` 报告 | 展示 RSI-14 + 6/12/24 | 描述状态 | `scripts/technical/rsi.py` → `report.py:82-92` |
| 个股技术面摘要 | 进 `features.rsi` | 描述状态 | `scripts/technical/analyzer.py:137`、`pipeline.py:70-73` |
| 技术综合评分 | `_score_rsi` 占 15 分（归一化前） | **买点吸引力**（反转视角） | `scripts/technical/scoring.py:277-300` |
| 买卖信号 | 超卖=买入候选、超买=卖出候选 | 可执行信号 | `scripts/technical/signals.py:119-123,204-205,230-231` |
| 选股动量因子 | 30–70 加分、>80/<20 扣分 | **横截面强度**（动量视角） | `scripts/strategies/factors/momentum.py:77-84` |
| 专家技术分 | 趋势 + RSI + MACD 合成 | 动量/风险视角 | `experts/scoring/_utils.py:267-292` |

同一个 RSI 数值，在「技术综合评分」里 `RSI<20` 是 **+12 分（看多）**，在「动量因子」和「专家技术分」里 `RSI<20` 却是 **扣分（看空）**。两个方向都有理论依据（反转 vs 动量），但项目里没有任何文档说明这是**设计使然而非 bug**；更麻烦的是，本次 33 股复检证明"超卖"本身并不构成稳定买点（§1.2），所以当前评分给超卖的 +8~+12 分缺乏证据支撑。

### 1.2 证据基础：既有 5 股结论 vs 本次 33 股复检

本方案撰写期间做了两件此前没做的事：**(A) 用 33 只股票、18,810 个股-日重跑 RSI 事件研究**（工作产物 `reports/rsi-empirical-2026-11-29.md`）；**(B) 对 RSI 口径/背离/阈值做外部公式级核对**（工作产物 `reports/rsi-research-2026-11-29.md`）。结论是：**既有报告里最强的"震荡市 RSI 超卖 10 日 81%"不可复现**，本方案不能把它当设计依据。

**证据等级约定**（本方案后续用 E0–E3 标注）：

| 等级 | 含义 |
| --- | --- |
| **E0** | 可锁死的数学/代码锚点（单测级） |
| **E1** | 本次 33 股事件研究，且 H1/H2 双段方向一致 |
| **E2** | 5 股旧报告或单段样本内观察（不得单独作为默认行为依据） |
| **E3** | 外部文献/工程实践（仅作参考，不替代本项目实证） |

**新旧证据对照**（同一口径：t 日收盘入场、t+N 收盘出场、边沿触发；旧报告基准为指数级，新报告为个股-日级，不可混用）：

| 结论 | 旧报告（5 股，E2） | 本次 33 股（E1） | 判读 |
| --- | --- | --- | --- |
| 震荡市 RSI<30 10 日 | **81.0%(21)、+3.6%** | **50.5%(91)、+0.8pp、均值+0.72%** | **冲突，不复现**；旧结论降级为样本内观察 |
| 震荡市 RSI<30 20 日 | 66.7%(21)、+2.2% | 52.7%(91)、+2.7pp | 方向一致，幅度缩水 |
| 强势市 RSI<30 | 无效/小样本 | 5 日 **22.7%(22)、−22.5pp**、均值−2.11%；10 日 31.8% | 一致，且负超额更强 |
| 弱势市 RSI<30 20 日 | 66.7%(15)、+3.5% | **61.6%(125)、+6.2pp**、均值+3.78% | 一致，样本放大 8 倍仍成立 |
| 超买>70 的卖出价值 | 仅弱势 1 日有效 | 全样本 1 日跌占比 52.7% ≈ 基准 52.6%；仅弱势 1 日 70.0%(40) | 部分冲突：只有弱势短线避险 |
| 低波蓝筹"均值回归" | 超卖买/超买卖双侧有效 | 低波股超卖 5 日 **35.9%(103)、−12.6pp** | **冲突**：低波超卖是阴跌陷阱 |
| 指数级基准 | 强势 56.0 / 震荡 51.3 / 弱势 55.9（5 日） | 个股-日级 45.3 / 48.5 / 52.8（5 日） | 口径不可混用 |

**本次确立的关键事实（E1，除特别标注）**：

1. **极值稀有**：RSI14<30 仅占个股-日 **4.64%**（<20 仅 0.35%），>70 占 4.39%（>80 0.66%），30–70 占 91.0%——超买超卖适合做"状态展示"，触发频率不足以支撑主决策。
2. **RSI<30 单独使用没有稳定超额**：1/5/10 日成功率 44.6%/47.1%/50.6% vs 基准 47.4%/48.7%/49.4%（−2.8/−1.5/+1.2pp）；20 日 +7.1pp（p=0.029）由 H1（+18.5pp）驱动，H2 仅 +0.6pp；去重叠后 10 日仅 +2.9pp。
3. **本次样本中双段一致的候选信号是 RSI 底背离**（未做多重比较校正）：n=76 事件 / 28 只股票，3/5/10/20 日 61.8%/58.7%/62.7%/59.2%（+13.5/+10.0/+13.3/+9.1pp）；H1/H2 的 10 日 **+13.6pp / +13.1pp** 几乎一致；频率约 **3.6 次/千根**，属稀有事件，适合小权重辅助加分。注意 p=0.022 在约 150 次检验（30 信号 × 5 持有期）下未校正，P1 需预注册主假设并做 BH-FDR 复核。
4. **超买不能当卖出信号**：全样本 1 日跌占比 52.7% vs 基准 52.6%（+0.1pp），5 日均值收益仍 +1.01%；只有弱势环境 1 日 70.0%(40)、+18.3pp 有避险价值；三周期共振过热（rsi6/12/24 全>70）5/10 日跌占比 +9.9/+12.1pp，但**中位/均值收益为负或约 0**，只能"不追高"。
5. **环境门控是必须的**：同一 RSI<30 在强势市 5 日 22.7%(22)、−22.5pp，在弱势市 20 日 61.6%(125)、+6.2pp，方向相反；全局常量阈值在两种环境下会给出相反的错误建议。
6. **趋势过滤与 RSI 极值共线**：873 个 RSI<30 个股-日中 **0 个**站上 MA60（close>MA60 时 RSI14 最低 36.5）——设计里"超卖 + MA60 之上"是**空集**。可用替代：**RSI14<40 & MA5>MA20**，n=55/27 股，10 日 61.8%(+13.2pp)、20 日 67.3%(+17.9pp)，H1/H2 的 20 日 +16.6/+18.1pp。
7. **波动率分层是必要维度**：RSI<30 在低波股 5 日 35.9%(n=103)、−12.6pp（阴跌陷阱），中波 +8.0pp、高波 +4.6pp——低波标的应禁用"超卖反转"，或要求叠加趋势/背离确认。
8. **多周期旧定义不成立**：`rsi6<20 & rsi24>50` 在样本中 **0 事件**（rsi24>50 时 rsi6 最低 20.6）；放宽到 `rsi6<30 & rsi24>50` 后 20 日胜率 31.4%(−18.7pp, p=0.008)，是负 alpha；三周期共振超卖（全<30）只 1–5 日有效（+11.8/+9.0pp）。
9. **极度阈值不可用**：<20 的 10 日成功率 H1 88.9%(9) vs H2 20.0%(15)；>80 的 10 日 H1 +7.5pp vs H2 −13.1pp——小样本 + 极端分裂，禁止据此设计规则。
10. **T+1 口径警示（方法学）**：新旧两次事件研究都是"t 日收盘确认、t 日收盘价入场"，隐含收盘瞬时成交；A 股 T+1 下最早只能 t+1 交易，**所有成功率都应视为上界**。P1 复跑必须改 t+1 开盘入场并报告差异（外部调研同样独立指出该问题）。
11. **口径纠错（E3）**：`rsi.py:12-16` 把"与通达信差异"归因于"分母用绝对涨跌"——经公式推导，两者**数学上恒等**（`SMA(ABS(Δ)) = G + L`，RSI=100·G/(G+L)）；真实差异来自**初始化/预热与 2 位小数舍入**：60 根时判定相反约 3.9%，120 根 0.22%，≥250 根约 0（合成序列模拟）；真正会大幅分叉的是 Cutler/EMA 口径（约 1/6 判定相反）。P0 应修正该 docstring。

> 结论：**本方案不再以"RSI 超卖是强买点"为前提**。设计重心转为：口径唯一 + 状态/事件分离 + **底背离与趋势回调两类 E1 级候选信号（待 T+1 复跑）** + 环境/波动/失真门控 + 证据分级。

### 1.3 目标与非目标

**目标（按优先级）**

- G1：**口径唯一**——全项目只有一套 RSI 计算实现、一套阈值配置源，任何消费方不得再硬编码 20/30/35/40/60/70/80。
- G2：**语义明确**——状态（现在处于什么位置）与事件（刚刚发生了什么）分离；反转视角与动量视角显式命名，不再"暗地里方向相反"；**RSI<30 不再单独构成买入信号**。
- G3：**补齐 E1 级能力**——RSI 底背离（双段一致的候选信号）、趋势回调确认（RSI14<40 & MA5>MA20）、多周期上下文、涨跌停/复权失真标记。
- G4：**可验证**——每个新增信号都有数学锚点单测、无前瞻证明、**T+1 入场**事件研究与 OOS 验收口径。
- G5：**可执行**——报告、评分、选股、专家、监控拿到结构化字段，不是字符串子串。

**非目标（本方案明确不做）**

- 不引入 TA-Lib / pandas / pandas_ta 等运行时依赖（保持零外部依赖基线；TA-Lib 仅可作为 CI 外挂的 golden 对照，不作运行时依赖）；
- 不把 RSI 改写成"唯一买卖圣杯"，不承诺任何未经 OOS 的胜率；
- 不在 P0/P1 改默认阈值、不改技术评分权重（避免静默改变全市场排名）；
- 不做分钟级/周线多周期 RSI（数据链路与验证成本另立方案）；
- 不做自动交易/仓位自动执行；
- 不实现"通达信 SMA 口径"开关（数学等价，收益极低；理由见 §4.1）。

---

## 二、现状盘点（代码地图与 9 个缺口）

### 2.1 计算与消费地图

```text
                      ┌──────────────────────────────────────────────┐
                      │ scripts/technical/rsi.py                      │
                      │  _rsi_wilder(closes, period)                  │
                      │  rsi_features(closes, period=14)              │
                      │      → rsi/rsi6/rsi12/rsi24/signal/zone_desc  │
                      └───────────────┬──────────────────────────────┘
                                      │
       ┌──────────────────────────────┼───────────────────────────────────────┐
       │                              │                                       │
 technical/analyzer.py:137     technical/pipeline.py:70            technical/scoring.py:277
 → features["rsi"]（完整）      → rsi / rsi_signal（稀疏）           → _score_rsi（15 分）
       │                              │                                       │
 technical/report.py:82          stock_analysis.py:297/405           signals.py:119/204
 报告展示（仅数值）              个股技术摘要（丢掉 signal）           买卖信号（<35 / >70）
       │                              │                                       │
 skills/stock 模板               screener 行 rsi 列                  experts/scoring/_utils.py
                                 momentum.py:77（30-70/80/20）        （30-70/80/20，<20 扣分）
```

另一套独立实现：`scripts/backtest/engine.py:823 _calc_rsi`（供 `backtest` 包导出、集成测试引用）；`scripts/indicator_env_backtest.py` 则在外部对 `rsi["signal"]` 做"边沿触发"（前一天未触发、当天触发才记录），说明**状态→事件的转换目前散落在回测脚本里**，实盘消费方拿不到事件。

### 2.2 缺口清单（每条都有代码位置与证据）

| # | 缺口 | 证据 | 影响 |
| --- | --- | --- | --- |
| **G1** | **两套实现，行为已漂移** | `technical/rsi.py:35-37`：完全平坦序列 → `50`（中性）；`backtest/engine.py:838-839`：`avg_loss==0` 一律 → `100`，平坦序列被判"极度超买"。实测 `_rsi_wilder([10]*30,14)=50.0`，`_calc_rsi([10]*30,14)=100.0` | 两套口径未来必然分叉；当前 `_calc_rsi` 无生产调用方（仅测试/导出），影响限于回测工具与后续复用；TA-Lib 语义是 0/0→50，engine 版是 bug |
| **G2** | **5 套阈值 + 2 种方向语义** | ①`rsi.py:56-60` 30/70；②`signals.py:119,204` 买入 **<35**、卖出 >70、结构化 `rsi_oversold<35`；③`scoring.py:289-300` 20/30/40/60/70 分段；④`momentum.py:79-84` 30–70/**80**/**20**；⑤`experts/scoring/_utils.py:278-285` 30–70/**80**/**20**，且 `<20` **扣 5 分**（与技术评分 +12 方向相反） | 用户侧结论不一致；改阈值要改 5 处，必然改漏 |
| **G3** | **多周期只算不用** | `rsi6/rsi12/rsi24` 在 `rsi.py:52-54,80-82` 计算、`report.py:88-92` 展示；全仓 grep 无任何决策消费 | 白算；且本次实证证明旧的"短周期超卖+中期趋势"阈值不可用 |
| **G4** | **没有 RSI 背离** | 全仓 `grep "背离\|divergence"` 只有 MACD（`macd.py:68`）与 OBV（`volume.py`）；而 `technical/core.py:143 _find_swing_points` 已具备复用条件 | 丢失本项目双段一致的 RSI 候选信号（E1） |
| **G5** | **状态当事件用** | `rsi_features.signal` 是**状态**（RSI<30 期间每天都为 1）；`indicator_env_backtest.py:208-210` 不得不在回测侧统一做边沿触发；`signals.py` 直接消费状态 | 监控/提醒（P3 接入后）会在超卖持续期每天重复触发；评分若按事件处理会重复计分 |
| **G6** | **数据口径防护不足** | `data/__init__.py:224-330` 支持 `adjust="qfq"`，但前复权源全挂时**兜底返回不复权数据**且只写 debug 日志；`pipeline.py`/`analyzer.py` 不检查 `bar.adjust`；外部调研演示：除权后不复权序列 RSI 可长期卡在 0（假超卖），不会自愈 | 除权日附近 RSI 跳变，报告中无提示；连续涨停/跌停的失真会持续多日 |
| **G7** | **参数/阈值不可配** | 14/6/12/24、30/70、20/40/60/80 全部硬编码；`scoring.yaml` 的 `score_max.rsi` 被注释、默认值在 `scoring.py:27` | 无法做阈值实验；无法按环境/波动/板块差异化 |
| **G8** | **无验证闭环** | 现有单测只覆盖：数据不足→None、全涨→100、平坦→50、区间描述、超卖/超买 signal（`test_technical_supplement.py:179-221`、`test_technical_indicators.py:363-385`）、多周期键存在/平坦/数据不足（同文件 :225-258）；**无**背离、无前瞻、无边沿事件、无 T+1 入场测试；多周期**无决策断言** | 任何改动都无法证伪，只能靠"感觉没变" |
| **G9** | **旧结论未升级** | 2026-10-29 的 5 股报告结论（"震荡市超卖 10 日 81%"）从未用 ≥30 股复检，却被当作既有依据；本次 33 股复检已推翻 | 后续维护者会继续引用错误锚点；设计必须先纠偏再谈增强 |

### 2.3 现有测试基线（改动前必须保留的锚点）

| 锚点 | 位置 | 现有断言 |
| --- | --- | --- |
| 数据不足 | `test_technical_supplement.py:186` | `rsi_features([1.0, 2.0]) is None` |
| 超卖/超买 signal | 同上 :189-199 | `<30 → +1`、`>70 → -1` |
| 区间描述 | 同上 :216-217 | 7 档 `zone_desc` 全覆盖 |
| 平坦序列 | 同上 :219-221；`test_technical_indicators.py:378-382` | 平坦 → 中性 50（`rsi.py` 口径） |
| 全涨 | `test_technical_indicators.py:383-385` | → 100 |
| backtest 版 | `tests/integration/test_backtest_engine.py:689-712` | 上涨→100、下跌→≈0、震荡→20-80、不足→50 |

⚠️ **P0 会改变其中一条**：`_calc_rsi` 平坦序列从 100 改为 50（修 G1，与 TA-Lib/Wilder 语义一致）。这是**有意的行为修正**，需同步更新/新增测试并在 CHANGELOG 标注；除此之外 P0 不改变任何用户可见输出。

---

## 三、设计原则与关键决策

### 3.1 六条原则

1. **单一真源**：计算只有 `technical/rsi.py`；配置只有 `scripts/config/rsi.yaml`；任何消费方只读不写阈值。
2. **状态与事件分离**：`rsi_features()` 回答"现在在哪"；`rsi_events()` 回答"刚刚越过了什么"；评分/展示用状态，交易/监控用事件。
3. **视角显式命名**：反转视角（`rsi_reversal_score`，越超卖越有吸引力）与动量视角（`rsi_momentum_score`，超卖=弱）分名分档，允许方向不同，但必须写在文档与代码注释里。
4. **证据分级**：改默认行为（阈值/权重/输出）必须有 E1 级证据（≥30 股、双段一致）；E2 级结论只能作为线索；证据不足时只加**可选能力**（opt-in），不动默认。
5. **无前瞻、可复现、T+1**：所有事件在 t 日收盘确认，**交易按 t+1 开盘执行**；背离用 `_find_swing_points(confirm=True)` 的确认延迟并以 `confirmed_at` 显式暴露；回测与实盘同源。
6. **后向兼容**：JSON 只增字段不改语义；配置默认值 = 现有硬编码值；评分改造用开关灰度。

### 3.2 关键决策

| # | 决策 | 选择 | 理由 | 被否方案 |
| --- | --- | --- | --- | --- |
| D1 | 计算实现 | 保留 `technical/rsi.py` 为唯一实现，`backtest._calc_rsi` 改为薄封装 | Wilder 口径 + 平坦→50 与 TA-Lib 一致；backtest 版是历史遗留 | 反向统一到 backtest 版 |
| D2 | 默认阈值 | **保持 30/70**；20/80 只作"极端区"描述，**不可作信号** | 无稳健更优阈值：25 虽在样本内好看（5 日 +13.6pp, n=106）但非单调、未做双段验证；<20/>80 双段极端分裂（E1） | 直接改 25/75 或 20/80 |
| D3 | 自适应阈值 | **opt-in**（`adaptive.enabled: false`），只允许 2–3 档环境矩阵或个股分位；OOS 通过且与固定基线信号日重叠 ≥50% 才考虑默认 | 无 OOS 前默认开启=用全市场用户做实验；5 档×多参数过拟合风险高（E3） | 立即默认 5 档环境矩阵 |
| D4 | 背离 | **底背离 = P1 核心辅助信号**（小权重、不单独触发）；**顶背离不作卖出信号** | 底背离是本次样本双段一致性最好的候选（+13.3pp, H1/H2 一致；未校正多重比较）；顶背离 1 日反而偏"反指"（E1） | 顶/底背离对称接入买卖 |
| D5 | 多周期 | **P1 只输出上下文/展示**；入场过滤改用 E1 候选的 **RSI14<40 & MA5>MA20**（趋势回调代理，待 T+1 复跑确认） | 旧 `rsi6<20 & rsi24>50` 零事件；放宽后负 alpha（E1） | 多周期共振直接加权 |
| D6 | 评分改造 | P2，配置化 + 门槛（环境/波动/确认）+ 灰度开关 + 回测对照 | 改 `_score_rsi` 会移动全市场排名；且现有超卖加分缺乏 E1 支撑 | P0 直接改评分 |
| D7 | 阈值语义 | 保留"信号候选阈值 35"（`signals.py` 现状）与"状态阈值 30"两个概念，写入配置并注释 | `<35` 现有行为；20 日样本 n=469、+9.6pp 但未做双段验证，不能直接改 30 | 一刀切全部改 30 |
| D8 | 失败/缺失语义 | 数据不足返回 `None`（保持）；pipeline 的 `50` 回退加 `rsi_ok: false` 标记；不复权数据在 `quality.degraded` 里标 `raw_adjust` | 不破坏现有 schema，但让下游能区分"中性"与"缺失" | 直接把 50 改成 None（破坏契约） |
| D9 | 超卖语义 | **RSI<30 不再单独构成买入信号**；`signals.py` 文案改为"RSI超卖(需确认)"，至少叠加一种确认（底背离/趋势回调/MA 止跌/缩量） | E1：单超卖 1/5/10 日 −2.8/−1.5/+1.2pp，不稳 | 维持"超卖即买入候选" |
| D10 | 波动门控 | 低波股（20 日年化 <22.2%）**禁用超卖反转**；中/高波可用 | E1：低波超卖 5 日 −12.6pp（阴跌陷阱） | 全波动区间同规则 |
| D11 | T+1 | 验证/回测默认 t+1 开盘入场；旧口径数字标注"收盘瞬时成交上界" | A 股 T+1 制度；外部调研独立指出该问题；ADR-004 的防前视/执行现实性原则同向（原文未直接规定 T+1） | 沿用 t 日收盘入场 |
| D12 | 通达信口径 | **不新增开关**；修正 docstring，脚注改为提示 Cutler/EMA 才是主要分叉源 | 数学等价，≥250 根时差约 0.03 分（E3） | 增加 `method: tongdaxin` |

---

## 四、指标层设计（口径与数据前提）

### 4.1 算法口径：Wilder 是唯一默认，跨平台差异必须解释对

- **默认**：Wilder(1978) 平滑，初始值用前 `period` 个涨跌的简单平均，之后 `avg = (avg*(n-1)+cur)/n`。TA-Lib、backtrader 默认、多数海外平台与本项目一致（E3，源码级核对）。
- **与通达信/同花顺的关系（纠错）**：`SMA(MAX(C-LC,0),N,1)/SMA(ABS(C-LC),N,1)` 与 Wilder **数学上恒等**——设 G=平均涨幅、L=平均跌幅，因 `|Δ|=gain+loss` 且 SMA 线性，`SMA(ABS(Δ))=G+L`，故 `100·G/(G+L) = 100 − 100/(1+G/L)`。真实差异只有两处：**初始化/预热**（通达信自首根递归，Wilder 用前 N 根 SMA 作种子）与**图表 2 位小数舍入**。
  - 量化（合成序列，本地模拟）：60 根时 30/70 判定相反约 3.9%，120 根 0.22%（与项目历史实测 0.44% 同量级），≥250 根约 0（最大差 0.03 分）。
  - 因此 `rsi.py:12-16` 的"分母用绝对涨跌"说法**应修正**为"初始化/预热与舍入差异；数学恒等，历史足够长时判定一致"。
  - 真正会大幅分叉的是 **Cutler(SMA) / EMA(2/(N+1))** 口径：判定相反率约 **15%–17%**（约 1/6）。报告脚注应提示这一点，而不是只提示通达信。
- **预热保护**：报告显示实际参与计算的 K 线数；`<120` 根时标注"RSI 预热不足，与第三方平台可能不一致"（60 根时相反率可达 3.9%）。
- **不新增 `method: tongdaxin` 开关**：≥250 根时差约 0.03 分，维护与测试面翻倍，收益极低。若未来需要跨平台核对，只做 CI 外挂的诊断脚本，不参与评分/信号。

### 4.2 数据前提（比算法更容易出错）

| 前提 | 规则 | 失败处理 |
| --- | --- | --- |
| 复权 | 必须前复权（`bar.adjust == "qfq"`） | `quality.degraded` 加入 `raw_adjust` + 报告警示；兜底不复权必须 WARNING，不能只 debug |
| 有效 K 线 | OHLCV 五字段全 > 0（与 `technical/core.py:184 filter_records` 同口径；`pipeline.py` 有内联等价逻辑） | 丢弃该根，计数入 `quality.dropped_bars` |
| 最小长度 | `< period+1` → `rsi_features` 返回 `None` | pipeline 回退 50 时附 `rsi_ok: false` |
| 预热 | `< 120` 根 | `quality.warmup="insufficient"` + 报告提示 |
| 涨跌停/一字板 | 当日涨跌幅绝对值 ≥ 板限精确价（`engine._limit_ratio`）或连续同向板 ≥2 | `distortion: {"limit_up_streak": n, "persistent": true}`；极端值（100/0）**持续期**不作反转信号（外部演示：14 连板后一根 −5% 仍达 93.2） |
| 停牌 | 停牌日无 K 线，复牌首日跳空 | 按复权后价格序列计算；报告标注"含复牌跳空" |
| 新股/次新 | 上市不足 `period+1` 根 | `None` + "数据不足"，不用 50 伪装中性 |
| 板限 | 复用 `scripts/classifier.py:102` 的 `{"主板":9.5,"创业板":19.5,"科创板":19.5,"北交所":29.5}`；ST 5% 判定见 `data/pool.py:327 is_st` 与 `backtest/engine.py:937 _limit_ratio` | 不写死 10%；北交所/ST 单独标注 |

### 4.3 指标层 API（P1 计划新增，保持向后兼容）

```python
# scripts/technical/rsi.py（P0/P1）
def rsi_series(closes, period=14) -> list[float | None]:
    """逐日 RSI 序列，长度 == len(closes)；前 period 个为 None。
    一次 O(n) 计算，供事件/回测复用，避免逐日重算的 O(n²)。"""

def rsi_features(
    closes, period=None, *, bars=None, code="", board="", is_st=False, extras=True, config=None
) -> dict | None:
    """现有返回值只增不改。bars/code 提供时额外产出 quality/distortion；
    不提供时为 None（后向兼容）。quality 需要 adjust/board，由 analyzer/pipeline/technical.py 传入。
    {
      "rsi": 42.3, "rsi6": ..., "rsi12": ..., "rsi24": ...,
      "signal": 0, "zone_desc": "偏弱",
      # P1 新增（全部可选，缺失时为 None/空）：
      "zone": "weak",                      # 机器可读档位
      "divergence": None,                  # "底背离(看涨)" | "顶背离(风险提示)"；顶背离不作卖出
      "divergence_meta": {"confirmed_at_lag": 5, "price_pivots": [...], "rsi_pivots": [...], "strength": 0.0},
      "trend_pullback": False,             # RSI14<40 & MA5>MA20（E1）
      "multi_period": "neutral",           # 仅上下文：multi_oversold/multi_overbought/neutral
      "distortion": {"limit_up_streak": 0, "limit_down_streak": 0, "persistent": False, "extreme": False},
      "volatility_bucket": "mid",         # low/mid/high（20 日年化，E1 门控用）
      "quality": {"bars": 240, "adjust": "qfq", "degraded": [], "dropped_bars": 0, "warmup": "ok", "sufficient": True},
    }

def rsi_events(closes, *, config=None) -> list[dict]:
    """边沿触发事件（P1）。t 日收盘确认，只使用 ≤t 数据。
    事件类型：oversold_enter / oversold_exit / overbought_enter / overbought_exit
             / divergence_bottom_confirmed / trend_pullback_enter
    单条：{"index": t, "type": "...", "value": 28.3, "prev": 31.2,
           "confirmed_at": t_or_later, "lag": 0, "strength": ...}"""
```

**契约影响**：`technical.schema.json` 的 `features` 是 `additionalProperties: true`，新增子键不破坏 schema；`stock.schema.json` 的 `rsi` 仍是 number（个股摘要继续只透出数值），新增字段只在完整技术报告输出。`skills/` 文档与 `methodology.md` 同步补口径说明。

**P1 接线**：`technical/pipeline.compute_indicators(..., code="", rsi_extras=True)` 把 bars/code 传入 RSI 并透出完整 `rsi_data`；回测逐日循环传 `rsi_extras=False` 关闭较贵的背离检测（性能护栏）。`analyzer._compute_all` 额外传 `board` 与 `is_st`（由 `is_st_name(quote.name)` 判定），ST 主板 5% 涨跌停失真可被识别。

### 4.4 数值锚点（单元测试必须锁死，E0）

| 输入 | 期望 | 说明 |
| --- | --- | --- |
| `[1,2]`，period=14 | `None` | 数据不足 |
| `[10]*30` | `50.0` | 完全平坦=中性（**非** 100；与 TA-Lib 0/0→50 一致） |
| `[10+i for i in range(20)]` | `100.0` | 全涨 |
| `[30-i for i in range(20)]` | `≈0`（<0.01） | 全跌 |
| 构造 ratio=gain/loss 的序列 | `100 - 100/(1+ratio)` | 公式锚点（复用 `test_technical_supplement._rsi_ratio_series`） |
| `len == period+1` / `len == period` | 有值 / `None` | 边界 |
| 追加未来 100 根后重算历史值 | 历史值完全不变 | 无前瞻 |
| 通达信对齐用例 | 120 根预热后 30/70 判定相反率 ≤0.5% | 口径恒等锚点（本地模拟：0.22%） |

### 4.5 配置契约（新增 `scripts/config/rsi.yaml`）

```yaml
# RSI 全链路配置（唯一阈值源；默认值与 v1.33.1 硬编码行为完全一致）
rsi:
  method: wilder            # 仅 wilder；不提供 tongdaxin（数学等价，见 §4.1）
  warmup_warn_bars: 120     # 低于该根数报告提示"预热不足"
  periods: {main: 14, refs: [6, 12, 24]}

  zones:                    # 报告/评分用的档位（阈值不参与交易触发）
    extreme_oversold: 20
    oversold: 30
    weak: 40
    neutral_high: 60
    strong: 70
    overbought: 80

  events:                   # P1 事件阈值（带迟滞，避免 30 附近抖动）
    oversold_enter: 30
    oversold_exit: 35       # = signals.py 现有 <35 语义，显式化
    overbought_enter: 70
    overbought_exit: 65

  signal:                   # 买卖信号候选阈值（保留现有行为；仅候选文案，不单独触发）
    buy_candidate: 35       # signals.py 现状；P1 起文案改"需确认"（D9）
    sell_candidate: 70

  divergence:               # P1：底背离作辅助信号；顶背离仅提示不卖出
    lookback: 60            # 与本次 E1 原型一致（60 根尾随）
    swing_window: 5
    pair_max_dist: 5
    min_pivot_gap: 8
    cooldown: 10            # 相邻两轮背离最小间隔（根）
    bottom_context_rsi: 40  # 底背离第二个低点 RSI < 40，过滤高位假背离
    top_context_rsi: 60     # 顶背离第二个高点 RSI > 60（仅展示）
    use_top_as_sell: false

  trend_pullback:           # E1 候选的入场过滤（RSI14<40 & MA5>MA20；40 = zones.weak；待 T+1 复跑）
    rsi_max: 40
    ma_fast: 5
    ma_slow: 20

  volatility:               # E1 门控：低波股禁用超卖反转
    window: 20              # 已实现年化波动率窗口
    low_max: 0.222          # 低波 < 22.2%（E1 池化边界）
    mid_max: 0.327          # 中波 < 32.7%，之上为高波
    disable_oversold_reversal_below: 0.222

  multi_period:             # 与 zones.oversold/strong 同值；P1 仅上下文，不作信号
    use_as_signal: false

  extreme:                  # 与 zones.extreme_oversold/overbought 同值；E1 双段不稳
    allow_as_signal: false

  scoring:                  # P2 评分门槛（T+1 评分回测通过后默认开启；false 可回滚）
    enabled: true
    low_vol_zero: true            # 低波股超卖分归零（E1：−12.6pp）
    strong_env_zero: true         # 强势/亢奋环境超卖不加分（E1：−22.5pp）
    downtrend_penalty: 0.6        # MA 空头排列 ×0.6
    divergence_bonus: 2.0         # 底背离确认加分
    trend_pullback_bonus: 2.0     # 趋势回调确认加分
    divergence_cap: 8.0           # 背离类合计加分上限

  adaptive:                 # P2，默认关闭
    enabled: false
    method: quantile        # quantile | regime（regime 最多 3 档）
    window: 252
    lower_q: 0.15
    upper_q: 0.85
    clamp: {lower: [15, 35], upper: [65, 85]}

  quality:
    treat_raw_adjust_as_degraded: true
    min_bars: 15
```

> 加载方式复用 `scripts/config/loader.py::safe_get("rsi.yaml", ...)`，缺失文件/键时回退代码内默认值（与现状一致）。
> **阈值映射**：`momentum.py`/`experts` 的 30–70/80/20 从 `zones` 派生（`oversold=30`、`strong=70`、`overbought=80`、`extreme_oversold=20`），但**方向语义保持动量视角**（超卖=弱）；`signals.py` 的 35/70 从 `signal` 读取；`scoring.py` 分段从 `zones` 读取。五处消费方共享同一 YAML，不再各写各的常量。

---

## 五、信号层设计（从"数值"到"可执行信号"）

### 5.1 事件定义与语义

| 事件 | 触发条件（t 日收盘） | 用途 | 去重/迟滞 |
| --- | --- | --- | --- |
| `oversold_enter` | `rsi[t] < 30` 且 `rsi[t-1] >= 30` | **仅"状态进入"**，不是买入触发 | 同一轮超卖只触发一次 |
| `oversold_exit` | `rsi[t] > 35` 且 `rsi[t-1] <= 35` | 反弹兑现/失效 | 与 enter 配对 |
| `overbought_enter` | `rsi[t] > 70` 且 `rsi[t-1] <= 70` | 短线避险提示（**非**中期卖出） | 同上 |
| `overbought_exit` | `rsi[t] < 65` 且 `rsi[t-1] >= 65` | 超买解除 | 同上 |
| `divergence_bottom_confirmed` | 底背离确认日（lag=swing_window） | **P1 核心辅助信号**（小权重） | 每个枢轴对一次 |
| `trend_pullback_enter` | `rsi14 < 40` 且 `MA5 > MA20` 新成立 | **E1 候选的趋势回调过滤**（待 T+1 复跑） | 状态新成立一次 |
| `extreme_distortion` | 连续同向涨跌停 ≥2 或 RSI 触 100/0 | **抑制**反转信号，标"情绪极端" | 状态型，持续期均标记 |

> 阈值关系：**<30 = 状态超卖（事件）**；**30–35 = 弱超卖候选区**（`signals.py` 的 buy_candidate=35，仅文案/候选，不单独触发）；**>70 = 超买**；**65–70 = 超买解除迟滞区**。

**关键约束**：事件在 `confirmed_at` 当天及之后才可见；回测按 `confirmed_at + 1` 个交易日开盘入场（T+1）；禁止用 `rsi[t]` 穿越阈值当天还用到 `rsi[t+1]`。

### 5.2 背离算法（复用 MACD 的成熟实现思路；E1 双段一致候选，待 T+1/BH-FDR 复核）

伪代码（P1 落地，参数见 `rsi.yaml::divergence`）：

```text
输入: closes, rsi_series, lookback=60, window=5, max_dist=5, min_gap=8
1. 取末 lookback 根: c = closes[-L:], r = rsi_series[-L:]
2. price_highs, price_lows = _find_swing_points(c, window, confirm=True)   # 最近 5 根不判极值
3. rsi_highs, rsi_lows   = _find_swing_points(r, window, confirm=True)
4. 底背离: 取 price_lows 最后两个 p0<p1
     - p1 - p0 >= min_gap
     - c[p1] < c[p0]（价格创新低）
     - 在 rsi_lows 中找与 p0/p1 距离 <= max_dist 的配对 q0/q1
     - r[q1] > r[q0]（RSI 未创新低）
     - r[q1] < bottom_context_rsi(40)（必须处于低位区，排除"高位假背离"）
     - 确认日 = p1 + window，lag = window
5. 顶背离: 对称（价格新高、RSI 未新高、r[q1] > 60）→ 仅展示，不作卖出信号
6. 同一个 p1 只产出一次；相邻两轮背离间隔 < cooldown（默认 10 根）不重复计数
7. 输出 divergence + meta（枢轴、RSI 差值、确认延迟、强度）
```

设计取舍（结合 E1/E3）：

- **只把底背离当信号**：t 收盘口径 3/5/10/20 日 +13.5/+10.0/+13.3/+9.1pp；**T+1 复跑 10 日 +11.7pp（n=75，H1/H2 +7.4/+14.6，q=0.087）**，过 §8.5 阈值但偏弱（H1 贴近下沿），维持「辅助加分」而非主买点；20 日 T+1 仅 +7.5pp（q=0.25）不延伸。顶背离 T+1 10 日 −1.0pp、H1/H2 反向，无规避价值，**不写卖出规则**。
- **延迟换可靠**：`confirm=True` 意味着信号晚 `window` 根出现（外部调研确认这是 by-design 的确认延迟，非未来函数），但不会重绘；盘中即时版 `confirm=False` 仅展示、标 `realtime_unconfirmed=True`、不进评分/回测。
- **上下文过滤**：底背离要求第二个低点 RSI<40（E3 实践共识）；无过滤的背离≈噪声。注意 E1 原型**未加** RSI<40 过滤与 cooldown；评审复算加过滤后 n=75→70、10 日 62.7%→62.9%，结论不变，P1 按本配置实现并重新验证。"底背离+超卖"叠加样本仅 n=14/6 股，属待验证假设，不作为独立规则。
- **与 MACD 背离不叠加满权重**：两者同源收盘价、高度相关。P1 必须先**实测重叠率**（同一枢轴两指标是否同判）；重叠 >60% 则合并为单一"背离因子"、合计加分上限 ≤8 分。外部文献没有任何高被引研究支持"RSI 背离可独立产生超额"，本项目的 E1 是当前最强证据，只能支撑"小权重辅助"。
- **频率**：3.6 次/千根（每只股票 2.3 次/640 根），属稀有事件。
- **P2 补充验证（2026-11-30）**：与 MACD 同向背离重叠仅 **22.4%**（<60%），RSI 底背离并非 MACD 的冗余复制；按 20 日波动三分位，高波组底背离 10 日胜率仅 48%（低/中波 ~68%），高波样本的底背离只作展示/小权重。

### 5.3 趋势回调与多周期上下文（P1 只展示，P2 才接权重）

| 状态/组合 | 判定 | E1 结果 | 设计用法 |
| --- | --- | --- | --- |
| **`trend_pullback`（推荐）** | `RSI14 < 40` 且 `MA5 > MA20` | t 收盘：10 日 +13.2pp、20 日 +17.9pp；**T+1：10 日 +10.3pp（q=0.19）、20 日 +17.0pp（q=0.042，严格基准 +17.8pp），H1/H2 +15.1/+17.2pp** | **T+1 通过**，作为超卖的"趋势内回调"确认项；20 日口径最稳 |
| `multi_oversold` | rsi6/12/24 全 <30 | t 收盘：1 日 +11.8pp、5 日 +9.0pp、10/20 日归零；**T+1 10 日 +2.2pp 且 H1 +21.5/H2 −4.7pp 双段分裂** | 仅展示，**不作买入信号** |
| `multi_overbought` | rsi6/12/24 全 >70 | t 收盘 5/10 日跌占比 +9.9/+12.1pp，但中位为负、均值≈0；T+1 隔夜缺口 +1.55%，追高不可行 | 仅"不追高"提示，不作卖出 |
| `rsi6<20 & rsi24>50` | 候选定义 | **0 事件**（rsi24>50 时 rsi6 最低 20.6） | 不实现 |
| `rsi6<25 & rsi24>50` | 放宽一档 | n=9/6 股；20 日 44.4%/−5.6pp | 样本不足，仅展示 |
| `rsi6<30 & rsi24>50` | 再放宽 | n=51/25 股；20 日 31.4%(−18.7pp, p=0.008) | 负 alpha，不作买点 |
| `bear_rally` | `rsi6≥75 & rsi24≤50` | 未验证 | 仅展示 |
| `neutral` | 其余 | — | 描述 |

**结论**：`rsi6` 系列组合在本样本均不能作为买点（0 事件或负 alpha，T+1 后多周期全<30 双段分裂）；"回调确认"实际是 **RSI14<40 + MA5>MA20**（不是多周期共振），多周期只保留上下文价值。

### 5.4 阈值语境化（P2，opt-in；优先做波动门控）

三种候选方案，P2 用同一事件研究框架（**T+1 入场**）比较，胜者才允许改变默认：

| 方案 | 规则 | 优点 | 风险 |
| --- | --- | --- | --- |
| A. 固定 30/70（现状） | 不变 | 无 E1 级更优阈值（25 非单调、极端区不稳）；E2 旧观察仅作参考；简单可解释 | 高波股超卖阈值过晚、低波股过早（但低波已由 D10 禁用反转） |
| B. 市场环境矩阵（最多 3 档） | 强势不抄底、震荡/弱势用 30/70；冰点/亢奋不单独设参数 | 与项目已有 `detect_market_environment` 对齐；E1 显示环境方向相反 | 环境标签本身有噪声；参数一多就过拟合（E3） |
| C. 个股滚动分位 | 近 252 日 RSI 的 15%/85% 分位，clamp 到 [15,35]/[65,85] | 自适应个股波动特征（个股 RSI 中位 43–55，固定阈值含义不同） | 需 ≥252 根历史；分位数随行情漂移 |

**优先级**：先做**波动率门控**（E1 证据最强：低波 −12.6pp），再做环境门控，最后才考虑分位。任何自适应版本必须通过：OOS 10 日成功率 ≥ 固定阈值 +5pp、n≥100、前后半段同向、**信号日重叠 ≥50%**（重叠过低说明是另一套信号，不能叫"改良"）。阈值 `25` 在样本内 5 日 +13.6pp（n=106）但不能写死——敏感性非单调（15/20/25/30/35 对应 +1.3/+9.7/+13.6/−1.5/+0.7pp），属样本内挑选。

### 5.5 失真与例外（必须显式，不能静默）

- **连续涨停**：`avg_loss=0 → RSI=100`；外部演示 14 连板后加一根 −5% 阴线仍为 93.2——失真会持续多日，不是单日误判。处理：`distortion.persistent=True` + "情绪极端，勿用 RSI 判超买"；涨停**买不进**（也不该追高），但持仓者可正常卖出。
- **连续跌停**：对称；跌停可买但属接飞刀，且**持仓者卖不出止损**；标"流动性失真"，超卖反转信号不可靠。
- **不复权**：除权后 RSI 可能长期卡在 0（假超卖），不会自愈；`quality.degraded` 含 `raw_adjust` + 报告警示。
- **复牌跳空**：标注"含跳空/复权口径"，不做缺口修正（需复权因子，超出本方案）。
- **ST/北交所**：板限参数化（ST 5%、北交所 30%），板限表复用 `scripts/classifier.py:102`，ST 判定复用 `data/pool.py:327 is_st` 与 `backtest/engine.py:937 _limit_ratio`；样本池扩容时按板块分层报告。
- **T+1 可成交性**：A 股"涨停买不进、跌停卖不出"。E1 显示超卖多头入场日**涨停 0 次**（买入侧不受阻）、跌停 5 次（可买但属接飞刀）；超买/回避信号的卖出侧遇涨停 17 次（5.7%，>80 档 18.6%）仍可卖出。回测按 t+1 开盘执行，并按引擎 `_is_limit_down`（卖出侧）/涨停拒单（买入侧）口径检查。

---

## 六、策略层设计（可执行规则，而非"指标好看"）

> ⚠️ 本章是**规则草案**；阈值需 P2 事件研究（T+1、含成本）确认后才能进入 `backtest`/`screener` registry。默认不改变现有选股/评分行为。

### 6.1 信号质量分级

| 级别 | 条件（以震荡市为例） | 动作 |
| --- | --- | --- |
| **A** | `trend_pullback`（RSI14<40 & MA5>MA20，且非强势环境）**或** `divergence_bottom_confirmed`（强势环境仅此项可作候选，但仅 n=25/环境、按 E2 处理，降为小仓/观察） | 可执行买入候选，正常仓位；持有 3–10 日（背离）/10–20 日（趋势回调） |
| **B** | `oversold_enter`（RSI<30）+ 任一确认（底背离 / trend_pullback / MA 止跌 / 缩量） | 观察/小仓位，等待确认；**不可仅凭 RSI<30 入场** |
| **C** | RSI<30 单独；低波股超卖；强势市超卖；<20 或 >80 极端区；连续涨跌停失真 | 不买，标"下跌中继/情绪极端风险" |

**顶背离**：仅输出"不追高/降低推荐强度"，**不作卖出信号**（E1 反指）。

### 6.2 按市场环境的规则差异（E1/E2 混合；环境子组除注明外均为 E2）

| 环境 | RSI 超卖 <30 | 底背离 | RSI 超买 >70 |
| --- | --- | --- | --- |
| **强势** | **禁止抄底**（E1）：5 日 22.7%(22)、−22.5pp、均值 −2.11% | E2（子组未双段）：1/5/10 日 68.0%/56.0%/64.0%，n=25/环境；仅 B 级观察 | **不卖**（E1；5 日均值仍 +2.44%） |
| **震荡** | 无稳定超额（E1；5 日 45.3%、−3.3pp；10 日 50.5%、+0.8pp） | **主场景**（E2，环境子组）：5 日 66.7%(+18.2pp)、10 日 63.3%(+13.6pp) | 仅"不追高"（E2）；10 日跌占比 +12.1pp 但中位收益为负 |
| **弱势** | 20 日 61.6%(125)、+6.2pp、均值 +3.78%（E2；弱势初段仍可能继续亏，需等企稳） | 10 日 60.0%、+7.3pp（E2） | 仅 **1 日**短线避险：70.0%(40)、+18.3pp（E2） |
| **冰点/亢奋** | 历史不可回补，无分组证据 | 无分组证据 | 无分组证据 |
| **低波股（任意环境）** | **禁用反转**（E1）：5 日 35.9%(103)、−12.6pp | 低波 5 日 +11.4pp、10 日 +15.0pp（E2，n=20 样本小） | 不追高 |

> 等级说明：全样本结论为 E1；按环境/波动分层后的子组未单独做 H1/H2 切分，一律按 E2（仅作线索，不单独作为默认规则）。
>
> **T+1 环境复核**：底背离三档环境全正（强势 +10.1pp/n=25、震荡 +16.6pp/n=30、弱势 +6.7pp/n=20）→ 不必按环境关闭底背离加分；趋势回调 20 日超额集中在弱势（+21.9pp/n=27），震荡仅 +2.3pp（n=21）、强势 n=4 不足 → 环境门控保留。

**持有期**：底背离 3–10 日；趋势回调 10–20 日；超买避险只做 1 日级别，不做中期卖出。

### 6.3 出场与风控

- **均值回归持仓**：入场后 3–20 个交易日（按信号类型），RSI 回到 50–60 或 `MA5<MA20` 失效离场；到期未兑现按时间止损。
- **硬止损**：收盘跌破入场日最低价 / −5%~−8%（按波动率调整，复用 ATR 止损思路）；**不补仓摊薄**。
- **T+1**：信号日收盘确认，**t+1 开盘**才可交易；回测必须按 t+1 开盘执行并计入佣金/印花税/滑点。
- **流动性/涨跌停**：**涨停不可买、跌停不可卖**（与 `engine.py:765,944` 一致）；回测按引擎 `_is_limit_down`（卖出侧）与涨停拒单（买入侧）处理，并顺延到可成交日。
- **仓位**：单票上限按项目现有集中度约束（portfolio/risk_manager），高波股仓位减半。
- **不做空**：A 股无个股做空；超买/顶背离只用于"回避/减仓"，不计算空头收益。

### 6.4 与现有策略体系的关系

- RSI 规则**不**直接进 `scripts/strategies/registry.py` 的 6 策略，也不进 `screener` 评分——先以"事件研究 + 可执行规则"存在；
- 若未来注册，必须满足项目既有 OOS 门禁：**≥30 只股票、≥2 个股票池、win_rate ≥50%、total_return >0**，并改用 T+1 入场，才能从 `in_sample` 升级为 `oos_verified`（见 `docs/strategy-validation.md`）；
- 明确避免重蹈 `ma_volume` 覆辙：不得用"5 只股票样本内 71.4% 胜率"作为上线依据；本次 5 股 RSI 81% 被 33 股推翻就是同一类教训。

---

## 七、集成层设计（谁消费、消费什么、怎么兼容）

### 7.1 数据流

```text
# 取数：technical.py:103 → kline.fetch → data.get_kline（KlineBar 含 adjust 字段）
# P1：kline.fetch 增加 adjust="qfq" 透传 + rsi_features(bars=...) 读取 adjust 做质量标记
data.get_kline  ──→  technical/rsi.py::rsi_features(bars=...)  # 状态（含 quality/distortion）
   └→ technical/rsi.py::rsi_events()            # 事件（信号/监控/回测）
        ├→ technical/signals.py                 # 买入/卖出候选（P1 接线；超卖改"需确认"）
        ├→ technical/report.py                  # 报告新增背离/趋势回调/多周期上下文行
        ├→ technical/scoring.py::_score_rsi     # P2 改造（配置+门槛+灰度）
        ├→ strategies/factors/momentum.py       # 保持动量视角，阈值改读配置
        ├→ experts/scoring/_utils.py            # 保持动量视角，补结构化证据
        ├→ scripts/monitor/                     # P3 提醒（底背离/趋势回调事件）
        └→ scripts/indicator_env_backtest.py    # 复用 rsi_events，删掉本地边沿触发
```

### 7.2 各消费方契约（P0/P1 的兼容策略）

| 消费方 | 现在 | P1 之后 | 兼容性 |
| --- | --- | --- | --- |
| `technical.py -j` | `features.rsi = {rsi,rsi6,rsi12,rsi24,signal,zone_desc}` | 只增 `zone/divergence/trend_pullback/multi_period/volatility_bucket/quality/distortion` | 额外字段，schema `additionalProperties: true` |
| `stock.py` 摘要 | `rsi` 为 number | 不变（继续 number），另加可选 `rsi_zone` | 加字段不改类型 |
| `report.py` | `RSI-14: x (zone) / 6/12/24` | 追加"背离/趋势回调/多周期/数据质量"行 | 纯展示 |
| `signals.py` | `<35` 买、`>70` 卖 | 超卖改"RSI超卖(需确认)"；`>70` 移出 sell，仅弱势 1 日 warning；底背离/趋势回调为独立正向项；低波股抑制超卖反转；顶背离不作卖出 | 字符串/结构化语义有变，需 CHANGELOG 标注 |
| `scoring.py` | 硬编码分段 | P2 改配置分段 + 趋势/波动/环境门槛 + 灰度 | 默认行为由回测对照决定 |
| `momentum.py` / `experts` | 硬编码 30-70/80/20 | 改读 `rsi.yaml`，**保持动量语义** | 默认值相同，行为不变 |
| `backtest.engine._calc_rsi` | 独立实现 | 委托 `_rsi_wilder`，平坦→50 | 修复漂移（唯一行为变更） |
| `indicator_env_backtest` | 本地边沿触发 | 复用 `rsi_events`；入口改 t+1 | 统计口径升级 |
| `screener` | 行内 `rsi` 列 | 不变；P2 可选增加 `rsi_zone` 列 | 加列不破坏 |

### 7.3 技术评分改造（P2，重点）

现状 `_score_rsi` 的问题有两层：**缺门槛**（`RSI<20` 直接给 12 分）与**缺证据**（E1 显示超卖单独无稳定超额，低波股是负 alpha）。**P2 已按下方逻辑实现，由 `rsi.scoring.enabled` 控制；2026-11-30 T+1 评分回测通过后已默认开启**（`enabled:false` 可回滚）。P2 方案：

```text
rsi_reversal_score(rsi_data, trend, divergence, trend_pullback, regime, vol_bucket, type_w):
  base = 分段分（沿用 20/30/40/60/70 分档，配置化）
  # 门槛 1：低波股（vol < 22.2%）→ 超卖分归零（E1：−12.6pp）
  # 门槛 2：强势环境 + 超卖 → 不加分（E1：−22.5pp）
  # 门槛 3：下跌趋势（MA 空头排列 / momentum_down）→ ×0.6（与现有 vol_signal 降权并列）
  # 门槛 4：底背离 / trend_pullback 确认 → +2~4 分（与 MACD 背离合计封顶 8）
  # 门槛 5：超买 70+ 在强势/亢奋环境 → 环境权重 overbought(0.8) 只降不罚；
  #         震荡/弱势 → 0 分（不再给 3 分正向贡献）
  # 门槛 6：<20 / >80 极端区 → 归中性（E1 双段不稳定），不额外加减
  return clamp(base × gates, 0, 15)
```

验收：同一批股票改前/改后评分相关性 >0.98（不整体漂移），且回测（`multi_stock_backtest`，T+1 + 成本）收益不降、回撤改善；否则回滚灰度开关。

### 7.4 Schema/文档更新清单

- `scripts/technical/rsi.py:12-16`：修正口径 docstring（数学恒等，差异来自预热/舍入；Cutler/EMA 才是主要分叉源）；
- `skills/_shared/contracts/technical.schema.json`：`features` 描述补 `rsi.divergence/trend_pullback/multi_period/volatility_bucket/quality/distortion`（`additionalProperties` 已放开，仅文档性）；
- `skills/stock-technical/SKILL.md:29`：RSI 说明补"底背离 + 趋势回调 + 多周期上下文 + 口径/预热提示"；
- `skills/stock/reports/full-template.md` §3.3：RSI 行补背离/趋势回调；
- `methodology.md:404`：补"Wilder 口径；长历史与通达信一致，短历史/预热不足可能不同"；
- `docs/design/rsi-scheme-design.md`（本文）为唯一设计源。

---

## 八、验证方案（可证伪，不接受"感觉没变"）

### 8.1 单元测试（P0/P1 必做）

| 类别 | 用例 | 断言 |
| --- | --- | --- |
| 数学锚点 | 4.4 表全部 | 精确值/None |
| 阈值一致性 | 读配置后 `zones/events/signal` 与消费方取值 | 5 个消费方同源（grep 无硬编码 20/30/35/40/60/70/80） |
| 事件边沿 | 构造 `...28,29,31...` 与 `...31,30.5,29...` | 只在穿越日触发一次；迟滞不抖动 |
| 无前瞻 | 对 `closes[:t]` 逐步计算并与全量序列第 t 个值比对 | 全部相等；背离 `confirmed_at` 不早于枢轴+window |
| 背离 | 合成"价格新低、RSI 未新低"序列（低位 RSI<40）；对称顶背离；`confirm=False` 不进入评分 | 检出/不误报/不参与信号 |
| 趋势回调 | 构造 RSI<40 且 MA5>MA20 序列 | `trend_pullback=True` |
| 多周期上下文 | 构造 rsi6/12/24 全<30、全>70 | 状态分类正确且**不产生买入信号** |
| 失真 | 连续涨停序列、`adjust="none"` 序列 | `distortion.persistent=True`、`quality` 降级 |
| 回归 | `rsi.py` vs `_calc_rsi` 随机 1000 条序列 | 差值 <0.01（平坦除外，见 P0 修正） |

### 8.2 Golden fixture（防公式漂移）

- 从真实前复权数据取 2 只股票 × 120 根（低波蓝筹 + 高波成长各一），把 `rsi_series` 期望值写入 `tests/fixtures/rsi_golden.json`；
- 可选：CI 外挂脚本用 TA-Lib（BSD-3，dev-only）生成对照值，人工一次性比对；**不加入运行时依赖**；
- 任何算法/初始化/舍入改动都会使 fixture 失败——**有意修改需同时更新 fixture 并在 CHANGELOG 说明**。

### 8.3 事件研究（P1 起，≥30 股，T+1）

复用/扩展 `scripts/indicator_env_backtest.py` 的方法，升级为可重复脚本 `scripts/rsi_event_study.py`：

- 股票池：≥30 只（跨主板/创业板/科创板、低波/高波、5+ 行业、最好含北交所/ST 分层），窗口 ≥2 年；
- **入场：t 日收盘确认，t+1 开盘入场**（同时输出 t 日收盘入场的对照，量化乐观偏差）；
- 指标：n、成功率、均值/中位数、与**个股-日级**随机基准差、前后半段稳定性、逐股一致性、去重叠（间隔≥N 日）；
- 分组：环境（强势/震荡/弱势）、趋势（MA60/MA5-MA20）、波动（年化三分位）、多周期、背离、是否涨停/跌停；
- 成本：佣金+印花税+滑点至少一档敏感性；
- 多重比较：主假设预注册（底背离/趋势回调/超卖/超买），探索性检验用 **BH-FDR q<0.1** 复核；报告披露检验次数；
- 输出：可复现命令 + 样本量；不覆盖 `docs/archive/` 历史报告。

### 8.4 策略级 OOS（P2）

- 规则固定后，用 `multi_stock_backtest.py --update-validation` 跑 ≥2 个独立股票池，T+1 入场；
- 升级门槛沿用 `STRATEGY_VALIDATION`：n_stocks ≥30、win_rate ≥50、total_return >0、≥2 池全部达标才 `oos_verified`；
- 自适应阈值/评分改造必须与"固定 30/70 基线"在同一 OOS 窗口对照，优于基线才默认。

### 8.5 验收指标（依据 E1 实测校准）

| 项 | 通过标准 | 当前证据（口径/状态） |
| --- | --- | --- |
| P0 回归 | `python3 -m pytest tests/ -x -q` 全绿；`/stock-technical` 输出 diff 仅新增字段 | ✅ 已实施：2900 unit + 666 integration/contracts/e2e 全绿 |
| 底背离（辅助加分） | 10 日成功率 ≥ 基准 +10pp；n≥60；H1/H2 同向；与 MACD 重叠 <60%；**T+1 复跑仍成立**；BH-FDR q<0.1 | ✅ **通过（偏弱）**：T+1 10 日 +11.7pp、n=75、H1/H2 +7.4/+14.6、q=0.087；20 日 +7.5pp（q=0.25）不延伸；MACD 重叠/波动三分位待 P2 补测 |
| 趋势回调（入场过滤） | 20 日成功率 ≥ 基准 +10pp；H1/H2 同向；**T+1 复跑仍成立** | ✅ **通过**：T+1 20 日 +17.0pp（严格基准 +17.8pp）、q=0.042、H1/H2 +15.1/+17.2 |
| 超卖单独 | **不得单独构成买入触发**：P1 文案必须带"需确认"、不得仅凭其进入 buy；P2 评分不得仅凭超卖加分；结构化 `rsi_oversold` 仅作状态字段 | T+1 10 日 +1.4pp、N=1 −4.9pp；文案已改"需确认" ❌ |
| 极端阈值 <20/>80 | 禁止作信号（仅展示） | E1：双段极端分裂 ❌（未作信号） |
| 超买作卖出 | 禁止中期卖出；仅弱势 1 日避险提示 | T+1 跌占比 +8.9pp 但 H2 仅 +1.4pp、均值 −0.37%；已移出 sell 列表 ❌ |
| 顶背离 | 不作卖出信号（仅风险提示） | T+1 10 日 −1.0pp、H1/H2 反向 ❌（仅展示） |
| 自适应阈值 | OOS ≥ 固定 +5pp、n≥100、前后半段同向、**与固定基线信号日重叠 ≥50%** | 已实现 opt-in（默认关闭）；OOS/重叠率未验证 |
| 评分改造 | 改前后评分相关性 >0.98；T+1 回测收益不降、回撤改善 | ✅ 相关性 0.9957；T+1 三组参数均改善 → 已默认开启（可回滚） |
| T+1 对照 | 报告 t+1 入场与 t 日收盘入场的差异；**T+1 结果出来前所有 E1 数字只作上界** | ✅ 已完成：`reports/rsi-t1-study-2026-11-29.md` |
| 多重比较 | 主假设预注册；探索性检验 BH-FDR q<0.1；披露检验次数 | ✅ 已做：6 个预注册检验（底背离 q=0.087、趋势回调 q=0.042） |

### 8.6 负对照（防自欺）

- 同一频率的随机信号（同分布随机日）作为对照，信号必须显著优于随机；
- 标签置换（打乱未来收益）+ 成本敏感性（佣金/滑点 ×1/×2/×3）；
- 多重比较：本次 E1 检验约 30 个信号 × 5 个持有期，个别 p<0.05 可能来自抽样；只对**双段一致**者下结论；P1 起主假设预注册，其余用 BH-FDR q<0.1 复核；
- 禁止在测试期调参；所有阈值只看前半段，后半段只做验证。

---

## 九、分期实施（建议 4 个 PR）

| 阶段 | 范围 | 文件 | 交付物/验收 | 预估 | 风险 |
| --- | --- | --- | --- | --- | --- |
| **P0 口径收敛** | 单一实现、配置化（5 个消费方阈值全部改读 YAML，默认值不变）、修 drift、修正口径 docstring | `technical/rsi.py`、`config/rsi.yaml`(新)、`backtest/engine.py`、`signals.py`、`scoring.py`、`strategies/factors/momentum.py`、`experts/scoring/_utils.py`、测试 | 全量测试绿；平坦序列统一 50；5 处硬编码阈值全部迁配置且默认值不变；除 engine drift + docstring 外无行为变化 | 1–2 人日 | 低（纯收敛） |
| **P1 信号增强** | `rsi_series`/`rsi_events`、**底背离**、趋势回调、多周期上下文、**quality/distortion 接线**、报告/信号接线、T+1 事件研究 | `technical/rsi.py`、`signals.py`、`report.py`、`analyzer.py`、`pipeline.py`、`technical.py`、`kline.py`、`indicator_env_backtest.py`、`scripts/rsi_event_study.py`、schemas、skills 文档 | 新增 30+ 单测；`/stock-technical` 显示背离/趋势回调/数据质量；30+ 股 T+1 事件研究报告；MACD 背离重叠率实测；复权/涨跌停失真标记不再静默 | 2–3 人日 | 中（背离误报/口径/重叠） |
| **P2 评分与阈值** | `_score_rsi` 门槛/权重改造、波动/环境门控、自适应 opt-in、OOS | `scoring.py`、`scripts/rsi_event_study.py`、`multi_stock_backtest`、相关单测 | 评分相关性/回测对照达标；自适应有 OOS 结论（通过才默认，否则保持 opt-in） | 3–5 人日 | 高（影响排名/评分） |
| **P3 监控闭环** | 事件提醒、快照/校准、专家证据链 | `monitor/`、`snapshots.py`、`calibration*`、`experts_cli.py` | 底背离/趋势回调事件可推送；快照记录 RSI 供 IC 校准；专家引用结构化字段 | 2–3 人日 | 低–中 |

> **实施状态（2026-11-30）**：P0–P3 代码已全部落地（见 §十三）；P2 评分门槛经 T+1 评分回测后**默认开启**；自适应阈值仍默认关闭（OOS 未通过）；MACD 重叠/波动三分位已补测，IC 校准仍待接线。

**P0 实施注意**：

- `backtest._calc_rsi` 改为 `from technical.rsi import _rsi_wilder` 封装，保留函数名/签名（`backtest/__init__.py` 导出、集成测试引用）；
- **新增**平坦序列测试（现有 `tests/integration/test_backtest_engine.py` 无该用例；引擎现返回 100 属 bug），并新增"两实现一致性"测试；
- 修正 `rsi.py:12-16` docstring（引用外部调研结论，不复制第三方代码）；
- 阈值迁移必须"默认值 = 现值"，用单测锁死；`signals.py` 的 35/70、`scoring.py` 的分段、`momentum.py`/`experts` 的 30–70/80/20 都改为读 `rsi.yaml`，但**方向语义不变**（反转视角 vs 动量视角保持分离）；
- CHANGELOG 记录"修正回测 RSI 平坦序列口径"。
- **P1 取数接线**：`kline.fetch` 透传 `adjust="qfq"`（当前未传），`technical.py`/`analyzer.py`/`pipeline.py` 把 bars 传入 `rsi_features(bars=...)` 以产出 `quality/distortion`；不传时保持旧行为。

---

## 十、风险与反例

| 风险 | 说明 | 缓解 |
| --- | --- | --- |
| 🔴 旧结论仍在仓库 | 2026-10-29 的"震荡市超卖 81%"在 `docs/archive/`（只读），后续维护者可能继续引用 | 本文 §1.2 显式标注"已被 33 股复检推翻"；P1 事件研究重跑后更新引用 |
| 🔴 小样本/多重比较 | 底背离 n=76、极端阈值 n=24/59；p 值未做多重比较校正 | 只采用双段一致结论；极端阈值禁止作信号；报告披露检验次数 |
| 🔴 背离主观/重绘 | swing 定义、窗口、配对距离都可调；`confirm=False` 会重绘 | 固定参数进配置；只认 `confirm=True` 的确认事件；实时版不进评分 |
| 🟠 低波陷阱 | 低波股超卖 5 日 −12.6pp，但用户直觉仍会抄底 | D10 硬门控；报告显示波动分层；信号文案提示 |
| 🟠 超买"卖出"惯性 | 旧版 `signals.py` 把 >70 当卖出；E1 证明中期无效 | 改文案"短线避险/不追高"；顶背离不作卖出 |
| 🟠 阈值语境化过拟合 | 环境矩阵/分位自适应参数多；25 阈值样本内最优但非单调 | 默认关闭；只允许 2–3 档；OOS + 重叠率检查；禁止全样本调参 |
| 🟠 复权兜底静默 | 前复权源全挂时返回不复权数据；除权后 RSI 可长期卡 0 | P1 加 `quality` 标记 + WARNING + 报告警示（P0 只做纯计算收敛） |
| 🟠 涨跌停失真持续 | 连续板后失真持续多日，不是单日 | `distortion.persistent` + 抑制反转信号；板限参数化 |
| 🟠 T+1 乐观偏差 | 新旧事件研究都是 t 日收盘入场 | P1 已改 t+1 开盘复跑；旧数字标"上界"；回测含成本 |
| 🟠 P2 门槛误伤 | 评分门槛已默认开启（低波/强势/空头/背离规则） | T+1 评分回测 3 组参数均改善；`rsi.scoring.enabled=false` 可回滚；相关性 0.98+ |
| 🟡 MACD 背离合并封顶 | 已实现「MACD 同向底背离时 RSI 侧不重复加分」；重叠率实测 22.4%（<60%） | 保持独立指标；如未来重叠升高再合并为单一因子 |
| 🟡 ST/北交所覆盖 | ST 5% 已按 name 识别；北交所样本与停牌口径仍未实测 | 失真标记参数化；扩容样本后分层报告 |
| 🟡 评分改造移动排名 | `_score_rsi` 影响全市场技术分与选股 | P2 灰度开关 + 相关性/回测验收 + 可回滚 |
| 🟡 跨平台数值不一致 | 用户对照通达信/同花顺 | 报告脚注：长历史一致；Cutler/EMA 口径才是主要分叉源；短历史预热提示 |
| 🟡 多消费方耦合 | signals/scoring/momentum/experts 各自消费 | 配置单一源 + 契约表 + 一致性单测 |

**明确的"不做"**：不把 RSI 变成唯一决策依据；不为每只股票单独优化参数；不承诺回测胜率可复现到实盘；不在 P0/P1 改默认阈值或评分；不引入第三方运行时依赖。

---

## 十一、需要拍板的决策点

| # | 问题 | 建议 | 影响 |
| --- | --- | --- | --- |
| Q1 | 默认阈值是否保持 30/70？ | **保持**（无 E1 级更优阈值） | 不改用户可见行为 |
| Q2 | P0 是否修 `_calc_rsi` 平坦→50 的 drift？ | **修**（明确 bug，对齐 TA-Lib；同步测试/CHANGELOG） | 仅回测工具行为 |
| Q3 | 是否新增 `scripts/config/rsi.yaml`？ | **是**（默认值=现值） | 阈值单一源 |
| Q4 | 底背离是否 P1 接入（辅助加分），顶背离是否不作卖出？ | **是**（E1 双段一致候选；顶背离反指） | signals/report 文案变化 |
| Q5 | 自适应阈值是否默认开启？ | **否**，opt-in；OOS 通过后再议 | 避免全市场实验 |
| Q6 | 是否 P2 改造 `_score_rsi`？ | **是**，灰度 + E1 门控 + 回测对照；2026-11-30 T+1 回测通过后已默认开启 | 可能移动选股排名（相关性 0.98+，可回滚） |
| Q7 | RSI 策略是否注册进 screener/backtest registry？ | **暂不**；OOS ≥30 股 ≥2 池后再议 | 避免重蹈样本内拟合 |
| Q8 | 是否新增通达信口径开关？ | **否**（数学等价；修正 docstring/脚注即可） | 减少维护面 |
| Q9 | 是否接受 `signals.py` 的"RSI 超卖"从买入候选降级为"需确认"？ | **是**（E1 单独无超额；不降级会持续误导用户） | 用户可见文案变化，需 CHANGELOG |
| Q10 | 低波股是否默认禁用超卖反转？ | **是**（E1 −12.6pp；作为评分/信号门槛而非硬删） | 改变低波股提示 |
| Q11 | 验证/回测是否默认 T+1 开盘入场？ | **是**（合规且防乐观偏差） | 既有数字需重新标定 |

> **拍板记录（2026-11-29）**：用户确认「全按推荐方案决策」，Q1–Q11 全部采用上表建议值；随后进入 P0 实施（见 §十三）。

---

## 十二、验收清单（方案层）

- [x] 评审通过本方案（含 Q1–Q11 拍板，2026-11-29 全按推荐方案决策）
- [x] P0：5 处硬编码阈值全部迁入 `rsi.yaml`，默认值有单测锁死
- [x] P0：`rsi.py` 与 `backtest._calc_rsi` 一致性测试通过；平坦序列统一 50
- [x] P0：修正 `rsi.py` 口径 docstring
- [x] P1：复权/涨跌停失真标记落地（`quality/distortion` 接线），不再静默
- [x] P1：`rsi_events` 边沿触发 + 无前瞻 + T+1 单测通过
- [x] P1：T+1 事件研究完成（底背离 +11.7pp/q=0.087、趋势回调 +17.0pp/q=0.042）
- [x] P1：底背离/趋势回调在 `/stock-technical` 报告可见；超卖文案改"需确认"；顶背离不作卖出
- [x] P1：30+ 股 T+1 事件研究报告产出（含前后半段、个股-日基准）
- [ ] P1 遗留：MACD 背离重叠率、波动率三分位补测（§8.5 指定，未做）
- [x] P2：评分门槛已实现并**默认开启**（T+1 评分回测通过；可回滚）；自适应阈值仍默认关闭
- [x] P2：截面评分相关性 0.9957（>0.98）；T+1 评分回测 3 组参数均改善（`reports/rsi-score-backtest-2026-11-30.md`）
- [x] P2：MACD 重叠率 22.4%、波动三分位已出报告（`reports/rsi-p2-validation-2026-11-30.md`）；自适应 OOS 未通过（保持关闭）
- [x] P3：监控提醒（`monitor.rsi_alerts`）、快照 RSI 字段、专家证据链（`kline_features.rsi_*`）已接线
- [x] 文档：`SKILL.md`、`full-template.md`、`methodology.md`、schema 描述同步
- [x] 命令目录：`scripts/rsi_event_study.py` 已加入 `commands.json` 与 `script-catalog.md`

---

## 十三、实施记录（P0–P3，2026-11-29）

### 13.1 P0 口径收敛

| 文件 | 改动 |
| --- | --- |
| `scripts/config/rsi.yaml`（新） | RSI 唯一阈值源：periods/zones/events/signal/divergence/trend_pullback/volatility/multi_period/extreme/scoring/adaptive/quality |
| `scripts/config/rsi.py`（新） | `RSI_CONFIG_DEFAULTS` + `get_rsi_config()`（YAML 深合并、缺失回退默认值） |
| `scripts/config/__init__.py` | 导出 `get_rsi_config` |
| `scripts/technical/rsi.py` | 阈值/周期改读配置；`period=None` 默认取 config.main；更正 Wilder/通达信口径 docstring |
| `scripts/technical/signals.py`、`scoring.py`、`momentum.py`、`experts/scoring/_utils.py` | 五处消费方阈值改读配置（默认值逐项不变） |
| `scripts/backtest/engine.py` | `_calc_rsi` 委托 `_rsi_wilder`；平坦序列 100→50（唯一行为变更） |
| `tests/unit/test_rsi_config.py`、`tests/integration/test_backtest_engine.py` | 默认值/一致性/平坦 50 锚点 |

### 13.2 P1 信号增强（T+1 已验证）

| 文件 | 改动 |
| --- | --- |
| `scripts/technical/rsi.py` | 新增 `rsi_series`（O(n)）、`rsi_events`（边沿触发/无前瞻）、底/顶背离（confirm=True）、`trend_pullback`、`volatility_bucket`、`quality`、`distortion`、`multi_period`、`zone`；`rsi_features(bars=..., code=...)` 扩展 |
| `scripts/technical/analyzer.py`、`pipeline.py`、`business/stock_analysis.py`、`screening_service.py` | 把 bars/code 传入 RSI；pipeline 透出完整 `rsi_data`；摘要路径保留完整 RSI 特征 |
| `scripts/technical/signals.py` | 底背离/趋势回调为独立正向项；超卖改"需确认"；>70 移出 sell；低波抑制超卖；结构化字段扩展 |
| `scripts/technical/report.py` | RSI 段渲染背离/趋势回调/多周期/数据质量 |
| `scripts/business/screening_service.py`、`snapshots.py` | 结果行/快照增加 `rsi`、`rsi_zone` |
| `scripts/rsi_event_study.py`（新） | 可复跑 T+1/t 收盘对照研究（离线 bars.json / 联网），BH-FDR、环境分层、成本、JSON 明细 |
| `tests/unit/test_rsi_p1.py`（新） | 23 项：序列/事件/无前瞻/背离/趋势回调/波动/失真/质量/门槛/信号/报告/提醒/自适应 |

**P1 验收证据（T+1，`reports/rsi-t1-study-2026-11-29.md`）**：底背离 10 日 +11.7pp（q=0.087，通过但偏弱）；趋势回调 20 日 +17.0pp（q=0.042）；超卖单独 +1.4pp（N=1 −4.9pp，不可单独买）；多周期全<30 双段分裂（仅展示）；超买/顶背离不作卖出。MACD 重叠率、波动三分位留待 P2 补测。

### 13.3 P2 评分门槛（默认开启，可回滚）

| 文件 | 改动 |
| --- | --- |
| `scripts/technical/scoring.py` | `_score_rsi` 新增 `market_state`/`ma_alignment`/`macd_bottom_divergence` 入参；低波/强势市归零、空头降权、背离/趋势回调加分；`enabled=false` 回滚旧行为 |
| `scripts/config/rsi.py`/`rsi.yaml` | 新增 `scoring` 块（enabled=false + 6 个门槛参数） |
| `scripts/technical/rsi.py` | `rsi_adaptive_thresholds()`：分位自适应 opt-in（默认关闭，clamp [15,35]/[65,85]） |
| `tests/unit/test_rsi_p1.py` | 门槛启用/禁用、自适应阈值边界测试 |

> ⚠️ P2 未默认开启：设计要求「评分相关性 >0.98 + T+1 回测不降 + 自适应 OOS」验收，当前尚未跑完，故保持 `enabled=false`（不影响任何现有用户输出）。

### 13.4 P3 监控闭环（最小可用）

| 文件 | 改动 |
| --- | --- |
| `scripts/monitor/rsi_alerts.py`（新） | `build_rsi_alerts` / `format_rsi_alert` / `send_rsi_alerts(manager,...)`；事件→可推送文案 |
| `scripts/monitor/__init__.py` | 导出三个提醒函数 |
| `scripts/snapshots.py` | 快照行新增 `rsi`、`rsi_zone` 供后续 IC 校准 |
| `scripts/dev/experts_cli.py` | `kline_features` 新增 `rsi_zone/rsi_divergence/rsi_trend_pullback/rsi_volatility_bucket/rsi_quality` 证据链 |
| `tests/unit/test_rsi_p1.py` | 提醒构建/格式化/发送（fake manager）测试 |

### 13.5 验证结果

- 全量：**2900 unit + 666 integration/contracts/e2e passed**（4 个外部依赖用例按既有条件 skip）；随后 ST 失真/`rsi_extras`/文档小改，用受影响子集复验（137 + 23 项）通过
- `ruff`、`black --check`（新增文件与 RSI 相关改动文件；`backtest/engine.py` 存在与本轮无关的既存格式差异，未做全文件重排）、`lint_silent_excepts --strict`、`gen_script_catalog --check`、`sync_version --check` 通过
- T+1 复跑与 E1 t 收盘口径逐 N 复现（事件数 249/296/76/79/55/54/111 完全一致），差异仅来自隔夜缺口
- **P2 补充验证**（`scripts/rsi_p2_validation.py` → `reports/rsi-p2-validation-2026-11-30.md`）：
  - MACD 同向背离重叠率 **22.4%**（<60% 阈值）→ 保持独立指标；「MACD 同向时 RSI 侧不重复加分」已实现；
  - 底背离按 20 日波动三分位：低/中波 10 日胜率 ~68%，高波仅 48%（20 日 34.8%）→ 高波底背离降级为"仅展示/小权重"（P2 候选，不默认改）；
  - 自适应分位阈值：信号日重叠 0–69%（多数 <50%），H1/H2 不稳定 → **维持默认关闭**；
  - 评分门槛开关截面相关性 **0.9957**（>0.98），平均分差 −0.11、最大 1.10；
  - **RSI 截面 IC**（T+1 10 日）：76 个截面平均 IC **+0.0262**、ICIR 0.1、H1/H2≈0 → RSI 原值不是强横截面因子；继续作为事件/技术信号，不接入 factor_ic live overlay（需先注册为策略因子）；
  - **T+1 评分驱动回测**（`scripts/rsi_score_backtest.py`）：10 日/5 只 17.5%→35.5%、最大回撤 −24.8%→−17.1%；20 日/5 只 35.6%→58.7%；10 日/10 只 27.7%→29.9%；选股重叠 86.7–89.3%、评分相关 0.980–0.984 → **gates 已默认开启**（可回滚）。

**遗留（P2/P3 后续）**：IC 接入 factor_ic live overlay（需先把 RSI 注册为策略因子）；北交所/停牌样本口径实测。

---

## 附录 A：本次 33 股实证摘要（E1）

> 完整报告：`reports/rsi-empirical-2026-11-29.md`（未提交；含 `fetch.py`/`analyze.py`/`bars.json` 可离线复现）。口径：33 只 A 股（26 板块）× 640 根前复权日线，2024-04-10 → 2026-11-27，18,810 个股-日；t 日收盘入场（**注意：这是上界口径，P1 验证改 T+1**）；基准为个股-日级随机日。

| 指标 | 结果 | 样本量 | 判读 |
| --- | --- | --- | --- |
| RSI14 分布 | 均值 49.8、中位 49.6；P5=30.4、P95=69.3；<30 占 4.64%、>70 占 4.39%、30–70 占 91.0% | 18,810 个股-日 | 极值稀有，适合展示不适合主决策 |
| 超卖<30（1/5/10/20 日） | 44.6/47.1/50.6/57.1%；超额 −2.8/−1.5/+1.2/+7.1pp | n=249/244/239/238 | 10 日内无稳定超额；20 日由 H1 驱动 |
| 底背离（1/3/5/10/20 日） | 53.9/61.8/58.7/62.7/59.2%；超额 +6.5/+13.5/+10.0/+13.3/+9.1pp | n=76/28 股 | **双段一致候选**（H1/H2 10 日 +13.6/+13.1pp；未校正多重比较） |
| 顶背离（1/10/20 日） | 跌占比 37.7/50.7/56.5% | n=77/73/69 | 1 日反指，不作卖出 |
| 超买>70（1/5/10 日） | 跌占比 52.7/53.0/56.2% vs 基准 52.6/51.3/50.6% | n=296 | 中期无效，仅弱势 1 日有避险价值 |
| 趋势回调（RSI14<40 & MA5>MA20） | 1/5/10/20 日 56.4/56.4/61.8/67.3%；超额 +8.9/+8.2/+13.2/+17.9pp | n=55/27 股 | E1 候选（胜率双段稳；H2 10 日均值 −0.31%，收益幅度不稳） |
| 环境门控 | 强势 5 日 22.7%(−22.5pp)；弱势 20 日 61.6%(+6.2pp) | n=22/125 | 方向相反，必须门控 |
| 波动分层 | 低波 5 日 35.9%(−12.6pp)；中波 +8.0pp；高波 +4.6pp | n=103/85/56 | 低波禁用反转 |
| 多周期 | rsi6<20 & rsi24>50：0 事件；全<30 三周期：1 日 +11.8pp、5 日 +9.0pp、10 日归零 | n=54/20 股 | 仅 1–5 日展示，不作 10 日信号 |
| 阈值敏感性 | <15/20/25/30/35 5 日超额 +1.3/+9.7/+13.6/−1.5/+0.7pp | n=6/24/106/244/480 | 非单调，25 不可写死 |
| 样本内外 | 多个候选结论跨段不稳（如 <20 10 日 H1 88.9%→H2 20.0%） | — | 只采纳双段一致 |
| 可交易性 | 超卖多头入场日涨停 0 次（可买）、跌停 5 次（可买但接飞刀）；超买信号卖出侧遇涨停 17 次（5.7%，>80 档 18.6%，仍可卖） | — | 回测按"涨停拒买/跌停拒卖"检查 |

**与旧 5 股报告的冲突**：见 §1.2；旧报告基准是指数级、本次是个股-日级，**不可混用**。

### A.2 T+1 开盘入场复跑（P1 验收，2026-11-29）

完整报告：`reports/rsi-t1-study-2026-11-29.md`（脚本 `scripts/rsi_event_study.py`）。口径：t 日收盘确认、t+1 开盘入场、t+N 收盘出场；基准同口径个股-日；BH-FDR 按 6 个预注册检验。

| 信号 | T+1 10 日 | T+1 20 日 | H1/H2（10 日） | 判定 |
| --- | --- | --- | --- | --- |
| 底背离 | 61.3% vs 49.7% = **+11.7pp**（n=75，q=0.087） | +7.5pp（q=0.25） | +7.4 / +14.6pp | ✅ 通过但偏弱，维持辅助加分；不延伸 20 日 |
| 趋势回调 | +10.3pp（q=0.19） | 67.3% vs 50.3% = **+17.0pp**（q=0.042，严格基准 +17.8pp） | +15.1 / +17.2pp（20 日） | ✅ 通过，20 日口径作入场过滤 |
| 超卖 <30 | +1.4pp；N=1 **−4.9pp** | — | +4.0 / +0.4 | ❌ 不可单独买入（文案已"需确认"） |
| 多周期全<30 | +2.2pp | — | +21.5 / −4.7 | ❌ 双段分裂，仅展示 |
| 超买 >70 | 跌占比 +8.9pp（q=0.014），但 H2 +1.4pp、均值 −0.37% | — | — | ❌ 不作卖出；仅"不追高" |
| 顶背离 | −1.0pp | — | +14.7 / −15.2 | ❌ 无规避价值，仅风险提示 |

**乐观偏差**：T+1 与 t 收盘的差 = 信号日隔夜缺口（对每个 N 相同）。底背离缺口 +0.81%（均值高估 0.74pp、成功率高估 1.6pp）；趋势回调 −0.04%≈0（旧口径对趋势回调几乎无偏）；超买 +0.69%、RSI>80 +2.31%、多周期全>70 +1.55%（追高类旧数字不可外推）。扣往返 0.20% 成本后底背离 10 日 +1.61%、趋势回调 20 日 +4.24%。

> **证据归档**：`reports/` 已 gitignore，快照不随仓库提交（`bars.json` 2.9MB，sha256 `5e2735d2…eb1c6`）；研究脚本已固化为 `scripts/rsi_event_study.py`（git-tracked，可离线复跑）。原 33 股报告与 T+1 报告均为工作产物；本附录保留关键数字。

## 附录 B：外部调研摘要（E3）

> 完整报告：`reports/rsi-research-2026-11-29.md`（未提交；含来源 URL 与"未核实清单"）。

| 主题 | 结论 | 对本项目的影响 |
| --- | --- | --- |
| Wilder vs 通达信 | 数学恒等（`SMA(ABS)=G+L`）；差异仅初始化/预热与 2 位舍入，120 根 0.22%、≥250 根≈0 | 修正 docstring；不新增口径开关 |
| Cutler/EMA | 30/70 判定相反率约 15%–17%（约 1/6） | 报告脚注提示"先问平台口径"，比只提通达信更有用 |
| TA-Lib 边界语义 | 0/0→50、单边→0/100（源码级） | 现有 4 条数值锚点与之一致；engine drift 是 bug |
| 背离证据 | 无高被引同行评审支持独立超额；定义无标准；确认延迟/重绘是核心取舍 | 只作辅助加分；`confirm=True`；与 MACD 测重叠 |
| 自适应阈值 | 业界主流是牛熊区间切换（Fidelity：牛 40–90、熊 10–60），非波动率公式；过拟合风险有 PBO 文献支撑 | 默认固定；opt-in 最多 2–3 档 |
| 多周期 | 无可靠文献；6/12/24 是展示约定非优化结果 | 仅展示/上下文 |
| 工程/许可 | TA-Lib BSD-3、qlib MIT、finta LGPL-3、backtrader GPL-3、MyTT 无许可证 | 只借算法不复制代码；TA-Lib 仅 CI 外挂对照 |
| A 股特殊性 | 不复权失真不自愈；连续板失真持续；T+1 使 t 日收盘入场偏乐观；板限复用 `classifier.py:102` | P1 加复权/失真标记；P1 改 T+1 入场 |

**未核实项（不得当结论引用）**：通达信官方公式原文、Wilder 原书、Cardwell 原著、各文献全文/效应量、a-stock-data 具体仓库、停牌日各 fetcher 行为、T+1 对既有数字的削减幅度、A 股 RSI 区间漂移幅度。

## 附录 C：文件/行号索引（审计用）

| 能力 | 文件:行 |
| --- | --- |
| RSI 计算 | `scripts/technical/rsi.py:7,42` |
| 超卖/超买 signal | `scripts/technical/rsi.py:56-60` |
| 区间档位 | `scripts/technical/rsi.py:62-76` |
| 多周期计算 | `scripts/technical/rsi.py:52-54,80-82` |
| 报告渲染 | `scripts/technical/report.py:82-92` |
| 完整技术特征 | `scripts/technical/analyzer.py:137` |
| 稀疏管线 | `scripts/technical/pipeline.py:70-73` |
| 评分 | `scripts/technical/scoring.py:277-300`、`scoring.yaml:207` |
| 买卖信号 | `scripts/technical/signals.py:119-123,204-205,230-231` |
| 动量因子 | `scripts/strategies/factors/momentum.py:77-84` |
| 专家技术分 | `experts/scoring/_utils.py:267-292` |
| 回测实现（漂移） | `scripts/backtest/engine.py:823-841` |
| 指标环境回测 | `scripts/indicator_env_backtest.py:167-172,208-210` |
| 复权口径 | `scripts/data/__init__.py:224-330,609-643` |
| 板限定义 | `scripts/classifier.py:102` |
| swing 点/确认延迟 | `scripts/technical/core.py:143-176` |
| MACD 背离参考 | `scripts/technical/macd.py:54-115` |
| 契约 | `skills/_shared/contracts/technical.schema.json:101`、`stock.schema.json:145` |
| 多周期测试 | `tests/unit/test_technical_supplement.py:225-258` |
| ST 判定 | `scripts/data/pool.py:327`、`scripts/backtest/engine.py:937` |
| 既有单测 | `tests/unit/test_technical_supplement.py:179-221`、`tests/unit/test_technical_indicators.py:363-385`、`tests/integration/test_backtest_engine.py:689-712` |

## 附录 D：复现命令

```bash
# 1) 本次 33 股实证（离线快照，不联网）
PYTHONPATH=scripts:. python3 reports/rsi-empirical-2026-11-29-scripts/analyze.py

# 2) 现有指标 × 环境回测（5 股，历史报告；注意其基准是指数级）
PYTHONPATH=scripts:. python3 scripts/indicator_env_backtest.py --output /tmp/indicator-env.md --json-out /tmp/indicator-env.json

# 3) 单股 RSI 数值核对（P0 前后输出应一致，除新增字段）
PYTHONPATH=scripts:. python3 scripts/technical.py sh600989 -j | python3 -c "import json,sys; print(json.load(sys.stdin)['features']['rsi'])"

# 4) P0 之后：两实现一致性（随机序列）
PYTHONPATH=scripts:. python3 - <<'EOF'
from technical.rsi import _rsi_wilder
from backtest import _calc_rsi
import random
random.seed(0)
bad = []
for _ in range(1000):
    s = [10 * random.random() for _ in range(60)]
    a = _rsi_wilder(s, 14)
    if a is None or abs(a - _calc_rsi(s, 14)) > 0.01:
        bad.append(a)
print("mismatch:", len(bad))
EOF
```
