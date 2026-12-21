# <img src="docs/assets/icon.svg" alt="stock-analyzer-skill" width="32" height="32" align="absmiddle" /> stock-analyzer-skill

面向 A 股个人投资者的 AI 投资研究与组合风控工作台。你可以在 Claude Code、Codex 或 DeepSeek Harness 中直接提问，也可以使用 `/portfolio`、`/market` 等 12 个斜杠命令。

- **已有持仓**，用 `/portfolio health` 查看报价是否齐全、仓位是否集中、哪些风险需要优先核对。
- **先看市场**，用 `/market quick` 查看主要指数、个股涨跌分布和行业表现。
- **研究一家公司**，用 `/stock sh600519 quick` 查看关键证据、主要风险和下一步观察条件。

[项目定位](docs/positioning.md)将“每天 10 分钟做完 A 股持仓体检与复盘”作为日常阅读和核对的设计目标。首次安装、数据重试、完整研究和回测另计。

**所有结果仅供研究参考，不构成投资建议。工具不会代你下单，也不承诺收益。**

[![Version](https://img.shields.io/badge/version-1.39.0-2563eb?style=flat-square)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-3.11+-3776ab?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-f59e0b?style=flat-square)](#许可)
[![Deps](https://img.shields.io/badge/python_deps-stdlib_%2B_pyyaml-10b981?style=flat-square)](pyproject.toml)
[![Skills](https://img.shields.io/badge/skills-12-8b5cf6?style=flat-square)](#-12-个-skill-速查)

[快速开始](#快速开始) · [两个日常入口](#-两个日常入口) · [报告示例](#报告示例) · [专家圆桌](#专家圆桌) · [命令速查](#-12-个-skill-速查) · [常见问题](#常见问题) · [文档导航](#文档导航)

<a id="-30-秒上手"></a>

## 快速开始

需要 **Python 3.11+ 和 PyYAML 6.0+**。以下示例适用于 macOS 和 Linux。已有可用的虚拟环境时，可以跳过创建环境的步骤。

### 1. 在终端准备环境

```bash
python3 --version
git clone https://github.com/CurtisTong/stock-analyzer-skill.git
cd stock-analyzer-skill
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'PyYAML>=6.0'
```

### 2. 让客户端加载技能

| 客户端 | 操作 |
| --- | --- |
| Claude Code 或 Codex | 在项目根目录运行 `./install.sh`，完成后重启客户端。脚本会创建技能链接并尝试初始化股票池 |
| DeepSeek Harness | 直接打开仓库根目录，客户端会读取 `.dsh/skills/` 中的项目入口 |
| Claude Code 插件 | 也可通过[本地插件市场](docs/quick-start.md#在客户端加载技能)安装，或运行 `npm install -g stock-analyzer-skill`，由安装程序尝试注册插件 |

选择一种方式即可。在客户端的 `/` 菜单或 `/stock-help` 中看到 12 个 skill 后，再检查能否获取行情。插件安装的命令可能带有插件名前缀。

### 3. 在对话框中运行第一次查询

```text
/market quick
```

也可以直接问“今天指数上涨，个股也普遍上涨了吗？”阅读报告时，先核对行情时间和覆盖范围，再看上涨、下跌的股票各有多少。若缺少涨跌家数，仅凭指数涨幅无法判断市场整体表现。

如果没有收到行情，在终端运行 `python3 scripts/quote.py sh600989` 检查单股报价。安装步骤和故障排查见[快速入门](docs/quick-start.md)。

## 🎯 两个日常入口

| 命令 | 先看什么 | 接下来可以做什么 |
| --- | --- | --- |
| `/portfolio health` | 核对实盘、模拟盘或示例持仓，再看报价覆盖、集中度和风险提示 | 用 `/portfolio health --full` 查看持仓明细和自选股 |
| `/market quick` | 对照指数涨跌、市场宽度和板块强弱。市场宽度反映有多少股票参与了这轮涨跌 | 用 `/sector 消费 compare` 比较同一板块内的公司，或用 `/market full` 查看市场风格和资金变化 |

收盘后可用 `/portfolio daily` 一次查看持仓风险、近期收益贡献和压力测试。日报按**当前持仓权重**回看区间表现，期间的买卖、现金流和费用请以账户流水为准。加 `--virtual` 可查看模拟盘。

## 核心能力

| 任务 | 命令示例 | 如何理解结果 |
| --- | --- | --- |
| 单股快评 | `/stock sh600519 quick` | 提取影响判断的证据和主要风险。省略模式时默认使用快评 |
| 完整分析 | `/stock sh600519 full` | 从基本面、估值、技术面、板块和风险收益比五个角度，逐项说明依据、反例及判断失效的条件 |
| 比较长短线观点 | `/stock sh600519 debate` | 对照两组专家的理由、投票和分歧，检查哪些假设需要继续验证 |
| 筛选候选股 | `/screener --strategy quality_value --top 5` | 查看筛选范围、剔除原因和排名。入选只说明符合本次筛选条件 |
| 检验策略 | `/backtest --strategy balanced --days 60 --benchmark sh000300` | 对比策略与沪深 300 的历史表现，同时检查成本、最大回撤和样本范围 |

各项技能使用当前会话模型。脚本获取数据、计算指标，模型负责解释结果。报告中的数据完整性提示会说明缺失项及其影响。若 `conclusions_allowed=false`，只列出可核实的事实、影响和待核项，暂缓方向判断。

## 报告示例

下列动图演示操作流程，界面与数据来自历史版本。当前报告按[输出模板](skills/_shared/references/output-template.md)组织。阅读时请以本次查询的时间、来源和覆盖范围为准。

### 单股快评

![单股快评演示](docs/assets/stock-quick.gif)

例如，若快评显示“估值处于近五年较低水平，但盈利增速放缓”，可以继续问“估值下降有多少来自盈利预期变化？与同行相比是否仍然偏低？”用 `/stock sh600519 full` 查看估值口径、同行对照和相反证据。

<details>
<summary>查看市场复盘演示</summary>

![市场复盘演示](docs/assets/market-quick.gif)

观察指数和个股表现是否一致，再对照领涨板块。若涨幅主要来自少数行业，复盘时应单独说明这些行业的影响。

</details>

<details>
<summary>查看专家圆桌演示</summary>

![专家圆桌历史版本演示](docs/assets/stock-debate.gif)

早期动图中展示了 16 份专家档案。现行圆桌由 8 位活跃专家参与，另外 8 份历史档案保留供研究参考。

</details>

更多示例见[演示动图](docs/assets/)和[贵州茅台研究演练](docs/tutorials/walkthrough-600519.md)。在终端运行 `bash scripts/demo.sh --dry-run` 可预览演示命令。去掉 `--dry-run` 会实际执行查询、回测，并写入本地策略记录和快照。

<a id="-16-份专家人设招牌功能"></a>

## 专家圆桌

`/stock sh600519 debate` 用 8 个模拟研究角色分析同一只股票。长线组侧重公司质量和估值，短线组侧重市场情绪和趋势。可以在命令末尾加 `长线` 或 `短线`，只查看其中一组。

| 分组 | 研究角色 | 重点问题 |
| --- | --- | --- |
| 长线 | [林奇](experts/lynch.md) | 盈利增长能否支撑当前估值？ |
| 长线 | [索罗斯](experts/soros.md) | 宏观趋势与市场预期如何相互影响？ |
| 长线 | [价值机构锚](experts/value_institution.md) | 盈利质量如何，估值是否留有安全边际？ |
| 长线 | [行业专家](experts/sector_specialist.md) | 公司的经营指标在同行中处于什么水平？ |
| 长线 | [风控官](experts/risk_manager.md) | 持仓集中度和潜在损失是否可控？ |
| 短线 | [题材龙头](experts/topic_leader.md) | 板块热度能否延续，个股表现是否领先？ |
| 短线 | [情绪技术](experts/emotion_tech.md) | 市场情绪与价格走势是否相互印证？ |
| 短线 | [动量派](experts/momentum_trader.md) | 趋势是否持续，哪些变化表明动量减弱？ |

例如，长线组认可盈利质量，短线组却观察到量价走弱。这两个判断可以同时成立。复核时分别跟踪下一期经营数据和近期成交量，避免把票数当成上涨概率。详见[汇总规则](experts/decide.md)和[专家档案](experts/README.md)。

正式 `debate` 命令在数据允许时会记录预测，供后续校准。只想试算时，可直接说“请长短线专家讨论贵州茅台，不记录预测”。样本不足时，历史命中率不具备参考价值。

## 常用研究流程

| 场景 | 操作顺序 |
| --- | --- |
| 排查持仓异常 | 先看 `/portfolio health`，再对异常持仓运行 `/stock sh600519 quick`。请将示例代码替换为实际持仓代码 |
| 从行业筛选公司 | 用 `/sector 消费 overview` 了解板块，再用 `/screener --sector 消费 --strategy quality_value --top 5` 筛选，逐一核对入选原因 |
| 比较同业表现 | 用 `/sector 消费 compare` 对比核心公司，留意财报期间和估值口径是否一致 |
| 研究一家企业 | 用 `/research financial 分析贵州茅台的财务质量` 检查利润和现金流，再用 `/research report 贵州茅台投资价值研究` 汇总证据与风险 |
| 评估隔夜市场影响 | 用 `/market full` 查看可用的美股收盘和波动率数据，开盘后用 `/market intraday` 核对 A 股实际表现 |

[工作流指南](workflow.md)介绍了 12 个 skill 完整衔接时需要核对的数据与判断条件。

## 📋 12 个 Skill 速查

下表给出可在对话框中使用的示例。点击技能名称可查看参数和使用限制。

| 技能 | 示例 | 用途 |
| --- | --- | --- |
| [portfolio](skills/portfolio/SKILL.md) | `/portfolio health` | 检查持仓、查看组合日报、管理自选股 |
| [market](skills/market/SKILL.md) | `/market quick` | 快速复盘、完整复盘或查看盘中变化 |
| [stock](skills/stock/SKILL.md) | `/stock sh600519 full` | 单股快评、五层分析或专家圆桌 |
| [stock-technical](skills/stock-technical/SKILL.md) | `/stock-technical sh600519` | 分析趋势、量价和技术指标 |
| [sector](skills/sector/SKILL.md) | `/sector 消费 compare` | 分析板块、比较公司或筛选板块内个股 |
| [screener](skills/screener/SKILL.md) | `/screener --strategy balanced --top 5` | 管理股票池，按 6 种策略之一筛选候选股 |
| [backtest](skills/backtest/SKILL.md) | `/backtest --all --benchmark sh000300` | 比较策略的历史收益、风险和基准表现 |
| [research](skills/research/SKILL.md) | `/research financial 分析贵州茅台` | 财务建模、现金流折现估值或完整研究报告 |
| [portfolio-web](skills/portfolio-web/SKILL.md) | `/portfolio-web --virtual` | 在本机浏览器中管理模拟持仓 |
| [portfolio-natural](skills/portfolio-natural/SKILL.md) | “帮我核对刚才这笔模拟加仓的记录” | 将口语描述转换为持仓操作，确认后记账 |
| [learn](skills/learn/SKILL.md) | `/learn 什么是最大回撤` | 解释投资术语、指标和用法 |
| [stock-help](skills/stock-help/SKILL.md) | `/stock-help` | 按任务查找命令和示例 |

统一的输出规范对 12 个 skill 自动生效。研究报告保留数据来源、时间和风险提示，具体字段随任务而异。证券简称相近时，请用带交易所前缀的代码，例如 `sh600519`（沪市）或 `sz000858`（深市）。

### 扩展查询与数据记录

| 需求 | 使用方法 | 注意事项 |
| --- | --- | --- |
| 复核投资假设 | `/stock sh600519 thesis --status due` | 列出已到期的判断、失效条件和已记录的证据，只读查询 |
| 对比新旧财报 | `/research earnings sh600519` | 分开查看单季环比、单季同比和累计同比，核对非经常性损益与现金流 |
| 核对卖出盈亏 | `/portfolio ledger --virtual` | 按卖出日和证券汇总录入的成交，列出未纳入的流水和原因 |
| 检验选参效果 | `/backtest --walk-forward --train-weights` | 每轮只用训练期选择权重，在随后不重叠的测试期评估一次 |
| 查询历史估值 | `/stock sh600519 valuation --as-of 2026-12-11` | 按 3、5、10 年对比 PE-TTM、PB 和滚动股息率。需提供日估值文件或具备 Tushare Pro 权限 |
| 回放完整净值 | `/portfolio nav --input tests/fixtures/portfolio_nav.json --virtual` | 仓库内的合成示例，逐日核对买卖、分红、费用和出入金 |
| 核对风险预算 | `/portfolio risk-budget --days 120` | 以当前持仓市值为权重分解波动风险，限额可自行设置 |
| 复核专家表现 | `/stock calibration --market-state 震荡 --horizon medium` | 查看按预测环境和期限分组的已结算样本，样本不足时权重保持 1 |
| 还原历史成分 | `/backtest --universe-history .local-research/universe.json` | 用户提供带生效日和可知日的成分记录，逐次调仓核对历史范围 |
| 查看市场情绪 | 在对话框使用 `/screener --full --show-sentiment` | 将个股情绪参考列作为筛选结果的参考信息 |
| 保存和查看情绪快照 | 在终端执行 `python3 scripts/sentiment_panel.py refresh`，再执行 `python3 scripts/sentiment_panel.py show` | `refresh` 会联网并保存当日快照。分析连续变化需要积累多个交易日的数据 |
| 核对公司事件 | 在终端执行 `python3 scripts/events.py sh600519` | 查看财报披露、分红和限售解禁。事件源不可用时，需另行核实公告 |
| 附加历史回测 | 在对话框使用 `/stock sh600519 --with-backtest` | 查看近 60 日的回测指标，注意样本长度和回撤 |
| 跨设备同步校准记录 | 在终端执行 `python3 scripts/calibration_sync.py --auto` | 需先配置 GitHub CLI 认证。按预测 ID 合并并检测冲突（不使用条数覆盖）；校准库含个人预测历史，仅使用私人 Gist，使用前请确认同步范围 |

个人台账和研究输入可保存在本机 `.local-research/` 目录，Git 和 npm 均排除该目录。示例文件只随源码提供。数据格式及限制见 [API 参考](docs/api-reference.md)。

## 常见问题

### 可以离线使用吗？

`/screener init default` 可以离线初始化内置股票池，无需 API 密钥。股票池只提供候选范围。查询最新行情和财报仍需要联网。要更新板块清单，用 `/screener init force`。要筛选全市场，先运行 `/screener init full-market`，再运行 `/screener --full-market --top 10`。

### 怎样录入持仓？

首次练习可在对话框输入 `/portfolio add sh600989 1000 18.50 --virtual`，按提示核对后，用 `/portfolio health --virtual` 查看模拟持仓。重复录入同一股票会增加持股数量。实盘与模拟盘分别保存在本地，示例持仓仅用于演示。

也可以在终端运行 `python3 scripts/portfolio_web.py --virtual`，按启动提示访问[本地持仓页面](http://127.0.0.1:8765/)。该命令使用模拟盘。请勿分享访问令牌或包含令牌的地址。

### 为什么报告缺少数据？

先看报告中的缺失标的、数据时间和降级原因。以下终端命令分别检查配置、报价和财报。

```bash
python3 scripts/monitor.py --sources -j
python3 scripts/monitor.py --probe --code 600519 --domain quote -j
python3 scripts/finance.py -c 600519,000001 --periods 4 -j --json-envelope
```

`--sources` 只查看配置和熔断状态。`--probe` 会发送真实请求，支持 `quote`、`kline` 和 `finance`。批量查询财报时，可从 `finance_meta` 查看每只股票实际取得的报告期数及待核原因。

### 如何查看和清理缓存？

在终端运行 `python3 scripts/monitor.py --cache` 查看缓存状态。需要清理过期缓存时运行 `python3 scripts/monitor.py --cleanup`。

### 如何卸载？

在仓库根目录运行 `./uninstall.sh`，移除指向本项目的技能链接并尝试清理插件市场注册。`./uninstall.sh --all` 还会逐项询问是否清理 npm 全局包和运行缓存。仓库自带的 `.dsh/skills/` 会保留。清理项目目录前请先备份自己的持仓和研究记录。

## 已知限制

- **数据时效**受上游接口和披露频率影响。切换到备用源可提高可用性，单次返回的数据仍需核对来源和统计口径。项目不提供逐笔行情或高频交易执行。
- **筛选结果**取决于股票池、过滤条件和策略权重。选股脚本默认总时限为 1800 秒，超时后退出，不返回部分名单。
- **历史回测**受样本、交易成本和信息披露时间影响。回测按法定披露截止日筛选财报，非标准报告期采用 90 天延迟。缺失或无法解析的报告期仍可能引入前瞻偏差。`in_sample` 表示结果仍属样本内表现，详见[策略验证](docs/strategy-validation.md)。
- **可选数据源**需要额外依赖。例如，获取美股参考数据需要 `yfinance`。可用的扩展依赖见 [pyproject.toml](pyproject.toml)。

## 项目架构

`skills/` 定义各类任务的调用方式和输出要求。[脚本目录](skills/_shared/references/script-catalog.md)列出可直接运行的命令。主要实现位于以下目录。

| 目录 | 职责 |
| --- | --- |
| `scripts/business/` | 单股分析、筛选等业务流程 |
| `scripts/fetchers/` | 从不同来源获取行情、K 线和财报等数据 |
| `scripts/common/` | 网络请求、缓存、限流和异常处理 |
| `scripts/config/`、`scripts/data/` | 评分配置、数据源配置、股票池与本地数据 |
| `scripts/strategies/`、`scripts/technical/` | 策略权重、因子和技术指标 |
| `scripts/portfolio/` | 持仓管理与本地网页服务 |
| `experts/` | 各研究角色的分析规则、投票与校准 |

数据获取模块包含 40 个 fetcher 类，覆盖行情、K 线、财报、历史估值等 12 个数据域。按继承关系划分，核心故障转移链 38 个类直接继承 `BaseFetcher`，其余 2 个类间接继承。架构表中的“核心链 38”统计的是实现类数量，同一家数据提供方可以对应多个类。详见[产品架构](docs/product-architecture.md)。

历史测试记录（2026-12-20）为全量 5762 passed / 0 skipped（13 项 network 标记未运行）。自动化测试检验程序行为，策略表现需另行验证。

## 文档导航

| 阅读目的 | 推荐文档 |
| --- | --- |
| 安装、日常使用与故障排查 | [快速入门](docs/quick-start.md) · [使用者指南](docs/user-guide.md) · [完整文档索引](docs/INDEX.md) |
| 理解指标与研究方法 | [分析方法及术语](methodology.md) · [策略验证](docs/strategy-validation.md) · [专家档案](experts/README.md) |
| 开发与集成 | [开发者指南](docs/developer-guide.md) · [API 参考](docs/api-reference.md) · [产品架构](docs/product-architecture.md) |
| 贡献与发布 | [贡献指南](CONTRIBUTING.md) · [发布流程](docs/release-process.md) · [变更日志](CHANGELOG.md) |

遇到问题可在 [GitHub Issues](https://github.com/CurtisTong/stock-analyzer-skill/issues) 提交复现步骤和脱敏后的报错信息。已安装 mdBook 的用户可用 `mdbook build docs` 构建本地文档站。

## 许可

本项目以 [MIT License](LICENSE) 开源，© 2026 curtis。第三方数据源各自适用独立的使用协议。商用或再分发数据前，请逐一核对[数据源使用条款](docs/data-source-license.md)。

**v1.39.0** · 2026-12-20 · 最后更新见 [CHANGELOG.md](CHANGELOG.md)
