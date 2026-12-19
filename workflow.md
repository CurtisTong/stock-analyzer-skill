# Skill 工作流编排

12 个 skill 均沿用当前会话模型。按用户目标选入口，命令或明确的自然语言都能指定分析模式。圆桌试算默认不写预测，正式记录按 `stock` 技能处理。只问一个指标时直接回答；明确要求完整研判、专家讨论或回测时直接进入对应模式，无需先跑快评。

复用同一标的、时点、周期和口径的可信结果。可并行查询独立证据；存在依赖时先取得上游结果。按 [数据护栏](skills/_shared/references/guardrails.md) 传递来源、时点和降级信息，最后合成一份回答。分析请求不授权记账、发布或修改配置。自然语言记账先展示账户和参数，买卖、止损及清仓须二次确认。

## 入口选择

| 用户意图         | 首选 skill           | 按需联动                                                                   |
| ---------------- | -------------------- | -------------------------------------------------------------------------- |
| 今天市场怎么看   | `market`             | 强弱板块明确后转 `sector` 或 `screener`                                    |
| 想找股票/候选池  | `screener`           | 按市场环境判断策略，必要时用 `stock-technical` 检验触发条件                          |
| 看某个板块       | `sector`             | 需要挑标的时转 `screener`，需要个股深挖时转 `stock`                        |
| 看某只股票       | `stock`              | 技术买卖点转 `stock-technical`（等价别名 `/stock <代码> technical`），财务建模转 `research financial`            |
| 只看图形和买卖点 | `stock-technical`    | 不判断估值；如需基本面回到 `stock` 或 `research financial`                 |
| 核对新财报/单季变化 | `research earnings` | 先看 `finance.py --changes` 的可比口径；需要建模时转 `research financial` |
| 看持仓风险       | `portfolio`          | 健康检查先报告实际风险；需要替代候选时再联动 `screener`  |
| 做财务模型       | `research financial` | 输出假设和敏感性后回到 `stock` 做投资结论                                  |
| 做尽调/研究报告  | `research report`    | 汇总 `market`/`sector`/`stock`/`research financial`/`stock-technical` 证据 |
| 初始化股票池     | `screener init`      | 首次使用需要初始化候选池，零配置可用                                       |
| 历史回测验证     | `backtest`           | 验证选股策略的有效性                                                       |
| 查看帮助         | `stock-help`         | 显示所有可用 skills 和使用说明                                             |
| 学概念/查方法    | `learn`              | 只讲解概念与学习路径，不执行实时分析                                       |

## 每日体检与复盘

1. 组合日报用 `/portfolio daily`，模拟盘加 `--virtual`。只查风险用 `/portfolio health`。先核对账户、行情覆盖、权益回撤和行业集中度。没有持仓时直接用 `/market quick`，无需创建账户。
2. 将异常持仓与同期指数、行业成分比较。若涨跌停数据缺失，保留可核实的量价事实，降低市场状态判断的置信度。
3. 需要拆解盈亏来源或评估冲击时，复用日报结果，也可用 `/portfolio attribution` 按当前权重回看区间贡献，或用 `/portfolio stress` 估算指数、行业与相关性冲击。缺行业基准时只做贡献分解。
4. 只对可能改变研究假设的异常展开 `/stock`、`/stock-technical` 或 `/research`。区分公司经营变化、行业共同波动和短期价格信号。给出最强反例、失效条件和下次核对项。
5. 需要检验筛选假设时联动 `/screener` 与 `/backtest`，分别说明跨股票池和时间样本外证据。按标的复盘用 `/stock <代码> history`，分期限核对专家命中率用 `/portfolio profile`。持仓写入、正式预测记录及保存验证历史需要单独明确意图。

复核投资假设时，用 `/stock <代码> thesis --status due` 查看原判断和失效条件，再用 `/research earnings <代码>` 对照可比单季变化。查看已实现盈亏用 `/portfolio ledger`。分别说明证据和交易结果，只有用户明确指定的复核结论才可以追加到本地日志。检验需要定期调参的策略时，用 `/backtest --walk-forward --train-weights`，列明每次权重冻结的时间和未通过的窗口。

### 按研究问题补充证据

