---
name: screener
description: A 股多因子选股、板块内筛选、生成候选清单或初始化与刷新股票池。支持均衡、质量价值、成长动量、防守低波、拐点修复和量价动量。验证策略历史表现用 backtest。AI 辅助生成，仅供参考，不构成投资建议。
version: 1.38.0
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/screener.py *) Bash(python3 scripts/init_pool.py *) Bash(python3 scripts/refresh_pool.py *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/technical.py *) Read(./scripts/data/sector_stocks.json) Read(./skills/_shared/references/*.md)
---

# Screener

A 股选股策略系统：先排雷，再打分，最后给可执行跟踪清单。

## Usage

```text
/screener [--sector 板块] [--strategy balanced|quality_value|growth_momentum|defensive|turning_point|ma_volume_momentum] [--top N]
/screener init              # 初始化/刷新股票池（原 /stock-init）
/screener init force        # 强制重新初始化
/screener init default      # 使用预置默认数据（离线可用）
/screener init full-market  # 初始化全市场股票池（约 5000 只）
```

默认使用精简模式（一句话结论 + 核心表格 + 操作建议）。如需完整 17 列因子详情（含筹码列；`--show-sentiment` 再加情绪列），加 `--full`。

## 高级选项（Sprint 2-5）

```text
--full            完整模式：17 列因子详情（--no-chip 为 16 列；默认为精简模式）
--show-sentiment  完整模式下附加个股情绪参考列（仅 --full 生效，详见 ../_shared/references/strategies.md）
--no-regime       禁用市场状态 overlay（保留 V1 固定权重）
--no-normalize    禁用因子 z-score 标准化（保留 V1 原始分数）
--snapshot        保存本次筛选快照到 data/snapshots/<strategy>/<date>/<hash>.json
--full-market     全市场模式（约 5000 只股票）
--exclude-board   排除指定板块（仅 --full-market 生效，默认排除北交所）
--no-constraints  禁用组合约束（板块集中度 + 趋势降权）
--board-strict    板块模式使用完整阈值硬过滤（CLI 默认按 0.7× 放宽；--no-board-strict 等价默认）
--exclude-sector-momentum 剔除近 5 日板块 ETF 跌幅超阈值的退潮板块标的
--industry-neutral 行业中性化：因子按申万一级近似行业做截面分位排名（行业有效样本 <5 回退全样本；需启用归一化）
```

> 因子数据预热：`dividend`（真实分红）与 `chip`（股东户数）在选股阶段只读本地缓存，不逐股触网；运行 `python3 scripts/refresh_pool.py --refresh-factors` 可批量预热（会联网拉取）。

也可直接用自然语言触发，例如"按成长动量筛资源板块前 5 名"。

## Instructions

使用中文。先输出入选名单和策略结论，再解释因子分、剔除原因和交易计划。涉及最新行情时必须运行脚本，不要凭记忆选股。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。

### 一键深度分析（v2.4.0 新增）

用户只要筛选名单时，给出排名依据和风险。要求联动分析时按用户指定标的或数量展开；未指定数量时可用 `--analyze` 默认的前 3 只。已有五层结果时直接复用，两种调用方式选其一：

```bash
# 已有筛选结果时，按需分析候选
python3 scripts/stock.py <top1_code>
python3 scripts/stock.py <top2_code>
python3 scripts/stock.py <top3_code>

# 或筛选时直接加 --analyze 一键触发（默认 Top 3，--analyze-top N 调整）
python3 scripts/screener.py --strategy balanced --analyze
```


## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录：`../_shared/references/script-catalog.md`

## Workflow Coordination

完整链路见包根目录 `workflow.md`。本 skill 负责把市场/板块判断变成候选池：

- 上游来自 `market`：用 `market_regime` 选择策略。
- 上游来自 `sector`：用板块核心标的作为股票池。
- 下游到 `stock`：对 Top 1-3 候选做五层分析，验证基本面、估值和风险收益比。
- 下游到 `technical`：对候选股确认买点、失效位和量价状态。
- 下游到 `portfolio`：当用户要买入或替换持仓时，传递候选池、剔除原因和仓位上限。

输出必须包含 `strategy`、`candidates`、剔除原因和“观察/可跟踪/暂不参与”分层。

### Step -1: 自动初始化股票池

**每次运行 screener 前自动执行**，无需用户手动 init。检测股票池是否已初始化，未初始化时自动使用预置数据（离线可用，30 秒内完成）。

**自动检测逻辑（Claude 执行）**：检查 `scripts/data/sector_stocks.json` 是否就绪（存在且 ≥10 个板块、≥100 只股票）。

1. 已就绪 → 直接进入 Step 0（跳过初始化）。
2. 未就绪 → 输出 `⏳ 正在加载 A 股数据（离线预置，约 10 秒）...`，运行 `python3 scripts/init_pool.py --default`，完成后继续 Step 0。
3. 初始化失败 → 提示用户手动运行 `/screener init` 并终止。

**用户显式调用 `init` 子命令时：**

```bash
python3 scripts/init_pool.py                # 检测并初始化（已有数据则跳过）
python3 scripts/init_pool.py --force        # 强制重新初始化
python3 scripts/init_pool.py --default      # 使用预置默认数据（离线可用）
python3 scripts/init_pool.py --full-market  # 初始化全市场 A 股池（约 5000 只）
python3 scripts/init_pool.py --top 30       # 每板块取 Top 30
```

初始化成功后展示摘要：每板块股票数量和总计。无需配置即可使用（内置预置数据），API 失败自动 fallback。

### Step 0: 判断市场环境再选策略

**⚠️ 使用 screener 前建议先跑 `/market` 或 `/sector` 确认板块状态**：若某板块正处退潮（5 日板块 ETF 跌幅 >5%），即使个股评分高也可能被板块拖累。可在 `screener.py` 加 `--exclude-sector-momentum` 自动剔除退潮板块内标的，或对退潮板块高分标的按 `sector_momentum_warning` ⚠️ 提示降级处理。

先获取大盘指数和板块 ETF 数据来判断当前市场环境，再选择匹配的策略：

```bash
python3 scripts/quote.py sh000001,sh510300,sh510500,sh518880 -j
```

| 市场信号                   | 推荐策略                   |
| -------------------------- | -------------------------- |
| 沪深300 > MA20 + 量能放大  | `growth_momentum` 进攻态势 |
| 指数横盘 + 板块分化        | `balanced` 均衡精选        |
| 沪深300 < MA20 + 缩量      | `defensive` 防守低波       |
| PE 处于历史低位 + 情绪悲观 | `quality_value` 价值修复   |
| 指数急跌后企稳 + 技术转强  | `turning_point` 拐点修复   |

### Step 1: 运行选股脚本

以下命令从项目根目录运行：

```bash
python3 scripts/screener.py --strategy balanced --top 10
python3 scripts/screener.py --sector 资源 --strategy quality_value --top 5
python3 scripts/screener.py --codes sh600989,sz000807,300476 --strategy growth_momentum
python3 scripts/screener.py --strategy defensive --exclude-loss --json
python3 scripts/screener.py --full-market --strategy balanced --top 20
python3 scripts/screener.py --full-market --sector 创业板 --strategy growth_momentum
```

可选参数：

- `--full-market`：使用全市场股票池（~5000只），而非主题板块池（~280只）。需先运行 `python3 scripts/init_pool.py --full-market` 初始化
- `--full-market --sector 创业板`：全市场模式下只筛选创业板
- `--sector 消费` 的「消费」含养殖链（温氏/牧原/大北农等）：本仓库无「农林牧渔」板块，养殖归入大消费属**近似口径**，选股会带进养殖周期波动
- `--sector 资源` 只含煤炭/有色/钢铁/贵金属，不含券商与农业（2026-11-19 语义复核后）
- `--sector 券商`（同义 `--sector 证券`）使用内置 44 只券商/券商概念池（`scripts/data/broker_stocks.json`，已按腾讯名称核验；海通证券 sh600837 因换股合并停牌不纳入）。单一行业候选池会自动跳过板块集中度上限，仍执行趋势降权；被约束剔除的标的会写入剔除原因，不再静默消失
- `--min-amount 5000`：主板最低成交额基准（万元）；创业板/科创板/北交所阈值以 `scripts/config/limits.yaml` 为准（3000/3000/1000 万），CLI 参数只覆盖主板基准。CLI 默认按 0.7× 宽松阈值（主板 3500 万、创业板/科创板 2100 万、北交所 700 万）；`--board-strict` 使用完整阈值
- `--min-cap 40`：主板最低市值基准（亿元）；板块差异化阈值以 limits.yaml 为准（创业板/科创板 20 亿、北交所 10 亿），默认同样按 0.7× 放宽（主板 28 亿、创业板/科创板 14 亿、北交所 7 亿）
- `--exclude-loss`：剔除 EPS<=0 标的（默认不过滤亏损股）

策略含义详见 [`../_shared/references/strategies.md`](../_shared/references/strategies.md)。

> 行业中性化（`--industry-neutral`）：在截面归一化时按申万一级近似行业（`industry_standard`，见 `common/industry_taxonomy.py`）分组排名，避免把"选行业"误当成"选个股"；小行业（有效样本 <5）回退全样本。原始行业仍保留在 `industry` 字段供阈值/展示使用。
>
> 延迟事件因子：单阶段默认路径与两阶段 Phase 1 粗筛均不逐票请求事件接口（`event` 缺失按中性 50 计入）；粗排后仅对 Top × 3（至少 10 只）短名单补齐真实事件分并叠加 `(event - 50) × event_weight`，事件取数失败保持中性不阻断。

### Step 2: 解释评分

脚本输出**因子分数（以 balanced 权重为例：8 个有效权重维度 + analyst 权重 0）**+ 技术信号：

- 质量（0.28）：ROE、净利增速、营收增速、毛利率、负债率、经营现金流/EPS。
- 估值（0.19）：PE、PB、PEG、PE/ROE。
- 动量（0.14）：20 日收益、均线结构、MACD 金叉/死叉（↑/↓/→）、RSI、量能比、换手率、量价配合。
- 流动性（0.05）：成交额、市值、换手适中程度。
- 波动率（0.14）、红利（0.05）、筹码（0.10）、事件（0.05，灰度）：参与加权，其中 `--full` 表格展示质量/估值/动量/流动/筹码列（`--no-chip` 隐藏筹码列）；波动率/红利/事件参与总分但不单独成列。解释"因子分"时不要漏掉这四维（合计 0.34，约 1/3 权重）。
- 量价信号：放量上涨=资金介入、缩量下跌=抛压减轻、放量下跌=主力出货、缩量上涨=量价背离。

> 各策略权重以 `../_shared/references/strategies.md` 与 `scripts/strategies/registry.py` 为唯一事实源。

硬过滤（自动，按板块差异化；阈值来源 `scripts/config/limits.yaml` 与 `screening_service.py` 默认值，非 `thresholds.py`）：

- ST 名称子串匹配（含退市/名称尾“退”等风险标识）
- 成交额不足（严格阈值：主板 <5000 万，创业板/科创板 <3000 万，北交所 <1000 万；默认 0.7× 放宽）
- 市值过小（严格阈值：主板 <40 亿，创业板/科创板 <20 亿，北交所 <10 亿；默认 0.7× 放宽）
- 退市风险市值（主板 <5 亿，创业板/科创板 <3 亿，北交所 <2 亿）
- 涨跌停限制（依板块涨跌停制度自动判断）
- 商誉/总资产 >30%、质押率 >70%（财务过期时降级为软警告）
- EPS<=0（需 `--exclude-loss` 启用；默认不过滤）

### Step 3: 输出格式

```text
## 选股结论
- 当前市场判断:
- 推荐策略:
- 首选候选:
- 观察候选:
- 剔除/回避:

## 分数表
| 排名 | 代码 | 名称 | 行业 | 板块 | 总分 | 质量 | 估值 | 动量 | 流动 | 筹码 | PE | ROE | RSI | 20日% | 趋势 | 量价 |
（`--no-chip` 时省略筹码列；`--show-sentiment` 追加情绪列）

## 跟踪条件
- 观察触发:
- 失效条件:
- 下行风险:
- 参考仓位上限（数据允许时）:
```

### Step 4: A 股约束

- 主板（10%涨跌停）、科创板/创业板（20%）、北交所（30%）制度不同；结果中提示板块属性。
- A 股普通股票交易以 T+1 为主，短线策略必须考虑次日无法卖出的隔夜风险。
- 涨跌停附近标的已自动过滤，不纳入候选。
- 选股只是候选池，不是买入指令；买点必须由市场环境、板块强弱和个股触发条件确认。

## Guardrails

- 不要把多因子分数解释为确定收益。
- 不要只输出排名，必须说明策略适配的市场环境（Step 0 中判断）。
- 对高波动标的给仓位上限和失效条件；没有这些就不是完整建议。
- RSI >70 超买区标的需提示追高风险。
- 量价背离标的需特别警示。

- 任何含"买/卖/止损/仓位/介入/规避"结论的输出，最末行**必须**附带免责声明：「本输出为量化研判参考，不构成投资建议，据此操作风险自负」——`render`/`render_brief` 文本输出已内置该行；JSON 信封顶层 `disclaimer` 使用统一 `cli_base.DISCLAIMER_TEXT`。

### 策略证据与数据完整性

候选排名用于确定研究顺序。跨池达标只说明已记录股票池的表现和成分重合度达到门槛，不代表时间样本外验证通过。需要验证时交给 `/backtest`，交接股票池、交易日、策略、过滤条件和可用因子。区分没有股票满足筛选条件与行情获取失败。

`--json` 默认仍是**裸数组**（向后兼容，`jq '.[]'` 不变）；契约版本用 `--json-contract append|envelope` 显式选择（默认 `append`=裸数组，`envelope` 等价 `--json-envelope`，输出 `{"data_quality": {...}, "rows": [...]}`；v2 将翻转默认值）。行情域按 rows 里 `price` 为 `None`/`≤0` 的比例判定：全部缺失 = `failed`，部分缺失 = `degraded`，都置 `conclusions_allowed=false`。每行仍带 `_validation_status` / `_validation_note`。

- `status != ok` 时 `conclusions_allowed=false`：禁止据此给仓位建议或"可以买/加仓"类结论，只保留事实与待确认项。
- 文本模式首行固定输出数据完整性行（在任何标题之前）。
- 行级计数（2026-11-20）：有行级事实的域，`missing`/`degraded` 的条目是
  `{domain, missing_rows, total_rows}`（如 9 只持仓缺 2 只 → `degraded 7/9 只报价`），
  首行按行级渲染；同时保留 `missing_domains`/`degraded_domains` 扁平列表供机器判断，
  以及 `row_counts`（每域行级计数，正常时也在）。没有行级事实的域（kline/finance）
  条目只有 `{domain}`，仍按域级描述。
- `degraded_fields` 是"不可信字段路径"的扁平列表（旧键名兼容一版）；`missing` 为整域缺失、`degraded` 为走了降级源。下游以 `status` 判结论强度、以 `degraded_fields` 判字段可信度。

> 免责：AI 辅助生成，仅供参考，不构成投资建议。
