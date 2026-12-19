# 开发者指南

理解项目结构并能扩展开发。

## 项目结构详解

```text
stock-analyzer-skill/
├── README.md                       # 项目说明
├── CONTRIBUTING.md                 # 贡献规范
├── AGENTS.md                       # 共享项目指引和验证入口
├── CLAUDE.md                       # 引入 AGENTS.md 并补充脚本与模块索引
├── workflow.md                     # 12 个 skill 的协作流程
├── methodology.md                  # 完整投资方法论
├── install.sh                      # 一键注册到 ~/.claude/skills/、~/.codex/skills/、.dsh/skills/
├── package.json                    # npm 发布配置
├── pyproject.toml                  # Python 项目配置
├── experts/                        # 16 份专家档案（8 active + 8 legacy）
│   ├── buffett.md / lynch.md / soros.md / duan_yongping.md  # legacy
│   ├── xu_xiang.md / zhao_laoge.md / chaogu_yangjia.md / zuoshou_xinyi.md  # legacy
│   ├── value_anchor.md / institution.md  # 合并型 legacy（v2.4.0 并入 value_institution）
│   ├── topic_leader.md / emotion_tech.md  # 合并型 active
│   ├── sector_specialist.md / risk_manager.md  # 补盲区 active
│   ├── momentum_trader.md          # 动量派 active（v2.2.0）
│   ├── value_institution.md        # 价值机构 active（v2.4.0，合并上两行 legacy 人设）
│   ├── decide.md                   # 决策整合规则
│   ├── vote_engine.py              # 投票引擎
│   ├── registry.py                 # 专家注册表
│   └── scoring.py                  # 量化评分
├── skills/                         # skill 权威源（12 个：8 核心 + 4 变体）
│   ├── stock/SKILL.md
│   ├── stock-technical/SKILL.md
│   ├── market/SKILL.md
│   ├── sector/SKILL.md
│   ├── portfolio/SKILL.md
│   ├── portfolio-web/SKILL.md
│   ├── portfolio-natural/SKILL.md
│   ├── screener/SKILL.md
│   ├── backtest/SKILL.md
│   ├── research/SKILL.md
│   ├── learn/SKILL.md
│   └── stock-help/SKILL.md
├── .claude/skills/                 # Claude Code 项目级 skill 软链（-> skills/，install.sh [1/7]，gitignored）
├── .codex/skills/                  # Codex 项目级 skill 软链（-> skills/，install.sh [2/7]，gitignored）
├── .dsh/skills/                    # DeepSeek Harness 项目级 skill 软链（-> skills/，install.sh [3/7]，随仓库追踪）
├── scripts/                        # 工具脚本（三层架构）
│   ├── business/                   # 业务逻辑层
│   │   ├── stock_analysis.py
│   │   └── screening_service.py
│   ├── common/                     # 基础设施层
│   │   ├── __init__.py            # BaseFetcher, CircuitBreaker, DataFetcherManager, fetch_with_fallback
│   │   │                            # __all__ 精简到 41 符号，PEP 562 懒加载
│   │   ├── fetcher_base.py        # fetch_with_breaker / fetch_with_fallback（v1.16.0: 与 is_provider_disabled 编排）
│   │   ├── http.py                # HTTP 请求封装（except Exception 收敛到具体异常类型）
│   │   ├── cache.py               # 磁盘缓存（v1.3.2 从 data/cache.py 迁入）
│   │   ├── validators.py          # 输入验证器
│   │   ├── utils.py               # 工具函数
│   │   ├── parsers.py             # 数据解析器
│   │   ├── metrics.py             # 指标计算
│   │   ├── rate_limiter.py        # v1.16.0 + v1.16.0 hardening：slot() contextmanager + is_provider_disabled()
│   │   └── exceptions/            # 异常类体系（含 v1.16.0 silent_fallback.py 模块）
│   ├── config/                     # 配置外部化
│   │   ├── loader.py              # YAML 配置加载器
│   │   ├── data_source.yaml       # 数据源端点
│   │   ├── scoring.yaml           # 评分权重（含辅助因子）
│   │   └── limits.yaml            # 限流配置
│   │   # 行业阈值不在此目录：实际文件是 scripts/data/industry_thresholds.json
│   ├── data/                       # 数据层
│   │   ├── types.py               # 数据类型（含 goodwill/pledge_ratio，v1.3.1）
│   │   ├── cache.py               # 兼容 shim（实际在 common/cache.py，v1.3.2）
│   │   ├── chip.py                # 资金面数据汇总（v1.3.1）
│   │   ├── config.py              # 数据配置
│   │   └── *.json / *.csv         # 静态参考数据
│   ├── fetchers/                   # 数据获取层（40 个 fetcher 类 × 12 数据域，详见 product-architecture.md §2.3）
│   │   ├── tencent_quote.py       # 腾讯行情
│   │   ├── eastmoney_quote.py     # 东财行情
│   │   ├── eastmoney_finance.py   # 东财财务
│   │   ├── eastmoney_kline.py     # 东财 K 线
│   │   ├── eastmoney_chip.py      # 东财资金面（v1.3.1）
│   │   ├── eastmoney_flow.py      # 东财资金流向
│   │   ├── eastmoney_lhb.py       # 东财龙虎榜
│   │   ├── eastmoney_event.py     # 东财事件日历
│   │   ├── sina_quote.py          # 新浪行情
│   │   ├── sina_kline.py          # 新浪 K 线
│   │   ├── xueqiu_quote.py        # 雪球行情（v1.3.1）
│   │   ├── ths_quote.py           # 同花顺行情（v1.3.1）
│   │   ├── efinance_quote.py      # efinance 行情
│   │   ├── akshare_quote.py       # AkShare 行情
│   │   ├── tushare_quote.py       # Tushare 行情
│   │   ├── pytdx_quote.py         # pytdx 行情
│   │   ├── baostock_kline.py      # baostock K 线
│   │   └── ...                    # 更多数据源
│   ├── *.py                        # 顶层 CLI 脚本（SKILL.md 直接调用的入口）
│   ├── strategies/                 # 选股策略系统
│   │   ├── registry.py            # 策略注册中心
│   │   ├── thresholds.py          # 行业阈值管理
│   │   └── factors/               # 因子实现
│   │       ├── quality.py         # 质量因子
│   │       ├── valuation.py       # 估值因子
│   │       ├── momentum.py        # 动量因子
│   │       ├── liquidity.py       # 流动性因子
│   │       └── volatility.py      # 波动率因子
│   ├── technical/                  # 技术分析模块
│   │   ├── macd.py / kdj.py / boll.py / rsi.py
│   │   ├── moving_average.py      # 均线系统
│   │   ├── volume.py              # 量价分析
│   │   ├── trend.py               # 趋势判断
│   │   ├── volatility.py          # ATR / 容差计算（v2.0.0 新增）
│   │   ├── candlestick.py         # K 线形态
│   │   ├── astock.py              # A 股特色指标
│   │   ├── signals.py             # 信号生成
│   │   ├── scoring.py             # 综合评分（含资金面因子，v1.3.1）
│   │   └── report.py              # 报告生成
│   ├── chan/                       # 缠论模块（v1.3.1 重构）
│   │   ├── merge.py / fenxing.py / bi.py
│   │   ├── xianduan.py / zhongshu.py / macd.py
│   │   ├── beichi.py / maidian.py
│   │   └── __init__.py
│   ├── portfolio/                  # 持仓管理（v1.16.0 部分拆分：analytics.py + rebalance.py）
│   │   ├── manager.py              # 账户读写、并发校验和撤销
│   │   ├── analytics.py            # to_dict / summary / risk_summary / attribution_report
│   │   ├── rebalance.py            # advisory_rebalance
│   │   ├── oplog.py                # OpLog 快照管理（undo 支持）
│   │   ├── brinson.py              # Brinson 归因（缺真实基准时拒绝计算）
│   │   ├── daily.py                # 同一份行情下的体检、归因和压力测试
│   │   ├── review_data.py          # 单次复盘的日线复用、复权与报价校验
│   │   ├── attribution.py          # 当前权重下的区间收益贡献与基准对照
│   │   ├── stress.py               # 指数/行业/相关性情景压力测试
│   │   └── web/                    # portfolio_web Flask 服务 :8765
│   ├── quote.py                   # 腾讯实时行情
│   ├── finance.py                 # 东财财务数据
│   ├── kline.py                   # 新浪 K线
│   ├── chip.py                    # 资金面分析 CLI（v1.3.1）
│   ├── announcements.py           # 东财公告/研报
│   ├── screener.py                # A股多因子选股器
│   ├── technical.py               # 纯技术分析
│   ├── classifier.py              # 个股类型分类
│   ├── chan.py                    # 缠论结构（兼容层，已迁移至 chan/）
│   ├── backtest.py                # 回测引擎（v1.3.1 改为 8 线程并发）
│   └── patterns_local.py          # A股本土战法形态
├── data/                           # 静态参考数据
│   ├── industry_thresholds.json   # 行业阈值配置
│   ├── sector_etf.csv              # 板块 ETF 清单
│   ├── sector_stocks.json          # 板块核心标的库
│   └── portfolio_example.json      # 持仓配置示例
└── tests/
    ├── conftest.py                # pytest 配置
    ├── smoke_test.sh              # 端到端冒烟测试
    └── test_*.py                  # 单元测试（含 test_chip.py，v1.3.1）
```

