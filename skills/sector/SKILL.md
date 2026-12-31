---
name: sector
description: 行业和主题板块分析。用于查看行业景气、板块轮动与相对强度、识别龙头或对比同业标的。按量化条件筛出候选时联用 screener，单只股票深度判断用 stock。
version: 1.40.1
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/sector.py *) Bash(python3 scripts/sector_etf_strength.py *) Bash(python3 scripts/sector_summary.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/screener.py *) Read(./scripts/data/sector_*) Read(./workflow.md) Read(./skills/_shared/references/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/quote.py *) Bash(stock-analyzer scripts/sector.py *) Bash(stock-analyzer scripts/sector_etf_strength.py *) Bash(stock-analyzer scripts/sector_summary.py *) Bash(stock-analyzer scripts/stock.py *) Bash(stock-analyzer scripts/screener.py *)
---

# Sector Analysis

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

板块深度分析——标的对比+多空博弈+配置建议。

## Usage

```text
/sector <板块名称> [模式: overview|compare|stock]
```

- `overview`（默认）：板块全景，核心标的+估值+走势+轮动位置
- `compare`：板块内标的横向对比，选出最优
- `stock`：板块内指定个股深度分析

示例：

- `/sector 机器人` — 机器人板块全景
- `/sector PCB compare` — PCB板块标的对比
- `/sector 医药 stock 恒瑞医药` — 医药板块内恒瑞分析

## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录：`../_shared/references/script-catalog.md`

## Instructions

使用中文，重点突出对比和结论。先判断板块状态和首选标的，再解释数据依据。板块名称不在内置库时，先说明需要自行识别核心标的，不要编造代码。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。跨 skill 交接按 [handoff 契约](../_shared/contracts/handoff.schema.json) 输出 `sector_view`；若同时给出配置评级，按 [sector 契约](../_shared/contracts/sector.schema.json) 的 `view` 字段单独标注，不混用两种口径。

## Workflow Coordination

完整链路见包根目录 `workflow.md`。本 skill 位于 `market` 和 `screener`/`stock` 之间：

- 上游来自 `market`：接收强弱板块、市场风格和风险偏好。
- 下游到 `screener`：需要从板块里挑候选时，传递板块名称、核心标的池、推荐策略。
- 下游到 `stock`：用户指定板块内个股或需要深挖首选标的时，传递同业比较结论。
- 下游到 `portfolio`：用户问配置比例时，传递板块仓位上限、替代板块和退潮信号。

行业概览区分景气和交易强弱；轮动证据充分时给 `sector_view`。需要筛选或比较时再列候选与风险，证据不足时说明缺口。

### Step 1: 获取板块数据

先查 `scripts/data/sector_stocks.json` 和 `scripts/data/sector_etf.csv`，再按 `../_shared/references/script-catalog.md` 获取核心标的行情+财务+K 线（脚本支持 `-j` JSON 排序）。

`sector.py -j` 按查询范围去重成分，顶层 `data_quality` 报告总覆盖率，按代码查询时各板块另有自己的 `data_quality`。核对 `missing_codes` 和 `row_counts`。报价全缺为 `failed`，部分缺为 `degraded`。`conclusions_allowed=false` 时只报告事实、影响与待核项。报价完整仍需单独检查财务覆盖率。`technical.py -j` 的 K 线或特征缺失时按其完整性标记降级，缺失字段不得用 0 占位。

> 免责：AI 辅助生成，仅供参考，不构成投资建议。

**板块涨跌幅排行榜**：`python3 scripts/sector_summary.py -j --top 30 [--sector 医疗服务]`（数据源 akshare 同花顺 → 东财 push2 → 降级 `source: "none"`；覆盖度高于 sector_etf.csv 的 22 个 ETF）。
**多周期主题强度**：`python3 scripts/sector_summary.py --multi-horizon -j [--sectors 半导体,消费,银行]`（1/5/10/20 日涨幅、20 日相对沪深 300 超额与启动/主升/退潮判定，同花顺失败自动降级行业代理 ETF）。任一板块走 ETF 代理降级时 `data_quality.status="degraded"`、`conclusions_allowed=false`，只报告事实与缺口，不给出方向性阶段结论。

