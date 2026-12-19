# API 参考

脚本命令行参数和数据源快速查阅。

## 脚本命令行参数

### init_pool.py - 初始化股票池

```bash
python3 scripts/init_pool.py [--force] [--top N] [--default]
```

参数：

- `--force` / `-f`：强制重新初始化（忽略已有数据）
- `--top` / `-n <N>`：每板块取 Top N（默认 20）
- `--default` / `-d`：使用预置默认数据（不访问 API，离线可用）

示例：

```bash
python3 scripts/init_pool.py                    # 检测并初始化
python3 scripts/init_pool.py --force            # 强制重新初始化
python3 scripts/init_pool.py --top 30           # 每板块取 Top 30
python3 scripts/init_pool.py --default          # 离线模式
```

特性：

- 零配置可用：内置预置默认股票池数据，无需 token
- 自动 fallback：API 失败时自动使用预置数据
- 无 token 时自动尝试免费访问 API

### refresh_pool.py - 刷新股票池

```bash
python3 scripts/refresh_pool.py [--sector 板块] [--top N] [--sort 排序] [--dry-run] [--diff] [--default] [--refresh-factors]
```

参数：

- `--sector` / `-s <板块>`：只刷新指定板块
- `--top` / `-n <N>`：每板块取 Top N（默认 20）
- `--sort <排序>`：amount/cap/pe/turnover（默认 amount）
- `--dry-run`：只打印不写入
- `--diff`：对比当前池显示变更
- `--default`：使用预置默认数据初始化（不访问 API）

示例：

```bash
python3 scripts/refresh_pool.py                 # 刷新全部板块
python3 scripts/refresh_pool.py --sector 机器人  # 只刷新指定板块
python3 scripts/refresh_pool.py --diff          # 显示变更
python3 scripts/refresh_pool.py --default       # 离线模式
python3 scripts/refresh_pool.py --refresh-factors  # 预热分红/筹码缓存（供 screener 只读因子使用）
```

### quote.py - 实时行情查询

```bash
python3 scripts/quote.py <code|@文件> [-j]
```

参数：

- `<code|@文件>`：股票代码（支持逗号分隔批量），或 `@文件路径` 从文件读取代码列表
- `-j`：JSON 格式输出

示例：

```bash
python3 scripts/quote.py sh600989
python3 scripts/quote.py sh600989,sz000807,sh518880    # 批量查询
python3 scripts/quote.py @data/watchlist.txt             # 从文件读取
python3 scripts/quote.py sh600989 -j                    # JSON 输出
```

批量核对时加 `-j --json-envelope`。`data_quality.requested_codes` 按首次请求顺序去重。`missing_codes` 表示无有效价格，`degraded_codes` 表示有价但存在降级或时效问题。`winners_by_code`、`sources_detail_by_code` 记录本次报价的实际来源与失败原因。`cache_hit_by_code`、`unknown_chain_codes` 在有缓存证据时提供。旧缓存缺少降级链时，不能当成直接取数成功。

### finance.py - 财务数据查询

```bash
python3 scripts/finance.py SH600989 --periods 4
python3 scripts/finance.py -c SH600989,SZ000807 -j --json-envelope
python3 scripts/finance.py 600519 --periods 8 -j --no-cache
```

- 默认取最近 4 期。`--periods` 需要正整数。代码按交易所前缀归一化后去重。
- `-j` 保留以证券代码为键的财报列表。`-j --json-envelope` 额外提供 `records`、`finance_meta`、`data_quality` 与免责声明。`--no-cache` 跳过财务磁盘缓存。
- `finance_meta` 逐股记录来源、抓取时间、缓存命中、报告日期、实际行数、独立报告期数和 `reasons`。重复、乱序、未来或已过期的报告期会限制结论。金额字段沿用亿元口径，未披露与无效数值输出 `null`。
- 部分缺失时保留其他股票的记录，按 `missing_codes`、`degraded_codes` 核对缺口。全部无数据时退出码为 1，JSON 中包含 `error` 与 `error_code`。

#### `--changes` 对比财报

`python3 scripts/finance.py sh600519 --changes -j` 默认请求 8 期，支持 `-c` 批量和 `--periods`。JSON 自动包含质量明细。`report_date` 是报告期末，`disclosure_date` 是数据源提供的披露日。缺少披露日时留空，不把公告日期当作报告期。

`changes[代码].periods` 标识当前季度、上季度、上年同期和上季度的上年同期。`quarters` 记录单季金额、取值方法和差分基期。`comparisons` 中的 `qoq`、`yoy`、`previous_yoy`、`cumulative_yoy` 分别对应单季环比、单季同比、上季单季同比、累计同比。金额差 `delta` 沿用原单位，`change_pct` 表示百分比变化，`change_pp` 表示百分点差。非正基数或利润跨零时不计算增长率。

`flags` 仅标记盈亏跨零或连续两季同比差额变号。`caveats` 提示季节性、现金流和扣非反例。批量中存在缺失或降级时，整批保留可比事实和原因，暂停变化标记。

### monitor.py - 诊断指定标的的数据源