## 脚本模块说明

### common.py - 编码转换、字段映射、HTTP 工具

提供通用工具函数：

- GBK 编码转换与腾讯行情字段解析
- HTTP 请求封装（含磁盘缓存，TTL 6 小时）
- 代码标准化（sh/sz 前缀推断、交易所识别、板块类型判断）
- 批量分组工具（batchify，每批 ≤15 只）
- 字段映射配置（腾讯/东财/新浪）

### quote.py - 腾讯实时行情

从 `qt.gtimg.cn` 获取实时行情数据。

用法：

```bash
python3 scripts/quote.py sh600989
```

### finance.py - 东财财务数据

从 `emweb.securities.eastmoney.com` 获取财务摘要。

用法：

```bash
python3 scripts/finance.py SH600989
```

### kline.py - 新浪 K 线

从 `money.finance.sina.com.cn` 获取 K 线数据。

用法：

```bash
python3 scripts/kline.py sh600989 240 30
```

### screener.py - 多因子选股器

A 股多因子选股系统。

用法：

```bash
python3 scripts/screener.py --strategy balanced --top 10
python3 scripts/screener.py --sector 资源 --strategy quality_value --top 5
python3 scripts/screener.py --codes sh600989,sz000807,300476 --strategy growth_momentum
python3 scripts/screener.py --strategy defensive --exclude-loss --json
```

