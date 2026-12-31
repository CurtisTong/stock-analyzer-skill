# 脚本目录

> 命令以包含 `scripts/` 与 `skills/` 的包根目录为基准。全局或插件加载时先核实实际工作目录，避免在其他仓库误跑同名脚本。

## 运行目录与安装形态

- **优先方式（任意 cwd）**：`stock-analyzer scripts/<name>.py [参数...]`。仓库 `bin/stock-analyzer` 会解析自身真实安装路径（支持插件 `bin/`、npm `bin`、`install.sh` 链接到 `~/.local/bin`），切到包根目录后执行 `scripts/` 下脚本。各 skill 的 `allowed-tools` 同时声明了 `Bash(stock-analyzer scripts/<name>.py *)`。
- **仓库内 / DSH 项目技能**：会话工作目录就是包根目录时，可直接执行 `python3 scripts/<name>.py ...`（与 launcher 等价）。
- **Claude Code 插件**：插件启用期间 `bin/` 自动加入 PATH；也可在技能正文中使用 `${CLAUDE_PLUGIN_ROOT}`（例如 `"${CLAUDE_PLUGIN_ROOT}/scripts/quote.py"`）。
- **`install.sh` 全局软链**：会把 `bin/stock-analyzer` 链接到 `~/.local/bin/stock-analyzer`；若该目录不在 PATH，请把 `~/.local/bin` 加入 PATH，或在仓库根目录打开会话。
- 无法确认包根目录时向用户核实，不要在其他仓库误跑同名脚本。
- 共享参考文件按需读取；不要求把所有 `references/*.md` 预先载入上下文。

## 多代码批量调用约定（重要）

不同脚本对"批量代码"的语法支持不一致，三股/多股分析时务必按下表选择：

| 脚本 | 批量语法 | 说明 |
|------|----------|------|
| `quote.py` | 位置参数：`sh600519,sh600036` | 内部并行；返回 list |
| `finance.py` | `-c sh600519,sh600036` | **必须用 `-c`**，位置参数只取第一个 |
| `kline.py` | ❌ **不支持批量** | 必须逐个调用，或用 `xargs`/循环包装 |
| `announcements.py` | 位置参数：`sh600519,sh600036` | 串行调用后拼接 |
| `events.py` | 单个代码 | 逐个调用 |
| `technical.py` | 单个代码 | 逐个调用 |
| `market_anchor.py` | 单个代码 | 逐个调用（每只票单独拿个股 RPS） |

**常见反模式**：`python3 scripts/finance.py sh600519,sh600036 -j` 会**静默只处理第 1 只**，因为 `nargs="?"` 只取第一个参数。

**批量调用 helper**（推荐）：

```bash
# finance/kline/technical 批量取数（串行）
for code in sh600519 sh600036 sh000858; do
  python3 scripts/finance.py -c "$code" -j
done
```

## 脚本清单

<!-- BEGIN GENERATED: python3 scripts/dev/gen_script_catalog.py -->
> 55 个脚本，自动生成（`scripts/dev/gen_script_catalog.py`）。