```bash
python3 scripts/monitor.py --sources -j
python3 scripts/monitor.py --probe --code 600519 -j
python3 scripts/monitor.py --probe --code 600519 --domain kline --strict -j
```

默认检查、`--sources` 和 `--cache` 不发起行情请求，也不主动清理缓存。`--cache` 的 `expired_files` 统计修改时间超过 6 小时的文件，各数据域实际读取时仍使用自己的缓存时限。显式 `--cleanup` 才清理过期和超限文件。

`--probe` 绕过本地行情缓存。默认检查 `sh600519` 的报价、5 根前复权日线、4 期财报。可用 `--domain quote|kline|finance` 限定一个数据域。`domains` 逐域返回 `status`、来源、行数、耗时和原因。`ok` 代表样本通过校验，`degraded` 代表有数据但质量受限，`failed` 代表缺失或无法使用。`summary.failed` 包含所有未通过的域，另见 `degraded_domains` 和 `unavailable_domains`。默认返回诊断结果，加 `--strict` 后任何域未通过均退出 1。单个标的的诊断结果不能代表全市场可用性。

### kline.py - K 线数据查询

```bash
python3 scripts/kline.py <code> [scale] [datalen] [-j]
```

参数：

- `<code>`：股票代码（sh600989 / sz000807）
- `[scale]`：周期，默认 240（5/15/30/240 分钟）
- `[datalen]`：数据条数，默认 30（10/15/30/48）
- `-j`：JSON 格式输出

示例：

```bash
python3 scripts/kline.py sh600989 240 30
python3 scripts/kline.py sh600989 5 48                  # 5分钟K线
python3 scripts/kline.py sh600989 240 30 -j             # JSON 输出
```

### screener.py - 多因子选股

```bash
python3 scripts/screener.py [options]
```

选项：

- `--strategy <策略>`：balanced/quality_value/growth_momentum/defensive/turning_point/ma_volume_momentum（默认 balanced）
- `--sector <板块>`：板块名称，支持模糊匹配
- `--top <N>`：返回前 N 个候选（默认 10）
- `--codes <代码>`：自定义股票池（逗号分隔），优先于 --sector
- `--full-market`：全市场模式（从 `data/all_stocks.json` 加载）
- `--min-amount <万>`：最低成交额，单位万元（默认 5000）
- `--min-cap <亿>`：最低总市值，单位亿元（默认 40）
- `--exclude-loss`：剔除 EPS<=0 标的
- `--sector 券商`：内置 44 只券商/券商概念池（`scripts/data/broker_stocks.json`）
- `--industry-neutral`：行业中性化（行业内截面分位归一化，小行业回退全样本）
- `--no-normalize`：禁用因子截面归一化（保留原始评分）
- `--deadline <秒>`：整体任务超时（默认 1800s；环境变量 `STOCK_SCREENER_DEADLINE` 可覆盖；超时为 watchdog `os._exit(2)` 真终止，stdout 无部分结果）
- `-q` / `--quiet`：静默模式，禁用进度条
- `--json` / `-j`：JSON 格式输出（由 `scripts/common/cli_base.py::create_parser` 全局提供）
- `--json-envelope`：JSON 输出加 `{data_quality, rows}` 信封；默认裸数组（向后兼容）

示例：

```bash
python3 scripts/screener.py --strategy balanced --top 10
python3 scripts/screener.py --sector 资源 --strategy quality_value --top 5
python3 scripts/screener.py --codes sh600989,sz000807,300476 --strategy growth_momentum
python3 scripts/screener.py --strategy defensive --exclude-loss --json
```

### technical.py - 技术分析

```bash
python3 scripts/technical.py <code> [--quick] [--classify] [--no-chan] [--scale N] [--datalen N] [--market-index CODE] [--json]
```

参数：

- `<code>`：证券代码（如 sh600989）
- `--quick` / `-q`：快速摘要模式（趋势、量价、支撑阻力）
- `--classify`：启用个股分类+缠论+本土战法+市场环境自适应
- `--no-chan`：跳过缠论分析（仅与 --classify 配合）
- `--scale` / `-s <N>`：K线周期（240=日K, 60=60分钟, 30=30分钟, 15=15分钟, 5=5分钟，默认 240）
- `--datalen <N>`：K线数量（默认 250）
- `--market-index <CODE>`：市场环境参考指数（如 sh000001）
- `--chip`：附加成本分布（筹码）：获利盘/套牢盘、主密集区、上方抛压（需额外取不复权 K 线）
- `--json` / `-j`：JSON 格式输出

示例：

```bash
python3 scripts/technical.py sh600989                    # 完整分析
python3 scripts/technical.py sh600989 --quick            # 快速模式
python3 scripts/technical.py sh600989 --classify         # 分类+缠论+战法
python3 scripts/technical.py sh600989 --classify --no-chan  # 跳过缠论
python3 scripts/technical.py sh600989 --scale 60         # 60分钟K线
```

### announcements.py - 公告/研报查询

```bash
python3 scripts/announcements.py <code> [reports] [-j]
```

参数：