### technical.py - 技术分析引擎

纯技术分析，包含均线、MACD、KDJ、BOLL、缠论、本土战法。

用法：

```bash
python3 scripts/technical.py sh600989 --classify   # 完整分析（含缠论+战法）
```

### chan.py - 缠论结构

缠论分析：K线包含处理 → 分型 → 笔 → 线段 → 中枢 → 背驰 → 买卖点。

算法口径（v1.27.0 起，与标准缠论的差异见 `scripts/chan/__init__.py` 顶部声明）：

- **线段**：特征序列分型判定（特征序列包含处理 → 分型 → 跌破分型区间确认）。
  不区分第一种/第二种情况（缺口二次确认），线段划分偏严格。
- **中枢**：**笔中枢**——连续 3 笔重叠区间构成，后续笔与中枢区间重叠则延伸。
  （v1.26.0 及之前为线段中枢，日线上识别率极低且中枢易退化为"全年区间"。）
- **背驰**：比较同向笔的**同色 MACD 柱面积**（上涨笔比红柱、下跌笔比绿柱），
  面积衰减 + 价格创新极值方成立；进入段无同色动能（面积 0）不判背驰。
- **买卖点**：一买/一卖依赖背驰确认（趋势背驰与盘整背驰在描述中区分标注）；
  三买/三卖用笔口径——回踩低点 = 离开中枢后最近向下笔的 low，反弹高点对称。

> ⚠️ 本模块为简化实现，输出可能与通达信等标准缠论软件有差异，仅供学习参考。

### patterns_local.py - A 股本土战法形态

本土战法形态识别：三阴一阳、老鸭头、美人肩等。

### classifier.py - 个股类型分类

A 股个股类型分类器。

## 核心技术组件

### BaseFetcher - 数据源抽象基类

```python
# scripts/common/fetcher_base.py（定义处；业务代码用 from common import BaseFetcher）
from abc import ABC, abstractmethod

class BaseFetcher(ABC):
    """数据源抽象基类。"""

    def __init__(self, name: str, priority: int = 0):
        self.name = name
        self.priority = priority
        self.circuit_breaker = get_circuit_breaker(name)

    @abstractmethod
    def fetch(self, code: str, **kwargs) -> dict | list | None:
        """获取数据。返回 None 表示失败。"""
        pass

    def is_available(self) -> bool:
        """检查数据源是否可用。"""
        return self.circuit_breaker.can_execute()
```

### CircuitBreaker - 线程安全熔断器

```python
# scripts/common/circuit_breaker.py（定义处；common/__init__.py 仅 re-export）
class CircuitBreaker:
    """三态熔断器：CLOSED → OPEN → HALF_OPEN"""

    def __init__(self, name: str, failure_threshold: int = 5,
                 recovery_timeout: int = 60):
        self.state = CircuitState.CLOSED
        self.failure_count = 0
        self._lock = threading.Lock()  # 线程安全
```

### DataFetcherManager - 多源故障转移

```python
# scripts/common/fetcher_base.py（定义处）
class DataFetcherManager:
    """按优先级尝试各数据源，自动故障切换。"""

    def fetch(self, code: str, **kwargs):
        for fetcher in self.fetchers:  # 已按 priority 排序
            if not fetcher.is_available():
                continue
            result = fetcher.fetch(code, **kwargs)
            if result is not None:
                return result
        return None  # 所有源失败
```

### fetch_with_breaker / fetch_with_fallback - 单源/多源故障转移

> v2.0.0 起 BaseFetcher 提供（`scripts/common/fetcher_base.py`）：