| 脚本 | 用途 | 常用参数 |
|------|------|----------|
| `python3 scripts/announcements.py` | 东方财富公告 + 研报 | --json-envelope、--sources、--no-cache、--debug |
| `python3 scripts/backtest.py` | 多因子选股策略回测（thin wrapper） | --strategy、--all、--optimize、--validate、--no-validate |
| `python3 scripts/block_trade.py` | 大宗交易查询 | --days、--sources、--no-cache、--debug |
| `python3 scripts/calibration.py` | 专家校准数据管理 CLI | --stock、--direction、--scores、--composite、--verify-days |
| `python3 scripts/calibration_backfill.py` | 校准数据回填与管理 CLI（v2.4.3 引入） | --days、--no-price、--verbose、--file、--sources |
| `python3 scripts/calibration_sync.py` | 校准数据 GitHub Gist 双向同步 | --pull、--push、--auto、--status、--sources |
| `python3 scripts/cb.py` | 可转债行情查询 | --top、--sources、--no-cache、--debug |
| `python3 scripts/chan.py` | 缠中说禅理论（缠论）实现（兼容层入口） | — |
| `python3 scripts/chip.py` | 资金面分析 CLI 入口 | --margin、--holders、--top-holders、--chip、--all |
| `python3 scripts/chip_dist.py` | 成本分布（筹码分布）分析——获利盘/套牢盘、平均成本、主密集区、上方抛压 | --codes、--pool、--window、--bins、--tier |
| `python3 scripts/classifier.py` | A 股个股类型分类器 | — |
| `python3 scripts/concept.py` | 题材概念板块数据层 | --top、--board、--arbitrage、--scan、--sources |
| `python3 scripts/events.py` | 个股事件日历查询 | --days、--json-envelope、--sources、--no-cache、--debug |
| `python3 scripts/factor_ic.py` | 因子 IC 评估 CLI（v1.26 阶段 2） | --strategy、--days、--rounds、--top、--universe |
| `python3 scripts/finance.py` | 财务数据查询（多数据源自动切换） | --codes、--periods、--changes、--json-envelope、--sources |
| `python3 scripts/hot_rank.py` | 热度榜（活跃 Top N） | --top、--days、--merge、--min-appear、--historical |
| `python3 scripts/indicator_env_backtest.py` | 指标信号 × 市场环境 条件回测（逐日重放，与 technical 模块同源） | --codes、--datalen、--output、--json-out |
| `python3 scripts/industry_beta.py` | 个股 beta 系数计算（v2.6.0 新增） | --index、--window、--sources、--no-cache、--debug |
| `python3 scripts/init_pool.py` | 首次安装初始化脚本 — 为每个板块拉取前 20 只股票 | --force、--top、--default、--full-market、--sources |
| `python3 scripts/ipo_calendar.py` | 新股/新债日历查询 | --days、--sources、--no-cache、--debug |
| `python3 scripts/kline.py` | K 线数据查询（多数据源自动切换） | --days、--json-envelope、--sources、--no-cache、--debug |
| `python3 scripts/limit_up.py` | 涨停池与涨停原因归因查询 | --date、--sources、--no-cache、--debug |
| `python3 scripts/macro_indicators.py` | 宏观指标获取模块（v2.5.x 新增） | --sources、--no-cache、--debug |
| `python3 scripts/market_anchor.py` | 市场环境锚定编排器（v2.5.0 新增） | --no-sector、--no-portfolio、--no-rotation、--no-northbound、--index |
| `python3 scripts/market_breadth.py` | 市场宽度分析脚本 | — |
| `python3 scripts/mcp_server.py` | 只读 MCP 服务与 JSON 接口（行情 / K线 / 财务 / 估值 / 研究运行记录） | --args、--args-file |
| `python3 scripts/monitor.py` | 数据源健康检查和缓存监控 | --cache、--sources、--probe、--cleanup、--code |
| `python3 scripts/multi_stock_backtest.py` | 多股票回测与基准对比。跨股票池复核不包含时间样本外验证 | --codes、--top、--holding-days、--total-days、--strategies |
| `python3 scripts/perf_bench.py` | 性能压测脚本：测量 screener / backtest 端到端耗时 | --codes、--rounds、--sources、--no-cache、--debug |
| `python3 scripts/portfolio_correlation.py` | 组合相关性矩阵（v2.6.0 新增） | --stock、--window、--list、--risk-weights、--risk-weights-cap |
| `python3 scripts/portfolio_plan.py` | 日常交易计划只读绩效报告、一致性审计与个人台账解耦 CLI（A3） | --state、--target-return、--plan-dir、--source、--target |
| `python3 scripts/portfolio_review.py` | 组合日报、净值回放、风险预算、收益归因与压力测试 | --risk-days、--with-risk-budget、--include-current、--virtual、--days |
| `python3 scripts/portfolio_web.py` | 持仓录入 Web 服务（零依赖 stdlib http.server） | — |
| `python3 scripts/quote.py` | 实时行情查询（多数据源自动切换） | --json-envelope、--fresh、--max-age-sec、--sources、--no-cache |
| `python3 scripts/refresh_pool.py` | 股票池自动刷新脚本 — 从东财 push2 API 拉取板块成分股 | --sector、--top、--sort、--dry-run、--diff |
| `python3 scripts/rsi_event_study.py` | RSI P1 T+1 事件研究：t 日收盘确认 → t+1 开盘入场（无前瞻） | --bars-json、--sha256、--datalen、--pool、--pool-file |
| `python3 scripts/rsi_evidence.py` | RSI 证据快照：加载 / 哈希 / 清单 / 打包 / 校验 | --snapshot、--manifest、--sha256、--source、--out |
| `python3 scripts/rsi_gate_ablation.py` | RSI 评分门槛分项消融（T+1 评分驱动回测） | --bars-json、--hold、--top、--cost、--warmup |
| `python3 scripts/rsi_iteration.py` | RSI 自我迭代驱动：一条命令重跑证据 → 产出决策 → 校验配置/记录是否漂移 | --bars-json、--fixture、--sha256、--record、--update-record |
| `python3 scripts/rsi_p2_validation.py` | RSI P2 剩余验证：MACD 背离重叠、波动三分位、自适应阈值 OOS、评分门槛相关性 | --bars-json、--out-md、--out-json、--no-score |
| `python3 scripts/rsi_score_backtest.py` | 评分驱动的 T+1 回测：RSI 评分门槛开/关对照（P2 遗留项） | --bars-json、--hold、--top、--cost、--warmup |
| `python3 scripts/rsi_walk_forward.py` | RSI 评分门槛 Walk-Forward 验证：滚动训练选臂 → 验证段执行 → 静态基线对照 | --bars-json、--fixture、--train-rounds、--test-rounds、--step-rounds |
| `python3 scripts/run_record.py` | 多步研究可重放运行记录（init / run / finish / show / list / verify / replay） | --skill、--topic、--code、--note、--run-id |
| `python3 scripts/screener.py` | A 股多因子选股器 | --strategy、--sector、--codes、--top、--min-amount |
| `python3 scripts/sector.py` | 板块查询——根据股票代码查找所属板块及板块内标的行情 | --list、--sources、--no-cache、--debug |
| `python3 scripts/sector_etf_strength.py` | 板块 ETF 横向强度对比 + 个股相对位置（RPS） | --no-index、--sources、--no-cache、--debug |
| `python3 scripts/sector_momentum.py` | 板块动量工具（v1.21.0 ）：基于行业 ETF 动量判断板块退潮 | — |
| `python3 scripts/sector_summary.py` | 板块涨跌幅汇总 CLI（v1.20.1 新增） | --source、--top、--sector、--multi-horizon、--sectors |
| `python3 scripts/sentiment_panel.py` | 情绪面板 CLI（v1.26 阶段 1） | --date、--top、--sources、--no-cache、--debug |
| `python3 scripts/snapshots.py` | 选股快照系统（review#16） | --strategy、--limit、--sources、--no-cache、--debug |
| `python3 scripts/source_scores.py` | 数据源评分：按五维给各数据源打分（只读，不改变 failover 顺序） | --domain、--details、--min-grade |
| `python3 scripts/stock.py` | 个股五层分析（v1.3.2 接入 business/StockAnalysisService） | --no-finance、--no-technical、--no-chan、--with-backtest、--brief |
| `python3 scripts/strategy_performance.py` | 策略表现校准（review#17）：定期回测并记录到 strategy_performance.json | --days、--top、--codes、--month、--metric |
| `python3 scripts/technical.py` | 兼容入口：import technical 包后转发 CLI | --scale、--quick、--datalen、--classify、--no-chan |
| `python3 scripts/valuation.py` | 确定性估值计算与校验（DCF / 三情景 / 敏感性 / 杜邦） | --input、--code、--periods、--period-index、--price |
<!-- END GENERATED -->