- `<code>`：股票代码（如 600989，不需要 sh/sz 前缀）
- `[reports]`：传入 `reports` 时查研报，默认查公告
- `-j`：JSON 格式输出

示例：

```bash
python3 scripts/announcements.py 600989                  # 查公告
python3 scripts/announcements.py 600989 reports          # 查研报
python3 scripts/announcements.py 600989 -j              # JSON 输出
```

> 本脚本只接受纯数字代码（无 sh/sz 前缀）；带前缀会查不到数据。

### chip.py - 资金面（筹码）分析（v1.3.1 新增）

```bash
python3 scripts/chip.py <code> [选项]
```

选项：

- `<code>`：股票代码（如 sh600989）
- `--margin`：仅显示融资融券数据
- `--holders`：仅显示股东户数
- `--top-holders`：仅显示十大流通股东
- `--all`：显示全部（默认）
- `-j, --json`：JSON 格式输出
- `--days N`：融资融券天数（默认 20）

示例：

```bash
python3 scripts/chip.py sh600989               # 全部资金面数据
python3 scripts/chip.py sh600989 --margin -j   # 融资融券 JSON
python3 scripts/chip.py sh600989 --holders     # 股东户数
python3 scripts/chip.py sh600989 --top-holders # 十大流通股东
```

### stock.py - 五层分析业务层入口（v1.3.2 新增）

```bash
python3 scripts/stock.py <code> [选项]
```

业务层入口：`scripts/business/stock_analysis.py::StockAnalysisService.analyze`，本脚本只负责参数解析、调用业务层、渲染结果。

选项：

- `<code>`：股票代码（带 sh/sz/bj 前缀，如 sh600989）
- `-j, --json`：JSON 格式输出
- `--no-finance`：跳过财务拉取（加速模式）
- `--no-technical`：跳过技术分析
- `--no-chan`：跳过缠论分析
- `--with-backtest`：附加近 60 日回测胜率
- `--brief`：简要模式（一句话结论 + 关键数据 + 操作建议）
- `--finance-periods <N>`：财务数据期数（默认 8 季）

示例：

```bash
python3 scripts/stock.py sh600989           # 五层分析（基本面/估值/技术/板块/风险收益比）
python3 scripts/stock.py sh600989 -j        # JSON 输出
python3 scripts/stock.py sh600989 --no-finance  # 加速模式
```

> 与 `/stock <code>` skill 的关系：`stock.py` 是 CLI 直跑入口，`/stock` skill 走的是 Claude Code 工具调用 + 多步推理。如需结构化 JSON 接入工作流用 `stock.py`；如需 LLM 推理 + 五层讲解用 `/stock`。

### backtest.py - 滚动训练与测试

```bash
python3 scripts/backtest.py --walk-forward --train-weights --strategy balanced --train-days 120 --test-days 30 --n-windows 5 --top 3 -j
```

逐窗结果补充 `effective_universe_codes` / `effective_universe_size` / `min_window_universe_size`，供时间样本外证据核对实际入池规模与指纹（不能用请求代码数替代）。

`--train-weights` 仅与 `--walk-forward` 一起使用。`weight_selection` 给出训练目标、候选数、基准权重、交易成本和状态。`windows` 中的 `trial_scores`、`trial_errors`、`valid_trials`、`selected_trial`、`selected_weights` 和 `oos_total_return_pct` 可逐窗复核。无有效窗口时退出 1 并返回 `error_code=no_data`，收益与回撤为 `null`。部分失败时保留有效窗口并禁止方向结论。逐窗 `oos_returns`、测试日期与冻结权重是 `time_oos` 证据复算依据，连续验证与认证门槛见[策略验证](strategy-validation.md)。

### source_scores.py - 数据源评分（2026-11-29 新增）

五维（可靠/性能/可用/质量/合规）给各数据源打分，只读、不改变 failover 顺序。

```bash
python3 scripts/source_scores.py                            # 评分表
python3 scripts/source_scores.py --domain quote             # 只看某域
python3 scripts/source_scores.py --json                     # JSON（summary + scores）
python3 scripts/source_scores.py --details                  # 附 C/D 级扣分理由
python3 scripts/source_scores.py --min-grade C              # 只看 C 及以下
```

| 参数 | 说明 |
| --- | --- |
| `--domain` | 限某数据域（quote/kline/finance/flow/lhb/event/chip/...） |
| `--json` | 输出 `{domain, summary, scores}` |
| `--details` | 打印 C/D 级数据源的逐维扣分理由 |
| `--min-grade` | 过滤等级（A/B/C/D，显示该级及以下） |

> 无采样的源评级显示 `·`：可靠性/性能按中性 70 分计入，可用/质量/合规仍按真实状态计算。

## 数据源 API

### 腾讯实时行情字段映射

字段按 `~` 分隔，从 1 开始：

| 字段位 | 含义       | 示例        |
| ------ | ---------- | ----------- |
| 1      | 市场代码   | 1=沪, 51=深 |
| 2      | 名称       | 宝丰能源    |
| 3      | 代码       | 600989      |
| 4      | 当前价     | 24.59       |
| 5      | 昨收       | 24.92       |
| 33     | 涨跌幅%    | -0.49       |
| 37     | 成交量(手) | 547985      |
| 38     | 成交额(万) | 134521      |
| 39     | 换手率%    | 0.75        |
| 40     | PE(动)     | 14.34       |