```python
# scripts/common/fetcher_base.py
def fetch_with_breaker(fetcher: BaseFetcher, *args, **kwargs):
    """单 fetcher + 熔断器封装：处理 NOT_HANDLED / RateLimitError / 异常三种边界。"""

def fetch_with_fallback(fetchers: list[BaseFetcher], *args, **kwargs):
    """多源故障转移（T22）：按优先级遍历，每个走 fetch_with_breaker。
    - NOT_HANDLED / None → 换下一个源
    - RateLimitError / 异常 → 记录失败，换下一个源
    - 成功 → 立即返回
    用于 chip/event/flow/lhb 等不走 DataFetcherManager 的数据域。
    仅 1 个 fetcher 时等价于 fetch_with_breaker。"""
```

**使用场景**：

- `fetch_with_breaker`：单源调用 + 熔断器管理（data 层多数接口走这条）
- `fetch_with_fallback`：多源调用（`data/flow.py` 的 `get_northbound_flow` 等场景）

### 请求限速与风控面冷却（2026-11-29）

`scripts/config/data_source.yaml` 新增以下旋钮，与 CircuitBreaker / 429 退避正交，
无需改代码即可调优：

| 配置项 | 默认 | 作用 |
| :--- | :--- | :--- |
| `rate_limit.min_interval` | `0.0` | 同一 provider 两次请求的最小间隔（秒）。并发下按原子预留分配时隙，不会因多线程同时醒来而失效。 |
| `rate_limit.provider_min_interval` | `{eastmoney: 0.05}` | 按 provider 覆盖全局间隔。批量抓取建议**最多 0.1**，理由见下方「节流与批量窗口」。 |
| `rate_limit.risk_group_cooldown` | `30.0` | 同风控面被封后的冷却秒数。 |
| `rate_limit.risk_group_network_failure_threshold` | `3` | 弱信号（`NetworkError`）连续失败多少次才冷却整面。 |
| `risk_groups`（顶层） | 见 YAML | provider → 风控面组名映射；东财系各端点与 `efinance` 同组。 |

实现位置：`scripts/common/rate_limiter.py`（限速）、`scripts/common/risk_group.py`
（分组冷却）、`scripts/common/fetcher_base.py`（三条 failover 路径统一接入）。
状态可在 `python3 scripts/monitor.py` 的「风控面冷却」段查看。

**强弱信号语义**（避免一次网络抖动误伤整组健康源）：

| 信号 | 行为 |
| :--- | :--- |
| `HTTPStatusError` 403 | **强信号**：立即冷却整组（明确的封禁响应）。 |
| `NetworkError`（超时/DNS/连接重置） | **弱信号**：仅累计计数，连续达 `risk_group_network_failure_threshold` 次才冷却。 |
| 任意成功请求 | 清零该组计数（证明风控面健康）。 |
| 404 / 429 | **不触发**：404 是业务错误，429 由 RateLimiter 单独退避。 |

跳过事件写入降级链 `event=risk_group_cooldown`，可在输出血缘中看到。

**节流与批量窗口**：`min_interval` 是按 provider 的**硬吞吐上限**，与线程池大小无关。
`prefetch_finance_all` 的总窗口是 480s（约 2550 只）：0.1s 约 255s（安全），
0.3s 约需 765s（**会超时并把未完成项静默置空**）。调高节流时须同步评估
`STOCK_SCREENER_DEADLINE` 与批量超时预算。

### 数据源评分（2026-11-29）

`scripts/common/source_scoring.py` 把"哪个数据源更可信"变成可复核的分数，
供 `scripts/source_scores.py` 与 `scripts/monitor.py` 展示。**评分只读**，
不改变 failover 顺序，也不回写 YAML——优先级仍由 `data_source.yaml` 决定，
分值用于人工调参。

五个维度（权重在 `source_scoring.weights` 配置，自动归一化）：

| 维度 | 取值依据 | 默认权重 |
| :--- | :--- | :--- |
| reliability | `ok / (ok + 各类错误)`；429 额外扣分；样本不足给中性分 | 0.35 |
| performance | 平均延迟：≤`latency_good_ms` 满分，≥`latency_bad_ms` 0 分，中间线性 | 0.20 |
| availability | 启用状态（0）+ CircuitBreaker（open=10 / half_open=60）+ 风控面冷却（40） | 0.20 |
| quality | 空结果率扣分 + 最小字段源（`minimal_providers`）扣分 | 0.15 |
| compliance | 静态许可风险 `license_risk`：low=100 / medium=60 / high=30 / 未标注=50 | 0.10 |

等级：A≥85、B≥70、C≥55、D<55。**`sampled=false`（本进程无采样）时评级显示
`·`，等级分布与「需关注」只统计有采样的源**——避免冷启动被判差评。

指标来源：`common.metrics.MetricsCollector`（此前已实现但无调用方），现由
`fetcher_base` 的三条 failover 路径在每次请求后记录 outcome
（`ok/empty/rate_limited/http_4xx/http_5xx/timeout/network/error`）与延迟。
`empty`（没数据）不计入错误，只影响质量维度。

