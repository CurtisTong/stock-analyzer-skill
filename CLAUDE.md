# Stock Analyzer · Claude Code

> 版本：v1.36.0 | 更新日期：2026-12-15

@AGENTS.md

[AGENTS.md](AGENTS.md) 是跨客户端共用的项目指引。本文件补充 Claude Code 的脚本索引、运行约定和维护入口。

## 项目概述

项目提供 12 个 skill。版本以 `package.json` 为准，技能继承当前会话的模型。用户可以直接描述任务，也可以指定斜杠命令。多个入口能回答同一问题时，按 [工作流](workflow.md) 选择需要的证据。

## Skill 索引表（12 个）

| 入口                 | 主要实现与适用范围                                                                                                  |
| -------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `/stock`             | `scripts/stock.py` 汇总个股数据和评分。市场环境另取 `scripts/market_anchor.py`，圆桌用 `scripts/dev/experts_cli.py` |
| `/stock-technical`   | `scripts/technical.py` 与 `scripts/kline.py`，支持 `stock technical`                                                |
| `/market`            | `scripts/market_anchor.py`、`scripts/quote.py`、`scripts/sector_summary.py`，覆盖指数、宽度、风格与板块             |
| `/sector`            | `scripts/sector.py`、`scripts/sector_etf_strength.py`，板块成分和相对强度                                           |
| `/screener`          | `scripts/screener.py` 选股，`scripts/init_pool.py` 与 `scripts/refresh_pool.py` 管理股票池                          |
| `/backtest`          | `scripts/backtest.py` 进入 `scripts/backtest/cli.py`，支持基准、成本、情景和滚动验证                                |
| `/research`          | 组合财务、公告、事件、市场与个股脚本，财务排雷见 `scripts/business/mine_risk.py`                                    |
| `/portfolio`         | `scripts/portfolio/manager.py` 提供持仓、自选、健康检查和再平衡接口                                                 |
| `/portfolio-natural` | 解析自然语言并交给 `portfolio`，写入前确认                                                                          |
| `/portfolio-web`     | `scripts/portfolio_web.py` 提供本地录入和查询服务，默认监听 `127.0.0.1:8765`                                        |
| `/learn`             | 投资概念与练习                                                                                                      |
| `/stock-help`        | 命令索引与使用说明                                                                                                  |

旧入口映射见 [技能帮助](skills/stock-help/SKILL.md)。完整选项查 [脚本目录](skills/_shared/references/script-catalog.md) 和相应 CLI 的 `--help`。

## 开发入口

- `scripts/business/stock_analysis.py` 并行取行情、K 线及财务数据。`scripts/common/data_quality.py` 负责数据完整性与结论许可。`scripts/data/types.py` 中财务字段 `None` 表示未披露，保留真实零值。
- 数据源在 `scripts/fetchers/__init__.py` 注册。`scripts/common/fetcher_base.py` 管理故障转移，配合 `circuit_breaker.py` 和 `rate_limiter.py`。配置见 `scripts/config/`。涉及循环导入时可沿用函数内延迟导入。
- `scripts/common/exceptions/silent_fallback.py` 提供 `log_silent_fallback()`。`scripts/common/fallback_telemetry.py` 汇总进程内和跨进程降级计数，去重和限速留在日志层。CI 用 `scripts/dev/lint_silent_excepts.py --strict` 检查异常降级。可选源不可用时说明缺口，留意行情和宽度中的降级标记。
- `scripts/sector_summary.py -j --top 30` 优先用同花顺，再用东财。两者失败返回 `source: "none"`。ETF 行情可单独作为代理证据，注明范围。
- `scripts/business/screening_service.py` 执行筛选。超时与数据单位见 [数据护栏](skills/_shared/references/guardrails.md)。`scripts/monitor.py --sources --json` 只显示配置和熔断状态，`--probe --json` 才会发出真实请求。
- `scripts/strategies/registry.py` 定义策略，`get_validation()` 合并运行时验证状态。单池结果保持 `in_sample`，外样本升级条件见 [策略验证](docs/strategy-validation.md)。量价策略的单股样本内胜率不可外推。
- 专家配置见 `experts/yaml/` 和 `experts/registry.py`。`experts/decide.py` 与 `experts/vote_engine.py` 负责校准和聚合。8 位活跃专家分长线 5 人、短线 3 人，历史档案不参与投票。规则见 [圆桌决策](experts/decide.md)。

## RSI 与时间相关测试

- RSI 计算统一用 `scripts/technical/rsi.py`，阈值由 `get_rsi_config()` 读取 `scripts/config/rsi.yaml`。分清 `rsi_features` 状态与 `rsi_events` 边沿事件。研究和生产共用 `detect_divergence()`，提醒入口为 `scripts/rsi_alert.py`。见 [设计与验收](docs/design/rsi-scheme-design.md)。
- `scripts/rsi_iteration.py --fixture` 用合成数据自检，`--check` 校验决策记录。`scripts/rsi_walk_forward.py` 做双池滚动样本外验证，不写决策记录。快照清单和打包见 `scripts/rsi_evidence.py` 与 [证据闭环](docs/design/rsi-evidence-loop.md)。
- 测试新鲜度或过期判定时，优先注入 `today`、`as_of` 或 `checked_at`，否则冻结时钟或用相对时间构造样本。包括间接读取当前时间的调用，不用固定历史日期配真实时钟断言新鲜度。

## 技能与权限

- `skills/<name>/SKILL.md` 包含 `name`、`description`、`version`。工具按脚本逐项声明，如 `Bash(python3 scripts/quote.py *)`。保留现有授权边界，禁止 `sudo`、`rm -rf`、`chmod 777`。
- `.claude/skills/` 和 `.codex/skills/` 由 `install.sh` 生成，`.dsh/skills/` 随仓库追踪。脚本还会更新全局链接和初始化股票池，编辑技能源文件无需重装。npm 包在安装时由 `install-plugin.js` 生成 DSH 入口。检查链接时按 [开发者指南](docs/developer-guide.md) 核对目标。
- `scripts/dev/sync_version.py --check` 同步校验包版本、技能、测试、本文版本头与文档。版本日期随发版同步，`scripts/dev/release.py` 会提交、打标签和推送，预览用 `--dry-run`，见 [发版流程](docs/release-process.md)。
- 新增技能时同时核对数量、安装清单、用户文档与测试。常用测试见 [项目指引](AGENTS.md)，端到端冒烟入口为 `./tests/smoke_test.sh` 或 `npm test`。