### 东财财务数据字段映射

| 字段               | 含义            | 示例值 |
| ------------------ | --------------- | ------ |
| EPSJB              | 每股收益        | 0.5    |
| ROEJQ              | ROE(加权)       | 7.28   |
| TOTALOPERATEREVETZ | 营收同比增长%   | 22.9   |
| PARENTNETPROFITTZ  | 净利润同比增长% | 50.2   |
| XSMLL              | 毛利率%         | 37.4   |
| XSJLL              | 净利率%         | 27.7   |
| ZCFZL              | 资产负债率%     | 44.9   |
| BPS                | 每股净资产      | 7.11   |
| MGJYXJJE           | 每股经营现金流  | 0.76   |

### 东财资金面数据字段（v1.3.1 新增）

| 字段                       | 含义                | 数据源端点                |
| -------------------------- | ------------------- | ------------------------- |
| `rzrqye` / `rqye`          | 融资余额 / 融券余额 | datacenter-web.eastmoney.com |
| `rzye` 变化额              | 融资余额日变化       | datacenter-web.eastmoney.com |
| `gdhs` / `gdhs_bd`         | 股东户数 / 变化比例  | datacenter-web.eastmoney.com |
| `sdgd`（Top10 流通股东）   | 持股比例、变动方向    | f10.eastmoney.com         |

注意：

- `WEIGHTAVG_ROE`、`GROSSPROFITINRATIO`、`NETPROFITRATIO` 返回 None，不要用
- 正确字段是 `ROEJQ`、`XSMLL`、`XSJLL`

### 新浪 K 线参数

| 参数    | 含义       | 取值                |
| ------- | ---------- | ------------------- |
| symbol  | 股票代码   | sh600989 / sz000807 |
| scale   | 周期(分钟) | 5/15/30/240         |
| ma      | 均线       | no=不显示           |
| datalen | 数据条数   | 10/15/30/48         |

## 输出格式说明

### 文本格式

默认人类可读格式，适合直接阅读。

### JSON 格式

使用 `-j` / `--json` 参数获取 JSON 格式输出，适合程序处理。该开关由 `scripts/common/cli_base.py::create_parser` 全局提供，多数顶层 CLI 脚本均支持。

**OOS 验证字段契约**（`screener.py::_emit_json_with_validation` 与 `backtest/cli.py::_attach_validation` 透传）：凡涉及策略筛选/回测的 JSON，每行或顶层可带以下字段，程序化消费时必须判读而非只看总收益：

| 字段 | 含义 |
| :--- | :--- |
| `_validation_status` | 当前多股票回测保持 `in_sample`。`get_validation()` 的 `cross_pool_verified` 单独表示跨池检验结果，不能替代时间样本外证据 |
| `_validation_note` | 状态说明（样本数、达标情况等） |
| `win_rate_pct` / `n_stocks` | 胜率与真实入池股票数（修复后取引擎回传的有效样本数，非请求数） |

> 定位口径：策略外样本全部未达标时对外表述必须保留 `in_sample` 事实（见 `docs/positioning.md` §六依据），不得把样本内胜率当作收益承诺。

### 历史成分回测

