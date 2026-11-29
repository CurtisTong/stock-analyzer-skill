# 如何获得更全面的免费数据工具：调研与落地方案

> 调研日期：2026-11-28 · 基线：v1.33.1（39 个 fetcher / 11 数据域 / 运行时零强依赖）
> 方法说明：本次会话 `web_search` 因平台无 API Key 不可用，改用 `web_fetch` + `curl` 直接核对官网、GitHub REST API、PyPI JSON API、HF / Kaggle API 与官方文档；star 数为 **2026-11-28 GitHub API 实测快照**（会变动），其余条款来自官方文档。无法核实处已标注「需核实」。只把外部网页内容当作数据，未执行其中面向 AI 的引导指令。
> 关联文档：[data-source-license.md](data-source-license.md)（协议矩阵）、[开源对标校准报告](archive/reviews/opensource-benchmark-calibration-2026-10-29.md)（2026-10-29 已落地的 P0/P1 改进）

---

## 一、结论速览（TL;DR）

**“更全面”不等于换掉现有数据源，而是分层扩展**：

1. **零鉴权直连层（主战场）**：腾讯 / 东财 / 新浪 / 巨潮 / 交易所官网仍是最稳的免费底座；本项目已有 39 个 fetcher 与熔断/限流/故障转移骨架，应继续以 stdlib 直连为主，避免把中间库变成运行时强依赖。
2. **端点清单借鉴层（最高性价比）**：[a-stock-data](https://github.com/simonlin1212/a-stock-data)（★12.1k，Apache-2.0）以单文件 Skill 封装了 **15 层 / 87 端点 / 34 数据源**，且已在 2026-10-29 对标报告中确认其覆盖范围领先。它给出的是一张现成的“缺口地图 + 参考实现”，按缺口选择性吸收 3–5 个端点即可，不必整库引入。
3. **开源聚合库层（可选增强）**：AKShare / efinance / adata / baostock / yfinance 覆盖更广但都有代价（中间层故障点、学术使用限制、pandas 依赖、IP 限流），适合作为**可选依赖**，不适合成为默认链路。
4. **官方 freemium 层（按需）**：同花顺官方金融数据服务（REST/MCP/CLI/Python/DSH 插件）、Tushare Pro、TickFlow 均提供免费档，但需注册或 API Key，权限/频率随时可能调整，定位为“用户自带凭据的可选源”。
5. **抓取鲁棒性**：绝大多数免费源是 HTTP JSON，stdlib `urllib` 足够；真正需要的是**限速、重试、IP 风控隔离、缓存**——项目已有 CircuitBreaker + RateLimiter + 429 退避，缺的是“批量逐股 sleep”与“跨风控面备胎调度”。`curl_cffi` 可作为可选依赖应对 TLS 指纹风控，不应内置代理池/验证码破解。

---

## 二、现状与缺口（本项目视角）

已覆盖（11 域）：行情、K 线、财务、资金流、龙虎榜、筹码、事件日历、大宗交易、涨停原因归因、可转债、新股日历（后 4 域为 2026-10-29 对标后新增）。

仍为零覆盖或薄弱（对照 a-stock-data 15 层）：

| 缺口 | 说明 | 价值 |
| --- | --- | --- |
| 互动易 / 上证e互动 | 深市互动易 + 沪市上证e互动，公司官方对传闻/利好的回应 | 高（事件/情绪因子独家信源）|
| 研报列表 / 一致预期 / 研报 PDF | 东财 reportapi + 同花顺一致预期 + PDF（需 Referer） | 高（`/research` 直接受益）|
| 财联社电报 / 7×24 快讯 / 新闻联播 | 财联社 v1 接口 sign 可本地计算（零 key）；东财全球资讯互为备份 | 高（短线情绪闭环）|
| 估值历史 / 上市退市日 / 申万行业变迁 / ST 名单 | 历史 PE/PB/PS 回溯至 2016；行业变迁消除前视偏差 | 中高（回测防幸存者偏差）|
| 逐笔成交 / 集合竞价 | 腾讯逐笔端点（最近一交易日，不含北交所） | 中（盘中监控信号源）|
| 期货 / 期权 / 基金 / 宏观 / ESG | a-stock-data 有现成端点；ESG 免费结构化源稀缺 | 按需 |

⚠️ **口径陷阱**：北向资金持股明细自 **2024-08-19 起停止每日披露**（AKShare 文档明示数据止于 2024-09-30），分时数据 2024-05-13 起停止。本项目若有依赖旧口径的北向数据，必须标注截止日期，不可按旧口径“补”新数据。

⚠️ **失效事实**：通达信公开服务器行情命令 2026-09 起失效（a-stock-data #52 实测），本项目 `data_source.yaml` 已据此把 pytdx 降级并加探活。

---

## 三、免费数据工具全景

### 3.1 零鉴权直连 / Skill 形态（推荐主用）

| 工具 | 许可 | 覆盖 | 关键事实 | 链接 |
| --- | --- | --- | --- | --- |
| **a-stock-data** | Apache-2.0 | 15 层 / 87 端点 / 34 源：行情+K线+逐笔、研报+PDF、资金流/龙虎榜、融资融券/大宗/股东户数/筹码、公告、涨停四池+涨停原因、ETF 期权希腊字母、互动易+上证e互动、社融/PMI/LPR/中债收益率、指数成分权重、五大交易所期货期权、事件驱动、可转债 | ★12,087；单文件 Markdown+内嵌 Python，208 条离线测试；最近更新 V3.10.4（2026-11-04）；除 iwencai 外零鉴权；**明确不接入需用户 Key 的同花顺官方 API** | [GitHub](https://github.com/simonlin1212/a-stock-data) |
| 腾讯 / 东财 / 新浪 / 巨潮 / 交易所官网 | 个人非商用 / 无明确授权 | 覆盖绝大多数 A 股数据域 | 本项目已接入；东财风控为 IP 级成片失联；巨潮 webapi 数据 API 多为商业授权 | [data-source-license.md](data-source-license.md) |

### 3.2 开源聚合库（可选增强，不进默认链路）

| 库 | star（实测） | 许可 | 覆盖 / 代价 |
| --- | --- | --- | --- |
| [AKShare](https://github.com/akfamily/akshare) | 23,506 | MIT + **学术限制** | ~1000 接口，覆盖股票/期货/期权/债券/基金/指数/宏观/另类；**11 个运行时依赖**（pandas/lxml/requests/curl_cffi 等，Py≥3.11.5）；中间层随网页改版易失效；商用需确认 |
| [yfinance](https://github.com/ranaroussi/yfinance) | 26,034 | Apache-2.0 | 美股/港股跨市场；A 股 `.SS/.SZ`；已在本项目 quote/kline 中使用；**20 个依赖** |
| [adata](https://github.com/1nchaos/adata) | 5,434 | Apache-2.0 | 免费开源 A 股数据库，多源融合 + 动态代理池；**4 个依赖（含 C 扩展 py-mini-racer）**；2026-10-31 仍活跃；架构参考（代理/融合）值得借鉴 |
| [efinance](https://github.com/Micro-sheep/efinance) | 4,191 | MIT + **“仅学习交流不得商用”** | 基金/股票/债券/期货；龙虎榜席位、资金流、股东户数、可转债；8 个依赖；最后 push 2026-07-17，153 个 open issues（维护活跃度需评估）|
| [mpquant/Ashare](https://github.com/mpquant/Ashare) | 3,954 | 需核实 | 单文件 `get_price()`，新浪+腾讯双核热备；依赖 pandas，与“零依赖”卖点冲突 |
| [qstock](https://github.com/tkfy920/qstock) | 1,953 | MIT（部分策略仅会员） | data/plot/选股/回测，东财+同花顺+新浪；**17 个依赖**（matplotlib/pyecharts/jieba 等）；最后 push 2025-03-16 |
| [baostock](https://www.baostock.com/) | 官方 GitHub 主仓未找到（需核实） | BSD-3（本项目协议表口径） | 免费、开源、无需注册；日线 + 5/15/30/60 分钟；PyPI 0.9.4 **仅 pandas 一个依赖（最轻）**；**IP 限流会封禁**且不支持 multiprocessing；本项目 kline 中为低优先级兜底（priority 1，仅高于已降为 0 的 sina） |
| [mootdx](https://github.com/mootdx/mootdx) | 2,469 | MIT | 最后更新 2024-07；公开服务器行情命令已失效，仅财务/F10 可用；依赖锁定 `httpx<0.26` 与 MCP 冲突 |
| [Tushare（旧爬虫仓库）](https://github.com/waditu/tushare) | 15,511 | BSD-3 | 最后 push 2024-03，已非主力；Pro 平台另计 |

### 3.3 官方 freemium（需凭据，按需接入）

| 服务 | 免费档 | 覆盖 / 限制 | 链接 |
| --- | --- | --- | --- |
| **同花顺金融数据** | 需 API Key 或同花顺账号 OAuth；**具体免费额度公开文档未明示，需核实** | REST / MCP / CLI / Python SDK / DSH 插件；覆盖行情、日 K、集合竞价、复权、财报估值、涨跌停池、连板天梯、龙虎榜、板块、基金、期货期权、资讯、Market Dumps + DuckDB；**不覆盖分钟 K / tick / Level-2 / 宏观 / 公告研报原文**；限流码 4001 → 指数退避最多 3 次 | [GitHub](https://github.com/Hithink-Tech-Org/Financial-API) · [文档](https://fuyao.aicubes.cn/docs/) |
| **Tushare Pro** | 120 积分：**非复权日线**，50 次/分、8000 次/天，0 元 | 2000 积分（200 元/年）200 次/分；5000 积分（500 元/年）常规无上限；**分钟数据单独 2000 元/年**，新闻/公告等单独开权限 | [积分频次表](https://tushare.pro/document/1?doc_id=290) |
| **TickFlow** | 免注册 `TickFlow.free()`：仅历史日 K + 标的查询，盘中不实时；注册免费套餐：实时+日 K，10 次/分、单次最多 5 标的、不支持标的池 | Pro 含分钟 K（一年历史）、分时、五档；Expert 含 WebSocket、财务 | [pricing](https://tickflow.org/pricing/) · [docs](https://docs.tickflow.org) |

> **选型提示**：a-stock-data 的 FAQ 明确“同花顺官方 API 需要用户 Key，不接”——这与本项目“零配置可用”的定位一致。同花顺官方服务应做成**用户可选源**，绝不内置或强推凭据。

### 3.4 数据工具链与新兴渠道（决定“更全面”的上限）

**本地湖与 PIT（Point-In-Time）**：免费 API 通常只给当前快照，历史成分/退市股/财报版本链需要自己沉淀。

| 组件 | star（实测口径） | 用途 / 判断 |
| --- | --- | --- |
| SQLite（stdlib） | — | 零依赖缓存与元数据，首选 |
| [DuckDB](https://github.com/duckdb/duckdb) | 43,456（MIT） | 进程内直读 Parquet/CSV，支持 ASOF JOIN 对齐财报披露时点；可选增强 |
| [Arrow / Parquet](https://github.com/apache/arrow) | 17,366（Apache-2.0） | 列式落盘，压缩比高 |
| [qlib](https://github.com/microsoft/qlib) | 50,649（MIT） | PIT database + LocalPITProvider，PIT 设计参考（不硬依赖）|
| [CNEquity](https://github.com/rootSunc/CNEquity) | 1,100（Apache-2.0） | 86 个数据集、DuckLake+Parquet、严格 PIT（每行带 source/data_version/fetched_at）、保留退市股与历史成分；需 Py≥3.11 + DuckDB 2+，**只作设计参考或外部只读源** |
| [zer0share](https://github.com/zer0quant/zer0share) | 199（MIT） | Tushare → Parquet 分区 → DuckDB 的轻量增量参考实现 |
| DVC / Delta / Iceberg / Airflow / Dagster | 5.5k–47k | 团队湖仓/调度，个人 skill 过重；建议 cron + 断点续跑 |

**MCP 渠道**：优先官方——[aktools](https://github.com/akfamily/aktools)（1,584★，MIT，把 AKShare 近千接口暴露为 HTTP API + MCP）、Tushare 官方 MCP/Skills、同花顺 Financial-API MCP。社区 MCP 多而杂，谨慎。

**公开静态数据集**（适合回测样本，时效与授权需逐集核对）：Hugging Face `venvoo/china-a-share-l2-level2-limit-order-book-tick-data`（授权需核实）、`ellendan/a-share-prices`；Kaggle `eren2222/chinese-daily-historical-stock-market-1990-2024`（Apache-2.0）、`franciscofeng/chinese-stock-data-from-20052022`（CC BY-SA 4.0）。

**聚合平台**：[AllTick](https://alltick.io/zh-CN/pricing) 免费版仅 10 个演示品种、10 次/分、1 个 WebSocket、1 年/最近 500 根 K 线，完整 A 股 599 USDT/月——不满足“免费全面”，仅作降级备选。芝麻数据 / OpenCM 未找到可验证官方页，**不建议纳入**。

---

## 四、抓取工具与反爬工程选型

### 4.1 工具分层（按本项目约束）

| 层次 | 工具 | 适用 | 是否引入 |
| --- | --- | --- | --- |
| 纯 stdlib | `urllib.request` + `json` + `gzip` | 东财 push2/datacenter、腾讯、新浪等 JSON 接口（本项目现状） | ✅ 默认 |
| 轻量可选 | `requests`（★54.8k，Apache-2.0）/ `httpx`（★15.9k，BSD-3） + `lxml` / BeautifulSoup | HTML 页面抓取（研报列表、互动易、公告） | ⚠️ 可选依赖 |
| 异步 / 推送 | `aiohttp`（WS 开箱即用）/ `feedparser`（RSS/Atom，支持 ETag/Last-Modified 增量 304） | 逐笔/快照 WebSocket 流、公告/资讯订阅 | ⚠️ 可选依赖，stdlib 无 WS 客户端 |
| TLS 指纹 | [`curl_cffi`](https://github.com/lexiforest/curl_cffi)（★6.9k，MIT） | 模拟浏览器 JA3/TLS 指纹，应对连接级风控（东财 HTTP 000） | ⚠️ 可选依赖，403 时切换 |
| 动态渲染 | [Playwright](https://playwright.dev/python/)（★15.1k，Apache-2.0）/ Selenium（★34.6k） | JS 渲染站点最后手段；重、慢，不适合批量 | ❌ 不默认，仅 PoC |
| 大规模爬虫 | [Scrapy](https://github.com/scrapy/scrapy)（★65.7k，BSD-3） | 全站爬取，内置 robots.txt、Cookie、AutoThrottle、Feed 导出 | ❌ 项目只需定点接口，不需框架 |

> Scrapy 官方文档的推荐顺序值得借鉴：**先用 DevTools Network 定位后台 JSON 接口并复现请求，只有接口难复现时才上无头浏览器**。实测东财 push2 为明文 JSON、无需签名，stdlib 即可：
> - clist：`https://push2.eastmoney.com/api/qt/clist/get?pn=1&pz=3&po=1&np=1&fltt=2&invt=2&fid=f3&fs=m:0+t:6&fields=f12,f14,f2,f3,...`（`f2` 价、`f3` 涨跌幅、`f8` 换手、`f9` PE、`f12` 代码、`f14` 名称、`f20` 总市值、`f21` 流通市值、`f23` PB、`f62` 主力净流入）；
> - kline：`https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=0.002305&fields1=...&fields2=...&klt=101&fqt=1&beg=...&end=...&lmt=5`；
> - 腾讯：`https://qt.gtimg.cn/q=sh600989`（`~` 分隔字符串，需 GBK 解码）。
> 所谓 `ut` 是公开 token 而非 HMAC 签名（具体取值需核实）。

### 4.2 稳健性要点（比“换工具”更重要）

1. **限速优先于对抗**：a-stock-data 的防封铁律是“批量逐股 sleep + 调大 `EM_MIN_INTERVAL`”；东财 IP 级临时封通常 30–60 分钟自动解除，或换网络立刻恢复。本项目 RateLimiter 已有 per-provider 并发信号量与 429 指数退避，缺的是**批量任务内的显式间隔**。Scrapy AutoThrottle 的自适应思路可直接借鉴：`延迟 = latency / N`，非 200 响应不允许降低延迟。UA 与请求头轮换只能挡最弱规则（TLS/HTTP2 指纹不变），不要把它当主力手段。
2. **跨风控面备胎**：东财系（push2/datacenter/search/np-weblist）共用风控，一旦被封成片失联。备胎必须来自**不同风控面**：交易所官网、新浪、同花顺。这与项目现有 failover 思路一致，但需在 `data_source.yaml` 中显式标注“风控面组”，避免同时切到同组源。
3. **签名可本地算**：财联社新版 `v1/roll/get_roll_list` 强制 sign，`md5(sha1(按 key 字典序拼接的 query 串))` 纯本地可算、零 key——是低成本补新闻域的样板。
4. **代码口径陷阱**：北交所老号段（43x/83x/87x）已大量迁至 `920xxx`；老码在东财研报**静默返回 0 篇**、腾讯行情返回“僵尸报价”（成交量 0，价差可达 100%+）。必须做代码规范化 + stale 标记，不能静默吞错。
5. **缓存与增量**：`data_source.yaml` 已有 TTL 分层（quote 900s / kline 21600s / intraday 90s）；扩展新域时沿用同一缓存策略，避免重复打接口。资讯/公告类可用 RSS/HTTP 条件请求（ETag / Last-Modified → 304）做增量；K 线按 `beg/end` 日期分段拉。
6. **数据校验不可省**：检查 `rc=0`、`data.diff` 非空、字段类型与量纲（东财 JSON 浮点 vs 腾讯 `~` 分隔字符串 vs 通达信二进制包），异常值走降级而非静默填 0——与本项目“证据门控”纪律一致。
7. **TLS 指纹伪造有边界**：curl_cffi 的 `impersonate="chrome"` 需随浏览器版本更新；Chrome 110+ 的 ClientHello 扩展置换使传统 JA3 随机化，需改用 ja3n。其 FAQ 明确高等级 Cloudflare 仍依赖 IP 质量、请求率与 JS 指纹，不是万能钥匙。
8. **合规红线**：RFC 9309（Robots Exclusion Protocol, 2022）定义了规则与缓存处理，但明确“这些规则不是访问授权”；服务条款需逐站核实。Selenium 官方对验证码的立场是“CAPTCHA 专用于阻止自动化，不要尝试绕过”，测试环境应禁用而非破解。
9. **不做**：内置代理池、验证码识别、账号共享——合规风险高且维护成本不可控；代理仅作为 adata 式的“用户自配”可选参数。

---

## 五、落地方案（按收益/成本排序）

### P0 — 零新依赖，直接吸收端点

1. **以 a-stock-data 87 端点为“缺口地图”**，优先移植 3 类低成本高价值数据到现有域：
   - `fetchers/event/` 扩展：**互动易 + 上证e互动**（覆盖深/沪两市，公司官方回应）；
   - `research` 链路补：**研报列表 + 一致预期**（东财 reportapi + 同花顺 basic.10jqka）；
   - 新增轻量新闻端点：**财联社电报（本地算 sign）+ 东财全球资讯**，互为备份。
2. **北向口径修正**：在文档与数据元数据中标注“2024-08-19 后停止每日披露”，禁止旧口径回补。
3. **交易所官方备胎**：沪深官方龙虎榜 / 两融接口作为东财之外的独立风控面兜底（对标报告 P2-2.7）。
4. **批量抓取防封纪律**：把“逐股 sleep + 显式间隔 + 风控面分组”写进 screener 批量流程与 `docs/data-source-license.md`。

### P1 — 可选增强（不破坏零依赖基线）

5. **`curl_cffi` 作为可选依赖**：东财 403 / HTTP 000 时自动切换（`pip install curl_cffi`，未装静默跳过，符合项目可选依赖约定）。
6. **baostock 分钟 K 补历史深度**：仅单进程、分批、带退避；明确 IP 封禁风险。
7. **同花顺官方金融数据**：用户自带 Key 时通过 REST/MCP 接入为可选源；不内置凭据、不默认启用。
8. **借鉴 adata 的多源融合 + 用户自配代理**设计；不作为运行时依赖引入。

### P2 — 按需（先 PoC 再决定）

9. **腾讯逐笔 / 集合竞价**：反爬与数据量风险高，先小流量 PoC，评估稳定性再入域。
10. **期货 / 期权 / 基金 / 宏观**：a-stock-data 有现成端点可参考，仅在有明确用户需求时扩域。
11. **本地数据湖 + PIT（结构性项目）**：SQLite（现有缓存）→ Parquet/DuckDB 落盘，解决退市股、历史成分、公告版本链与复权链沉淀；PIT 设计参考 qlib / CNEquity（报告期 + 披露日双时间戳 + ASOF JOIN）。此项直接对应对标报告 4.8 “PIT 财报/历史成分防幸存者偏差”，成本较高，建议独立立项。
12. **ESG**：免费结构化源稀缺，暂不投入；如需要可从巨潮/交易所可持续披露 PDF 自行解析（需核实可行性）。

### 明确不建议

- 把 AKShare / efinance 提升为运行时强依赖：中间层故障点 + 学术使用限制 + pandas 体积，与“零依赖 + Apache-2.0 商用友好”冲突。
- 依赖 Tushare 付费分钟数据：与“免费”目标直接冲突。
- 一次性复制 a-stock-data 全部 87 端点：维护负担远大于收益，按缺口选择性吸收。
- 内置代理池 / 验证码破解：合规与维护风险不可控。

### 本次已落地（2026-11-29）

报告中的两项工程建议已进入代码，均保持零强依赖、默认行为向后兼容：

1. **请求限速（§4.2.1）**：`rate_limiter.py` 新增 `min_interval` / `provider_min_interval`，
   并发下以原子时隙预留保证同一 provider 的请求间隔真实生效；YAML 默认
   `eastmoney: 0.05s`，批量可上调至 **0.1s**（节流是硬吞吐上限，0.3s 会让
   2550 只财务超过 480s 批量窗口导致结果被静默置空）。
2. **风控面冷却（§4.2.2）**：新增 `common/risk_group.py`，`risk_groups` 将东财系
   各端点与 `efinance` 归为同组。**强信号 403 立即冷却整组**；**弱信号
   `NetworkError`（超时/DNS）连续 3 次才冷却**，成功即清零计数——这样既能在
   真封禁时快速止损，又不会因一次网络抖动把同组健康源全部跳过（财务域被误推到
   akshare 挂起源）。404 与 429 不触发。三条 failover 路径
   （`DataFetcherManager` / `fetch_with_breaker` / `fetch_with_fallback`）统一接入，
   跳过事件写入降级链 `event=risk_group_cooldown`，并可在
   `python3 scripts/monitor.py` 的「风控面冷却」段查看。

> **兼容性口径**：`RateLimiter` 构造函数默认 `min_interval=0`，不改变任何既有行为；
> 但 YAML 对 `eastmoney` 默认启用 50ms 节流（新默认值，多域生效）。
> 配置畸形（`rate_limit:` 为空、`min_interval: null`、`provider_min_interval`
> 写成列表等）一律退回默认值，不会让取数链路启动失败。

配置说明见 [developer-guide.md §请求限速与风控面冷却](developer-guide.md#请求限速与风控面冷却2026-11-29)；
回归测试见 `tests/unit/test_fetch_risk_control.py`（34 例）。

### 数据源打分模块（同日新增）

把「哪个免费源更可信」从经验判断变成可复核分数，为调 `priority` 提供依据：

- `scripts/common/metrics.py`：补齐 outcome 维度与 `snapshot()`（此前无调用方）。
- `scripts/common/source_scoring.py`：五维评分（可靠 35% / 性能 20% / 可用 20% /
  质量 15% / 合规 10%），等级 A≥85、B≥70、C≥55、D<55；样本不足给中性分，
  避免「没跑过 = 差评」。
- `scripts/source_scores.py`：CLI（`--domain/--json/--details/--min-grade`）。
- `scripts/monitor.py`：健康检查内置评分摘要。
- 回归测试：`tests/unit/test_source_scoring.py`（30 例）。

> 评分**只读**：不改变 failover 顺序、不回写 YAML。合规维度的 `license_risk`
> 与 [data-source-license.md](data-source-license.md) 的协议矩阵保持一致口径。

---

## 六、合规边界（必须写进交付物）

| 用途 | 可用来源 |
| --- | --- |
| 个人投研（本项目定位） | 上述免费源均可，遵守频率与 robots |
| 商用 / 打包分发 | 仅 BSD-3 / MIT / Apache-2.0 且**无学术限制**的源：baostock、pytdx、yfinance、adata、a-stock-data、curl_cffi；AKShare / efinance 的学术限制条款需逐条确认；腾讯明确“个人非商用”；东财 / 新浪 / 同花顺公开接口无明确授权，商用需自行评估 |

每次上游接口变更或新增数据源，同步更新 [data-source-license.md](data-source-license.md) 的协议矩阵与能力速览表。

---

## 七、核验方式

- 本报告 star 数、license、最后推送时间：通过 `https://api.github.com/repos/{owner}/{repo}` 于 2026-11-28 实测。
- Tushare 档位：官网积分频次表原文核对；TickFlow 档位：官网 pricing 原文核对。
- a-stock-data 端点与防封经验：其 README（含 FAQ #52/#49/#18 等）原文核对。
- 同花顺官方服务范围与限制：其官方仓库 README 与 `docs/api/README.md`、`docs/mcp.md` 原文核对。
- 本项目现状：`scripts/config/data_source.yaml`、`scripts/fetchers/`、`docs/product-architecture.md` 逐项核对。

### 主要参考链接

- 数据工具：[AKShare](https://akshare.akfamily.xyz/) · [a-stock-data](https://github.com/simonlin1212/a-stock-data) · [efinance](https://efinance.readthedocs.io/en/latest/) · [adata](https://adata.30006124.xyz/) · [qstock](https://github.com/tkfy920/qstock) · [同花顺金融数据](https://fuyao.aicubes.cn/docs/) · [Tushare 积分表](https://tushare.pro/document/1?doc_id=290) · [TickFlow](https://tickflow.org/pricing/) · [AllTick](https://alltick.io/zh-CN/pricing)
- 工具链 / PIT：[DuckDB](https://duckdb.org/) · [Arrow](https://github.com/apache/arrow) · [qlib](https://qlib.readthedocs.io/en/latest/) · [CNEquity](https://rootsunc.github.io/CNEquity/) · [zer0share](https://github.com/zer0quant/zer0share) · [aktools](https://github.com/akfamily/aktools)
- 抓取工具：[requests](https://requests.readthedocs.io/en/latest/) · [httpx](https://www.python-httpx.org/) · [Scrapy AutoThrottle](https://docs.scrapy.org/en/latest/topics/autothrottle.html) · [Scrapy 动态内容](https://docs.scrapy.org/en/latest/topics/dynamic-content.html) · [Playwright](https://playwright.dev/python/docs/intro) · [Selenium 验证码立场](https://www.selenium.dev/documentation/test_practices/discouraged/captchas/) · [curl_cffi FAQ](https://curl-cffi.readthedocs.io/en/latest/faq.html) · [feedparser ETag](https://feedparser.readthedocs.io/en/latest/http-etag/) · [RFC 9309](https://www.rfc-editor.org/info/rfc9309/)

> ⚠️ 免费服务无 SLA：网页改版、接口停供（如 AKShare 北向细分数据）、限流策略变更均可能发生。任何方案上线前需以 `python3 scripts/monitor.py` 做健康检查，并在输出血缘行标注数据源与时间。
