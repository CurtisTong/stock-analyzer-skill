---
name: portfolio
description: 持仓和自选股管理。用于查询持仓盈亏、组合健康、集中度、风险预警、再平衡、组合日报、收益归因、压力测试和专家画像，或按确认的交易信息记账。分析调仓方案与实际记账分开，自然语言记账用 portfolio-natural，Web 录入用 portfolio-web。AI 辅助生成，仅供参考，不构成投资建议。
version: 1.40.1
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/kline.py *) Bash(python3 scripts/technical.py *) Bash(python3 scripts/market_anchor.py *) Bash(python3 scripts/screener.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/chip_dist.py *) Bash(python3 scripts/portfolio_web.py *) Bash(python3 scripts/portfolio_review.py *) Bash(python3 -c *) Bash(curl -X POST http://127.0.0.1:8765/api/positions *) Bash(lsof -i:8765 *) Read(./scripts/data/portfolio.json) Read(./scripts/data/portfolio_example.json) Read(./workflow.md) Read(./skills/_shared/references/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/quote.py *) Bash(stock-analyzer scripts/finance.py *) Bash(stock-analyzer scripts/kline.py *) Bash(stock-analyzer scripts/technical.py *) Bash(stock-analyzer scripts/market_anchor.py *) Bash(stock-analyzer scripts/screener.py *) Bash(stock-analyzer scripts/stock.py *) Bash(stock-analyzer scripts/chip_dist.py *) Bash(stock-analyzer scripts/portfolio_web.py *) Bash(stock-analyzer scripts/portfolio_review.py *)
---

# Portfolio Management

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

持仓组合管理与健康检查——增删改查 + 实时盈亏 + 板块分布 + 风险监控 + 调仓建议。

> 本 skill 是 **持仓 CRUD 主流程**；两个子模块共享同一 `portfolio_web.py` 入口（非独立进程）：
> - Web 服务操作（`--port` / `--no-open` / `--virtual`，无 `--stop`——前台进程 Ctrl-C 终止）见 [`/portfolio-web`](./../portfolio-web/SKILL.md)
> - 自然语言触发词典（"我买了 XX" / "减仓" / "清仓" 等）见 [`/portfolio-natural`](./../portfolio-natural/SKILL.md)

## API 契约

CRUD 函数签名、返回类型与读取侧不变量见 [CRUD 与复盘参考](references/crud-and-review.md)（按需加载）。核心约束：写入必须走 `PortfolioManager`/`crud.py`（或 Web API），不要直接编辑 JSON；`get_position()` 未找到返回 `None`，`is_virtual` 是 property。

## Usage

```text
/portfolio [操作] [参数...]
```

### 持仓操作

| 操作 | 说明 | 示例 |
| --- | --- | --- |
| `add <code> <qty> <cost>` | 买入建仓/加仓 | `/portfolio add sh600989 1000 18.50` |
| `reduce <code> <qty>` | 减仓 | `/portfolio reduce sh600989 500` |
| `remove <code>` | 清仓 | `/portfolio remove sh600989` |
| `update <code> [字段=值]` | 更新持仓信息 | `/portfolio update sh600989 cost=19.00` |
| `tag <code> <标签...>` | 添加标签 | `/portfolio tag sh600989 长线 能源` |
| `untag <code> <标签...>` | 移除标签 | `/portfolio untag sh600989 短线` |
| `undo` / `history` | 撤销最近操作 / 查看操作历史 | `/portfolio undo` |

### 自选操作

| 操作 | 说明 | 示例 |
| --- | --- | --- |
| `watch <code>` | 加自选 | `/portfolio watch sz000807 --buy 12.00` |
| `unwatch <code>` | 删自选 | `/portfolio unwatch sz000807` |

### 查询模式

| 模式 | 说明 |
| --- | --- |
| `health`（默认） | 持仓健康检查：**单屏摘要**（结论 + 需要处理 + 下一步，≤40 行） |
| `health --full` | 全量明细：持仓表 + 自选股 + 保护机制 + 数据护栏 |
| `daily` | 组合日报，合并体检、收益归因、压力测试与待核清单，支持 `--virtual` |
| `nav` | 用用户指定的完整历史台账计算每日净值和回撤，必须提供 `--input`，模拟账户加 `--virtual` |
| `risk-budget` | 按个股和行业分解年化波动，核对用户给出的风险贡献上限 |
| `ledger`、`equity` | 只读复核录入的卖出成交、已实现盈亏与权益采样。可加 `--virtual`、`--include-current` |
| `attribution`、`stress`、`profile` | 单独查看收益贡献、情景损失或专家画像 |
| `rebalance` | 调仓建议（**按 `workflow.md`「持仓再平衡」联动 `market` → `stock-technical` → `screener` → `stock`**，不是单点输出） |
| `compare` | 未实现——标的对比由 `/stock` 多股对比或 `/sector` 覆盖 |

### 虚拟持仓（模拟盘）

`--virtual` 参数启动虚拟持仓模式，数据存 `scripts/data/portfolio_virtual.json`（与实盘隔离），支持所有 CRUD，适合练习与策略验证：

```bash
# Web 服务前台阻塞运行（serve_forever），会话内启动必须放后台：
nohup python3 scripts/portfolio_web.py --virtual >/tmp/portfolio_web.log 2>&1 &
/portfolio health --virtual
```

## Instructions

使用中文。查询时先说组合状态和最需要处理的风险，明细按用户需要展开。讨论调仓方案不等于要求记账；自然语言写入先按 `portfolio-natural` 展示账户与参数。买卖、止损、清仓及减仓至零或超量的操作必须二次确认。不要假设用户的真实持仓，除非 `scripts/data/portfolio.json` 或用户消息提供了持仓。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。健康检查 JSON 形状见 [portfolio 契约](../_shared/contracts/portfolio.schema.json)，跨 skill 交接按 [handoff 契约](../_shared/contracts/handoff.schema.json) 写入 `position_plan`、`data_quality` 与 `evidence_refs`。

Web 服务相关命令见 [`/portfolio-web`](../portfolio-web/SKILL.md)，**不要阻塞当前会话等 `serve_forever()` 结束**。

### 持仓数据读取

从项目根目录定位数据，核实用户选择的实盘或模拟盘。实盘文件 `scripts/data/portfolio.json` 不存在时，说明尚无实盘数据。若管理器回退到 `scripts/data/portfolio_example.json`，按 `portfolio_type` 标注“示例持仓”，不作用户实盘分析。

v2 数据模型包含 `positions`（持仓）和 `watchlist`（自选）两个列表，自动兼容 v1 格式（仅 `codes` 列表）。

### 持仓操作执行与组合复盘

CRUD 调用示例、撤销/风控接口，以及 `daily` / `nav` / `risk-budget` / `ledger` / `attribution` / `stress` / `profile` 的完整命令和口径见 [CRUD 与复盘参考](references/crud-and-review.md)（按需加载）。写入前按 `portfolio-natural` 展示确认；`conclusions_allowed=false` 时只列事实、影响和待核项，不给仓位结论。

### 数据获取

按 `../_shared/references/script-catalog.md` 调用 `quote.py` / `finance.py` / `kline.py`，组合维度用 `-j` JSON 计算权重、行业暴露和排序。

- 大盘：`sh000001,sz399001,sz399006,sh000016`
- 板块 ETF：`sh512010,sh512480,sh512690,sh512800,sh513120,sh518880`

## Workflow Coordination

完整链路见包根目录 `workflow.md`。本 skill 是最终落地和再平衡环节：

- 上游来自 `market`：接收市场状态，决定组合进攻/均衡/防守。
- 上游来自 `technical`：接收破位、止损、支撑阻力，决定减仓或观察。
- 上游来自 `screener`/`stock`：接收替代候选和投资结论，决定换仓。
- 下游到 `screener`：组合需要补行业、降集中度或替换弱势股时，生成候选池。
- 下游到 `stock`：对拟买入或拟替换标的做最终五层确认。

**再平衡联动执行**（《持仓再平衡》流程的脚本入口；已有同口径上游 handoff 时直接复用，只补缺失项）：

1. 市场环境：`python3 scripts/market_anchor.py --no-portfolio -j`（读取 `regime` 与置信度）。
2. 弱势持仓技术复核：`python3 scripts/technical.py <代码> -j`（查看支撑、阻力与 `features.breakdown`）。
3. 替代候选：`python3 scripts/screener.py --strategy <策略> --top 5`（板块退潮时加 `--exclude-sector-momentum`）。
4. 候选五层确认：`python3 scripts/stock.py <代码> -j`。

先核对账户类型、报价覆盖和行业集中度。只有用户要求且数据允许时才讨论仓位情景与替代候选，不能从单股评分直接推导账户仓位。`conclusions_allowed=false` 时只列事实、影响和待核项。调仓建议不是交易指令，不自动写入持仓或预测。

权益回撤从 `initial_capital` 起算，计入已实现盈亏和有效报价对应的浮盈亏金额。旧账户以 `total_assets` 作为兼容估算，缺少资金依据时不报权益回撤。区分当前回撤与历史最大回撤，说明交易记录无法还原盘中峰值和外部出入金。模拟账户独立记录交易、撤销和保护状态，历史共享日志不会自动拆分。

## Output Format

健康检查的完整输出模板、双时间戳说明、风险预警规则与技术交叉校验见 [输出与风险参考](references/output-and-risk.md)。按需加载，不改变输出要求：

- 脚本 JSON 按 [portfolio 契约](../_shared/contracts/portfolio.schema.json) 读取；默认单屏摘要，`--full` 或用户明确要求时展开明细。
- 保留数据完整性首行；`conclusions_allowed=false` 时只列事实、影响和待核项，不给仓位建议。
- 摘要只回答“有没有问题 / 要处理什么 / 下一步”；缺报价显示停牌/无报价，不写健康；自选股目标卖点不是止损。

## Guardrails

- 自动兼容 v1 格式，首次使用时引导用户补充成本价和数量。
- 加仓时自动计算加权平均成本，减仓时保持成本价不变。
- 清仓前二次确认，确认后从当前持仓移除。`remove_position` 会记录交易日志，不能承诺抹除历史。
- 未知成本价时，不计算真实盈亏，只做当日涨跌、估值和风险状态。
- 止损只对**有成本价的持仓**生效；自选股（未持仓）不判止损。持仓 -8% 与「单笔风险预算 ≤ 总资产 1%」属操盘口径，health 报告只做展示与提示，不得据此生成仓位建议。
- 数据完整性（P0-4a）：`health_report()` 输出与 Markdown 报告都带 `data_quality`（`status/missing/degraded/degraded_fields/sources/conclusions_allowed`）。`status != ok`（如行情缺失）时 `conclusions_allowed=false`，此时**禁止**输出仓位建议或"可以买/加仓"类结论，只保留事实与待确认项；Markdown 首行固定为数据完整性行，位于标题之前。`degraded_fields` 是旧键名（不可信字段路径列表），`missing` 表示整域缺失、`degraded` 表示走了降级源。有行级事实时（持仓报价）条目带 `missing_rows`/`total_rows`，首行按「缺 N/M 只」渲染，例如 9 只持仓缺 2 只 → `degraded 7/9 只报价`。
- 调仓建议必须包含"减/加多少、触发条件、替代标的或现金比例"，避免泛泛而谈。
- 不要建议超过用户风险承受能力的集中仓位；单一行业或主题过重时优先提示组合风险。
- web server 与 CLI / 外部脚本同时写 `scripts/data/portfolio.json` 时，后写覆盖前写；建议 web 作为唯一录入入口。

- 任何含"买/卖/止损/仓位/介入/规避"结论的输出，最末行**必须**附带免责声明：「本工具为量化研判参考，不构成投资建议，据此操作风险自负」——与 output-template.md 的"卡片下斜体 + 护栏条 + 页脚"三处冗余保持同一措辞。
## 辅助专家引用

仓位上限与集中度约束的权威来源 = [experts/risk_manager.md](../../experts/risk_manager.md) §四 仓位与止损（前 3 大 ≤ 50%、前 5 大 ≤ 70%、单一行业 ≤ 30%；总仓位牛 80-90% / 震 70% / 熊 ≤ 50% / 极度恐慌 ≤ 30-40%）；portfolio 任何"加仓到 X%"建议必须在此上限之内。
