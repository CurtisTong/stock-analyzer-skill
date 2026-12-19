---
name: market
description: 大盘快评、完整复盘和盘中分时分析。用于解释今日行情、指数和板块 ETF 表现、市场宽度、风格轮动、资金流向和隔夜美股影响。指定行业的深入比较用 sector，找候选股用 screener。
version: 1.38.0
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/kline.py *) Bash(python3 scripts/sector_summary.py *) Bash(python3 scripts/market_anchor.py *) Bash(python3 scripts/market_breadth.py *) Read(./scripts/data/sector_*) Read(./scripts/data/portfolio.json) Read(./scripts/data/portfolio_example.json) Read(./methodology.md) Read(./workflow.md) Read(./skills/_shared/references/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/quote.py *) Bash(stock-analyzer scripts/kline.py *) Bash(stock-analyzer scripts/sector_summary.py *) Bash(stock-analyzer scripts/market_anchor.py *) Bash(stock-analyzer scripts/market_breadth.py *)
---

# Market Review

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

大盘复盘：指数、板块、风格、资金与后续观察条件。

## Usage

```text
/market [范围: full|quick|intraday]
```

- `quick`（默认）：3分钟快评，涨跌+最强最弱板块+一句话结论
- `full`：完整复盘，指数、板块、风格、持仓影响与后续观察条件
- `intraday`：分时复盘，大盘+关键标的5分钟走势分析

> **职责边界（去重）**：`market` 负责市场面（指数/资金/板块/风格），`portfolio` 负责持仓面（盈亏/关键价位/风控）。

## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录：`../_shared/references/script-catalog.md`

## Instructions

使用中文，输出简洁有结构。先给市场状态和操作倾向，再展开指数、板块、风格证据。涉及”今天、盘中、最新”时必须取实时数据。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。脚本 JSON 按 [market 契约](../_shared/contracts/market.schema.json) 读取，跨 skill 交接摘要按 [handoff 契约](../_shared/contracts/handoff.schema.json) 组织，保留 `data_quality`、`market_regime` 及对应标签/置信度。

## Workflow Coordination

完整链路见包根目录 `workflow.md`。本 skill 是大多数分析的上游入口：

- 下游到 `sector`：当输出强/弱板块、轮动方向或行业主题时，继续做板块全景。
- 下游到 `screener`：当用户要“找机会/选股/候选池”时，把市场状态映射为策略：进攻=`growth_momentum`，均衡=`balanced`，防守=`defensive`，价值修复=`quality_value`，急跌企稳=`turning_point`。
- 下游到 `portfolio`：当用户关心持仓影响或调仓时，交接 `market_regime`、强弱板块、风险级别。

输出必须包含 `market_regime`（进攻/均衡/防守/冰点/亢奋）和适合的下一步 skill。

### Step 1: 获取大盘数据 + 板块 ETF + 美股参考

**盘后复用**：若同一交易日已生成 `scripts/data/close_snapshot.json`（15:05 槽），优先运行 `python3 scripts/market_anchor.py --from-close-snapshot -j` 读取快照，不重复取数；快照缺失/过期/日期不符时再走下面的实时取数。`--from-close-snapshot` 失败返回 exit 2，按数据护栏标注缺口，不静默复用旧快照。

**full 模式证据**：按以下来源核对，已有同一时点的有效结果可复用，互不依赖的查询可并行。

1. `python3 scripts/market_anchor.py -j --no-portfolio` —— 锚定结论：regime/市场宽度/板块 ETF 强度/宏观/情绪周期/多时间框架（**内部已含** sh000300 行情与 K 线、宽度涨跌家数与 market_state，**无需再单独跑 `market_breadth.py`**）。耗时较长（多源串行），先启动。
2. `python3 scripts/quote.py -j sh000001,sz399001,sz399006,sh000300,sh000016,sh000905` —— 大盘全景表（anchor 只拉 sh000300，其余指数由此补齐）。
3. `python3 scripts/sector_summary.py -j --top 30` —— 板块涨跌排行（akshare 同花顺源，含净流入/领涨股/上涨家数；**板块 up_count/down_count 是宽度降级时的替代情绪证据**，见"数据降级硬约束"）。
4. 美股参考（full 模式）：`quote.py -j us:^gspc,us:^ixic,us:^dji,us:^vix,us:spy,us:qqq`。

- `intraday` 模式额外取 5 分钟 K 线（48 根）。

