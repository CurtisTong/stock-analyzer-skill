---
name: research
description: 深度研究、财务排雷、杜邦分解、DCF 估值与敏感性分析。用于评估盈利质量、长期投资价值、跨公司对比或撰写完整研究报告。日常单股快评与专家圆桌用 stock。
version: 1.38.0
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/kline.py *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/technical.py *) Bash(python3 scripts/announcements.py *) Bash(python3 scripts/events.py *) Bash(python3 scripts/market_anchor.py *) Bash(python3 scripts/sector.py *) Bash(python3 scripts/concept.py *) Bash(python3 scripts/industry_beta.py *) Bash(python3 scripts/portfolio_correlation.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/valuation.py *) Bash(python3 scripts/run_record.py *) Bash(python3 scripts/business/mine_risk.py *) Read(./methodology.md) Read(./experts/*.md) Read(./skills/_shared/references/*.md)
---

# 深度研究

本技能通过现有脚本组合研究证据，无独立的 `scripts/research.py` 入口。聚焦财务质量、排雷或估值时用 `financial`；要求综合研究或跨标的尽调时用 `report`。

## Usage

```text
/research earnings <股票名称或代码>  # 比较新旧财报和可比单季变化
/research financial <任务描述>       # 财务建模：排雷/杜邦/DCF/敏感性
/research report <任务描述>          # 全维度研究报告：整合多模块证据
/research report <代码> --brief      # 简版报告（仅核心结论+风险）
```

典型任务：

- "排雷 sh600989"、"DCF 估值 sz300750"
- "研究宁德时代，给一份完整投资报告"
- "对比比亚迪和宁德时代的投资价值"

## Instructions

使用中文。明确研究对象、期限和要检验的假设。完整报告当次给出核心判断、支持与反对证据、敏感性和失效条件；简报压缩展示，不跳过核验。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。

### 可重放运行记录

`financial` / `report` 等多步研究用 `scripts/run_record.py` 记录取证过程（单次查询可省略），便于复核与回放：

1. 初始化并记住返回的 `run_id`（记录在本地 `.local-research/runs/`，不改持仓、校准库或配置）：
   ```bash
   python3 scripts/run_record.py init --skill research --topic "<主题>" --code <代码> -j
   ```
2. 需要复现的证据步骤用 `run` 包装（只允许 `scripts/` 下的 Python 脚本；stdout/stderr/退出码原样透传）：
   ```bash
   python3 scripts/run_record.py run --run-id <id> --name finance -- python3 scripts/finance.py <代码> --periods 8 -j --json-envelope
   python3 scripts/run_record.py run --run-id <id> --name valuation -- python3 scripts/valuation.py <代码> -j
   ```
3. 完成全部步骤后结束并校验；`data_quality` / `validation` 异常时按对应护栏降级：
   ```bash
   python3 scripts/run_record.py finish --run-id <id> -j
   python3 scripts/run_record.py verify --run-id <id> -j
   ```
4. 报告页脚标注 `run_id` 与 `verify` 结果；引用脚本数值时仍需同时列来源、时点与假设。需要复现时用 `replay --run-id <id> -j` 查看计划，或 `replay --run-id <id> --execute -j` 新建 `replayed_from` 记录并比对输出哈希。

记录只保存命令与输出快照，不构成写入持仓/预测/配置的授权；`run` 的 `--` 后只放 `scripts/` 下的脚本路径及参数，不要传 shell 管道、重定向或 `-c`。

### 新旧财报对比

`earnings` 或“新财报改变了什么”使用 `python3 scripts/finance.py <代码> --changes -j`，批量用 `-c`。默认取 8 期。先核对 `finance_meta` 的来源、时效和缺口，再看 `changes` 中的单季推算依据、环比、同比和累计同比。金额用亿元，利润率变化用百分点。基数非正或跨零时报告差额与方向。结合扣非和现金流复核变化能否持续。`conclusions_allowed=false` 时保留可比事实和待核项，不推断经营反转。

## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录：`../_shared/references/script-catalog.md`
- 五层框架：`../_shared/references/five-layer.md`

## Workflow Coordination

本 skill 是深度研究的**总控编排**，整合其他 skill 的产出：

```
用户需求 → research (编排器)
  ├─ market: 市场状态、风格、风险偏好 → market_regime
  ├─ sector: 行业景气、竞争格局、轮动位置 → sector_view
  ├─ stock: 五层分析 → score/finance（fundamental 评级按 five-layer 推导）
  ├─ technical: 交易窗口、支撑阻力、失效条件 → technical_trigger
  └─ portfolio: 组合适配、仓位上限 → 仓位计划（position_plan 语义）
```

---

## 子命令 1: /research financial — 财务建模

财务深挖——排雷→指标→建模→验证，不做交易买点。

### Step 1: 确定分析范围

- 排雷模式：检查财务造假信号（营收/利润/现金流匹配度、非经常性损益占比、关联交易）
- 质量评估模式：杜邦分解、ROE 驱动力拆解、毛利率趋势
- 估值分歧模式：DCF 建模、情景分析、同业对比
- 增长预测模式：历史增速拆分、驱动因子、天花板判断

### Step 2: 收集财务数据

```bash
python3 scripts/finance.py SH600989 --periods 8 -j  # 请求最近 8 期，以实际返回为准
python3 scripts/quote.py sh600989 -j          # 实时行情（PE/PB/市值）
python3 scripts/announcements.py 600989       # 最新公告
python3 scripts/announcements.py 600989 reports  # 券商研报
```

### Step 3: 分析框架

#### 财务排雷

| 信号 | 危险阈值 | 含义 |
| --- | --- | --- |
| 经营现金流/净利润 < 0.5 | ⚠️ | 利润无现金支撑 |
| 非经常性损益占比 > 30% | 🔴 | 主业利润被夸大 |
| 应收/营收增速 > 2×营收增速 | 🔴 | 收入质量下降 |
| 毛利率突变 > ±10pct/年 | ⚠️ | 需确认原因（产品结构/价格/成本） |
| 商誉/净资产 > 30% | ⚠️ | 减值风险 |
| 大股东质押 > 60% | 🔴 | 流动性风险 |

**排雷数据源（v1.31 新增，此前商誉/质押/应收无任何数据来源）**：

```bash
python3 scripts/business/mine_risk.py sh600989 -j --revenue-yoy <finance.py 的 revenue_yoy>
```

输出 `{goodwill, pledge, receivables, flags, degraded}`：
- 商誉/净资产比例（akshare 东财年报，报告期自动回退最近可用年）
- 大股东质押比例（全市场最新交易日快照，无记录=0）
- 应收账款同比增速（东财资产负债表本期 vs 去年同期；传 `--revenue-yoy`
  时自动应用"应收增速 > 2×营收增速"排雷规则，未传则由调用方自行对照）
- 超阈值 flags；`degraded` 非空时如实标注"数据不可用"，不得编造排雷结论

注意：本表阈值为 research 口径；screener 流水线用 limits.yaml 的
goodwill_ratio（商誉/总资产 30/50）与 pledge_ratio（70/85），分母与阈值均不同。

#### 杜邦分解（ROE 驱动力）

```
ROE = 净利率 × 资产周转率 × 权益乘数
```

高净利率 → 护城河/品牌溢价 | 高周转率 → 运营效率型 | 高杠杆 → 风险驱动型（需警惕去杠杆）。

**对账要求**：手工重建的 ROE 与 `finance.py` 输出的原始 ROEJQ 偏差超过 2pp 时必须标注"对账偏差"并核查口径（东财净利率基于营业收入、ROE 基于
平均净资产，口径差本身约 1-2pp；年报期偏差最大——重建用期末/时点数，
ROEJQ 是加权平均口径）。编程入口：`strategies/factors/dupont.py:dupont_analysis(fin)`
（含 total_assets/net_assets 回推与 2pp 对账，单测锁定）。优先用年报期数据。

#### DCF 估值与敏感性（必须脚本计算）

DCF、三情景、WACC × 永续增长率敏感性、杜邦分解必须由 `scripts/valuation.py` 计算并校验，不得在回答中手算或编造结果：

```bash
python3 scripts/valuation.py <代码> -j
python3 scripts/valuation.py <代码> --discount-rate-pct 9 --terminal-growth-pct 2.5 --cycle-position mid -j
```

返回 `base`（内在价值/安全边际/采用的增速与折现率来源）、`scenarios`（悲观/中性/乐观加权）、`sensitivity`（敏感性矩阵，行列与单元格均以 `_pct` 后缀标注百分数）、`dupont`（杜邦与 ROE 对账）、`source_data`（来源/时点/降级）与 `validation`（公式/情景加权/中心格/单调性/杜邦对账/输入 data_quality 门禁）。

- 引用 `base` / `scenarios` / `sensitivity` 的数值时必须同时列出关键假设（增速、折现率及来源、永续增长率、周期位置）；`source_data` 标明行情/财务来源与时间。
- `validation.ok=false` 时**不得把估值作为结论依据**，只报告可核实项与 `validation.issues`（如缺现金流、对账偏差、永续增长率不低于折现率、杜邦异常）。
- 缺少可靠现金流时明确说明无法估值；三情景权重按周期位置自动应用，不要另造手工假设表。

---

## 子命令 2: `/research report` — 全维度研究报告

综合多模块证据，输出存档级研究报告。

### Step 1: 明确研究范围

个股/行业/市场？时间维度？投资风格（价值/成长/趋势/逆向）？分析深度（快速扫描 / 标准报告 / 深度尽调）？

### Step 2: 核对证据覆盖

按研究对象选择证据，记录来源、时点和缺口。复用同一标的、期间、复权口径与时点下可核验的结果。`stock.py` 已汇总行情、财务摘要、技术信号和评分，不能替代完整财报或原始 K 线。缺失、过期、粒度不够或信号冲突时补查。无依赖的查询可并行。

| 研究内容 | 证据入口与边界 |
| --- | --- |
| 完整个股研究 | `python3 scripts/stock.py <代码> -j` 取得画像、综合评分和完整性；明确所用行情、财务、K 线及技术信号。 |
| 估值、盈利质量 | 需多期财报时用 `python3 scripts/finance.py <代码> --periods 8 -j`；对比同业、核对行情用 `python3 scripts/quote.py <代码> -j --json-envelope`。 |
| 图形、技术争议 | 按需查 `python3 scripts/kline.py <代码> 240 60 -j --json-envelope` 和 `python3 scripts/technical.py <代码> --classify -j`。 |
| 个股事件和公告 | `python3 scripts/events.py <代码> --days 60 -j --json-envelope` 及 `python3 scripts/announcements.py <数字代码> -j --json-envelope`；卖方预期另查 `reports`。区分没有记录与请求失败。 |
| 市场与板块 | `python3 scripts/market_anchor.py --no-portfolio -j` 提供大盘环境。个股相对强度需附股票代码；行业研究与多股比较核对 `python3 scripts/sector.py <板块> -j`。 |

**事件日历规则**：`forecast_type=increase` 且 `change_midpoint > 50%` → 评级上跳候选（**需经信号冲突检测后生效**）；`decrease` 且 `< -30%` → 下调候选；公告日期 < 7 天 → 强催化，需在"核心观点"显著标注。

**市场环境规则**：必须用 `market_anchor.py` 的 `regime` + `breadth.advance_ratio` 联合判断，不可用 `quote.py sh000001` 涨跌替代；`regime=sideways` 时禁止"大盘强势"等乐观定性；查个股 RPS 用 `market_anchor.py <code> --no-portfolio -j`。

**综合评分规则**：`stock.py` 综合评分是**多维度融合的最终结论**，与单维数据可能冲突；单维信号（业绩/事件/技术）与综合评分矛盾时**必须触发信号冲突检测**（见 Guardrails 规则 3.5）；综合评分 < 50 → **禁止评级上跳到 BUY**（除非 3 个以上独立维度强支撑）。

### Step 3: 融合分析

个股报告复用 [五层框架](../_shared/references/five-layer.md) 与 `skills/_shared/contracts/stock.schema.json` 字段映射。已有 `/stock full` 结果时补足缺口，避免重跑或拼接两份报告。行业和市场研究按研究范围验证，不借单只股票的评分代替整体结论。用户要求组合配置时才引入持仓约束与 `python3 scripts/portfolio_correlation.py -j`。

### Step 4: 输出格式

```
═══════════════════════════════════════
  研究报告: 名称(代码)
  综合研判: 主要发现与适用条件
  置信度: 高/中/低 | 数据日期: YYYY-MM-DD
═══════════════════════════════════════

## 核心观点与关键反证
## 事件催化 (event_catalysts)          个股报告必出
## 信号冲突声明 (signal_conflict)     ★ 强制（见 Guardrails 规则 3.5）
## 模块证据（市场/板块/基本面/估值/技术面/风险收益）
## 风险映射 (risk_map)
## 跟踪计划 (tracking_plan)
```

**event_catalysts 章节模板**：

```
## 事件催化 (event_catalysts)
- [YYYY-MM-DD] [业绩预增] [影响: 强正面] [内容: H1净利预增XXX%-XXX%，Q2单季X-X亿]
- [YYYY-MM-DD] [股东增持] [影响: 中性正面] [内容: 实控人增持计划，金额X亿]
- [YYYY-MM-DD] [限售解禁] [影响: 弱负面] [内容: X月X日解禁X万股，占比X%]
```

**signal_conflict 章节**：按 Guardrails 规则 3.5 判定后输出冲突类型/程度/维度明细/评级裁决/触发条件。

## Guardrails

- DCF 模型必须列出所有关键假设，不给出"黑箱"估值。
- 不要把脚本未返回的数据包装成事实；缺失项标注为"未覆盖"。
- 标的有效但确无数据（如无公告/研报/资金面记录）时脚本 exit 0 + `empty_reason`/`data_quality.status=degraded`，按"确无数据"如实说明，不得当成取数失败。
- 非经常性损益占比 > 30% 时必须有排雷标注。
- 财务分析不给出交易买点，只出具财务健康判断。
- 每个模块证据必须标注数据来源和时间戳。
- 综合建议需要体现分歧（看多 vs 看空），不做单一叙事。
- 所有投资建议需附带"不构成投资建议"声明。

### 证据与结论边界

- **按覆盖度判断**：缺少适用的关键证据时标明缺口、影响与低置信度，不以执行脚本的数量评分。`conclusions_allowed=false` 时只列事实与待确认项，不给评级、方向或仓位。成功查询但无相关事件不算取数失败。
- **业绩预告必看（带冲突检测）**：`forecast_type=increase` 且 `change_midpoint > 50%` 时**触发评级上跳候选**，但**必须经规则 3.5 信号冲突检测后**才生效。预减规则对称。
- **市场环境必查**：禁止用 `quote.py sh000001` 涨跌判断大盘强弱，必须用 `market_anchor.py` 的 `regime` 字段。`regime=sideways` 时定性必须为"震荡"而非"强势"。
- **板块强度必查**：多股对比必须用 `sector.py` 查询板块强度，不能凭印象给"产业链联动"结论。
- **同业基准必引**：估值对比至少引用 1 个行业龙头（如锂电→宁德时代 PE 锚），否则 PE/PB 数字无解读意义。
- **事件催化**：个股报告必须包含 `event_catalysts` 章节，列出 30/60 天内的业绩预告、解禁、股东变动等关键事件。
- **配置权重必量化**：组合配置权重需基于 `portfolio_correlation.py` 相关性矩阵或显式给出量化依据，禁止"3:2:5"等直觉数字。
- **个股综合评分**：完整个股报告使用 `stock.py` 的实际返回；评分为空时说明原因，不另造评分或绕过数据完整性限制。

### 规则 3.5 — 信号冲突检测（防止机械上跳评级）

> 🎯 **目的**：防止业绩催化（事件）信号与系统综合信号（技术面+多维度）冲突时，机械执行"上跳评级"导致结论与系统矛盾。

**触发条件**：以下任一组合出现时，必须**强制触发冲突检测**：

| 冲突类型 | 正向信号 | 负向信号 |
| --- | --- | --- |
| **类型A：业绩 vs 技术** | events 预增 +50% 以上 | technical KDJ 超买（v1.28 口径按 K 值判定：主板 K≥80，创业板/科创板 85，北交所 88）/ BOLL 触及上轨 / stock.py 卖出信号 |
| **类型B：基本面 vs 综合** | finance 营收/净利 YoY > 50% | stock.py 综合评分 < 50 / 系统评级"中性" |
| **类型C：市场 vs 个股** | market_anchor regime=bull 或强势板块 | stock.py 综合评分 < 40 |

**冲突处理规则**（按顺序判定）：

1. **冲突程度 = 高**（2 个以上独立维度同时冲突）：评级**禁止上调**至 BUY（可至 HOLD）；投资建议改为 **"等待确认"**（"中报兑现 + 技术面修复"双确认）；核心观点**显著标注**"业绩 vs 信号冲突"。
2. **冲突程度 = 中**（1 个维度冲突）：评级**可上调一档**但**不上跳到 BUY**；报告给出"冲突说明"章节。
3. **冲突程度 = 低**（仅单一指标轻微冲突）：评级按常规上跳；报告附"风险提示"标注冲突指标。

**判断矩阵示例**：

```
                  综合评分 ≥ 50    综合评分 40-50    综合评分 < 40
                  (系统非中性)      (中性)            (弱)
预增 +50%以上     ✅ 上跳生效       ⚠️ 类型B中等      🔴 类型B高 → 等待
+ KDJ 超买          类型A中等
+ BOLL 上轨
预增 +50%但       ⚠️ 类型A中等      🔴 类型A高       🔴 双重高
+ KDJ 超买(K≥80)   → HOLD上限      → 等待           → observe
```

**信号冲突声明**：报告中列出判定依据与影响。缺少判定所需数据时写“待核实”，不要当作“无冲突”。

```
## 信号冲突声明 (signal_conflict)
- 冲突类型: [类型A/B/C/无]
- 冲突程度: [高/中/低/无]
- 冲突维度明细:
  - [业绩预增 +1074%] vs [stock.py 综合评分 42.4 (中性)]
  - [H1预增催化] vs [KDJ J=96 超买 + BOLL上轨]
- 评级裁决: [BUY→HOLD / HOLD→HOLD / 按规则生效]
- 触发条件: [等待中报兑现 + KDJ回落至80以下]
```