`python3 scripts/backtest.py --universe-history .local-research/universe.json --strategy balanced -j` 读取 UTF-8 JSON。根对象只含 `snapshots` 或 `changes` 数组。每条记录必填 `effective_date` 与 `known_date`，格式均为 `YYYY-MM-DD`。快照另填完整 `codes` 数组，变更另填 `code` 和 `action`（`add` 或 `remove`）。[策略验证说明](strategy-validation.md#按历史成分回测)列出样例与边界。

不要合用 `--codes`、`--all`、`--optimize`、`--scenarios`、`--validate` 或 `--no-validate`。基础模式返回 `survivorship_bias_disclosure.universe_history`。滚动模式可加 `--walk-forward --train-weights`，用 `--train-days`、`--test-days`、`--n-windows` 设窗，不接受 `--benchmark`、`--days` 或 `--rounds`。每窗分别报告训练期与测试期的成员覆盖和行情缺口。

## 个股研究复盘

### 历史估值分位

`python3 scripts/stock.py sh600519 --valuation-history --as-of 2026-12-11 --history-file .local-research/valuation.csv -j` 读取 UTF-8 CSV 或 JSON 对象数组。每行提供 `date`、可选的 `code` 和至少一项日估值。`pe_ttm`、`pb` 用正倍数，`dividend_yield` 用滚动十二个月百分数，2.5 表示 2.5%。省略文件时需要 Tushare SDK、`TUSHARE_TOKEN` 和 `daily_basic` 权限。

核对 `source`、`observation_date`、`diagnostics` 和 `metrics.<指标>.windows.<3y|5y|10y>`。同一观察日不跨日补值。窗口左开右闭，分位按低于当前值的样本数加一半同值样本数计算。N 年窗口至少需要 120 × N 个样本，首样本距左界至多 31 天，相邻样本间隔至多 93 天，观察日距截止日至多 7 天。缺口超限时 `percentile=null`，查 `reason` 与 `sample_count`。无可用数据退出 1，输入错误退出 2。

### 专家动态校准

`python3 scripts/calibration.py adaptive --market-state 震荡 --horizon medium --window-days 90 -j` 按预测时环境、投资期限与验证自然日数查询。`items` 逐专家提供 `events`、`correct`、`hit_rate_pct`、`weight` 和 `last_settled_on`，`excluded` 汇总排除原因。`--as-of` 回看时只纳入截至该日已实际结算的记录。少于 10 条时命中率为空、权重为 1。达到门槛后按 `1 + (2 × 命中数 − 样本数) / (样本数 + 20)` 计算，限制在 0.75 至 1.25。

`python3 scripts/dev/experts_cli.py sh600519 --debate --adaptive --horizon medium --no-record -j` 只试算组内权重，结果见 `_adaptive_calibration.weights`。缺少实际结算日的旧记录只供当日预览。未取得可信环境或没有匹配样本时保留中性权重。试算不记录预测，不改变票数或否决规则。

### 查看历史预测和决策

`python3 scripts/calibration.py history --stock sh600519 -j` 返回 `stock`、`predictions` 和 `decisions`。按日期或追加顺序从新到旧展示。`--limit` 分别限制两个列表，`--due-only` 保留已到复核日的记录、其关联预测以及有到期未结算专家的预测。只查询本地文件，不自动取价或写入。

`window_results` 按计划到期日分组，保留实际收益率（百分数）、实际方向、总体命中和各专家当时的评分、方向、命中。`pending_experts` 包含尚未结算者，`due_experts` 是其中已到期者。核对每段表现时以窗口明细为准，旧记录的顶层收益只代表原有摘要，`actual_window_end` 缺失时不能推断对应期限。验证使用窗口内首末交易日收盘价，缺少端点时保留待验证状态。查询没有记录会返回空列表，文件损坏则报错。

仅在明确需要追加本地研究记录时使用下方示例。使用同一股票的正式预测 ID 可额外传 `--pred-id`。保存研究记录不会新建预测或改变持仓。

```bash
python3 scripts/calibration.py decision --stock sh600519 --reason '经营现金流改善' --invalidation '连续两个报告期经营现金流为负' --review-date 2027-04-30 -j
```

每次执行都会在 `data/decision_journal.jsonl` 追加新记录。文件使用 `0600` 权限及 `fcntl` 文件锁，适用于 macOS 和 Linux。计划复核日按本地日期计算，`due=true` 仅表示已到期。记录由本机保管，不随预测库同步。研究材料含有个人判断，不要在命令参数中写入账户凭据。

### 查看和复核投资假设

以下查询只读本地日志。省略 `--stock` 会核对全部标的。`--limit` 在筛选后生效。

```bash
python3 scripts/calibration.py hypotheses --status due -j
python3 scripts/calibration.py hypotheses --stock sh600519 --as-of 2026-12-15 -j
```

返回 `as_of`、`count`、`items`。每条记录保留原始 `review_date`，并列出 `reviews`、当前 `status`、`next_review_date` 和 `due`。按日回看只纳入当时已录入的证据，补记不会出现在更早的清单。`due` 只表示复核日期已到。

仅在明确要求写入并核对证据后，使用 `python3 scripts/calibration.py review --stock <代码> --decision-id <决策ID> --verdict <结论> --evidence <证据>`。`--reviewed-on` 默认为本地当天。每条决策每日最多复核一次，复核日不可倒序。`active` 和 `pending` 还须提供晚于复核日的 `--next-review-date`。`invalidated` 为终态，不接受下次日期。工具校验标的和决策关联，不联网核实证据，不改动持仓及预测库。

## 组合绩效与压力测试

`python3 scripts/portfolio_review.py` 提供七个只读子命令。账户分析默认使用实盘，`--virtual` 指定模拟盘。`profile` 单独读取专家校准记录。`nav` 只读显式指定的文件。

### 现金账户净值回放

`nav --input tests/fixtures/portfolio_nav.json --virtual -j` 使用[合成台账](../tests/fixtures/portfolio_nav.json)。私有文件建议放在 `.local-research/`。`account` 为 `real` 或 `virtual`，必须与命令一致。`price_basis` 固定为 `unadjusted`，避免现金股息重复计入。`opening` 填期初收盘日期、现金及逐证券数量和收盘价。`days` 按交易日递增，每日填 `date`、按实际顺序排列的 `events` 和收盘持仓对应的 `closes`。休市工作日可用 `non_trading_days` 声明。

每笔事件必填唯一 `id`、`type`、`fee`、`tax`，无费用时填 0。`deposit` 和 `withdraw` 填 `amount`，必须排在当日其他事件之前。`buy` 和 `sell` 填 `code`、`quantity`、`price`。`dividend` 填 `code` 和 `amount`，`expense` 只用费用和税额。缺价、重复编号、卖超或现金不足时拒绝整个区间。

`daily` 逐日列示权益、净入金、损益、收益率、净值与回撤。期初净值为 1，`当日净值 = 前日净值 × 当日收盘权益 /（前日权益 + 当日净入金）`。`summary` 返回 `final_equity`、`net_flow`、`pnl`、`final_nav`、`return_pct` 与 `max_drawdown_pct` 等。`data_quality.status=ok` 只表示输入完整。台账未经券商核验，顶层和 `data_quality` 内的 `conclusions_allowed` 均为 `false`，只供核账。

### 组合风险和日报

`risk-budget --days 120 --stock-limit 35 --sector-limit 60 --vol-limit 25 -j` 以当前持仓市值为权重，不计现金。`stocks` 和 `sectors` 分列 `weight_pct`、`risk_share_pct` 和 `vol_contribution_pp`。风险贡献为持仓权重乘以该证券与组合的收益协方差，再除以组合收益方差。负值表示抵消波动。`annual_vol_pct` 按 252 个交易日年化。

窗口可选 40 至 2520 个收益日。报价不全或共同收益不足 40 日时不分解。样本短于请求窗口、行业未分类或使用示例账户时暂停超限判断。默认不设限额，读取 `breaches` 前先核对 `conclusions_allowed` 和 `limits`。`daily --with-risk-budget` 复用报价和日线，按 `--risk-days` 返回 `risk_budget`。

`daily`、`attribution`、`risk-budget` 与 `stress` 支持 `--no-cache`，同时跳过报价和日线磁盘缓存。同一次日报仍复用已取得的数据。`health.watchlist_quote_quality` 单独列出自选股缺失和降级，相关价位暂停判断，持仓覆盖率只计算持仓。

`daily --days 20 --risk-days 120 --benchmark sh000300 -j` 返回 `account`、`health`、`attribution`、`stress` 和 `checks`。`quote_times` 给出报价抓取时间，`history` 逐证券记录来源、复权标记、根数、末日与失败原因。每个代码在本次复盘中仅获取一次日线，按各模块需要截取末尾窗口。以顶层 `data_quality` 和 `conclusions_allowed` 判断能否形成综合结论。示例账户、缺失必要数据或采用替代假设时只披露事实与待核项。

`ledger --virtual -j`（别名 `equity`）按卖出日和追加顺序读取模拟盘流水。`summary` 汇总纳入、排除、已实现盈亏、毛利和毛损。`by_stock` 和 `by_date` 按股票、日期分组，盈利贡献的分母是全部盈利成交的毛利。`trades` 与 `excluded` 可按 `record_no` 对照原始流水。仅纳入卖价来源为 `provided`、输入有效且盈亏可重算的成交。相同编号的矛盾记录会整组排除，无编号同日同量价记录保守去重。

`equity.points` 以期初权益为首点，按成交顺序累计已实现盈亏，提供采样点峰值和回撤。缺少期初基数时不生成曲线。显式传 `--include-current` 时，只有可核对的成交、有效期初权益和完整持仓估值同时具备，才追加当前浮盈亏点。流水未经券商核验，未还原完整费用、出入金和每日估值，`conclusions_allowed` 始终为 `false`。

`attribution --days 20 --benchmark sh000300 -j` 返回 `period_days/start/end`、`benchmark`（`code/return_pct/status`）、`portfolio`（`return_pct/value/covered_value/coverage_pct`）、逐持仓 `weight/return_pct/contribution_pct/status`、`excess_return_pct`、`missing` 与 `conclusions_allowed`。按当前市值权重回看前复权日线首末收盘价，未计历史交易和现金流。20 根日线对应 19 个收益间隔。短窗口、错期和无有效报价的持仓单列，成本仅可估计基数。覆盖率低于 80% 或存在无法估值的持仓时禁止方向结论。基准不可得时超额为 `null` 且禁止方向结论。`contribution_pct` 为对组合收益的百分点贡献，不是相对基准的选择效应。

`stress --days 120 -j` 返回 `base_value/covered_value/coverage_pct`、`scenarios[]` 与 `missing`。每个情景含 `loss_pct/loss_amount/status/drivers/assumptions/missing`，损失为正数表示占已覆盖市值的比例。内建情景为指数下跌、权重最大行业回调、相关系数升至 1 的单日冲击；`--market-shock/--sector/--sector-shock/--label` 追加自定义情景。每个收益日以相邻交易日期对匹配，120 个收益日需 121 根日线。基准无日收益时不测算指数冲击。有基准数据但共同收益日少于 40 个时，beta 按 1.0 假设并写入 `assumptions`，禁止方向结论。相关性样本不足、最大行业无法确认时，相应情景返回 `status=insufficient` 和空损失值。

`profile --min-samples 10 -j` 返回 `synthetic/min_samples/experts`。每位专家含 `overall`、`by_horizon`（short ≤30 天、mid 31–90 天、long >90 天）与 `by_direction`，结构为 `events/correct/hit_rate_pct/status`。只统计 `window_results` 中真实结算的窗口；样本低于门槛时 `hit_rate_pct=null`、`status=insufficient`。校准库为回测初始化时 `synthetic=true`，不能当真实预测表现。

历史 VaR 摘要（`PortfolioManager.risk_summary`）为单股 VaR 加权相加，未计相关性，输出 `note` 说明上限近似及缺失波动估算的标的。Brinson 库函数在缺真实行业收益或权重时拒绝输出效应数字，只提示改用真实归因命令。

## 错误码与常见问题

使用 `common.cli_base.handle_errors` 的命令遇到未处理的运行异常时，`-j` 模式输出包含 `error` 和 `error_code` 的 JSON 对象。超时、限频、通用计算失败和用户中断分别对应 `timeout`、`rate_limited`、`compute_failed`、`interrupted`。`--debug` 的堆栈仅写入标准错误。参数解析错误遵循 argparse 的退出码 2。

### 中文乱码

原因：GBK 编码未转换
解决：加 `iconv -f GBK -t UTF-8`

### 财务字段返回 None

原因：字段名错误
解决：用 ROEJQ 不用 WEIGHTAVG_ROE

### JSON 解析失败

原因：返回空或格式错误
解决：加 `2>/dev/null` + 判断 `d['data']`

### K 线数据为空

原因：symbol 格式错误
解决：检查 sh/sz 前缀

### 批量查询部分失败

原因：超过 API 限制
解决：分批查询，每批<=15 只

---

## v1.16.0 新增模块

### `common/exceptions/silent_fallback.py` — 静默降级治理

解决项目中 `except Exception:` 静默吞错导致业务失败不可观测的问题。**当前只有一个可用 API**：

- `log_silent_fallback(location, exception=None, *, default_value=None, fallback_reason="", extra_context=None)` — 直接调用，统一打 `logger.warning(..., extra={silent: True})`，便于 grep / 审计

> ⚠️ **不要引用不存在的 API**：`@silent_fallback` 装饰器与 `SilentFallbackError` 类**未实现**（CLAUDE.md 关键抽象段明确说明；源码 `silent_fallback.py` 仅有 `log_silent_fallback` 一个定义）。旧版文档中的装饰器示例已删除。

```python
from common.exceptions import log_silent_fallback

try:
    result = compute_wacc()
except Exception as e:
    log_silent_fallback(
        location="strategies.factors.dcf.compute_wacc",
        exception=e,
        fallback_reason="WACC 输入不可用 → DCF 该标的跳过",
    )
    result = None
```

> 配套 CI lint：`python3 scripts/dev/lint_silent_excepts.py --strict` 校验 HIGH/MEDIUM 的 `except Exception` 是否显式调用了日志或 `log_silent_fallback`。

### `common/rate_limiter.py` — RateLimiter hardening

v1.16.0 在 per-provider 并发信号量与 429 指数退避基础上新增 contextmanager 与 CircuitBreaker 编排：

- `RateLimiter.slot(provider)` — `@contextmanager` 强制 try/finally 释放信号量（解决 信号量泄漏）
- `RateLimiter.is_provider_disabled(provider)` — 检查 provider 是否处于 429 退避窗口
- 模块级 `rate_limiter_slot(provider)` 与 `is_provider_disabled(provider)` helpers

```python
from common.rate_limiter import rate_limiter_slot, is_provider_disabled

# contextmanager 用法
with rate_limiter_slot("eastmoney"):
    result = fetcher.fetch(code)

# 切源前判定
if is_provider_disabled(fetcher.provider):
    continue  # 跳过退避中的 provider
```

### `dev/lint_silent_excepts.py` — 静默吞错 lint

CI 阻断脚本，扫描 `scripts/`、`experts/` 下所有 `except Exception` 块，验证是否在作用域内调用 `logger.warning/error/exception` 或 `log_silent_fallback`，否则阻断：

```bash
python3 scripts/dev/lint_silent_excepts.py            # advisory（默认）
python3 scripts/dev/lint_silent_excepts.py --strict   # CI blocking (exit 1)
```

豁免的合理位置（白名单）：

- `scripts/portfolio/_file_utils.py`（atomic write cleanup）
- `scripts/portfolio/web/app.py`（browser fallback 兜底）
- `scripts/backtest/cli.py`（可视化失败非阻断）
- 等共 7 个白名单位置

### `portfolio/analytics.py` + `portfolio/rebalance.py` — god class 部分拆分

v1.16.0 第一阶段：将 `PortfolioManager` 的 5 个只读方法抽到子模块：

```python
from portfolio.analytics import to_dict, summary, risk_summary, attribution_report
from portfolio.rebalance import advisory_rebalance

# 接受 manager 实例作为唯一参数
text = summary(manager)  # 与 PortfolioManager.summary() 行为完全一致
```

`PortfolioManager` 的同名方法保留 thin wrapper 委派：

```python
class PortfolioManager:
    def summary(self) -> str:
        from portfolio.analytics import summary as _summary
        return _summary(self)
```

剩余 CRUD/查询/导入导出方法（约 28 个）仍留 `manager.py`；截至 v1.33.1 仍为**部分拆分**，`analytics.py` / `rebalance.py` 是 manager 的子模块入口，后续完整拆分尚无排期（原 v1.17.0 计划已过期）。

---

## 七、待确认的机器契约决策（2026-12-02）

> 来源：`docs/code-review-2026-11-30.md` §20.5 遗留。下列 3 项属**破坏性/产品口径**决策，代码侧已具备非破坏性基础，需产品负责人确认后再改默认行为；未确认前保持现状（现有契约测试锁定）。

### D1. `screener -j` 默认输出形状：裸数组 vs 信封

| 选项 | 描述 | 影响 |
| :-- | :-- | :-- |
| A. 保持现状（默认） | 默认裸数组（`jq '.[]'` 兼容）；`--json-envelope` opt-in 得到 `{rows, data_quality, disclaimer}` | 无破坏；但默认输出无 `data_quality`，消费方需显式开关 |
| B. 默认翻转为信封 | 默认 `{rows, data_quality, disclaimer}`，新增 `--json-raw` 回退裸数组 | 破坏 `jq '.[]'`/现有调度脚本；需主版本号升级 |
| C. 契约版本参数（**建议**） | 新增 `--json-contract append\|envelope`（默认 `append`=现状），v2 版本再翻转默认 | 无破坏、可灰度；代价是多一个参数与文档分支 |

- 代码触点：`scripts/screener.py::_emit_json_with_validation`、`_json_payload_for_rows`；测试 `tests/unit/test_cli_contract_aggregators.py`（成功路径 JSON 形状）。
- 若选 C：需补默认值/参数测试与 SKILL.md 说明；若选 B：需在 `docs/positioning.md` 与 CHANGELOG 标注 breaking change。

### D2. `announcements` / `chip` / `chip_dist` 的"空结果"语义

第八轮后现状：**空结果 = 错误**（`{"error","error_code":"no_data"}` + exit 1）。但"标的有效、接口正常、确实没有公告/筹码数据"是合法业务结论，与"取数失败"混同会让调度误报。

| 选项 | 描述 | 影响 |
| :-- | :-- | :-- |
| A. 保持现状 | 空结果一律 no_data + exit 1 | 保守、不误判"无事件"为成功；但合法空结果被当失败 |
| B. 用 `data_quality` 区分（**建议**） | 先探测标的有效性（复用 `events` 的 `probe_invalid_code` 模式）：标的无效/取数失败 → error+exit1；标的有效但确实为空 → `rows:[]`/空结构 + `data_quality.status=degraded` + exit 0，并给 `empty_reason="no_events"` 等标记 | 语义准确；需补探测调用（额外一次行情请求）与下游消费说明 |
| C. 增加 `--allow-empty` | 默认保守，显式开关放宽 | 兼容最好；但两套语义增加 LLM 编排复杂度 |

- 代码触点：`scripts/announcements.py`、`scripts/chip.py`、`scripts/chip_dist.py`、`scripts/data/event.py` 的探测逻辑；测试 `tests/unit/test_cli_contract_aggregators.py` 相关用例。
- 若选 B：需同步 `skills/research/SKILL.md` 的"无事件"表述与 `docs/developer-guide.md` 契约说明。

### D3. `ScreeningService.screen()` 默认返回形状

第六轮已加 `envelope: bool = False`（默认裸 list，`True` 返回 `{rows, data_quality, data_warnings}`）。该 API 目前**无生产调用方**（CLI 走 `screening_pipeline`），故：

- **建议保持默认裸 list**，等出现服务层消费者（Web/API）时再定；若定信封，需同步 `tests/integration/test_screening_service.py` 与内部调用方。
- 代码触点：`scripts/business/screening_service.py::screen` + `_screen_envelope`。

### 决策流程与验收

1. 产品负责人在本文件对应项下标注选择（A/B/C）与理由；
2. 实施时按"代码触点 + 测试 + SKILL/文档"三件套提交，并在 CHANGELOG 记录是否 breaking；
3. 若涉及默认形状变化，必须同步 `docs/positioning.md`（对外口径）与 `skills/*/SKILL.md`（LLM 消费契约），并跑 `scripts/dev/check_doc_numbers.py --check`。

> **决策执行记录（2026-12-02，按建议执行）**：D1 选 **C**（已实现 `--json-contract append|envelope`，默认 `append`=裸数组；`--json-envelope` 保留为等价简写；二者矛盾或非 `-j` 下显式传 `--json-contract` 均 exit 2）；D2 选 **B**（已实现：标的无效/取数失败 → 原 `error`+exit 1；标的有效但确无数据 → 空结构 + `data_quality.status=degraded` + `empty_reason` + **exit 0**；有效性探测失败/超时 → 保守回退原错误；默认裸数组 CLI 保持裸 `[]` 兼容 + stderr 提示）；D3 选 **A**（`ScreeningService.screen()` 默认保持裸 list，等出现服务层消费者再定）。
>
> 实现与测试：`scripts/screener.py::_resolve_json_contract`、`scripts/common/cli_base.py::probe_code_exists/emit_empty_result/empty_result_envelope`，测试 `tests/unit/test_screener_json_contract.py`（14 项）与 `tests/unit/test_empty_result_semantics.py`（31 项）；既有契约测试的"无效代码"分支改为 mock 探测结果锁定，不依赖真实行情。
