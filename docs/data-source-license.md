# 数据源商用协议标注

> 本文档标注本项目各数据源的协议状态与商用边界，供开源合规参考。
> 数据源协议可能变更，使用前请查阅各数据源最新版协议原文。
> 参考来源：[A股数据获取方案对比](https://zhuanlan.zhihu.com/p/2067944129309446823)

## 协议矩阵

| 数据源 | 协议 | 商用风险 | 本项目用途 | 备注 |
| --- | --- | --- | --- | --- |
| **Baostock** | BSD-3 | 无 | kline（沪深历史日线，最低优先级 fallback） | 最宽松协议，允许商用、修改、分发。本项目 MIT 可安全包含 |
| **AKShare** | MIT + 学术限制 | 有 | finance（财务）、kline fallback、market 涨跌停 | MIT 本身宽松，但 AKShare 含非学术用途限制条款，商业应用需确认 |
| **腾讯证券** | 个人非商用 | 高 | quote（实时行情）、kline fallback | 禁止商业使用，日线数据不能打包分发 |
| **东方财富** | 无明确协议 | 有 | quote/kline/finance/flow/lhb/chip/event 多域主源 | 公开接口但无明确使用协议，商业使用需自行评估 |
| **新浪财经** | 无明确协议 | 有 | quote/kline、国内商品期货（沪铝 nf_AL0 / 氧化铝 nf_AO0，实时 + 历史 K 线，用于铝-氧化铝价差） | 公开接口，无明确协议；商用需自行评估 |
| **Tushare** | 免费版限流 + 付费完整版 | 有 | quote/kline/finance fallback | 免费版有限流和数据限制 |
| **pytdx** | MIT | 无 | quote/kline（局域网通达信直连） | MIT 协议，商用安全 |
| **efinance** | MIT | 无 | quote/kline fallback | MIT 协议 |
| **同花顺(ths)** | 无明确协议 | 有 | quote fallback | 公开接口 |
| **雪球(xueqiu)** | 无明确协议 | 有 | quote fallback | 公开接口 |
| **yfinance** | Apache 2.0 | 无 | 美股/港股跨市场 | Apache 2.0，商用安全 |

## 按风险分级

### 🟢 可安全商用（BSD-3 / MIT / Apache 2.0）
- **Baostock**（BSD-3）：A 股历史日线基础数据源的最佳选择
- **pytdx**（MIT）：通达信本地直连，无限频
- **efinance**（MIT）：fallback 数据源
- **yfinance**（Apache 2.0）：美股/港股跨市场

### 🟡 有条件商用（需确认协议细节）
- **AKShare**（MIT + 学术限制）：协议含"非学术用途限制"条款，商业应用前需阅读协议原文
- **Tushare**：免费版有数据/限流限制，完整版需付费

### 🔴 高商用风险（禁止或无明确授权）
- **腾讯证券**：明确"个人非商用"，禁止商业使用
- **东方财富 / 新浪 / 同花顺 / 雪球**：公开接口但无明确使用协议，商用需自行评估法律风险

## 本项目现状

本项目采用 **MIT** 协议开源（见根目录 [LICENSE](../LICENSE)）。**第三方数据源协议与本项目协议相互独立**——下表标注的是各数据源自身的授权状态，不因本项目采用 MIT 而改变。各数据源的配置优先级见 `scripts/config/data_source.yaml`：

- **kline 主源**：sina(10) > eastmoney(8) > tencent(6) > pytdx(5)，baostock(1) 为最低优先级 fallback
- **quote 主源**：tencent(10) > eastmoney(8) > xueqiu(8) > yfinance(6) > sina(5) > pytdx(4)
- **finance 主源**：eastmoney(10) > akshare(3)

> pytdx 依赖本地通达信服务（默认 7709 端口），多数用户机器上没有该服务；
> v1.24.0 起已下调其优先级并加入 TCP 探活（`scripts/fetchers/_common/pytdx_probe.py`），
> 服务不可用时直接跳过，不计入降级链。

**风控面分组与批量限速（2026-11-29）**：东财系各端点（push2 / datacenter /
reportapi / search / np-weblist）与 efinance 共用同一 IP 风控面，被封时按
`risk_groups` 整组冷却 30 秒；`rate_limit.provider_min_interval.eastmoney`
默认 0.05 秒，批量抓取建议上调至 **0.1 秒（不建议更高：0.3 秒会让 2550 只财务
超过 480s 批量窗口，未完成项被静默置空）**。

冷却按信号强度分级：**403 立即冷却整组**（明确封禁）；**超时/DNS 等
`NetworkError` 仅累计，连续 3 次才冷却**（避免一次抖动误伤同组健康源）；
任意成功请求清零计数；404 / 429 不触发冷却。详见
[developer-guide.md §请求限速与风控面冷却](developer-guide.md#请求限速与风控面冷却2026-11-29)。

⚠️ **合规提示**：本项目作为个人量化投研工具使用时，各免费数据源均可正常使用。
若计划商业分发或打包数据，**腾讯/东财/新浪等无明确商用授权的数据源需替换或取得授权**，
Baostock（BSD-3）是唯一可安全作为商业产品基础数据源的免费选择。

## 数据源能力速览

| 数据源 | 覆盖市场 | 频率 | 历史长度 | 北交所 | 限流 |
| --- | --- | --- | --- | --- | --- |
| Baostock | 沪深主板/创业板 | 日线 | 自上市起 | ❌ | IP 限流（封禁） |
| 腾讯 | 沪深+北交所 | 日线+实时快照 | 最近 640 日 | ✅ | 无明确 |
| AKShare | 全市场 | 日线/分钟/分笔 | 差异大 | ✅ | 无明确 |
| 东方财富 | 沪深+部分港股 | 日线 | 较长 | ❌ | 无明确 |
| 新浪 | 沪深+北交所 | 日线+实时 | 较长 | ✅ | 无明确 |
| pytdx | 沪深 | 日线/分钟 | 长 | ❌ | 无限频（局域网） |

> 注：北交所覆盖、640 日限制、IP 封禁等细节已在代码中处理（见 P0/P1 改动）。