```bash
python3 scripts/source_scores.py              # 全部数据源评分表
python3 scripts/source_scores.py --domain quote --details   # 单域 + C/D 扣分理由
python3 scripts/source_scores.py --json       # 结构化输出
python3 scripts/monitor.py                    # 健康检查内含评分摘要
```

## 数据源架构

### 行情数据源（10 个 fetcher：5 直连 + 5 可选依赖；口径见 product-architecture.md §2.1）

| 数据源                              | 用途                 | 编码  | 优先级 |
| ----------------------------------- | -------------------- | ----- | ------ |
| 腾讯 qt.gtimg.cn                    | 实时行情、PE/PB/市值 | GBK   | 10     |
| 东财 emweb.securities.eastmoney.com | 实时行情             | UTF-8 | 9      |
| 雪球 stock.xueqiu.com               | 实时行情（v1.3.1）   | UTF-8 | 8      |
| 同花顺 quote.ths123.com             | 实时行情（v1.3.1）   | UTF-8 | 7      |
| 新浪 hq.sinajs.cn                   | 实时行情             | GBK   | 6      |
| efinance                            | 实时行情             | UTF-8 | 4      |
| akshare                             | 实时行情             | UTF-8 | 3      |
| tushare                             | 实时行情             | UTF-8 | 2      |
| pytdx                               | 实时行情             | UTF-8 | 1      |
| yfinance                            | 美股行情（可选依赖） | UTF-8 | —      |

### K线数据源（9 个 fetcher）

| 数据源                         | 用途                | 周期 |
| ------------------------------ | ------------------- | ---- |
| 新浪 money.finance.sina.com.cn | 5/15/30/240 分钟    | ✅   |
| 东财                           | 5/15/30/60/240 分钟 | ✅   |
| 腾讯                           | 5/15/30/60/240 分钟 | ✅   |
| efinance                       | 5/15/30/60/日       | ✅   |
| akshare                        | 全周期              | ✅   |
| baostock                       | 日/周/月            | ✅   |
| pytdx                          | 日/分时             | ✅   |
| tushare                        | 全周期              | ✅   |
| yfinance                       | 港股/美股           | ✅   |

### 财务数据源（2 个 fetcher）

| 数据源                              | 用途                       |
| ----------------------------------- | -------------------------- |
| 东财 emweb.securities.eastmoney.com | 财务摘要（fetcher）        |
| akshare                             | 财务数据（fetcher，另有 `akshare_balance.py` 为字段补全器，非 fetcher） |

> efinance 财务为可选直连接口，不计入 `BaseFetcher` 子类数。

### 资金面数据源（1 个，v1.3.1 新增）

| 数据源                  | 用途                             |
| ----------------------- | -------------------------------- |
| 东财 data.eastmoney.com | 融资融券、股东户数、十大流通股东 |

### 辅助数据源

- 资金流向：`eastmoney_flow.py`
- 龙虎榜：`eastmoney_lhb.py`
- 事件日历：`eastmoney_event.py`
- 公告/研报：`announcements.py`

## Skill 注册机制

### 三个运行时入口

| 目录 | 运行时 | 发现路径 | 版本控制 |
|------|--------|----------|----------|
| `.claude/skills/` | Claude Code | 项目级 | gitignored，install.sh 生成 |
| `.codex/skills/` | Codex | 项目级 | gitignored，install.sh 生成 |
| `.dsh/skills/` | DeepSeek Harness | `<projectRoot>/.dsh/skills/`（rank 100，优先级最高） | **随仓库追踪**，克隆即用 |

三者均为指向 `skills/<name>` 的符号链接，权威源只有 `skills/`。DSH 的 filesystem provider 会跟随符号链接目录读取 `<name>/SKILL.md`，并在目录变动时刷新会话技能目录；无需重启或用户级配置。

### symlink 机制

`install.sh` 分两级创建扁平 symlink（共 12 个 skill）：

- **项目级**（[1/7]～[3/7] 步）：`.claude/skills/<name>`、`.codex/skills/<name>`、`.dsh/skills/<name>` 软链到 `../../skills/<name>`，相对路径，便于仓库内移动；[4/7] 统一校验 12 条链接有效并清理残留。
- **全局级**（[5/7]、[6/7] 步）：`~/.claude/skills/<name>` 和 `~/.codex/skills/<name>` 软链到项目绝对路径，供全局调用（DSH 只用项目级入口）。

`.claude/skills/`、`.codex/skills/`、`.agents/skills/` 已在 `.gitignore` 声明不入版本控制，由 `install.sh` 在本地生成。**`.dsh/skills/` 是例外**：它随仓库追踪，这样在 DSH 中打开项目即可发现技能；`install.sh` 只做幂等刷新，不会改变链接内容。契约测试见 `tests/contracts/test_dsh_skill_support.py`。