## JSON 输出

按各入口的 `--help` 或 `commands.json` 确认参数与输出形状。需要完整性信息时，支持的入口可用 `-j --json-envelope`。`chan.py` 是缠论算法兼容模块，不是取数 CLI。

## 开发辅助脚本（`scripts/dev/`，不纳入自动生成表）

| 脚本 | 用途 | 常用参数 |
|------|------|----------|
| `python3 scripts/dev/multi_fetch.py` | 批量取数 helper：串行调用 finance/kline/technical/market_anchor/events 并合并为单 JSON dict | `finance`/`kline`/`technical`/`market_anchor`/`events` 子命令 |
| `python3 scripts/dev/experts_cli.py` | 8 位 active 专家量化评分 CLI：自动取数 + 跑 score_expert_precise + 跨股对比 | `--long`/`--short`/`-j` |
| `python3 scripts/dev/experts_cli.py <code> --debate` | 完整 debate 闭环：量化评分 → 市场环境 → run_debate（回灌校准因子 + 投票聚合 + 落库预测）→ decide.md §四 格式化报告 | `--no-record`（试跑不落库）/`--long`/`--short`/`-j` |
| `python3 scripts/dev/experts_cli.py <code> --reasoning` | 专家评分明细（含三元组：原始分 × 权重 = 贡献值），供报告直接引用 | `--long`/`--short` |

> 源码与 npm 包均提供 `multi_fetch.py` 和 `experts_cli.py`，其他开发脚本不随 npm 包分发。自然语言圆桌试算使用 `--debate --no-record`，正式预测的记录规则见 [stock 技能](../../stock/SKILL.md)。