- 判断估值位置时，用 `/stock <代码> valuation --as-of <日期>`，同时列出观察日、可用年限和样本数。用 `/stock calibration` 核对相同市场环境和期限的专家记录，圆桌加 `--adaptive` 只做试算。
- 核对账户收益时，用 `/portfolio nav --input <台账>` 分开报告净入金、损益和时间加权收益。判断当前风险集中在哪些持仓时，用 `/portfolio daily --with-risk-budget`，并列市值占比与风险贡献。需要核对自定上限时单独用 `/portfolio risk-budget`。
- 复现历史选股时，将 `--universe-history <文件>` 传给 `/backtest`。对照训练窗与测试窗的成分覆盖，披露缺价、未平仓和无法核实的退市结算。

## 常见组合示例

下列顺序表示证据的依赖关系。已有候选、财报或市场快照时从相应环节开始，核对时效后复用。用户明确要求比较或追溯时，展开决定差异的证据与反例。

### 1. 自上而下选股

`market` → `sector` → `screener` → `stock` → `stock-technical` → `portfolio`

- `market` 给出市场状态：进攻、均衡、防守。
- `sector` 找强弱板块和主题位置。
- `screener` 生成候选池和剔除原因。
- `stock` 对候选股做五层分析。
- `stock-technical` 给买入触发、失效位、支撑阻力。
- `portfolio` 决定是否纳入持仓、替换谁、仓位多少。

### 2. 自下而上验证

`stock` → `research financial` → `sector` → `stock-technical` → `portfolio`

- 适合用户已经给定个股。
- 先判断公司质量和估值，再看板块是否配合，最后确认技术触发。

### 3. 持仓再平衡

`portfolio` → `market` → `stock-technical` → `screener` → `stock`

- 先找组合风险，再确认市场风格。
- 对弱势持仓跑 `stock-technical` 判破位。
- 用 `screener` 找替代候选，再用 `stock` 精筛。

### 4. 深度研究报告

`research report` 作为总控，按需调用：

- `market`：宏观市场和风格。
- `sector`：行业景气和竞争格局。
- `research financial`：财务质量、预测、场景。
- `stock`：投资结论和风险收益比。
- `stock-technical`：交易窗口和失效条件。

## 交接字段

每个 skill 输出给下游时，保留以下字段；完整类型与必填项见
[`skills/_shared/contracts/handoff.schema.json`](skills/_shared/contracts/handoff.schema.json)，
字段与真实脚本输出的映射见 [`skills/_shared/contracts/README.md`](skills/_shared/contracts/README.md)。
交接摘要是派生视图，不得把推导字段伪造成脚本原始字段。

| 字段                 | 含义 / 取值来源                                                |
| -------------------- | -------------------------------------------------------------- |
| `producer`           | 产出该摘要的 skill 或脚本名                                    |
| `as_of`              | 数据或结论时点                                                 |
| `data_quality`       | 保留上游 `status`、缺失项、`degraded_fields`、`conclusions_allowed`；缺少标记时另核实证据 |
| `market_regime`      | `market_anchor.regime` 枚举：bull/bear/sideways/panic/euphoria/defensive/unknown；另附 `market_regime_label_zh` 与 `market_regime_confidence` |
| `sector_view`        | 交易视角：强势/弱势/轮动启动/主升/退潮（与 `sector.schema.json` 的配置评级 `view` 分开标注） |
| `strategy`           | balanced/quality_value/growth_momentum/defensive/turning_point/ma_volume_momentum |
| `candidates`         | 候选代码、名称、入选理由、剔除原因，以及“观察/可跟踪/暂不参与”分层 |
| `fundamental_rating` | 基本面质量和估值评级（按 `five-layer.md` 从实际字段推导）      |
| `technical_trigger`  | 买入触发、支撑、阻力、失效条件                                 |
| `position_plan`      | 试探仓/标准仓/重仓/回避，以及仓位上限                          |
| `confidence`         | 高/中/低，说明数据缺口                                         |
| `investment_horizon` | short（<1月）/medium（1-6月）/long（>6月），决定专家权重       |
| `catalyst`           | 预期催化剂（财报/政策/事件），决定论点时效性                   |
| `thesis_breaker`     | 论点破灭条件，决定何时退出                                     |
| `validation`         | 回测/验证状态、夏普、最大回撤与样本内外标识；未验证写 `not_run` |
| `evidence_refs`      | 实际执行过的工具/脚本、时点与可复核引用                        |
| `next_skills`        | 建议的下一步 skill                                             |