### SKILL.md frontmatter 格式

每个 skill 的 `SKILL.md` 以 YAML frontmatter 开头：

| 字段 | 必填 | 说明 |
|------|:----:|------|
| `name` | ✅ | 技能名称，须与目录名一致 |
| `description` | ✅ | 触发条件和用途，≤ 250 字符 |
| `version` | ✅ | 与 `package.json` 版本同步，由 `scripts/dev/sync_version.py` 管理 |
| `allowed-tools` | 按需 | 预授权脚本和仓库相对路径，保持最小授权；Claude Code 中这是“免确认预授权”而非硬拦截，DSH 会忽略该字段，真实权限由宿主 settings/hooks 决定 |
| `whenToUse` | - | DSH 的可选路由提示 |

项目技能省略 `model`，由宿主会话选择模型。保留模型按意图发现和用户直接调用两种入口，不设置 `disable-model-invocation: true` 或 `user-invocable: false`。`description` 说明适合的任务和易混淆入口的边界；执行条件、数据质量与变更确认写在正文。技能可被发现不代表用户授权修改数据。

`tests/contracts/test_skill_metadata_sync.py` 校验元数据和调用方式，`tests/contracts/test_dsh_skill_support.py` 校验相对链接、名称、描述和布尔字段，`check-allowed-tools` 检查命令和路径。DSH 忽略 `allowed-tools` 等客户端专有字段，仍需遵守实际运行环境的权限设置。

分析 skill 的跨 skill 交接摘要按 `skills/_shared/contracts/handoff.schema.json` 组织，不要求脚本直接输出交接 envelope；脚本 JSON 的契约见 `skills/_shared/contracts/*.schema.json`。

- 全局软链、项目级软链与 Claude Code 插件（`${CLAUDE_PLUGIN_ROOT}`）的运行 cwd 可能不同；`bin/stock-analyzer` 提供与 cwd 无关的 launcher（`stock-analyzer scripts/<name>.py ...`），插件/npm/install.sh 三条安装路径都指向同一真实包根目录；技能 frontmatter 同时声明 `python3 scripts/...` 与 `stock-analyzer scripts/...` 两种预授权。
- `allowed-tools` 在 Claude Code 中仅控制技能激活期间的免确认预授权，未列工具仍按权限设置处理；需要硬限制时使用 `disallowed-tools`、settings 权限或 hooks，不要依赖 frontmatter 自带拦截。
- 调度契约自审计：`python3 scripts/dev/check_skill_orchestration.py --ci`（handoff 字段、allowed-tools/launcher 预授权、描述边界、渐进披露预算、跨 skill 依赖）。
- Description 触发评估集在 `skills/_shared/evals/trigger_queries.json`，离线校验 `python3 scripts/dev/eval_skill_triggers.py --check-dataset`；真实评估用 `--run`（需要本机 `claude` CLI）。
- 定时调度槽位单一事实源为 `scripts/config/scheduling.yaml`：`scheduled_task.py` 由其编译 `TASKS`，`gen_scheduling_docs.py --check` 校验 `docs/scheduling.md` 槽位表。

## 扩展开发指南

### 添加新数据源

1. 在 `scripts/fetchers/<数据域>/` 下创建新模块，继承 `BaseFetcher`（行情域批量源可继承 `quote/_base_bulk.py::BaseBulkQuoteFetcher`）
2. 实现 `fetch()` 方法，返回 dict/list 或 None；核心字段无效时返回 `None` 让 manager 切源，不要返回全 0 占位 dict
3. 设置合适的 `priority`（越高越优先；`scripts/config/data_source.yaml` 可覆盖代码默认值）
4. 在 `scripts/fetchers/__init__.py` 的对应 `get_<域>_fetchers()` 中注册：直连源直接 `fetchers.append(...)`，可选依赖源加入 `_try_import` 列表（见 `get_quote_fetchers()`）
5. 在 `scripts/config/data_source.yaml` 补该源的 provider / priority / timeout——provider 名须与 YAML 键一致，否则配置静默失效
6. 补单元测试（fetch 返回契约 + 熔断/降级路径）

```python
# scripts/fetchers/my_custom_quote.py
from common import BaseFetcher, http_get, get_circuit_breaker

class MyCustomQuoteFetcher(BaseFetcher):
    def __init__(self):
        super().__init__("my_custom_quote", priority=5)

    def fetch(self, code: str, **kwargs) -> dict | None:
        if not self.is_available():
            return None
        try:
            url = f"https://api.example.com/quote/{code}"
            data = http_get(url, timeout=8)
            # 解析数据...
            self.on_success()
            return parsed_data
        except Exception as e:
            self.on_failure()
            return None
```

### 添加新因子