**数据完整性字段（P0-4b）**：`quote.py` / `kline.py` 的 `-j` 默认仍是裸数组（向后兼容），加 `--json-envelope` 才输出 `{"data_quality": {...}, "rows": [...]}`。行情域按 rows 里价格（quote 用 `price`、kline 用 `close`）为 `None`/`≤0` 的比例判级：全部缺失 = `failed`，部分缺失 = `degraded`；`status != ok` 时 `conclusions_allowed=false`，不得据此给仓位建议或"可以买/加仓"类结论。文本模式首行固定输出数据完整性行（在任何标题之前）。缺失字段一律 `null`，不得用 0 占位。

> 免责：AI 辅助生成，仅供参考，不构成投资建议。

**跨市场代码约定**：美股用 `us:` 前缀 + yfinance 符号（`us:^gspc`=标普500、`us:spy`=标普500 ETF）；港股用 `hk:` 前缀 + 数字代码（`hk:0700`=腾讯，4-5 位自动补齐）。依赖可选包 yfinance（`pip install yfinance>=0.2`）。**返回 `[]` 有两种原因，处理一致**（跳过跨市场段落并在输出中说明）：① yfinance 未安装；② **Yahoo 429 限流**（2026 年起对无认证请求常态化限流，已安装也会触发，429 时 `macro_*_source` 同步降级为 `fixture(stale)`）。不要为区分二者反复重试。

**通达信局域网数据源（可选）**：本地通达信开启 7709 端口后可 `pip install pytdx` 启用（v1.24.0 起优先级降至 quote=4/kline=5——通达信公开服务器行情命令 2026-09 已失效，未配局域网时 pytdx 默认超时；已配局域网直连的用户可在 `scripts/config/data_source.yaml` 手动调回高优先级；速度快、无限频、800 根回溯）。未安装不影响主流程。

### Step 2: 分析输出

**full模式输出结构：**

```
## 大盘全景
| 指数 | 收盘 | 涨跌 | 信号 |

## 板块涨跌排行
🔥 强势板块 | 💀 弱势板块

## 风格判断
- 大小盘分化: 上证50 vs 中证500
- 市场风格: 成长/价值/防御
- 资金流向: 流入/流出板块

## 美股参考
| 指数 | 收盘 | 涨跌% | 对 A 股影响 |
- VIX 恐慌指数解读（>20 避险情绪升温）
- 美股板块强弱对 A 股映射（如科技→半导体、银行→金融）
- 美联储政策/美债收益率对北向资金的潜在影响

## 持仓影响
| 持仓 | 今日 | 板块 | 匹配度 |

## 后续观察
- 哪些变化支持或推翻当前判断
- 关注板块与风险触发条件
- 数据日期/时间
```

持仓影响必须覆盖全部持仓；读取方式、降级处理与时间戳约束见 [数据质量与风格证据参考](references/data-quality.md)。

**quick 模式：** 突出指数、强弱板块和市场判断，保留数据缺口与风险提示。

**intraday模式：** 额外获取关键标的5分钟K线做分时分析

### Step 3: 风格信号库

用上证 50 与中证 500 比较大小盘，用行业 ETF 与市场宽度区分局部轮动和普遍修复。板块背离、避险资产走强等可有多种解释，列出能区分它们的证据。只有实际回测覆盖相同条件时才给出历史胜率或持续期。

## Guardrails

- 不要虚构成交额、融资余额等脚本无法直接提供的数据；如用户需要，说明当前工具未覆盖或另行查询。北向资金净流入：东财源已下线，新浪源可用（`northbound_pricer` 消费）；拉取失败时自动降级为 `direction: unknown` + degraded 标记，此时不要引用北向数据。
- 若市场休市，明确说明行情数据可能是上一交易日。
- 输出建议按”进攻/均衡/防守”分层，不给无条件满仓或清仓指令。
- 美股/港股参考依赖 `yfinance` 包；未安装（`NOT_HANDLED`）或 Yahoo 429 限流（返回 `[]`）时，`market full` 应**自动跳过跨市场段落**而不是失败——输出中说明"跨市场参考不可用（yfinance 未安装 / Yahoo 限流）"，不要硬塞假数据，也不要反复重试拉取。

### 降级、时间戳与风格证据

宽度/涨跌停缺失、跨源时间差和风格/资金流证据的详细硬约束见 [数据质量与风格证据参考](references/data-quality.md)（按需加载）。摘要：`conclusions_allowed=false` 时只保留事实与缺口；`fixture`/`fixture(stale)` 不作为现时行情；价格信号与资金流信号分开表述，禁止从价格反推资金意图。

- 任何含"买/卖/止损/仓位/介入/规避"结论的输出，最末行**必须**附带免责声明：「本工具为量化研判参考，不构成投资建议，据此操作风险自负」——与 output-template.md 的"卡片下斜体 + 护栏条 + 页脚"三处冗余保持同一措辞。