## 决策门槛

| 门槛         | 量化标准                                   | 动作                             | 触发 skill                 |
| ------------ | ------------------------------------------ | -------------------------------- | -------------------------- |
| 市场不配合   | 沪深300 < MA20 且成交额 < 8000 亿          | 候选股降级为观察，不开新仓       | `screener` / `stock`       |
| 板块退潮     | 板块 ETF 跌破 MA10 且资金连续 3 日净流出   | 该板块仓位上限降为 5%            | `sector` / `portfolio`     |
| 基本面差     | ROE < 10% 或 EPS < 0                       | 仅允许短线观察，不进入中长期池   | `stock` / `screener`       |
| 技术未触发   | 未达到买入触发条件                         | 高分候选只进跟踪清单             | `stock`（technical 模式）  |
| 组合已拥挤   | 持仓数 ≥ 10 或单行业占比 > 30%             | 新增标的必须说明替换对象         | `portfolio`                |
| 回测验证     | `backtest` 输出夏普 < 0.5 或回撤 > 30%     | 不建议实盘使用                   | `backtest`（决策前先验证） |
| 专家分歧大   | debate 输出信心指数 < 40 或长短线组强烈分歧   | 仅观望，不开仓                   | `stock debate`             |
| 校准偏差     | 校准因子绝对值 > 0.3（专家历史准确率偏低） | 信心指数自动降权 ±10 分          | `experts`（校准报告为脚本命令，非 skill） |
| 美股剧烈波动 | VIX > 25 或标普 -2% 以上                   | A 股开盘前先 `/market full` 判断 | `market`                   |

> 表中"触发 skill"列指**应当主动核对或先行调用哪个 skill**：例如 `stock` 出投资结论前必须确认"市场不配合 / 基本面差 / 技术未触发"三条；`portfolio` 调仓时必须确认"组合已拥挤"和"板块退潮"；`stock debate` 决策前先看"专家分歧大"和"校准偏差"两栏判断是否值得信。数值门槛是研究纪律提示，实际以脚本输出的 `regime`、`data_quality`、`conclusions_allowed` 与 `scripts/config/` 为准；两者冲突时先报告数据口径，不静默择一。

---

## 12 Skills 速查表

| Skill     | 命令                                               | 功能                                  |
| --------- | -------------------------------------------------- | ------------------------------------- |
| stock              | /stock <代码> [quick\|full\|debate\|technical\|history\|thesis\|valuation\|calibration] | 五层分析 + 专家圆桌 + 研究复核 |
| market             | /market [full\|quick\|intraday]                        | 大盘复盘，指数+板块+风格+资金         |
| sector             | /sector <板块> [overview\|compare\|stock]              | 板块分析，标的对比+多空博弈           |
| portfolio          | /portfolio [health\|daily\|ledger\|nav\|risk-budget\|attribution\|stress\|profile\|rebalance] | 持仓体检、日报、归因、压力测试、专家画像与调仓 |
| screener           | /screener [--sector 板块] [--strategy 策略] [init]     | 多因子选股系统 + 股票池初始化         |
| research           | /research [earnings\|financial\|report]               | 财报变化、财务建模 / 市场研究 / 尽调  |
| backtest           | /backtest --strategy 策略 --days 天数                  | 策略回测验证                          |
| stock-help         | /stock-help                                            | 显示所有可用 skills 和使用说明        |
| stock-technical    | /stock-technical <代码> [指标\|战法\|缠论]     | 纯技术面分析（`/stock <代码> technical` 等价） |
| portfolio-web      | /portfolio-web                                         | Web 录入服务（从 portfolio 拆出）     |
| portfolio-natural  | /portfolio-natural <自然语言>                          | 自然语言 → 命令映射                   |
| learn              | /learn [basics\|valuation\|technical\|strategy\|risk]  | 系统化投资学习路径                     |