1. 在 `scripts/strategies/factors/` 下创建新因子模块
2. 实现因子计算逻辑
3. 在 `scripts/strategies/registry.py` 中注册
4. 更新权重配置 `scripts/config/scoring.yaml`

### 添加新策略

1. 在 `scripts/strategies/registry.py` 的 `STRATEGIES` 字典加入权重配置（5 主因子权重之和为 1.0），或运行时调用 `register_strategy(name, weights, label=...)`（同名默认拒绝覆盖，需 `replace=True`）
2. 若引入新因子，先在 `scripts/strategies/factors/` 实现并在 `scripts/config/scoring.yaml` 配权
3. 不走九因子加权的模式策略放 `scripts/strategies/patterns/`，在 registry 标注为模式策略
4. 在 `STRATEGY_VALIDATION` 加默认条目（立场默认 `in_sample`），补 `tests/unit/test_oos_validation.py` 用例，并在 [strategy-validation.md](strategy-validation.md) 更新口径
5. 冒烟：`python3 scripts/screener.py --strategy balanced --top 10` 跑通基线，再确认新策略名出现在 `list_strategies()` 输出中

### 添加新专家

1. 在 `experts/yaml/<name>.yaml` 新增人设，必须显式写 `active: true`（参与投票）或 `active: false`（legacy，已合并、不投票）
2. `experts/registry.py` 注册；`experts/vote_engine.py` 在 debate 模式只调用 `active: true` 的人设
3. 更新 `experts/README.md` 的人设表，保持"16 份人设 = 8 active + 8 legacy"口径：测试 `tests/unit/test_positioning_consistency.py::test_active_expert_count_is_eight` 硬断言 active 数为 8，新增 active 人设须同步调整该约束与对外表述（需产品专家确认）
4. 合并型人设在 CHANGELOG 记录合并来源与权重

### 添加新技能

1. 创建 `skills/<name>/SKILL.md`
2. 添加 YAML frontmatter（name、description）
3. 更新 `install.sh` 的 `SKILLS` 数组添加新 skill 名
4. 新增追踪链接 `.dsh/skills/<name> -> ../../skills/<name>`（DSH 入口，必须提交）
5. 运行 `./install.sh` 重新生成 `.claude/skills/` 和 `.codex/skills/` 软链并校验三个入口
6. 跑 `python3 -m unittest tests.contracts.test_dsh_skill_support -v` 验证 DSH 契约

```yaml
---
name: my-new-skill
description: 我的新技能 /my-new-skill
---
# 技能说明
...
```

### 行业差异化配置

1. 编辑 `data/industry_thresholds.json`
2. 添加新行业的阈值配置
3. 重启服务生效

```json
{
  "新行业": {
    "roe": { "min": 12 },
    "pe": { "max": 25 },
    "gross_margin": { "min": 30 },
    "debt_ratio": { "max": 65 }
  }
}
```

## 测试与验证

### 单元测试

在仓库根目录的虚拟环境中执行 `python3 -m pip install '.[test]'` 安装测试依赖。`pyproject.toml` 只提供依赖元数据，脚本仍从源码目录运行。CI 直接从同一文件读取基础和测试依赖。

```bash
python3 -m pytest tests/ -x -q
```

### 覆盖率趋势门禁与基线刷新

CI `checks` job 除两档**绝对阈值**（`.coveragerc` fail_under=48 / `.coveragerc-core` fail_under=57）外，还有一道**趋势基线**门禁，拦住"缓慢下滑但仍高于下限"的假绿（例：全仓 59.5% → 58.0% 仍 ≥48，阈值门禁照绿）。

**两档 XML 生成链路**（同一 `checks` job 内串行，后一步依赖前一步的产物）：

1. 全仓：`.coveragerc`（fail_under=48）→ `pytest --cov=scripts --cov-report=xml:coverage-full.xml tests/unit/` → 上传 artifact `coverage-full`（14 天，`if: always()`，门禁红时也可下载定位）。
2. 核心 10 目录：`COVERAGE_RCFILE=.coveragerc-core`（fail_under=57）→ `pytest --cov=scripts/common … --cov-report=xml:coverage-core.xml tests/unit/` → 上传 artifact `coverage-core`。
3. 趋势门禁：`python3 scripts/dev/coverage_check.py --check` 解析两份 XML 的 `line-rate`，与 tracked 基线 `data/coverage_baseline.json`（当前 full 59.46% / core 71.29%）逐档比较；`actual < baseline - 1.0pp` 才 exit 1；缺 XML 时跳过并告警（本地未跑覆盖率不应误红）。

**基线来源与刷新流程**（`data/coverage_baseline.json` 随仓库追踪，不要手改）：