### Step 2: 板块分析框架

**overview模式：**

| 分析维度 | 内容                    |
| -------- | ----------------------- |
| 板块定位 | 赛道空间+增长逻辑       |
| 核心标的 | 5-10只，PE/ROE/增速对比 |
| 估值水平 | 板块平均PE vs 历史分位  |
| 近期走势 | 5日/10日涨跌+量能       |
| 轮动位置 | 启动/主升/高潮/退潮（由 market 模块 `market_anchor` 的轮动强度/位次差提供，sector 单模块不产出） |

**compare模式：**

```
| 标的 | PE | ROE | 增速 | 毛利率 | 今日 | 评分 |
| --- | --- | --- | --- | --- |
| 标的A | 14  | 25%  | +50% | 35%    | +2%  | A  |
| 标的B | 45  | 8%   | +20% | 28%    | -1%  | B  |
```

输出：可比口径、关键差异、相对优势及失效条件。

**stock模式：** 调用 `/stock` 的五层分析框架

如果用户要求板块内指定个股，直接复用 stock skill 的五层框架，但增加“与板块内其他核心标的比较”。

### Step 3: 配置分析（用户要求时）

- 板块占组合建议比例
- 首选/次选/回避标的
- 观察条件与风险边界

**回避名单分类**：回避理由需按证据等级区分，不得把"未深度分析"当成"基本面走坏"：

| 回避理由类型 | 判定标准 | 处置 |
| --- | --- | --- |
| 硬性回避 | 财务造假嫌疑、退市风险、重大违规、连续巨额亏损且无改善 | 直接列入回避 |
| 基本面走弱 | ROE/净利/毛利率同步下滑 ≥2 期，且有行业层面佐证 | 回避 + 说明恶化路径 |
| **业绩反转陷阱** | 单期扣非大幅下滑但缺深度分析（未核行业地位/产品结构/产能进度） | 标记"**观察**"而非"回避"，并附反转触发条件清单（如：价格/毛利率企稳、产能投放落地、订单/合同负债回升、环比扭亏），达标前不纳入首选 |

> 例外：若已对标的做过财务建模（`/research financial`）确认恶化是趋势性的，可升级为"回避"并在理由中注明依据。

### Step 4: 常用板块标的库

| 板块       | 核心标的                                                 |
| ---------- | -------------------------------------------------------- |
| 机器人     | 绿的谐波、汇川技术、埃斯顿、昊志机电、双环传动、伟创电气 |
| PCB/AI算力 | 胜宏科技、沪电股份、深南电路、生益科技、兴森科技         |
| 医药       | 恒瑞医药、药明康德、迈瑞医疗、片仔癀                     |
| 新能源     | 宁德时代、亿纬锂能、鹏辉能源、阳光电源                   |
| 资源       | 云铝股份、洛阳钼业、华友钴业、宝丰能源、中国神华         |
| 消费       | 贵州茅台、五粮液、伊利股份、海天味业                     |
| 金融       | 招商银行、中信证券、国泰海通                             |
| 科技       | 海康威视、兆易创新、中芯国际                             |

## Guardrails

- 板块结论必须区分“行业基本面”和“交易轮动”，不要把短线涨跌直接等同长期景气。
- 对无法确认的主题概念，明确标注“标的库未覆盖”并使用用户给出的标的。
- 不要给出确定性涨幅目标；用情景区间、触发条件和止损位表达。

- 任何含"买/卖/止损/仓位/介入/规避"结论的输出，最末行**必须**附带免责声明：「本工具为量化研判参考，不构成投资建议，据此操作风险自负」——与 output-template.md 的"卡片下斜体 + 护栏条 + 页脚"三处冗余保持同一措辞。
## 辅助专家引用

行业差异化阈值（消费/科技/医药/周期/金融 5 大类 ROE/PE/毛利率/增速门槛）参考 [experts/sector_specialist.md](../../experts/sector_specialist.md) 与 [methodology.md §二.6](../../methodology.md#二五层分析框架)；周期股 PE 反向逻辑（顶部前 PE 高为买入信号）见 [experts/sector_specialist.md](../../experts/sector_specialist.md) §决策逻辑。
