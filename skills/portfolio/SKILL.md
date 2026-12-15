---
name: portfolio
description: 持仓和自选股管理。用于查询持仓盈亏、组合健康、集中度、风险预警、再平衡、组合日报、收益归因、压力测试和专家画像，或按确认的交易信息记账。调仓分析与实际持仓变更分开。AI 辅助生成，仅供参考，不构成投资建议。
version: 1.38.0
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 -c *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/kline.py *) Bash(python3 scripts/chip_dist.py *) Bash(python3 scripts/portfolio_web.py *) Bash(python3 scripts/portfolio_review.py *) Bash(curl -X POST http://127.0.0.1:8765/api/positions *) Bash(lsof -i:8765 *) Read(./scripts/data/portfolio.json) Read(./scripts/data/portfolio_example.json) Read(./skills/_shared/references/*.md)
---

# Portfolio Management

持仓组合管理与健康检查——增删改查 + 实时盈亏 + 板块分布 + 风险监控 + 调仓建议。

> 本 skill 是 **持仓 CRUD 主流程**；两个子模块共享同一 `portfolio_web.py` 入口（非独立进程）：
> - Web 服务操作（`--port` / `--no-open` / `--virtual`，无 `--stop`——前台进程 Ctrl-C 终止）见 [`/portfolio-web`](./../portfolio-web/SKILL.md)
> - 自然语言触发词典（"我买了 XX" / "减仓" / "清仓" 等）见 [`/portfolio-natural`](./../portfolio-natural/SKILL.md)

## API 契约（关键不变量）

CRUD 操作在 `scripts/portfolio/crud.py`，`PortfolioManager` 仅作 facade。SKILL 命令与 Web `/api/positions` 共用同一层契约，**避免上层假设返回类型漂移**。

| 操作 | 函数 | 入参关键约束 | 返回类型 |
| --- | --- | --- | --- |
| 买入/加仓 | `add_position(manager, code, name, cost, quantity, buy_date="", tags=None, auto_save=True, cost_source="user_input", force=False)` | `cost >= 0`（0 = 未知成本价）、`quantity > 0`、code 自动 normalize；熔断/冷却期默认**硬阻止**（`force=True` 知情越过） | `dict`（已存在则加权平均成本；截图自动置 `cost_source="screenshot"`，加权平均后自动置 `"calculated"`） |
| 减仓 | `reduce_position(manager, code, quantity, auto_save=True, sell_price=None)` | `quantity > 0`；**超量自动全部清仓**（不报错，走清仓落账） | `dict`（清空则 `None`） |
| 清仓 | `remove_position(manager, code, auto_save=True)` | — | `bool` |
| 更新字段 | `update_position(manager, code, auto_save=True, **fields)` | fields 允许 `cost/name/quantity/buy_date/tags/cost_source` | `dict \| None`（未找到返回 `None`） |
| 加自选 | `add_watch(manager, code, name="", target_buy=0, target_sell=0, auto_save=True)` | code 自动 normalize（无 `note` 参数） | `dict` |

**读取侧契约**：`get_positions() -> list[dict]`；`get_watchlist() -> list[dict]`；`get_position(code) -> dict | None`（未找到返回 `None`，**不是空 dict**）；`is_virtual`（**property**，非方法调用——`pm.is_virtual` 而非 `pm.is_virtual()`）。

> **错配历史（避免回归）**：`add_position` 返回 `dict` 而 `get_positions` 返回 `list` 是符合各操作语义的（CRUD 返回变更后的实体，读取返回集合），**不要统一成同一种类型**。`cost_source` 显式列为入参，加仓产生加权平均成本时自动置 `"calculated"`。详见 `scripts/portfolio/crud.py` 顶部 docstring。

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
| `rebalance` | 调仓建议（**按 `workflow.md` §3 联动 `market` → `technical` → `screener` → `stock`**，不是单点输出） |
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

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。

Web 服务相关命令见 [`/portfolio-web`](../portfolio-web/SKILL.md)，**不要阻塞当前会话等 `serve_forever()` 结束**。

### 持仓数据读取

从项目根目录定位数据，核实用户选择的实盘或模拟盘。实盘文件 `scripts/data/portfolio.json` 不存在时，说明尚无实盘数据。若管理器回退到 `scripts/data/portfolio_example.json`，按 `portfolio_type` 标注“示例持仓”，不作用户实盘分析。

v2 数据模型包含 `positions`（持仓）和 `watchlist`（自选）两个列表，自动兼容 v1 格式（仅 `codes` 列表）。

### 持仓操作执行

使用 Python 调用 `crud.py`（或走 `/portfolio-web` HTTP API）：

```bash
python3 -c "
import sys; sys.path.insert(0, 'scripts')
from portfolio import PortfolioManager
pm = PortfolioManager()
pm.add_position('sh600989', '宝丰能源', 18.50, 1000, tags=['能源', '长线'])   # 买入/加仓
pm.reduce_position('sh600989', 500)                                          # 减仓
pm.add_watch('sz000858', '五粮液', target_buy=120.0)                         # 加自选
"
```

加仓时自动计算加权平均成本：原 1000 股 @ 18.50 + 加仓 500 股 @ 19.00 → 新成本 = (18.50×1000 + 19.00×500) / 1500 = 18.67。

撤销与风险报告（高级功能）：

```bash
python3 -c "
import sys; sys.path.insert(0, 'scripts')
from portfolio import PortfolioManager
pm = PortfolioManager()
print(pm.undo())                                            # 撤销最近一次操作（最多保留 50 条）
print(pm.risk_summary(quotes={'sh600519': 1900}))           # 1 日 VaR/CVaR + 风险贡献 Top5
"
```

### 组合日报、绩效归因与压力测试

用户想一次复盘组合时使用 `daily`。按同一批报价和日线核对结果，保留首行数据状态。先列 `checks` 和触发的风险，再说明已覆盖的历史回看和假设情景。日报以顶层 `conclusions_allowed` 为准。自选缺价查 `health.watchlist_quote_quality`，不可用该报价判断目标价触发。用户要求刷新时，`daily`、`attribution`、`stress` 可加 `--no-cache` 同时跳过报价和日线缓存。默认实盘，加 `--virtual` 查看模拟盘。

```bash
python3 scripts/portfolio_review.py nav --input tests/fixtures/portfolio_nav.json --virtual -j
python3 scripts/portfolio_review.py risk-budget --days 120 --stock-limit 35 --sector-limit 60 --vol-limit 25 -j
python3 scripts/portfolio_review.py daily --with-risk-budget -j
python3 scripts/portfolio_review.py ledger --virtual -j             # 只读模拟账户的成交记录
python3 scripts/portfolio_review.py ledger --include-current        # 追加当前持仓估值点
python3 scripts/portfolio_review.py daily                              # 体检、归因、压力测试与待核清单
python3 scripts/portfolio_review.py daily --virtual --days 20 --risk-days 120 -j
python3 scripts/portfolio_review.py attribution --days 20          # 各持仓区间收益、贡献与沪深300对照
python3 scripts/portfolio_review.py attribution --days 60 -j       # 机器可读，含缺口与覆盖率
python3 scripts/portfolio_review.py stress --days 120              # 指数下跌、行业回调、相关性冲击
python3 scripts/portfolio_review.py stress --market-shock -8 --sector 医药 --sector-shock -20 --label 医药回调
python3 scripts/portfolio_review.py profile --min-samples 10       # 专家分期限命中画像
```

- 用户要核对历史净值、交易费用或出入金影响时用 `nav`，先核对文件所属账户。只读取 `--input` 指定的完整台账，不覆盖持仓。提供日初资金流、净损益、时间加权收益和最大回撤，缺收盘价或漏估值日要求先补齐记录。仅有卖出流水时用 `ledger`，不能据此还原逐日净值。
- 用户问波动风险来自哪些持仓时用 `risk-budget`，综合日报可加 `--with-risk-budget`。`--stock-limit` 和 `--sector-limit` 限制风险贡献占比，`--vol-limit` 限制组合年化波动率，单位均为百分数。示例阈值只用于演示，不替用户设定。负贡献表示分散作用。少于 40 个共同收益日不计算，数据降级时不判超限。
- 用户问“实际卖出赚亏多少”时使用 `ledger`，先说明账户、纳入和排除笔数，再列按日期和股票的盈亏。仅纳入用户提供卖价且能对账的记录。盈利贡献以全部盈利成交毛利为分母。缺期初权益时仅列成交，报价不全时不追加估值。权益点按卖出流水采样，不可当作逐日净值或扣费后收益。
- 归因按当前权重回看前复权日线，未还原历史交易和现金流。只比较起止日一致的完整窗口。缺有效报价时成本只用于估计组合基数。被排除的持仓列入 `missing`，覆盖率不足时禁止方向结论。没有真实行业基准时不计算配置/选择效应，不拿常数假设充当结果。
- 压力测试披露 beta、波动、相关性和行业映射假设。缺少基准日收益时跳过指数冲击。基准可用但共同样本不足时，披露 beta=1 的替代假设。波动样本不足则不计算相关性冲击，缺行情持仓不计入损失。损失为线性近似，不是损失预测。
- 历史 VaR 单股相加未计相关性，`口径` 行会说明；缺历史波动的标的按 20% 估算并点名。
- 画像只统计已结算的真实窗口；样本不足不展示命中率。校准库来自回测初始化时明确标注。
- 这些输出都是研究测算，不构成投资建议，也不自动写入持仓、预测或决策日志。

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

先核对账户类型、报价覆盖和行业集中度。只有用户要求且数据允许时才讨论仓位情景与替代候选，不能从单股评分直接推导账户仓位。`conclusions_allowed=false` 时只列事实、影响和待核项。

权益回撤从 `initial_capital` 起算，计入已实现盈亏和有效报价对应的浮盈亏金额。旧账户以 `total_assets` 作为兼容估算，缺少资金依据时不报权益回撤。区分当前回撤与历史最大回撤，说明交易记录无法还原盘中峰值和外部出入金。模拟账户独立记录交易、撤销和保护状态，历史共享日志不会自动拆分。

## Output Format

### 双时间戳约定（health_report 返回 as_of + data_mtime）

| 字段 | 含义 | 来源 | 用途 |
| --- | --- | --- | --- |
| `as_of` | 行情快照/调用时间 | `quotes_map["__as_of__"]` → `datetime.now()` 兜底 | 标题时间戳"📊 我的持仓 (YYYY-MM-DD HH:MM)" |
| `data_mtime` | portfolio.json 最后写入时间 | `Path.stat().st_mtime` | 数据新鲜度判断；与行情时间错位时提示"持仓快照 16:15 / 行情 10:30" |

### 实际总仓位（可选）

`portfolio.json` 顶层可配置 `total_assets`（账户总资产），health_report 输出 `position_ratio`（持仓成本 ÷ 总资产 %）。未配置时不报错，仅提示无法计算实际总仓位；选股报告给新标的仓位建议时，须结合 `position_ratio` 校验实际组合仓位不超限。

### 持仓一览（明细示例）

```
📊 我的持仓 (2025-06-08 14:30)
┌──────────┬───────┬────────┬─────────┬──────────┐
│ 股票      │ 现价   │ 涨跌    │ 盈亏      │ 状态      │
├──────────┼───────┼────────┼─────────┼──────────┤
│ 宝丰能源  │ 19.20 │ +3.2%  │ +700 📈  │ 🟢 健康   │
│ 云铝股份  │ 13.80 │ -1.5%  │ -1,200📉 │ 🟡 弱势   │
└──────────┴───────┴────────┴─────────┴──────────┘
总成本: 47,500 | 总市值: 50,400 | 总盈亏: +2,900 (+6.1%)

📋 自选股 (2)
┌──────────┬────────┬────────┬────────┬──────────┐
│ 股票      │ 现价    │ 目标买  │ 目标卖  │ 状态      │
├──────────┼────────┼────────┼────────┼──────────┤
│ 云铝股份  │ 13.80  │ 12.00  │ 16.00  │ ⚪ 区间内观察 │
│ 北方华创  │ 290.00 │ 280.00 │ 360.00 │ 🟡 接近买点 │
└──────────┴────────┴────────┴────────┴──────────┘
```

自选股状态分级（`target_sell` 是**目标卖出价**，不是止损价；未持仓标的一律不出现"已破止损"）：🟢 到达买点（需技术确认）（现价 ≤ target_buy）| 🟡 接近买点（距买点 ≤5%）| ⚪ 区间内观察（target_buy < 现价 < target_sell）| 🟡 接近目标卖出价（距卖点 ≤3%）| 🟠 到达目标卖出价（现价 ≥ target_sell，超出幅度见 `over_target_sell_pct`）| ⚠️ 价位设置异常（target_sell ≤ target_buy）| ⚪ 观望（无目标价或无报价）。

> 「到达买点（需技术确认）」**不是买入信号**：触发只是必要条件，A 股实务要过大盘风偏、板块强度、个股技术确认三道关，禁止据此输出"买入/可买"。触发价落在涨跌停、一字板或停牌时，行内 `tradeable_hint` 标注「当日可能无法成交」，不能只报价位。

### 健康检查（health 模式）

**默认输出单屏摘要**，由 `PortfolioManager.health_summary_markdown(report)` 渲染（≤40 行）：

```
## 📊 我的实盘（2026-11-08 15:00）

**结论**: ⚠️ 技术破位：鹏辉能源（跌破 technical.py 判定支撑）；等 2 项集中度超阈值
**盈亏**: 总成本 128,400 | 总市值 141,200 | +12,800 (+9.97%)
**今日**: 涨 3 / 跌 2，最大拖累 鹏辉能源 -4.21%

### 需要处理（3）

- ⚠️ 技术破位：鹏辉能源（跌破 technical.py 判定支撑）
- 单标的 32.4% > 20%（柳工）
- 单行业 35.1% > 30%（锂/新能源）

**下一步**: `/portfolio health --full` 看全量明细 · `/stock sz300438 quick` 看个股

---
📅 行情 2026-11-08 15:00 | 持仓 2026-11-07 09:31 | regime_state 12分钟前
📜 免责声明：本工具非证券投资咨询业务持牌机构，输出为数据汇总与个人研判参考，不构成投资建议。
```

摘要只回答三个问题：**有没有问题 / 要处理什么 / 下一步点哪**。详细表格不默认铺开。

**告警口径**

- **破位 = 技术信号**：只有 `technical.py -j` 的 `features.breakdown=true`（或成本线 + 技术支撑同时失守）才能写"破位 / 技术破位"；仅现价 < 成本×0.95 时只写「浮亏超成本纪律线（-5%）」，**不得**写"破位"。结构化字段同时保留 `breakdown`（成本 OR 技术，兼容旧消费方）与 `breakdown_kind`（`cost` / `technical` / `both` / `""`），渲染时按 kind 分开成两段。
- 缺有效期初权益时，`protections.drawdown = None`，明确说明回撤熔断已禁用。不得用累计清仓利润加浮亏触发保护。连亏熔断与冷却期仍有效。
- **集中度按持仓只数自适应**：`top3` 仅 N≥4 检查、`top5` 仅 N≥6 检查（N=1/2/3 不报 topN 结构性告警）；单标的/行业阈值不变。结论句里"等 N 项集中度超阈值"只统计集中度类告警（保护/破位/停牌不误计入）。
- **停牌/无报价**：`--full` 持仓行带 `quote_ok` / `is_suspended`；无有效报价时状态显示「⏸ 停牌/无报价」，**不得**显示「🟢 健康」，`pnl/pnl_pct` 保持 `None`（不伪造 0）。
- **自选股行情**：自选与持仓共用同一批量行情入口（`_fetch_live_quotes_or_none` 的 codes 包含 watchlist），`--full` 自选表显示真实现价与距买点/卖点，不得恒为 0.0 / -100%。

用户指定 `--full` 或明确要完整持仓明细时，直接展开：

```
持仓健康检查 | 时间: YYYY-MM-DD HH:MM
┌─────────┬──────┬──────┬──────┬──────┬──────┐
│ 标的     │ 现价  │ 今日  │ 盈亏  │ 状态  │ 风险  │
├─────────┼──────┼──────┼──────┼──────┼──────┤
│ 宝丰能源 │ 24.59│ +0.2%│ +6090│ ✅   │ 24.0 │
└─────────┴──────┴──────┴──────┴──────┴──────┘
板块分布: 资源40% 医药0% 科技5% 避险8% 金融3.5% 现金30%
风险评级: ⚠️ 资源仓位偏重，科技偏轻
```

### 筹码/套牢排序（health 模式推荐附加段）

> 用**成本分布**回答"组合里谁的反弹被上方套牢盘压住"，用于排处理优先级。
> 批量一条命令跑完全部持仓（`--codes` 逗号串，默认按套牢盘降序）：

```bash
python3 scripts/chip_dist.py --codes <code1>,<code2>,... -j        # 默认按套牢盘排序
python3 scripts/chip_dist.py --codes <code1>,<code2> --sort rebound
```

```
筹码/套牢排序 | 时间: YYYY-MM-DD HH:MM
代码           现价  获利盘  套牢盘  需反弹   墙厚  档位
--------------------------------------------------------
sh601689      40.55     1.0    99.0    14.8   22.1  深度套牢
sh600989      22.36    20.7    79.3     4.2   49.3  筹码在脚下
```

> 现价上方无筹码密集区时（250 日新高标的，如四大行），需反弹/墙厚列显示 `-`，单股模式输出「主密集区 无」；取数失败的标的保留为行并计入表尾汇总。

- 档位：`筹码在脚下`（密集区含现价/获利盘 ≥15%）/ `上方有墙` / `深度套牢`（套牢盘 ≥97% 或需反弹 ≥15%）。
- **处理优先级**：深度套牢（墙厚、需反弹大）> 上方有墙 > 筹码在脚下。
- ⚠️ 模型推算值（三角分布+换手衰减），非交易所观测数据；阈值未经校准，仅作**相对**比较，须与 `technical.py` 的破位/支撑结论交叉验证。

### 风险预警规则

> 权威阈值表：`../_shared/references/alert-thresholds.md`（与 `portfolio-web` 后台监控共享）。

| 预警 | 条件 | 操作建议 |
| --- | --- | --- |
| 🔴 破位 | 跌破关键支撑位 | 减仓/止损 |
| 🟡 弱势 | 连续2日跑输板块 | 观察/减仓 |
| 🟢 健康 | 在支撑位上方运行 | 持有 |
| 🟢 强势 | 板块领涨+放量 | 持有/加仓 |

### 持仓技术分析交叉校验（批量诊断必跑）

> 当对持仓批量做技术分析（如逐只跑 `technical.py`）时，必须对每只股票的止损位与现价交叉校验，防止"止损价高于现价"被误读为正常止损。详见 `../_shared/references/guardrails.md` §四止损位置约束。

1. `止损价 < 现价`（`breakdown=false`）：正常，按止损位执行风控。
2. `止损价 ≥ 现价`（`breakdown=true`）：标记"已破位"，汇总表用 ⚠️ 标出破位风险、原支撑和复核条件。风险提示不等同于交易指令，数据降级时遵循结论限制。
3. 汇总段必须单独列出"已破位标的"清单。

> 校验方式：`technical.py -j` 输出的 `features.breakdown` 布尔字段为权威信号，`features.stop_loss_pct` 为负值即破位。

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