1. 以 CI 真实运行为准（当前 3.11/3.12/3.13 矩阵）；基线只认 CI 口径。
2. 从该次 run 下载 artifact `coverage-full` / `coverage-core`，把 `coverage-full.xml`、`coverage-core.xml` 放到仓库根。
3. 本地执行 `python3 scripts/dev/coverage_check.py --update`（推荐 `.venv/bin/python`），回写 `line_rate` / `recorded_at` / `source`。
4. 检查 JSON diff 与差值，在 PR 中说明下降原因（如"删除 X 死代码/新增未覆盖分支，评审接受 0.8pp 净降"），再提交。
5. **不要用本机 Python 3.15 的数字直接改基线**：解释器/依赖差异会带来几 pp 的 line-rate 漂移，超过 1.0pp 容差后 CI 与基线会长期互相打架。

**CI-only 白名单机制**：趋势门禁依赖同一 job 前序 step 生成的 XML，pre-commit（本机）与 release validate（不跑覆盖率）都无法复刻，故登记在 `scripts/dev/sync_ci_precommit.py` 的 `CI_ONLY_GATES`（`step` 名 + `reason`）。校验语义：

- 白名单门禁的 CI step 必须存在，且命令带阻断参数（`--check`/`--strict`/`--ci`/`--check-json`/`--check-dataset`）；
- 命令**不得**出现在 pre-commit hook / release step（本地无产物时只会 skip，等于假门禁）；
- 白名单与 `GATE_STEP_TO_HOOK` 互斥（同一门禁不能既三入口又 CI-only）；
- 不提供 `coverage-trend` pre-commit hook：跑全量覆盖率需数分钟，且本机解释器与 CI 的 line-rate 差可达数 pp（超过 1.0pp 容差），只在"恰好本地有 XML"时误报；干净 checkout 无 XML 时 hook 恒 skip，收益为零。

**如何新增一个门禁**：

- 默认走**三入口**：ci.yml `checks` 加 step → `.pre-commit-config.yaml` 加 local hook（同命令签名）→ `release.yml` `validate` 加 step → 在 `sync_ci_precommit.py` 的 `GATE_STEP_TO_HOOK` 登记 step 名 ↔ hook id。
- 只有依赖 job 内产物、确实无法本地/发版复刻时，才登记 `CI_ONLY_GATES` 并写明理由；`sync_ci_precommit.py --check` 会拒绝任何未登记的阻断门禁命令。

**门禁清单现状**：阻断门禁由 12 项增至 **16 项**（第八轮新增覆盖率趋势 `coverage_check.py --check`；2026-12-19 新增调度契约/触发评估/定时槽位文档 3 条三入口门禁；其中覆盖率趋势为 CI-only，其余按三入口镜像或既有契约执行）。

### 包含网络请求的测试

```bash
python3 -m pytest tests/ -x -q --run-network
```

### 端到端冒烟测试

```bash
./tests/smoke_test.sh
```

预期输出：`N 通过, 0 失败`

### 手动测试流程

1. 运行单个脚本验证数据获取
2. 运行 skill 命令验证功能
3. 检查输出格式和内容

### 研究数据的复用边界

- `Quote.to_dict()` 与 `.copy()` 在进程内保留本次取数证据，普通 `dict(row)` 或裸 JSON 往返会丢失附加信息。跨进程传递使用 `-j --json-envelope`，按证券代码核对来源与时效。持仓和自选通过 `portfolio.quotes.QuoteSnapshot` 分开统计。
- `common.kline_quality.check_daily_kline` 按原始序列检查日期和复权。近期研究按北京时间和交易日历判断时效，历史回看可显式跳过相对于今天的时效检查。`business.finance_quality` 对批量财报和单股研究按相同规则计数和校验。
- `backtest._run_inputs` 只在一次策略比较、网格寻优或滚动验证中复用相同请求。代码、深度、周期、收盘日期要求或复权口径不同均隔离。每个决策时点仍独立截断历史，失败和空结果允许后续重取。
- `package.json` 的 `files` 逐项列出分发用静态数据，保留 `scripts/dev/clock.py` 和版本来源 `pyproject.toml`。新增运行资源后，执行 `python3 -m pytest tests/contracts/test_dsh_skill_support.py -q` 检查实际清单和隔离导入。持仓、备份、锁、快照和个性化配置不得随包发布。

### 健康检查

```bash
python3 scripts/monitor.py
python3 scripts/monitor.py --json
```

### 回测验证

```bash
python3 scripts/backtest.py --strategy balanced --top 5 --days 60
python3 scripts/backtest.py --optimize --strategy balanced
```

## 贡献流程

### Git 规范

- 提交信息：Conventional Commits（`feat` / `fix` / `docs` / `refactor` / `chore`）
- 标题与正文使用中文
- 分支命名：`<type>/<短描述>`

### 示例

```bash
git commit -m "feat: 添加新数据源"
git commit -m "fix: 修复编码问题"
git commit -m "docs: 更新 API 文档"
```

### 提交前检查

```bash
# 运行测试
python3 -m pytest tests/ -x -q

# 端到端测试
./tests/smoke_test.sh
```
