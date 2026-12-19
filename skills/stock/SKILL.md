---
name: stock
description: 个股快评、完整五层分析、估值与风险判断。用户询问一只股票的表现、基本面、多空分歧、历史预测或研究决策复盘时使用。明确要求专家讨论、圆桌或多空辩论时进入 debate，支持长线和短线分组。AI 辅助生成，仅供参考，不构成投资建议。
version: 1.38.0
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/kline.py *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/technical.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/events.py *) Bash(python3 scripts/chip_dist.py *) Bash(python3 scripts/market_anchor.py *) Bash(python3 scripts/calibration.py *) Bash(python3 scripts/calibration_backfill.py *) Bash(python3 scripts/data/lhb.py *) Bash(python3 scripts/dev/experts_cli.py *) Bash(python3 scripts/dev/multi_fetch.py *) Read(./methodology.md) Read(./experts/*.md) Read(./skills/_shared/references/*.md)
---

# Stock Analysis

按用户问题选择快评、五层分析、专家圆桌或纯技术分析。

## Usage

```text
/stock <股票名称或代码> [quick|full|debate|technical] [长线|短线]
/stock <股票名称或代码> history [--due-only] [--limit N]
/stock <股票代码> valuation --as-of YYYY-MM-DD [--history-file 文件]
/stock calibration [--market-state 震荡] [--horizon short|medium|long] [--window-days 14]
/stock <股票代码> debate --adaptive [--horizon short|medium|long]
/stock <股票名称或代码> thesis [--status due|pending|active|invalidated] [--as-of YYYY-MM-DD]
```

- `quick`（默认）：概括基本面、估值、技术面与主要风险
- `full`：五层完整分析、风险收益比与判断失效条件
- `debate`：五层分析 + 8人专家圆桌（5长线+3短线）
- `debate 长线`：仅5位长线（lynch/soros/value_institution/sector_specialist/risk_manager）
- `debate 短线`：仅3位短线（topic_leader/emotion_tech/momentum_trader）
- `technical`：纯技术分析，不做基本面
- `--brief`：精简展示判断、关键证据和风险，可与上述模式组合，不改变取数或校验要求

用户指定模式时按指定模式执行。只给标的或笼统问“怎么看”时默认 `quick`；要完整论证用 `full`，只问图形、指标用 `technical`。要求专家讨论、圆桌或多空辩论即选 `debate`，无需另写英文参数。只想知道上涨与下跌的理由，可以直接比较正反证据。名称先核实代码和市场，无法唯一定位再追问。

### 历史估值与专家校准

- 历史分位使用 `python3 scripts/stock.py <代码> --valuation-history --as-of YYYY-MM-DD -j`。未指定截止日且只问当前估值时取北京时间当天，标明实际观察日。有本地 CSV 或 JSON 时使用 `--history-file`。检查每个指标各自的有效样本和缺口。低分位只表示历史位置，禁止将行业相对估值或当前财报推算成多年历史。
- 查询专家表现用 `python3 scripts/calibration.py adaptive -j`，按需加 `--market-state`、`--horizon`、`--window-days`、`--as-of`。区分投资期限与专家验证窗口，未标记的历史记录不得套用当前环境；命中率须连同样本数、Wilson 95% 区间与基准（`calibration.py scorecard -j` 或 `report -j`）解读。
- 系统级概率记分用 `python3 scripts/calibration.py scorecard -j`：查看 Brier/LogLoss/可靠性分桶及恒多、恒空、恒横盘、多数类基线；样本不足或 Brier Skill Score ≤ 0 时不得宣称系统已校准。
- 只有用户明确要试算动态权重时才执行 `python3 scripts/dev/experts_cli.py <代码> --debate --adaptive --no-record -j`。可加 `--horizon` 指定期限。按 `_adaptive_calibration` 说明各专家样本与权重。仅调整组内均分，票数和否决规则不变，不写预测。普通圆桌沿用原规则。

### 研究复盘与决策记录

- 查看投资假设用 `python3 scripts/calibration.py hypotheses --stock <代码> -j`。用户要求查看全部标的时省略 `--stock`。`--status due` 按最新复核日筛选，`--as-of` 按证据实际录入日期回看。核对原理由、失效条件和最新证据。用户想核实经营变化时，用 `python3 scripts/finance.py <代码> --changes -j` 取证。
- 仅当用户明确要求记录复核时，先核对同股决策 ID、证据、结论和日期，再执行 `python3 scripts/calibration.py review --stock <代码> --decision-id <ID> --verdict <结论> --evidence <证据>`。`active`（仍有效）和 `pending`（待核）须加 `--next-review-date YYYY-MM-DD`。`invalidated`（已证伪）为终态，不带下一日期。不得仅凭到期、价格涨跌或一次经营变化自动写入。

- `/stock <代码> history` 或“上次为什么看好、现在验证到哪一步了”使用 `python3 scripts/calibration.py history --stock <代码> -j`。只读本地历史，可加 `--limit 5` 或 `--due-only`。先展示原判断、失效条件和到期复核项，再按 `pred_id` 对应正式预测，分窗口说明实际收益和专家对错。缺少关联时分别列出，不按相近日期猜测。
- 仅在用户明确要求保存研究判断时执行 `python3 scripts/calibration.py decision --stock <代码> --reason <依据> --invalidation <可核验的失效条件> --review-date <YYYY-MM-DD>`。逐项使用用户确认的内容并安全引用参数。只有明确关联已核验的同股正式预测时才加 `--pred-id`。缺少必要信息先补齐，不用试算结果创建正式预测。
- 历史查询不触发 `verify`、行情请求、记账或写入。到达复核日只提示人工核对，不能据此认定逻辑失效。若用户还要求验证当前基本面，另取现时证据，与当时依据分开。收益与当时判断是否成立分别说明，旧记录缺少的期限明细写“未记录”。

### 龙虎榜（短线可选）

```bash
python3 scripts/data/lhb.py sh600519 [--days 10]   # 最近 7 / 10 日龙虎榜
```

输出：上榜次数、累计净买入、买入/卖出前 5 营业部（机构/游资识别）、关联游资标签。

## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录与批量调用约定：`../_shared/references/script-catalog.md`
- 五层分析框架与评级阈值：`../_shared/references/five-layer.md`

按需加载，无须默读。

## Instructions

使用中文。行情、财报、公告、研报和盘中走势用当次可核实的脚本结果。区分事实、推算和研判，给出关键风险与能改变判断的证据。按 [统一输出规范](../_shared/references/output-template.md) 和 [数据护栏](../_shared/references/guardrails.md) 组织报告。

## Workflow Coordination

完整链路见包根目录 `workflow.md`。本 skill 负责把候选股变成投资判断：

- 上游来自 `screener`：接收候选分数、策略和剔除/入选理由，做五层验证。
- 上游来自 `sector`：接收板块景气和同业比较，避免孤立看个股。
- 下游到 `stock-technical`：需要时确认技术触发、支撑阻力和失效位。
- 下游到 `/research financial`：财务数据异常、估值分歧大或需要预测时进入建模。
- 下游到 `portfolio`：按需评估组合影响和替代方案，分析不触发持仓变更。

五层分析从 `python3 scripts/stock.py <代码> -j` 的实际字段推导，结构见 `../_shared/contracts/stock.schema.json`。使用 `score.score`、`score.grade`、`finance.roe`、`finance.net_profit_yoy`、`technical` 与 `profile.industry`，保留 `data_quality`。`market_anchor` 是另取的上下文，`--with-backtest` 才附加 `backtest` 或 `backtest_error`。勿把推导出的五层判断当成脚本原始字段。

### Step 0：核对市场环境

`full` / `debate` / `technical` 要结合市场环境解释突破、破位和相对强度。可复用同一时点、范围匹配的锚定结果。`quick` 需要判断相对强弱时也应核对。

```bash
python3 scripts/market_anchor.py <代码> --no-portfolio -j               # 个股、板块与大盘
python3 scripts/market_anchor.py <代码> --no-sector --no-portfolio -j   # 纯技术分析
```

大盘失败时的 `defensive` 是保守默认值，板块为空或归属低置信时说明缺口。宏观 `fixture` 不代表现值，`volume×close` 估算的成交额须标注推算。

> **周期股宏观桥（v1.34）**：`macro_indicators.fetch_all()["macro"]` 现已包含沪铝 `aluminum_cny_t`、氧化铝 `alumina_cny_t`、冶炼价差 `al_alumina_spread_cny_t`（= AL − 1.92×AO）及各自 `*_percentile_1y`（零依赖新浪期货，实时 `nf_` / 历史无前缀）。`full` / `debate` 模式下，电解铝产业链标的须在报告 §3.4.5 渲染该表，并**用价差分位而非单纯 ROE/PE 判断周期位置**——价差低分位=周期底部、高分位=周期顶部。数据缺失时才降级为单原料分位判断。

### Step 1: 获取数据

从仓库根目录运行脚本。快评、完整分析和圆桌先用 `stock.py -j` 的行情、财务、技术摘要与综合评分。按问题补充多期财务、原始 K 线、完整指标、公告或研究证据；纯技术问题直接按 Step 5 处理。可并行取得独立证据，勿为套用流程重复执行同一查询。

批量语法见 `../_shared/references/script-catalog.md`：`quote.py` 用逗号分隔的位置参数，`finance.py` 用 `-c`，多股技术指标可用 `multi_fetch.py` 合并返回，或按代码分别查询。

```bash
python3 scripts/dev/multi_fetch.py finance sh600519 sh600036 sh000858
python3 scripts/dev/multi_fetch.py technical sh600519 sh600036
```

`--with-backtest` 模式附加近 60 日回测胜率（`win_rate` / `total_return` / `sharpe` / `max_drawdown`）：

```bash
python3 scripts/stock.py sh600989 --with-backtest
```

### 成本分布（筹码）

判断上方解套抛压（"反弹的第一道墙是密集区，不是均线"）。`full` / `debate` 模式在技术面章节引用，`technical` 模式走 `technical.py --chip`：

```bash
python3 scripts/chip_dist.py sh600989 -j          # 单股：获利盘/套牢盘、平均成本、主密集区、需反弹
python3 scripts/chip_dist.py --codes sh600989,sz300274 -j   # 批量（组合排序）
python3 scripts/technical.py sh600989 --chip -j   # 并入技术面 features.chip_distribution
```

- 口径：**不复权**优先（筹码成本=实际成交价），失败降级前复权并在 `meta.adjust` 标记。
- 档位：`筹码在脚下`（密集区含现价/获利盘≥15%）/ `上方有墙` / `深度套牢`（套牢盘≥97% 或需反弹≥15%）。
- 输出为**模型推算值**（三角分布+换手衰减），非交易所观测数据；阈值未经校准，仅作相对比较。

### 事件日历

核对近期财报披露、解禁、分红等事件，重要事件在摘要中提示。已有同一标的和时间范围的有效返回时复用。

```bash
python3 scripts/events.py sh600989 --days 60 -j --json-envelope
```

### Step 2: 五层分析

五层定义与评级阈值详见 `../_shared/references/five-layer.md`（唯一权威源，去重）。仅在需要展开方法论时读取包根目录 `methodology.md`。

### Step 3: 输出结论

保留数据完整性首行。证据充分时先给一句话判断、最大风险和相关市场背景，再按模式展开。关键数据注明时点、来源和口径；区分营收与利润增速，杜邦重建偏差超过 2pp 要核查，PE 比较标明不同假设。排名限可比同业。

- `quick`：按 [快评模板](reports/quick-template.md) 选取最能影响判断的依据和反例，便于快速浏览。
- `full`：按 [完整模板](reports/full-template.md) 当次展开五层证据、估值假设、观察区间、下行情景和失效条件。标明主观情景与历史统计的区别。
- `debate`：在五层分析上增加 Step 4 的分组观点、弃权、投票、分歧和最终裁决。按用户所选组别报告，不按行业删减专家。
- `technical`：只展开技术证据、环境和风险，见 Step 5。

### 数据完整性字段

`stock.py -j` 的 `data_quality` 由 `scripts/common/data_quality.py` 生成。`status != ok` 时 `conclusions_allowed=false`，仅报告事实、影响和待核项，不给方向、仓位或“可以买/加仓”类判断。缺失值为 `null`，不以零代替。脚本报错时核查失败原因，不得绕过质量检查重新拼出评分。

`missing` 和 `degraded` 的条目包含 `domain`，有行级统计时还有 `missing_rows`、`total_rows`。域名列表看 `missing_domains`、`degraded_domains`，字段路径看 `degraded_fields`，覆盖数量看 `row_counts`。保留来源与核验时间。

- `checked_at` 回答"何时检查"，`data_time` 回答"数据有多新"：**两者不可互相替代**。缓存命中路径不经过 DataFetcherManager，`sources`/`winners` 会为空，此时只有 `data_time` + `staleness_seconds` 能说明数据是否过期；`stale=true` 时 `status` 已降为 `degraded`、`conclusions_allowed=false`，但字段值**保留**（陈旧 ≠ 缺失，用 `null` 覆盖会制造新的假数据）。
- `sources` 只回答"走过哪些源"，`sources_detail` 才回答"每个源为什么被跳过"（429 / empty / 接口改版）。判断降级原因时读后者；`sources_detail` 仅在信封自己读降级链时存在，调用方用 `events=` 预采时只有源名。

### Step 4: 专家讨论（debate 模式）

**三种子模式**：

| 模式           | 参数          | 参与专家            | 决策机制               |
| -------------- | ------------- | ------------------- | ---------------------- |
| 全模式（默认） | `debate`      | 8人（长线5+短线3）  | 跨组加权，市场环境调权 |
| 长线模式       | `debate 长线` | 长线5人             | 组内投票 ≥4/5 阈值    |
| 短线模式       | `debate 短线` | 短线3人             | 组内投票 ≥2/3 阈值（双组冲突时短线用均分区间驱动）|

> 长线5：林奇（成长）/ 索罗斯（趋势）/ 价值机构锚（merged 价值双锚+机构派）/ 行业专家 / 风控官；短线3：题材龙头（merged 徐翔+赵老哥）/ 情绪技术（merged 养家+新一）/ 动量派。8 份 legacy 档案（巴菲特/段永平/徐翔/赵老哥/养家/作手新一/value_anchor/institution）保留为研究档案，不参与新框架投票。完整决策引擎见 `experts/decide.md`。

**执行与核验**：

源码与 npm 包均提供圆桌工具。若当前环境缺少 `scripts/dev/experts_cli.py`，说明无法运行量化圆桌；可以用已核实的证据比较不同视角，但须标注为定性分析，不编造分数、票数或校准结果。

- 自然语言请求、试跑和复核默认运行 `python3 scripts/dev/experts_cli.py <代码> --debate --no-record -j`。仅长线加 `--long`，仅短线加 `--short`，全组不加。正式 `/stock <代码> debate` 或用户明确要求记录预测时，数据允许且未要求试算才移除 `--no-record`。同一次预测只记一次，以 `_pred_id` 确认是否成功。
- `--debate` 已取行情、财务、技术与市场环境，执行量化评分、校准和投票。逐项检查 JSON 数组中每个标的的 `error` 和 `data_quality`，不能只看退出码。`failed` 时报告失败和弃权，`partial` 时列出受影响的数据域，不能将数据缺失当作投票依据。保留引擎的环境权重，不凭单一指数二次定性。需要板块相对强度时补充 Step 0 的完整锚定。
- 按 `experts/decide.md` 解读有效票，缺少支撑数据时列出弃权和原因，不把弃权计为中性。引擎返回的历史教训见 `_lessons`；独立评估前用 `python3 scripts/calibration.py lessons --limit 2` 核对近期盲区。说明哪些适用于当前证据。若独立评估与量化分相差超过 15 分，列出依据，保留原始分和实际投票。

**发言规则**（强制约束每位专家 `reason` 字段）：

- **数据基础性**：`reason` 必须引用触发评分矩阵分支的具体数据值（如"PE 35倍处行业85%分位→估值分25"），禁止纯定性结论。
- **禁用表述**：不得使用"反向加分""反向指标"等表述。低分仅代表"不符合本专家体系"，不构成对价格走势的反向预测。
- **三元组展示**：展示维度拆分（breakdown）时，必须输出 `原始分 × 权重 = 贡献值` 三元组。**可直接取用**：`python3 scripts/dev/experts_cli.py <code> --reasoning`（可加 `--long`/`--short`）输出每位专家的维度拆分明细表与总分，无需自行拼装。
- **模型边界**：承认对强周期资产盈利能力评估的结构性局限；周期股因框架限制得低分时应说明"不符合本体系投资标准"，而非推断价格将下跌。

> 渲染层兜底：`experts/formatter.py` 检测 reason 缺数据引用或含禁用表述时追加 `⚠理由缺数据引用` / `⚠含禁用表述` 标记。

单组不做跨组加权。上述人数阈值指全员有效时的情况，出现弃权时以引擎按实际有效人数计算的结果为准。

### Step 5: 技术分析（technical 模式）

技术指标与参数见 [技术分析](../stock-technical/SKILL.md)。复用 Step 0 的轻量市场锚定；完整指标用 `python3 scripts/technical.py sh600989 --classify -j`，只要摘要时可用 `--quick`。说明市场环境如何影响信号的可靠性，避免把形态当成确定预测。

## Guardrails

- 明确声明这不是投资保证，给出风险触发条件而不是绝对化预测。
- 说明失败的数据源和影响，遵循数据完整性字段的结论限制。
- 不要虚构实时价格、最新公告、研报评级或成交数据。
- **专家 `reason` 字段约束**：核心理由必须基于实际数据值，不得编造"反向加分""反向指标"等无数据支撑的论述。`experts/formatter.py` 渲染层检测并标记违规。
- **筹码（成本分布）是模型推算值**：三角分布+换手衰减的口径推算，非交易所观测数据，不同软件参数不同；引用时须标"推算"，且**不得作为独立买卖依据**，只作技术面的抛压/支撑判断补充。`meta.adjust=qfq` 或 `degraded` 非空时须在报告中标注口径降级。

### 日内T策略过滤器

用户询问日内T、T+0、做T等短线操作时，先读取 `../_shared/references/day-trading.md`，按"禁止/谨慎/推荐做T条件"过滤后再给操作建议（下跌趋势不做T，超卖信号需二次确认）。