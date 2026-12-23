---
name: screener
description: A 股多因子选股、板块内筛选、生成候选清单或初始化与刷新股票池。支持均衡、质量价值、成长动量、防守低波、拐点修复和量价动量。用户要找股票或候选池时使用；验证策略历史表现用 backtest，单股分析用 stock。AI 辅助生成，仅供参考，不构成投资建议。
version: 1.40.1
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/screener.py *) Bash(python3 scripts/market_anchor.py *) Bash(python3 scripts/init_pool.py *) Bash(python3 scripts/refresh_pool.py *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/technical.py *) Read(./scripts/data/sector_stocks.json) Read(./workflow.md) Read(./skills/_shared/references/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/quote.py *) Bash(stock-analyzer scripts/stock.py *) Bash(stock-analyzer scripts/screener.py *) Bash(stock-analyzer scripts/market_anchor.py *) Bash(stock-analyzer scripts/init_pool.py *) Bash(stock-analyzer scripts/refresh_pool.py *) Bash(stock-analyzer scripts/finance.py *) Bash(stock-analyzer scripts/technical.py *)
---

# Screener

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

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

## 高级选项

`--full`、`--show-sentiment`、`--no-regime`、`--exclude-sector-momentum`、`--industry-neutral` 等全部参数说明见 [高级选项参考](references/options.md)（按需加载）；`--strategy`、`--sector`、`--top`、`--codes`、`--full-market` 等常用参数见下方 Usage 与 Step 1。

## Instructions

使用中文。先输出入选名单和策略结论，再解释因子分、剔除原因和交易计划。涉及最新行情时必须运行脚本，不要凭记忆选股。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。跨 skill 交接按 [handoff 契约](../_shared/contracts/handoff.schema.json) 写入 `strategy`、`candidates`（含分层、入选理由和剔除原因）与 `data_quality`。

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

### Step -1: 股票池检查

运行前确认股票池就绪：检查 `scripts/data/sector_stocks.json` 是否存在且 ≥10 板块/≥100 只；未就绪时按 [股票池初始化参考](references/pool-init.md) 加载预置数据（`init_pool.py --default`）后继续。用户显式执行 `/screener init` 时同一参考给出全部参数。

### Step 0: 判断市场环境再选策略

**⚠️ 使用 screener 前先确认市场状态**：已有本次会话的 `market` handoff 时直接读取 `market_regime`；否则运行唯一权威入口，不要自行用少数几只指数的涨跌推断市场状态：

```bash
python3 scripts/market_anchor.py -j --no-portfolio
```

读取返回的 `regime` / `regime_label_zh` / `regime_confidence`（若用户明确要求先看板块强弱，可先跑 `/sector`；退潮板块用 `--exclude-sector-momentum` 或 `sector_momentum_warning` 提示降级）。映射策略：

| market_anchor 输出 | 推荐策略 |
| --- | --- |
| `regime=bull` 或 `euphoria`（牛市/亢奋，进攻） | `growth_momentum` 进攻态势 |
| `regime=sideways`（震荡，均衡） | `balanced` 均衡精选 |
| `regime=bear` 或 `defensive`（熊市/防御型） | `defensive` 防守低波 |
| `regime=panic`（冰点，需企稳确认） | `turning_point` 拐点修复；未企稳则 `defensive` |
| 用户指定价值修复或市场处于低估值修复 | `quality_value` 价值修复 |

`regime_confidence=low` 或 `data_quality` 降级时在结论中标注；`market_anchor` 失败时使用 `balanced` 并在报告中说明缺口，不得静默编造 regime。盘后若同日 `scripts/data/close_snapshot.json` 存在且新鲜，优先用 `python3 scripts/market_anchor.py --from-close-snapshot -j` 读取同一份 regime/宽度/板块快照；需要 screener 直接复用快照 regime overlay 时加 `--from-close-snapshot`（可配 `--close-snapshot PATH`，快照缺失/过期/日期不符返回 exit 2 `data_not_ready`），输出会标注 `regime_source`；screener 自身因子与 K 线仍按本次选股时点独立计算并分别标注口径。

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

因子权重、硬过滤与评分解读见 [因子与过滤参考](references/factors.md)（按需加载）。输出时至少说明主导因子、剔除原因和量价信号，不把单一评分当作买入依据。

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
