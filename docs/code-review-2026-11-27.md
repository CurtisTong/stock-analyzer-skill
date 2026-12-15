# 分模块深度审查报告（2026-11-27）

> **范围**：`scripts/`（279 个 Python 文件 / 59,753 行，13 个包 + 42 个顶层 CLI）、`experts/`（30 文件）、`skills/`（12 个 SKILL.md）、`tests/`（224 文件 / 3,513 条用例）、`.github/`、根目录配置与文档。
> **方式**：12 个模块并行静态审查（每个模块独立读码 + 局部复现 + 定向跑测试），关键 P0/P1 由审查负责人**二次独立复现**。所有 P0 均已在本机实跑或数据交叉验证。
> **基线**：`pytest tests/ -q` → **1 failed, 3,499 passed, 17 skipped**（88s）。唯一失败项是时间耦合用例（`test_is_trading_day_is_not_is_trading_hours`），见 §4.10。
> **本次审查未修改任何源码**（工作区中 `data_quality.py`/`quote.py`/`SKILL.md` 的未提交改动属审查对象，非本报告产物）。

---

## 1. 结论摘要

| 项目 | 结论 |
| :-- | :-- |
| 总体评价 | 工程化骨架（熔断/限流/原子写/降级链/信封/门禁）明显强于同类脚本仓库，但**验证层、数据层、契约层三条主线同时存在"看起来生效、实际没生效"的系统性缺陷** |
| 严重度分布 | **P0 × 5**、**P1 × 30**、P2 × 40+、P3 × 25+ |
| 与上轮对比 | 上一轮（2026-11-21）修复的 33 项 P0/P1 中，**26 项确认真实修复**、**7 项部分修复**（无一项回退）；本轮 P0 全部是**上轮未覆盖或修复未收口**的位置，详见 §8 总表 |
| 最需优先处理 | ① CI `checks` job 在 HEAD 上恒红，mypy 与两档覆盖率门禁从未执行；② 腾讯源总市值/流通市值字段索引互换；③ 回撤熔断权益曲线缺初始资金起点；④ 回测风险指标为毛口径、与净收益自相矛盾；⑤ 顶层 CLI 机器可读契约在两个面上失效（失败无 JSON + `-j` 被污染） |
| 一句话结论 | **"绿灯"目前不是质量信号，"数据"也不总是真实数据，"JSON"也不一定是合法 JSON**——先修 5 个 P0 恢复"可信度"，再处理 30 个 P1 收口"静默降级"，否则这个仓库的自动化结论（选股/回测/OOS/风控）都不能直接采信 |

### 1.1 五个 P0（均已独立复现，证据见 §3）

| # | 问题 | 影响面 |
| :-- | :-- | :-- |
| P0-1 | CI `checks` job 在干净 HEAD 上三处必然失败 → 其后的 mypy×3 与 48%/57% 覆盖率门禁**从未执行** | 全仓质量信号，影响所有模块"CI 通过"的可信度 |
| P0-2 | 腾讯行情 `total_cap`/`circulating_cap` 字段索引互换（44/45 取反） | 估值/容量/筛选/锚点/DCF 全部按"总市值"消费，成倍失真 |
| P0-3 | 回撤熔断权益曲线缺初始资金起点，早期连亏被低估 | 风控硬阻止在最危险区间失效，且报告输出错误回撤数值 |
| P0-4 | 回测日收益序列不扣成本，风险指标为毛口径 | 夏普/索提诺/最大回撤/卡玛与总收益自相矛盾，`--optimize` 目标函数看不见摩擦 |
| P0-5 | CLI 机器可读契约双向失效：5 个脚本失败分支不输出 JSON 且 `exit 0`；`backtest -j` 全分支 stdout 被进度污染且失败仍 `exit 0` | SKILL/LLM 按"stdout 是纯 JSON + 退出码表失败"消费时全线失效 |

---

## 2. 分模块评分与定位

| 模块 | 规模 | 评分 | 定位问题 |
| :-- | --: | :-- | :-- |
| `common`（基础设施） | 5,187 行 / 22 文件 | B+ | 上轮 8 项修复**全部真实成立**；本轮问题集中在新写的 `data_quality` 陈旧判级（未提交改动） |
| `fetchers`（数据源） | 4,843 行 / 52 文件 | C+ | **P0-2 所在**；配置对 8 个域失效、复权口径未闭环、429 抑制链断裂 |
| `data`（数据中心） | 3,788 行 / 15 文件 | C+ | `fetch_time` 语义缺陷 + K 线 TTL 与 bar 完整性解耦 + 情绪面板失败当 0 |
| `strategies`（策略因子） | 8,721 行 / 53 文件 | B− | OOS 状态机依赖"文件纪律"而非内容自洽；宏观门限仓位倒挂 |
| `backtest`（回测） | 2,930 行 / 6 文件 | C | **P0-4 所在**；walk-forward 异构池失效、JSON 契约破坏 |
| `business`（业务层） | 3,459 行 / 10 文件 | B− | 降级信息在输出层丢失；`--no-finance` 必然崩溃；VaR 与持仓无关 |
| `technical` + `chan` | 5,659 行 / 31 文件 | B | **算法内核质量最高**（手算逐位一致、无前视偏差）；问题是"接线"——`/stock` 丢弃缠论结果导致两入口结论相反 |
| `portfolio` + `monitor` | 6,765 行 / 24 文件 | C+ | **P0-3 所在**；风控状态机被非清仓事件污染；Web 安全细节 |
| `experts` + `skills` | 7,266 行 + 12 skill | B+ | 注册表/YAML/投票闸门自洽；文档与实现有零星漂移 |
| `tests` + CI | 224 文件 / 3,513 用例 | D+ | **P0-1 所在**；门禁"假绿"、时间耦合、仓库外依赖 |
| 顶层 CLI | 13,662 行 / 42 脚本 | D | **再一个 P0**：5 个脚本失败分支无 JSON 且 exit 0；7 个脚本 `-j` 输出被污染 |
| 架构/文档/横切 | — | B | 文档口径基本可核对，但 fetcher 数量三处口径不一、30MB 未跟踪产物 |

---

## 3. 五个 P0 详述（含复现证据）

### P0-1 CI `checks` job 在 HEAD 上恒红，质量门禁从未执行

**位置**：`.github/workflows/ci.yml:50-51, 57, 59-60`（步骤链）；失败步骤本身在 `scripts/dev/gen_script_catalog.py`、`scripts/dev/lint_silent_excepts.py`、`black`

**证据（干净 HEAD 导出 `git archive HEAD` → /tmp/headcheck，逐条实跑）**：

```
gen_script_catalog.py --check    → exit 1（script-catalog.md 受管区域不是最新）
  - announcements/events/kline/quote 缺 --json-envelope 记录
  - chan.py 描述被生成成「（无描述）」
lint_silent_excepts.py --strict  → exit 1（2 处裸 except 缺日志）
  - scripts/dev/scheduled_task.py:203
  - scripts/dev/verify_sector_names.py:245
black --check scripts/ experts/ tests/ → exit 1（53 files would be reformatted）
ruff check（同环境）             → exit 0（仅 ruff 是绿的）
```

**因果链**：`ci.yml` 的 `checks` job 按顺序执行 `gen_script_catalog --check` → `--check-json` → `lint_silent_excepts --strict` → `black --check` → `ruff` → `mypy ×3` → 两档覆盖率（48% / 57%）。GitHub Actions 首个失败步即中止 job，因此**第 121 行之后的 mypy 与两档覆盖率门禁全部被跳过**。

**影响**：53 个文件未格式化本身就是"black 长期没跑过"的旁证；`checks` 在 main 上恒红意味着分支保护失效，且"核心 10 目录 57% 覆盖率"这道门禁**实际不存在**。同期其他模块的改动从未经过 black/mypy/覆盖率检查——本报告中任何以"CI 通过"为依据的历史结论都要打折扣。

**建议**：① 重跑 `gen_script_catalog.py` 生成器并修 `chan.py` 描述提取（模块 docstring 不在首行）；② 两处 `except Exception` 补 `log_silent_fallback`；③ 全仓 `black` 格式化一次；④ 把 lint/catalog/format 拆成**独立 job** 或加 `continue-on-error`，避免单点红吞掉 mypy 与覆盖率两条更重要的门禁；⑤ 修完在 PR 上确认真实转绿。

---

### P0-2 腾讯源总市值/流通市值字段索引互换

**位置**：`scripts/common/parsers.py:93-94`（`TENCENT_FIELDS = {"total_cap": 44, "circulating_cap": 45}`）、`:142-143`（输出）
**消费者**：`dcf.py:448-463`（EV≈市值、shares=total_cap/price）、`valuation.py:68-69`（PS）、`capacity.py:51`（大市值容量阈值）、`screening_service.py:386`（min_survival_cap）、`market_anchor.py:348`（换手承接比）

**证据一（代码对照）**：东财源方向相反且正确——`eastmoney_quote.py:75-76` 把 `f116 → total_cap`、`f117 → circulating_cap`（东财 f116=总市值、f117=流通市值）。腾讯的 44/45 与东财语义相反，说明至少一侧错。

**证据二（本机缓存交叉验证，决定性）**：遍历 `.cache/quote_*.cache`（腾讯源真实落盘数据，87 个有效样本）：

```
腾讯源缓存样本=87，其中 total_cap < circulating_cap 的比例 = 46/87
样例（code, name, total_cap亿, circulating_cap亿）：
  600028 中国石化   5432.81 < 6929.01
  002714 牧原股份   1408.99 < 2479.50
  000001 上证指数 568611.57 < 631922.82
  600019 宝钢股份   1295.55 < 1317.82
```

A 股总股本恒 ≥ 流通股本，**总市值不可能小于流通市值**。46/87 反转只能来自字段取反。（另：指数样本上 `000001 上证指数` 与 `000001 平安银行` 出现同 code 冲突，属另一处代码归一问题，见 §4.2。）

**影响**：对限售股/次新股/科创板/大蓝筹（如中国移动真实总市值约 2.29 万亿，当前给出约 952 亿）会成倍失真；同一只股票在腾讯源与东财源给出不同估值结论 → **静默错误数据 + 错误投资结论**。这正是"测试只测结构不测语义"的典型后果：现有用例只断言字段存在、未断言 总市值 ≥ 流通市值。

**建议**：交换 44/45；加两条防线——① 解析层断言 `total_cap >= circulating_cap`（不满足则告警并标记 degraded）；② 用"总股本≠流通股本"的真实报文样本做契约测试。

---

### P0-3 回撤熔断权益曲线缺初始资金起点

**位置**：`scripts/portfolio/guardrails.py:179-191`（`check_protections`）、`:361-366`（`sync_breakers`）

**证据（本机实跑）**：

```python
from portfolio.guardrails import check_protections
check_protections([{"profit": -20000}, {"profit": -5000}], initial_capital=100000)
# → {'triggered': False, 'drawdown_pct': 6.25,
#    'message': '累计利润回撤 6.2%（未触发，阈值 15.0%）'}
# 真实回撤：(100000 → 75000) = 25%
```

**根因**：权益序列只 append `initial_capital + acc`（逐笔累计利润后的值），**没有把交易前的初始权益作为 t0 点**。于是 `check_max_drawdown` 的峰值取到第一笔亏损后的 80000，而非 100000。

**影响**：账户"开户后先连亏、尚未创出利润新高"的最危险区间里，回撤熔断**不触发**、`breakers` 不落盘；同时健康报告输出"累计利润回撤 6.2%（未触发）"+"保护机制全部正常"——**静默产出错误风控结论**。测试 `tests/unit/test_guardrails.py::TestDrawdownOnEquityBasis` 还把"峰值 900"这种缺起点口径写进注释，把错误固化了。

**建议**：权益序列先 append 初始权益再逐笔累加；回撤计算取全量交易（`TradeLog.query()` 默认 `limit=100`，超过 100 笔还会截断更早的已实现收益）；修正该测试的峰值断言。

---

### P0-4 回测风险指标为毛口径，与净收益自相矛盾

**位置**：`scripts/backtest/engine.py:660-671`（`_calc_daily_returns` 直接由收盘价算，不含成本）、`:552-555`（只在期收益 `ret` 上扣 `total_cost`）、`scripts/backtest/metrics.py:77-78, 125-163, 177`（夏普/索提诺/回撤统一用 `daily_returns`）

**证据（代码确认）**：

```python
# engine.py:_calc_daily_returns —— 纯价格变动，无成本
returns.append((bars[j].close - bars[j-1].close) / bars[j-1].close)

# metrics.py —— total_return 用净口径 result["returns"]，
#                sharpe/max_drawdown 用毛口径 all_daily_returns
all_returns = result["returns"]; all_daily_returns = result.get("daily_returns", [])
```

模块审查进一步实测：同一组行情只改成本参数（默认 vs 佣金/滑点/印花税各 2%），**sharpe 0.26/0.26、sortino 29.11/29.11、max_drawdown 5.66%/5.66% 完全不变**，而 `total_return` 从 -3.84% 变为 -76.89%。

**影响**：每次回测都可能输出"年化 -99.8% + 夏普 0.26 + 最大回撤 5.66%"这类自相矛盾的报告；`--optimize` 以 sharpe 为目标函数，**成本/摩擦对参数选择完全不可见**——v1.25 引入的成本参数部分落空。

**建议**：`daily_returns` 也按净口径生成（把总成本按持有天数摊销到每期），保证 total/annualized/Sharpe/Sortino/MaxDD/Calmar 同口径；补回归测试断言"改 commission 必须改变 sharpe 与 max_drawdown"。

---

### P0-5 CLI 机器可读契约在两个面上同时失效

**证据（离线实跑，venv 3.15.2）**：

```
# 面一：失败/无数据分支输出中文句子、不输出 JSON、退出码 0（以下两例为本机复现）
scripts/block_trade.py -j sh600989   → stdout 42 字节「近 30 日 sh600989 无大宗交易记录」，rc=0
scripts/cb.py -j                     → stdout 61 字节「可转债数据不可用（接口异常或无活跃转债）」，rc=0
# 同模板：scripts/ipo_calendar.py:79-81、scripts/limit_up.py:73-75、scripts/industry_beta.py:344-346
# （这三者有数据时输出合法 JSON，污染只在无数据/失败分支命中——即最容易被误判为"成功"的路径）

# 面二：成功分支 JSON 被进度行污染
scripts/backtest.py -j --codes sh600989 → rc=0，stdout 12.9 KB
  前 3 行：「📊 回测股票池: 1 只」/ 空行 /「📈 回测策略: balanced…」→ json.loads 抛 Expecting value
scripts/backtest.py --codes sh999999  → 「❌ 无法获取足够的 K 线数据」，rc=0（失败也成功）
```

**根因**：`print()` 直接写 stdout 且不判 `args.json_output`（`backtest/cli.py:505,512-519,521,567,610,674-679`）；5 个脚本的"无数据"早退分支在 JSON 分支之前且不区分模式。

**影响**：`/backtest`、`/screener --full-market`、`hot_rank`、`factor_ic` 等都被 SKILL 直接按 JSON 消费；失败时拿不到非零退出码，调度/CI/自动化会把"没跑成"当"跑完了"。这是**契约层**的 P0：它不产生错误数值，但让所有下游无法可靠判断"我拿到的是什么"。

**建议**：① 所有进度输出改 `file=sys.stderr`（行业惯例）或统一 `if not args.json_output` 守卫；② 5 个失败分支改为 `print(json.dumps({"error": ..., "data_quality": ...}))` + `sys.exit(1)`；③ 抽 `common/cli_base` 的 `emit_json/emit_error` helper 统一实现；④ 补"`--json` 时 stdout 必须是纯 JSON"的 CLI 子进程契约测试（覆盖单策略/`--all`/`--walk-forward`/`--full-market`）；⑤ 区分退出码：业务失败 1、参数错误 2、watchdog 超时改 3 或 124（当前与 argparse 的 2 撞码）。

---

## 4. 分模块详评

### 4.1 `scripts/common` — 基础设施（22 文件 / 5,187 行）

**上轮 8 项修复全部经代码级核对确认成立**（非纸面修复）：

| 上轮项 | 结论 | 证据 |
| :-- | :-- | :-- |
| P1-1 cache 跨进程 flock 互斥 | ✅ 真实成立 | 锁加在按 key 固定的 `.lock` inode，`LOCK_EX` 覆盖 check/write/`os.replace` 全程 |
| P1-3 rate_limiter 退避 + try/finally | ✅ | `acquire()/slot()` 先 `sleep` 再 `sem.acquire()`；`slot()` 用 finally 释放 |
| P1-4 http 响应超限连接污染 | ✅ | 超限抛 `_ResponseTooLarge` 后 `_invalidate_connection` 而非回池 |
| P1-5 空降级链归档 | ✅ | 空链也写 `[]` 覆盖，不再沿用上次失败血缘 |
| P2 429 静默吞异常 | ✅ | 429/429_retry/error 三态均写血缘 + `last_error` |
| P2 Session 线程安全 / Retry 硬编码 | ✅ | thread-local Session 按 `max_retries` 分桶 |
| P2 `@file` 前缀绕过 | ✅ | 改 `Path.is_relative_to(DATA_ROOT.resolve())` |
| P2 silent_fallback 永久去重 | ✅ | 真实故障改为 60s 时间窗，仅缺依赖保留永久去重 |

**本轮问题（集中在新写的陈旧判级）**：

- **P1｜`stale` 判级在生产路径不可达**（未提交改动，若随本次发版应升 P0）
  `scripts/fetchers/` 全目录**零** `fetch_time` 赋值；`data/__init__.py:540` 用 `d.get("fetch_time") or _now_iso()` 兜底 → 缓存命中时数据时间被重置为**读取时刻**。因此 `data_time ≈ checked_at`、`staleness_seconds ≈ 0`、`stale` 恒 False。`quote.py:84` 与 `skills/stock/SKILL.md` 新增的"缓存命中旧价不再渲染成 ok"承诺**双双空转**；测试用手工注入的 `fetch_time` 构造，形成假绿。
- **P2｜`checked_at` 只到分钟**（`data_quality.py:66-67`）：`_now()` 丢秒，与秒级 `fetch_time` 相减可成负数 → 被 `_staleness_seconds` 静默转 `None`；盘中 90s TTL 下最多低估 59s。
- **P2｜批量行情按"最新一行"判陈旧**（`:152-171`）：9 只标的里 8 只 3 天前缓存 + 1 只新价 → 整体 `stale=false`，且 rows 无 per-row 标记。
- **P2｜判级阈值与缓存 TTL 同源同值**（`quote.py:89` vs `data/__init__.py:144`）：缓存层已按同一 TTL 过滤，判级窗口被压到 TTL×(1,1.1] 这条抖动带内，灵敏度≈0。
- **P3｜`staleness_ttl` 负值会让**所有行情恒判 stale（真值判断 `bool(staleness_ttl)`）。
- **P3｜`degraded_fields` 混入非字段 token `"stale"`**，且 `envelope_rows` 传 `field_map={"quote": ()}`，真正的价格字段名从未进入。
- **P3｜`quote.py:77` 空结果兜底 `fetch_batch(codes)` 会重复调用 `get_quotes`**，全源故障时耗时翻倍。

**正面**：`sources_detail` 落地干净（event/detail 保真、畸形条目跳过、detail 截断 200）；"陈旧≠缺失"（值保留、只收紧结论）这条硬约束守住了；三层边界未被打破。

---

### 4.2 `scripts/fetchers` — 数据源层（52 文件 / 4,843 行）

**上轮修复验证**：P1-6/P1-8/P1-9/P1-10/P1-12 确认真实修复；**P1-11 部分**；**P0-2 第二半（复权口径）未闭环**。

| 上轮项 | 结论 | 说明 |
| :-- | :-- | :-- |
| P0-2 sina 优先级 | ✅ | YAML/代码 priority=0，kline 首源已是 eastmoney(8) |
| P0-2 `KlineBar.adjust` 隔离 | ⚠️ 部分 | 字段与缓存键有了，但 **pytdx（不复权）YAML priority=5 高于 efinanced(4)/akshare(3)，且不标 `adjust="none"`**；`get_kline(adjust=)` 无生产调用方；全仓无代码读 `KlineBar.adjust` |
| P1-6 显式 provider + 独立熔断 | ✅ provider/name 正确；⚠️ 但配置对 8 个域失效（见下） |
| P1-7 THS is_minimal 透传 | ✅ | `Quote.is_minimal/is_realtime` + `neutralize_minimal_quotes` |
| P1-8 东财核心价 `"-"` 切源 | ✅ | `f43` 无效即返回 None 让 manager 切源（其余字段仍 to_float→0） |
| P1-9 腾讯涨跌停价 | ✅ | 47/48 段输出，`astock` 封板分支可达 |
| P1-10 baostock 退避 | ✅ | 改 5 分钟窗口节流 |
| P1-11 增减持四分支 | ⚠️ 部分 | **fetcher 端四分支正确，但消费端 `data/event.py:87` 仍是二分**：`unchanged`/`unknown` 被渲染成"大股东减持"（已复现） |
| P1-12 雪球代码处理 | ✅ | 后缀/BJ 前缀/跨市场 NOT_HANDLED + 返回 code 校验 |

**本轮新增问题**：

- **P0-2**：腾讯 total_cap/circulating_cap 互换（见 §3）。
- **P1｜`data_source.yaml` 对 8 个数据域从未生效**：`get_flow_manager/get_lhb_manager/get_event_manager/get_chip_manager/get_block_trade_manager/get_limit_up_manager/get_ipo_manager/get_cb_manager` **全仓零调用方**；这些域的生产入口是 `get_xxx_fetchers()` 取裸列表 + `fetch_with_breaker`。实测 `limit_up` fetcher `retry=3`（YAML 写 2）、`flow` sina priority=8（YAML 写 3）、`enabled:false` 无法关闭。P1-6 的回归测试是自己手工构造 manager 才断言生效——**生产路径根本没构造它**。与 YAML 首行"运行时优先级以此文件为准"直接矛盾。
- **P2｜429 抑制链断裂**：`xueqiu_quote`/`sina_flow`/`performance_forecast`/`akshare` 用 `except Exception: return None` 把 `RateLimitError` 吞成"无数据"；`fetch_with_breaker`/`fetch_with_fallback` 的 429 分支也**从不调用 `mark_429`**（对比 `DataFetcherManager.fetch` 会）。实测被吞后 `failure_count == 0`。screener 并发下会把限流转成封禁。
- **P2｜分页半途失败当完整**：`_fetch_all_pages` 第 N 页反爬 HTML 时 `break` 且 `truncated` 仍 False → 龙虎榜/事件/IPO/可转债/涨停池把"部分数据"当完整结果统计。
- **P2｜批量行情绕过熔断/限流**：`fetch_many` 每批直接 `http_get(max_retries=1)` + `except: continue`，不经过 breaker/limiter；`_get_quotes_tencent_batch` 每次新建 fetcher 实例（YAML timeout/retry 不生效）。而 `get_quotes` 在 n≥200 时**正是 screener 全市场主路径**。
- **P3｜可选依赖缺失的 fetcher 仍注册**（`is_available()=True`，降级链出现"从未真正请求"的源）；`max_datalen/timeout/retry` 对多数 K 线源是死配置；`NorthboundFlowFetcher` 的 `enabled=False` 会被 YAML `enabled:true` 覆盖。

**正面**：降级链按 code + thread-local 隔离、success_provider 补齐、HTTPStatusError 不计熔断、每域工厂单例 + LazyRegistry 双检锁，骨架扎实。

---

### 4.3 `scripts/data` — 数据中心（15 文件 / 3,788 行）

**上轮修复验证**：`sentiment_panel` 的 `_cache_ts` 串期 ✅（改 per-entry timestamp + 锁 + 逐条过期）；`cache.max_size/max_age` 死配置 ✅（`_effective_cache_limits()` + 每 50 次 put 清理）；`parallel_timeout` 误用 ⚠️ 改为独立键但**变死配置**。

- **P1｜`fetch_time` 语义缺陷（跨模块根因）**：`_dict_to_quote`(`:540`)/`_dict_to_kline_bar`(`:642`)/`_dict_to_finance_record`(`:738`) 均用 `d.get("fetch_time") or _now_iso()`，而 fetchers 从不写该字段 → **数据时间恒等于解析时刻**。这一处缺陷同时污染：`data_quality` 的 stale 判级（§4.1）、`/stock` 的 JSON `data_time`（`stock_analysis.py:199-200`）、`technical/astock.py` 的"K 线与行情同日"保护（`Quote` 无 `day` 字段 → `same_day` 恒 True）。**修复点在这一层，不在 `data_quality`**：缓存写入时固化 `fetch_time`（只往原始 dict 注入，**不要**改缓存 `to_dict()`——`:146-151` 记录了"缓存 to_dict 再读回会双重归一化 ×10000"的已知坑）。
- **P1｜K 线缓存 TTL 与 bar 完整性解耦，收盘后可能返回"盘中半根 K 线"**：`data/__init__.py:255-289` 中 `scale=240` 用 `kline_240m_cache_ttl=3600s`、分钟级用 21600s，命中分支只比对**末根日期**、**不校验该 bar 是否已收线**。典型时序：14:00 跑一次（当日日 K 被缓存的盘中半根 bar）→ 15:30 收盘后再跑 → TTL 内命中，收盘价/最高低/量全部缺最后 30–60 分钟（含 14:57–15:00 收盘集合竞价），而 `day` 是今天、即便传 `require_date` 也会通过。**唯一护栏 `require_date` 全仓无生产调用方**（36 个 `get_kline` 调用点零使用）。
- **P1｜情绪面板把"炸板池拉取失败"与"今日无炸板"记为同一个 0**：`sentiment_panel.py:76-79` 的 `except Exception: return []` 与"接口正常但池为空"返回同值；`refresh_panel` 只在**两池同时为空**时返 None。于是 `broken_count=0` → 消费端 `sentiment_overlay.py:62-67` 算出 `seal_rate=1.0`（封板率 100%）→ 失去 `ice` 判据，并把 100% 写进 `sentiment_snapshots.json`（回测/IC 的数据源，污染会固化进历史）。同文件对 `limit_down_count` 已用 `None` 表示缺失，说明设计上能区分，`broken/limit_up` 未照做。
- **P2｜行情 TTL 在"读取时刻"按 `is_trading_hours` 切换**：写入时不带 TTL，`get_quote`(`:144`) 在读取时调 `get_quote_cache_ttl()`。实测（冻结时钟 15:05 + 回填 mtime）：age=900s HIT、990s MISS → **收盘后约 15–16 分钟窗口内仍把 14:50 的价当"当前收盘价"返回**；叠加 `fetch_time` 兜底缺陷后输出上完全不可辨。
- **P2｜`is_trading_hours()` 用本机时区而非北京时间**：`data/config.py:149` 用 `dev.clock.now()`（= `datetime.now()`），而同模块 `market_now()` 注释明确写"CI/海外主机的本地时区会错日…取数日期默认值一律用本函数"。实测（冻结到 UTC 02:00 = 北京 10:00 盘中）`is_trading_hours()=False`、`get_quote_cache_ttl()=900` → 海外主机盘中价格最多旧 15 分钟，且 `quote.py:89` 又把这个 900 当 `staleness_ttl`，等于**自己给自己发"新鲜"证明**。
- **P2｜`sentiment_panel`/`zt_pool` 取"今天"用 `datetime.now()`**：`:156`/`:218`/`zt_pool.py:55` 均为本机 naive 时钟。UTC 主机 16:00–24:00（北京次日 00:00–08:00）会取到北京"昨天"，使 `:212-227` 的"历史回填不取当日跌停"护栏失效——正是该行注释声称已修的前视污染。
- **P2｜默认股票池混入 5 个 `_meta` 伪代码**（本机复现）：`load_universe` 默认分支 `for items in sectors.values(): all_codes.extend(items)` 未跳过 `_` 前缀键，`extend(dict)` 把键名当代码。实测返回 **232 个，前 5 个为 `['note','source','total_sectors','total_stocks','updated']`**（真实 227）。`load_full_market_universe` 与 `pool.py` 都有该过滤，此处漏了；伪代码还会污染 `_universe_fingerprint` 的 SHA1 → 历史 OOS"同池"判定失效。
- **P2｜data 层缺 `total_cap >= circulating_cap` 跨字段质检**：`_dict_to_quote:520-545` 对两字段各自独立归一，无比较、无告警；唯一探测在 `chip_dist.py:61-64` 且只记 note 不纠正、不回流 `data_quality` —— 与 P0-2 叠加时错误无 warning 传播。
- **P2｜财务 `None` 语义未贯通到输出**：`stock_analysis.py:173-179` 解包后**丢弃 `FinanceMeta`**，`stock._with_data_quality` 又不传 `degraded/stale` → 财务字段残缺时信封仍 `status=ok`、`conclusions_allowed=true`；同一份财报在 screener 会降级、在 stock 不会。
- **P3｜`parallel_timeout` 变成无人消费的死配置**（`config.py:41-48,76,99-102` 零消费方，实际并行预算仍是 `get_quotes` 里硬编码 `min(30+n//500*10,120)`）；`get_kline:275` 仍是 `if cached:` 而 `get_quote`/`get_finance` 已改 `is not None`；`sentiment_panel.py:383-386` 有恒真死分支。

**正面**：缓存键 `v4` 版本化 + 把 `scale/datalen/adjust/periods` 纳入键；缓存存原始 dict 规避二次归一化；`common/cache.py` 固定 `.lock` inode + 原子写；单位归一单一真相源（`_normalize_volume/_amount/_cap` 全部委托 `common.utils`，科创板 688/689 的"股 vs 手"特判集中）；`pool._board_key` 修了"主板键名错配导致整段丢弃"；`is_st` 覆盖 ST/*ST/退市/"X退"且无双轨实现；`_universe_fingerprint` 顺序无关稳定。

---

### 4.4 `scripts/strategies` — 策略与因子（53 文件 / 8,721 行）

**上轮修复**：P1-17 event 剔除归一 ✅、v1.23.1 单池不升级 ✅、双层 `get_validation` ✅；**P1-16 池指纹部分**。

- **P1｜OOS 顶层状态未与 `pools` 内容重算**：`registry.py:162` 直接透传 `oos.get("validation_status")`，`load_oos_overrides` 只 `json.load` 不校验。**手写 JSON 即可声称 `oos_verified`**（已复现：`{"balanced":{"validation_status":"oos_verified","pools":{"default":{"win_rate_pct":10,"n_stocks":5,...}}}}` → `get_validation` 返回 `oos_verified`）。更现实的是生产路径本身：`multi_stock_backtest.py:503-513` 先按单池写顶层 status，`:538` 才多池判定、`:546` 覆盖——**两步之间崩溃即留下单池 `oos_verified`**。
- **P1｜空/缺失池指纹被跳过**：`_fingerprint_collision` 只纳入 `str` 且非空的指纹，空指纹直接忽略。实测 `evaluate_multi_pool({"default":(60,40,5),"large":(60,40,5)}, {"default":"","large":""})` → `oos_verified`。**而上轮 P1-16 想拦的正是"同一批股票换 pool_type 重跑"**。
- **P1｜池结果无时间戳/无 TTL**：`pools[pool_type]` 不写 `validated_at`，顶层 `validated_at` 全仓无读取方。实况 `data/strategy_oos_validation.json` 里 `ma_volume_momentum` 的 `validated_at=2026-10-22`、且两池**都没有 `universe_fingerprint`** ——数月前的旧口径结果永久参与联合判定。
- **P2｜`evaluate_multi_pool` 缺指纹时整段跳过校验（默认不安全）**：`if pool_fingerprints:` 才校验，不传即放行。
- **P2｜宏观门限 YELLOW/ORANGE 仓位上限倒挂**：`gate.py:46-48` → GREEN 1.0 / **YELLOW 0.5 / ORANGE 0.6** / RED 0.0。风险更高反而允许更多仓位；被 `screening_pipeline.py:390-394`（截断输出条数）与 `portfolio/rebalance.py:22-26`（减仓建议）同时消费。
- **P2｜`overlay` 在 regime 缺桶时借用"任一份 IC"**（`overlay.py:336-340`）：用别的市场状态的 IC 实时调权，方向可能相反且无 warning。
- **P2｜分红因子用 PE 倒数估算股息率**（`dividend.py:38-43`）：真不分红（`0`）与数据缺失共用分支，PE=8 的周期股被估成约 3.1% 股息率；红利因子实质变成低 PE 因子副本，与 `valuation` 共线。
- **P3｜`ma_volume_strategy.py` CLI 数组错位**：`closes` 过滤了坏数据、`records`/`volumes` 未过滤 → 信号日期与价格错位一天（已复现 40/39/40 长度）。

**正面**：OOS 立场保守（默认 `in_sample`，删 JSON 即回落）；指纹双路径（Jaccard ≥0.8 / SHA1 序列 ≥0.875）设计合理；IC 读取四重守卫（缺失/损坏/全 0/7 天过期）；因子异常统一降级中性 50 且与回测口径一致。

---

### 4.5 `scripts/backtest` — 回测（6 文件 / 2,930 行）

**上轮修复**：P1-13 PE 口径 ⚠️ 部分、P1-14 市值/换手 ⚠️ 部分、P1-15 真实入池数 ✅、P1-17 ✅、基准 off-by-one ✅、alpha 单位 ✅、夏普年化 ⚠️ 部分。

- **P0-4**：风险指标毛口径（§3）。
- **P1｜涨跌停不可成交在默认前复权下约 22% 漏判**：`engine.py:320` 调 `get_kline` 未指定 `adjust`（数据层默认前复权），而涨跌停判定用 `_limit_price(prev_close×(1±ratio))` 与 `close` 精确比较——**该等式只对未复权价成立**。随机化复现：漏判涨停 21.7%、跌停 22.8%；`factor=1`（不复权）时漏判 0%。另外 ST 名单用"今天"的实时行情套到历史所有时点。
- **P1｜PE 未知被置 0 后进入"亏损股"分支**：`compute_pe` 对累计期返回 `None` → 引擎置 `pe=0.0`，而 `valuation_score` 的 `if pe <= 0:` 是**亏损股分支**（PS-proxy 加分）。实测同一盈利股 `pe=0` 得 48 分 vs 年报口径 `pe=10` 得 90 分。按法定披露日历模拟，**66% 的交易日最新可见报告是累计期** → 估值维度对 2/3 时间窗系统性误判。
- **P1｜walk-forward 异构池失效**：`eval_start/eval_end` 是**绝对 bar 下标**，而引擎只要求 `len(bars) >= 60` 就入池。长短历史混合池下（280 根 vs 200 根，同末根）：window0 的 OOS 在长历史股上是 07-10~07-15、短历史股上是 09-08~10-03 —— **同一窗口内跨股票落在相隔约 3 个月的日期上，且与 window2 的 OOS 日历重叠**。"窗口互不相交"只在单只股票内部成立；现有集成测试全部用单只/等长 K 线。
- **P1｜walk-forward IS 池化重复计入重叠训练段**：`is_ctx.eval_start` 恒为 0，引擎从 `i=MIN_HISTORY` 评估到 `train_end`，故窗口 w 的 IS 覆盖 `[60, train_end)` 全历史而非 docstring 声称的 `[w*step, w*step+train_days)`。实测池化 IS 120 期/12.08% vs 唯一区间 36 期/3.16%（**虚高约 3.8 倍**）→ 用户看到"IS 12% vs OOS 2%"会误判严重过拟合。
- **P1｜`-j` stdout 被进度行污染**：`cli.py:505` 在分支前无条件 `print("📊 回测股票池…")`，`:520/:567/:674` 同样。实跑 `backtest.py --codes sh600519 -j`，`json.loads(stdout)` 抛 `Expecting value: line 1 column 1`。
- **P1｜walk-forward/optimize 的 `data_quality` 恒 `failed`**：`cli.py:376` 用 `payload.get('total_return_pct') is None` 判 kline failed，而 `walk_forward.to_dict()` 顶层只有 `oos_total_return_pct`。成功的 OOS 结果被标成"K 线不可用、不得下结论"；`skills/backtest/SKILL.md:39` 还把这个行为写进了契约。
- **P2**：基准缺失期补 0 并被当作有效期（alpha/IR/beta 虚高）；Sortino 分母口径非标准（实测 -11.07 vs 标准 -0.56）；年化用 `--days` 而非实际评估跨度（12.61% 年化成 171% vs 真实 111%）；`multi_stock_backtest` 的"基准"是套了 -8%/+20% 止损的策略回测而非指数 buy&hold；`--walk-forward` 静默忽略全部成本参数；回测失败仍 `exit 0`。

**正面**：T+1/跳空成交/跌停顺延/分板块 10-20-30cm/涨跌停价 `Decimal ROUND_HALF_UP` 实现扎实；财报披露时点 + 多期回退消除 quality 前瞻；三处降级披露字段（`factor_degradation`/`event_excluded_from_scoring`/`survivorship_bias_disclosure`）；DSR 未计算时明示"无法排除选择偏差"；`visualize.py` 零第三方依赖且有 try 兜底。

---

### 4.6 `scripts/business` — 业务层（10 文件 / 3,459 行）

**上轮修复**：P1-18 classifier 标准字段 ✅、P1-22 阈值文案 ✅、P1-23 PE 分位 ✅（但 `long_term` 模块本身不可达）。

- **P1｜`--no-finance` 必然崩溃**：`_with_data_quality` 在 critical 域缺失时把 `score` 置 None（`data_quality.py:313-321`），而 `stock.py:239-243`（`render_text`）与 `:163-170`（`render_brief`）仍当 dict 用 → `AttributeError`。`--no-finance` 是文档化参数，**确定性崩溃**；K 线/财务任一取数失败同样触发。即"降结论强度"机制在默认文本模式下不可用。
- **P1｜硬过滤软警告在入选行被丢弃**：`_hard_filter` 返回 `(reasons, warnings)`，但只有 `rejected` 早退分支把 `warnings` 放进结果；`build_result_row` 的 `ResultRowContext` 没有 `warnings` 字段。**财务过期时 EPS<0/商誉超阈/质押超阈按设计降级为软警告，但入选行完全看不到 → 等价于静默丢弃硬过滤条件**。
- **P1｜`screener --json` 被业务层 `print` 污染**：`universe_loader.py:232-237` 无条件 `print("全市场预筛选: …")` 到 stdout，`screener` 最后把 JSON 打到同一 stdout。实跑 `--json --full-market`：`json.loads` 抛 `Expecting value: line 1 column 1`。
- **P1｜`mine_risk` 质押比例固定在约两年前的快照**：`mine_risk.py:102` 调 `ak.stock_gpzy_pledge_ratio_em()` **不传 date**，akshare 1.20.70 该函数默认 `date="20240906"` → 永远查询 2024-09-06。东财实际有 2025-12-31 数据未被使用；返回的 `trade_date` 无任何 freshness 校验，而 docstring/SKILL 称"最新交易日快照"。
- **P1｜组合 VaR/CVaR 与持仓无关**：`risk_metrics.py:175` 取 `p.get("vol", 0.20)`，但 `portfolio/analytics.py:83-96` 构造的 `weighted` 只有 code/name/weight（**未传 vol**），`quotes` 参数在函数体内完全未使用 → 任意组合恒为 **2.08%/2.58%**。实测 `[0.5,0.5]`、`[0.1,0.9]`、`[0.3,0.3,0.4]` 全部返回同一数值。
- **P2**：两阶段管线中 Phase1 被硬过滤剔除的行（原始分）仍参与 Phase2 Top-N，且与归一化分混比（实测 5/5 剔除行挤掉真实候选）；`--min-amount/--min-cap` 与 `board_relax` 对创业板/科创板/北交所无效（`limits.yaml` 绝对值覆盖了含 relax 的默认表达式）；`stock_analysis` 丢弃 `FinanceMeta`、不做财报时效判定。
- **P3**：`long_term.py` 入口 `ModuleNotFoundError`（无 `sys.path` 引导）且全仓无调用方，接通后会因"缺失当 0"给出确定性错误结论；`load_universe` 默认池把 `sector_stocks.json` 的 `_meta` 当成 5 个伪代码；`finance_freshness` 的 `stale_action: reject` 与 `board_overrides` 是死配置；`compute_phase2_parts` 无调用方。

**正面**：`reasons`/`warnings` 分离、板块精确涨跌停（不用 9.5% 宽松阈值）、缺失因子中性 50 与回测口径一致、`mine_risk` 商誉口径（东财 SUMSHEQUITY_RATIO 是比值）已独立验证正确。

---

### 4.7 `scripts/technical` + `scripts/chan` — 技术分析与缠论（31 文件 / 5,659 行）

**上轮修复全部确认落地**：`if True:` 死代码已删 ✅、`trend.py` 改 `math.floor` ✅、T 字/倒 T 字前置 ✅、MACD 背离 `max_dist=5` ✅、腾讯涨跌停价打通（`limit_up_price>0` 分支真实可达）✅、缠论背驰方向丢失 ✅、`.coveragerc` omit 移除 ✅。

**数学正确性经手算逐位核对通过**：BOLL（mid 11.16 / upper 12.54 / lower 9.79 / position 0.912）、KDJ（K 87.53 / D 86.83 / J 88.92）、RSI14（83.3）与实现输出完全一致；KDJ 超买超卖已从 J 值改回 K 值口径。**未发现前视偏差**：`_find_swing_points(confirm=True)` 要求右侧 window 根确认且末尾 window 根不标记，分型/笔/线段/中枢全部只用已发生 K 线。

- **P1｜`/stock` 丢弃已算出的缠论/涨跌停结果，同一股票两入口评分相差 13.8 分且跨档**：`stock_analysis.py:231` 已算出 `result["chan"]`，但 `:396-414` 构造的 `features` 只有 `ma_system/macd/kdj/bollinger/rsi/volume/patterns/bamboo/ma_stop_buy`，**缺 `chan_theory`/`limit_analysis`/`local_patterns`/`chip`**；`scoring.py:57,686-689` 里这些键归中性 50。复现：同一组信号（多头排列+MACD 金叉放大+缠论一买/底背驰+老鸭头+二板封涨停+两融净买入+筹码集中）→ 完整路径 **64.9（偏多）**、稀疏路径 **51.1（中性）**，买入信号由 4 条降为 1 条。即 `/stock` 的 JSON 里同时存在"缠论买点"与"不含缠论的评分"，LLM/用户会得出方向不一致的结论。
- **P2｜`technical` 路径 PEG 恒 0 → "估值偏高（PEG>2.5）"卖出分支永不可达**：`analyzer.py:244` 读 `quote.get("net_profit_yoy")`，但 `Quote` 数据类无该字段（`technical.py:108` 传的是 `Quote.to_dict()`）→ `growth=0`、`peg=0`；`signals.py:191-192` 的 `elif pe_pct >= 65 and peg > 2.5` 永不成立。而 `stock_analysis.py:431` 用 `fin.net_profit_yoy` 能算出真实 PEG → 两入口"一个报估值偏高、一个不报"。
- **P2｜KDJ 高位金叉（K>80）按普通金叉给满分，与 `kdj.py` 声明的"*0.3"不符**：`kdj.py:103-109` 产出组合信号"金叉+超买"，但 `scoring.py:241-252` 的分支链没有该分支 → 落进 `elif "金叉" in kdj_sig` 拿 0.8，实测 `_score_kdj("金叉+超买")=8.00` 与普通金叉完全相同（纯"超买区"只有 3.00）；同时 `signals.py:200` 又因串内含"超买"只把卖出。**评分偏多、信号卖出，自相矛盾**。
- **P3｜`astock.py` 的"K 线/行情同日校验"是死代码**：`quote_day = quote.get("day")`，而 `Quote` 无 `day` 字段 → `same_day` 恒 True，`kline_stale` 分支不可达。v1.28 声称的"K 线 stale 时不用今日涨跌停价误判封板"**永不生效**（与 §4.3 的 `fetch_time` 缺陷同源）。
- **P3｜报表把缺失涨跌停价渲染成"涨停0.0 / 跌停0.0"**：`astock.py:36-37` 用 `to_float()` 把缺失变 0.0，`report.py:288-290` 的 `get('limit_up_price','-')` 默认值只在**缺键**时生效 → 实测渲染出"涨停0.0 / 跌停0.0"。
- **P3｜`volume_ratio` 实为"5 日均量 / 前 15 日均量"，却标为 A 股标准"量比"**：实测同序列实现值 1.59 vs 通达信口径 1.10（差 45%）；`len(volumes)<20` 时恒为 1。
- **P3｜现价恰为整数关口时该关口被整体丢弃**：`trend.py:77-98` 的 else 分支 `base = round_num+step` 与注释"（或恰在此）→ 阻力（含关口本身）"不符。实测 `末值=100.0` → `nearest_support=None`、`nearest_resistance=110`、100 关口消失 → `technical.py:180-184` 的 `stop_loss_pct/breakdown` 整块不输出。另 `last<50` 时 step=1 给出 4 档 1 元间隔的"支撑"，噪音大。

**正面（重要）**：`chan` 全部子模块有明确坐标系约定（merged idx vs closes idx），`beichi.py:26-51` 用 `date_to_close_idx` 显式映射并在失败时诚实返回 None；评分归一化对可正可负子项用 0 为中性锚点的分段线性映射（`:665-691`），消除了"真实利好低于无信号"的倒挂；`sentiment.py` 对"空涨停池/全源失败"返回 `_degraded` 并在两层显式标注"分数不可用于决策"。

> 另一个值得单独记的接线问题：`technical.py:216-219` 的 JSON `data_quality` 门禁**形同虚设**——它用 `kline_rows = [{"close": meta.get("price")}]` 拿**行情价伪造一行 K 线**再调 `quote_flags`，只要现价非 0 就判 kline 域 ok，K 线缺失/陈旧无法被信封识别。

---

### 4.8 `scripts/portfolio` + `scripts/monitor` — 持仓与推送（24 文件 / 6,765 行）

**上轮修复**：P1-26 NaN 校验 ✅、P1-27 空值渲染 ✅、锁 TOCTOU ✅（改 flock）、相关性按日对齐 ✅、限流在鉴权后 ✅、`raw_write` fsync ✅、force 逃生口 ✅；**P1-25 与"回撤基准用 total_assets"部分**。

- **P0-3**：回撤熔断缺初始起点（§3）。
- **P1｜部分减仓被当"清仓"喂进冷却/连亏状态机**：`crud.py:293-303` 部分减仓写 `reason="partial_reduce"`，而 `check_cooldown`(`guardrails.py:124-152`)**只按 code 取最近一笔、不过滤 reason**。实测减仓后 `is_trading_allowed` 返回 False（"冷却期还有 10 天（…清仓后 10 天）"），`add_position` 抛"保护机制硬阻止"。Web 减仓表单本身就提供"卖出价"输入，属常规 UI 路径。
- **P1｜健康报告把持仓浮亏按总资产放大当权益回撤**：`health_report.py:525-528` 传的 `position_pnl_pct` 是"相对持仓成本"的比例，而 `guardrails.py:185-190` 乘的是 `initial_capital`（实为 `total_assets`）。实测 `total_assets=100000`、持仓成本 50000、浮亏 -18% → 报告 `drawdown 17.98%`、`triggered=True`（真实约 9%），而写盘路径不含浮亏 → **报告结论与硬阻止状态互相矛盾**。
- **P1｜`undo` 只回滚 `portfolio.json`，不回滚 `trade_log`/熔断状态**：`manager.py:373-395` 仅恢复持仓快照；清仓时已写入的 `trade_log` 与 `sync_breakers` 落盘不回退。实测 undo 后持仓恢复，但 `trade_log` 仍有 `profit=-2000`、`is_trading_allowed=False`、re-add 被硬阻止。而 SKILL.md 宣传 `/portfolio undo` 为"撤销最近一次操作"。
- **P2｜通知通道无异常隔离**：`monitor/manager.py:342-349` 逐通道直接调用、无 try/except；`channels/base.py:36` 只捕 `URLError/OSError`，`http.client.IncompleteRead/BadStatusLine` 不在其列。实测注入一个抛 `IncompleteRead` 的通道后**后续正常通道从未被调用**。
- **P2｜`/api/trades` 返回最旧 50 条**：`app.py:507` `tl.query()` 是**降序**，`:512` 却取 `history[-50:]`（尾部=最旧）。实测 61 笔时最新的 11 月记录被整体丢弃；模板 `t.date` 字段不存在（实际是 `sell_date`）→ 日期列恒"—"。
- **P2｜Origin 白名单忽略绑定 host**：`_rebuild_allowed_origins` 硬编码遍历 `('127.0.0.1','localhost')`，`--host 192.168.x.x` 启动时页面能打开但**所有写操作 403**。
- **P2｜Bearer token 经 URL 进 stderr 日志**：`Handler.log_message` 原样写请求行，而页面 URL 设计为 `/?token=<token>` → **每次打开页面都把明文 token 写进系统日志**；`:613` 还把完整 token 打到 stdout，与 `:617` 注释"token 不再 stdout 明文打印"直接矛盾。
- **P2｜facade 写接口只做正负比较**：`crud.py:168-172` 只校验 `cost < 0`、`quantity <= 0`，NaN 比较恒 False 直接放行 → `add_position(cost=float('nan'))` 成功并**写出非法 JSON**（后续严格解析整文件跳过）；`quantity=1e300` 也接受。Web 层有双保险，**Python facade 没有**。
- **P2｜Web 单例永不 reload**：`_get_pm()` 只在 `_pm is None` 时新建，读路径不按 mtime 失效 → CLI 写入后页面持续显示陈旧持仓（已复现）。
- **P2｜集中度把 `price=0` 当 0 市值**：`health_report.py:466-474` 未过滤 `price<=0`，导致误报"单一标的 100% / 前3大 100%…"4 条告警（成本口径应为各 50%）。

**正面**：`tempfile+fsync+os.replace`+目录 fsync、`flock` 内核锁且锁文件不删、`hmac.compare_digest` 常量时间比较、POST 强制 JSON + 8KB 上限 + 拒绝 NaN、模板全字段 `escapeHTML`、`monitor` 去重的"检查+占位+计数"同临界区设计、通道 SSRF 校验与指数退避框架。

---

### 4.9 `experts` + `skills` — 专家系统与技能契约（30 文件 / 16 人设 / 12 skill）

- **正面（本轮重点核验项均通过）**：`experts/yaml/` 16 份与 `registry.py` 的硬闸门一致（`total != 16 or active_count != 8` 直接 `RuntimeError`，防止投票基数静默变形）；active 8 = lynch/soros + value_institution/topic_leader/emotion_tech + sector_specialist/risk_manager + momentum_trader，与 CLAUDE.md 表述一致；legacy 6 份 `active: false` 且合并关系在 yaml 注释中留痕；12 个 `SKILL.md` 的 `name`/`version` 齐备，`sync_skill_count`/`sync_skill_test_versions` 均 exit 0；`allowed-tools` 指向的 `scripts/data/lhb.py`、`scripts/business/mine_risk.py`、`scripts/dev/experts_cli.py` 均存在且有 `__main__`。
- **P2｜`data_quality` 新字段只同步到 `skills/stock/SKILL.md`**：`screener`/`market`/`sector`/`portfolio` 四份仍只讲旧字段，`stale` 信号在这些入口对模型不可见。
- **P3｜`skills/backtest/SKILL.md:39`** 把"缺 `total_return_pct` → kline failed"写进契约，与 walk-forward/optimize 的输出形状冲突（见 §4.5），等于把 bug 固化成规范。

---

### 4.10 `tests` + CI + 工程化（224 文件 / 3,513 用例）

- **P0-1**：CI `checks` job 恒红（§3）。
- **P1｜`setup-test` 在门禁前跑"写模式"同步 → 两个门禁永远绿**：`.github/actions/setup-test/action.yml:38-50` 先执行写回式 `sync_skill_test_versions.py` 与 `sync_skill_count.py`，`ci.yml:41-45` 才跑对应 `--check`。实测：把 `DEFAULT_VERSION` 改成 1.0.0 → `--check` exit 1；跑一次写模式 sync 后 → `--check` exit 0。**版本漂移在 CI 中被静默修好而不是被拦住**，release 的 test job 同样先跑 setup-test。
- **P2｜时间耦合用例在 A 股盘中必红**（今日基线唯一失败）：`tests/unit/test_scheduled_task.py:51-58` 直接 `assert is_trading_hours() is False`，未用 conftest 的 `freeze_time`。实测把时钟拨到周五 10:00 → `is_trading_hours()=True`。CI runner 为 UTC，北京 09:30-11:30 / 13:00-15:00 对应 UTC 01:30-03:30 / 05:00-07:00，恰是国内主要提交时段；三腿矩阵全红还会让下游 integration/smoke/contracts 因 `needs: test` 全 skip。
- **P2｜4 个 unit 测试依赖仓库外 `monitor/` 目录，CI 永久 skip**：`test_execution_source_policy`/`test_rebuild_check`/`test_holdings_account_identity`/`test_premarket_price_date` 在 import 期检查仓库外路径不存在即 `pytest.skip(allow_module_level=True)`。本机实测 4 skipped；**这 4 个"unit"在 CI 中 0 执行**，且被测逻辑是仓库外双份副本。
- **P2｜`scheduled_task` 状态机可静默卡死**：`run_task` 跑命令前写 `status="running"`，`decide` 见 `running` 直接 `skip_running`，**无 `started_at` 超时/进程存活判定** → 进程被杀后当日槽位永远 skip 且返回 EXIT_OK、不告警；反向 `alert_not_started` 的 `not state.get("started_at")` 使"已 started 但 data_not_ready 到 deadline"既不告警又每 5 分钟无限重试。
- **P2｜Release 重跑路径缺失**：`release.yml:60-63` 的 `publish` 在 npm 已有同版本时 `skipped`，而 `github-release` 的 `if` 要求 `needs.publish.result == 'success'` → **Release 永不创建且无失败信号**；`validate` job 也不跑 `sync_version --check`/`validate_contracts`，CI 红时打 tag 仍可发布。
- **P2｜`gen_changelog --append` 合并到旧 `[Unreleased]` 段并整块重复追加**：正则要求 header 后直接换行，而 `CHANGELOG.md:56` 是 `## [Unreleased] - 2026-11-22（…）`（多中文标题）不匹配 → 落到文件尾 `:892` 的旧段；去重按 `\n\n` 切段而生成块内部无空行 → 每次整块重加。现状 `grep -c '^## \[Unreleased\]'` = **2**，两次 bot commit 出现重复条目。
- **P2｜pre-commit 的 `check-allowed-tools` 在干净 checkout 必然失败**：它校验 `scripts/data/portfolio.json` 是否存在，而该文件被 `.gitignore:28` 忽略，只有 `setup-test` 会从 fixture 复制 → 新克隆 `pre-commit run --all-files` 恒红，只能 `--no-verify` 绕过。
- **P3**：`.coveragerc` 的 `exclude_lines: pass` 是**子串正则**，会连带排除含 `pass` 的真实可执行行（如 `bypass = 2`），轻微虚增覆盖率；`gen_changelog --since` 在存在 tag 时被静默忽略；`smoke_test.sh` 的 `chip.py` 网络失败分支既不 ok/ko 也不 skip（静默略过）；`test_install.sh` 用 `grep -c "ln -s"` 统计文本出现次数而非行为断言，还会 `chmod` 修改仓库文件。

**上轮 CI 修复验证**：P1-28（`| tail` 吞退出码）✅、P1-29（Release 三者校验）✅、P1-30（`--check` 判 missing）✅、P1-31（补 jsonschema）✅、`.coveragerc` omit 活跃模块 ✅、`validate_contracts` 空目录返回 1 ✅；假绿测试 ⚠️ 部分。

---

### 4.11 顶层 CLI（42 脚本 / 13,662 行）

模块审查对 42 个脚本做了 **AST 全量枚举 stdout print + 离线实跑双重验证**，给出逐脚本污染清单。

**P0｜5 个脚本的"无数据/失败"分支不输出任何 JSON，且 `exit 0`**：`cb.py:55-57`、`block_trade.py:78-80`、`ipo_calendar.py:79-81`、`limit_up.py:73-75`、`industry_beta.py:344-346` 共用同一模板 `if result is None: print("…不可用/无记录"); return` —— print 在 `if args.json_output` 之前且不区分模式。**本机复现**：`block_trade.py -j sh600989` → stdout 42 字节中文提示、`rc=0`；`cb.py -j` → 61 字节、`rc=0`（后三者有数据时输出合法 JSON，污染只在无数据/失败分支命中）。下游 `json.loads` 直接崩，且无法区分"无数据"与"格式变了"。

**P0｜`backtest -j` 全分支 stdout 污染 + 失败 `exit 0`**：`backtest/cli.py:505,512-519,521,567,610,674-679` 的进度 print 全部无 `args.json` 守卫，位于 `:537/570/630/691` 的 `json.dumps` 之前。实跑 `backtest.py -j --codes sh600989` → `rc=0`、stdout 12.9KB 非合法 JSON。错误分支 `:691-700` 无退出码，无效代码也是 `rc=0`。

**P1｜`quote/kline/finance` 无效代码输出空数组/空 dict 且 `exit 0`**：实跑 `quote.py -j sh999999` → `[]` rc=0；`kline.py -j sh999999` → `[]` rc=0；`finance.py -j sh999999` → `{"SH999999": []}` rc=0。对照 `technical.py` 同场景 `sys.exit(1)`、`stock.py` 全降级 `exit 2` —— **同仓三种失败语义**。"代码写错/退市"与"正常无数据"不可区分。

**P1｜其余 stdout 污染**：`hot_rank.py:81,90,96,107,114,156,161`（含每批抓取进度，污染行数随批量增长）、`factor_ic.py:45-48,56`（stale 提示，而 stale 正是最需要机器读 warnings 的状态）、`screener --json --full-market` 经 `universe_loader.py:229-238` 的 `print("全市场预筛选: …")`。

**P1｜"子命令 `-j` 覆盖父解析器"未修完（P1-20 同类）**：`strategy_performance.py:246,260` 与 `sentiment_panel.py:141` 的子命令 `-j` 默认 `False`，会覆盖 `create_parser` 注册的全局 `-j`。实跑：`strategy_performance.py -j report` → 文本；`report -j` → JSON —— 同一脚本两种参数顺序两种输出。`calibration`/`snapshots`/`refresh_pool` 的同类修复已确认生效。

**P1｜3 个脚本继承全局 `-j` 但从不输出 JSON**：`calibration_sync.py`/`calibration_backfill.py`/`perf_bench.py` 全文件 0 处 `if args.json_output`。实跑 `calibration_sync.py --status -j` → 中文表格 rc=0。**"接受却忽略"比报错更危险**。

**P2｜`market_breadth`/`monitor` 只认 `--json` 不认 `-j`**：实跑 `market_breadth.py -j` → `error: unrecognized arguments: -j` rc=2；`monitor.py -j` 同样 rc=2。二者都被 `skills/market/SKILL.md` 直接调用，flag 漂移会直接打穿 SKILL。

**逐脚本污染清单（42 个，实跑/静态标注）**

| 脚本 | `-j` 纯净 | 问题行 |
| :-- | :-- | :-- |
| announcements / chip_dist / classifier / events / finance / kline / sector_summary | ✅ 实跑 PURE | — |
| quote / technical | ✅ 实跑 PURE | 但空结果 rc=0（见上） |
| chan / chip / concept / init_pool / macro_indicators / market_anchor / portfolio_correlation / sector / sector_etf_strength / snapshots / stock | ✅ 静态确认 | — |
| refresh_pool | ✅ | P1-21 已修（diff→stderr） |
| **backtest** | ❌ 实跑 DIRTY | 505/512-519/521/567/610/674 |
| **block_trade / cb** | ❌ 实跑 DIRTY | 78-80 / 55-57 |
| **ipo_calendar / limit_up / industry_beta** | ❌ 空数据分支 | 79-81 / 73-75 / 344-346 |
| **hot_rank / factor_ic** | ❌ 静态确认 | 81,90,96,… / 45-48,56 |
| **screener** | ❌ `--full-market` 时 | 污染源 `universe_loader.py:233,237` |
| **calibration_sync / calibration_backfill / perf_bench** | ❌ `-j` 被忽略 | 无 JSON 分支 |
| market_breadth / monitor | ⚠️ 不支持 `-j` | argparse rc=2 |
| multi_stock_backtest / portfolio_web / sector_momentum | — | 无 JSON 契约（不适用） |

**正面**：`technical.py`（失败 → stderr + `exit 1`）与 `stock.py`（全降级 → stderr + `exit 2`）是全仓最规范的失败契约样本；`screener._run_deep_analysis` 在 JSON 模式把子进程输出定向 stderr（`:629`）是"进度降级"的正确写法；`cli_base.create_parser` 已为 34 个脚本提供统一 `-j/--sources/--no-cache/--debug`，具备一次性统一修复的基础；JSON 输出普遍带 `data_quality`/`_validation_status` 元信息。

> 附带发现：`screener` 的 watchdog 用 `os._exit(2)`，与 argparse 参数错误的 `rc=2` **撞码**，调用方无法区分"超时"与"参数错误"，建议超时改 3 或 124。

---

### 4.12 架构 / 文档 / 横切

- **P2｜`fetch_time` 与 `freshness.py` 两套新鲜度口径分裂**：`common/freshness.py` 规定"禁止用 `datetime.now()` 冒充行情时间、naive 时间必须按 `source_tz` 定位、未来 >5min 直接抛 `StaleDataError`"，但 `data_quality._parse_time` 把 aware 时间 `astimezone()` 成系统本地 naive，`_staleness_seconds` 对负差返回 `None`（未来时间静默放过）。**同一仓库两套语义**，VIX/美股走严格校验、A 股信封走宽松启发式。
- **P3｜fetcher 数量三处口径不一**：`CLAUDE.md:9,70`/`README.md:148,628` 写 **37**，`docs/product-architecture.md:3,382,462` 写**实测 39**，本轮 `grep "^class .*Fetcher"` 实测 **40**（含抽象基类 `BaseBulkQuoteFetcher` 时；排除后 39）。文档已用长注解释差异来源，但数字本身已再次漂移。
- **P3｜30MB 未跟踪产物**：`graphify-out/`（30MB，含 12MB `graph.json`、760KB `html`）与根目录 `银行ETF_512800_近10交易日曲线.png` 均为 `git status` 的未跟踪项且**未进 `.gitignore`**，有误提交风险。
- **P3｜`business` 层存在真实模块级循环导入**：`screening_service.py:836` ⇄ `screening_pipeline.py:27` 均为模块级 import。实测两种导入顺序当前均可成功（靠 `business/__init__` 的加载顺序与 service 文件末尾 re-export 稳定），但一旦调整顺序或新增导入点即 `ImportError`。
- **P3｜docs 计数漂移**：`docs/INDEX.md:6` 声称 docs/ 共 81 份 Markdown，实测 82。
- **正面（安全横切）**：全仓 grep 无 `eval/exec/shell=True/os.system`、无硬编码密钥；`subprocess` 调用点均常量化参数并有 `noqa: S603` 说明；Web 层 Origin 白名单、常量时间 token 比较、模板转义、原子写等真实防护齐备。

---

## 5. 横切主题（根因归纳）

1. **验证机制"写了但没接电"**：CI 门禁恒红（P0-1）、`setup-test` 中和 check（P1）、`data_source.yaml` 对 8 个域失效（P1）、`OOS` 顶层状态不重算（P1）、`stale` 判级不可达（P1）、`require_date` 零接线（P1/P2）、`/stock` 丢弃 chan（P1）、`technical.py` 用行情价伪造 K 线域（P2）、`board_overrides`/`stale_action`/`max_datalen`/`parallel_timeout` 死配置（P3）。**共同模式：能力存在、测试存在、生产路径不经过它**。这是本项目最系统性的风险，也是本报告绝大多数 P1 的同一根因。
   一个针对性的检查手段：**给每个"开关/守卫/参数"补一条"从生产入口出发"的测试**，而不是直接构造内部对象——本轮的 `data_source.yaml`（测试手工构造 manager）、`require_date`（只有单测调）、`OOS 指纹`（实况 JSON 里根本没有指纹字段）三例都是这类假绿。
2. **"缺失/0/未知"三态仍在混用**：`pe=0` 被当亏损股（P1）、`change_num` 缺失被当减持（P1）、`price=0` 被当 0 市值（P2）、`position_pnl_pct` 口径错配（P1）、`fetch_time` 缺失被填"现在"（P1）、`broken_count` 拉取失败被当 0（P1）、`peg` 缺失被当 0（P2）、涨跌停价缺失被渲染成 0.0（P3）。上轮已把这条列为横切主题，**修复只覆盖了部分链路**。
3. **口径分裂**：毛/净收益（P0-4）、绝对下标/日历窗口（P1）、前复权/不复权（P1）、本机时区/北京时间（P2）、两套 freshness（P2）、总市值/流通市值（P0-2）、`volume_ratio` 的"5日/15日" vs 通达信标准（P3）。
4. **降级信息在输出层蒸发**：硬过滤 warnings 被丢（P1）、`FinanceMeta` 被丢（P2）、`data_quality` 新字段只同步 1 个 skill（P2）、`sources_detail` 在 `events=` 预取路径为空（P3）、`technical.py` 的 K 线域被行情价顶替（P2）。
5. **测试用"注入的理想输入"替代"生产的真实形态"**：`stale` 测试手工塞 `fetch_time`、市值测试只断言字段存在（不断言 `total>=circulating`）、walk-forward 测试只用等长 K 线、`TestDrawdownOnEquityBasis` 把缺起点的峰值写进注释、`test_benchmark_date_alignment` 把"基准缺失补 0"断言成期望行为。**假绿不是断言写错，而是测试数据不真实。**
6. **契约分层不清**：业务层直接 `print` 到 stdout（`universe_loader`）、CLI 层进度与数据共用 stdout、失败用"输出中文句子 + exit 0"表达。三者叠加导致 P0-5 与 §4.11 的整片契约问题。

---

## 6. 修复路线图

### 阶段一（立即，1–2 天）— 恢复"可信度"
1. **P0-1** 修 CI：重生成 script-catalog、补 2 处 `log_silent_fallback`、全仓 black、拆分 lint/format 为独立 job，确认 `checks` 真绿。
2. **P0-2** 交换腾讯 44/45，并加 `total_cap >= circulating_cap` 合理性断言 + 真实报文样本测试。
3. **P0-3** 权益曲线补初始权益点；回撤改用全量交易；修正 `TestDrawdownOnEquityBasis`。
4. **P0-4** `daily_returns` 改净口径，保证 6 个指标同源；补"改成本必须改夏普"的测试。
5. **P0-5** CLI 契约：进度输出全部改 stderr；5 个失败分支输出 JSON + `exit 1`；补"stdout 纯 JSON"子进程契约测试。

### 阶段二（近期，1–2 周）— 堵住"静默错误数据"
6. **数据时间链**：缓存写入固化为 `fetch_time`（只注入原始 dict）；`checked_at` 改秒级；`quote.py` 的 `staleness_ttl` 与缓存 TTL 解耦；补"缓存命中可触发 stale"的回归测试。
7. **K 线完整性**：缓存命中加"末根已收线"判据（或按 scale 收窄 TTL）；把 `require_date` 接到 screener/backtest/technical 的收盘后跑批路径。
8. **配置接线**：8 个域的工厂统一应用 `source_config`；回归测试改为从生产工厂取 fetcher 再断言。
9. **复权口径**：pytdx 标 `adjust="none"` 并降优先级；未知口径禁止写入指定口径缓存桶；回测显式请求 `adjust='none'` 做成交/涨跌停判定。
10. **OOS 状态机**：`get_validation` 用 `pools` 重算；空指纹视为不可独立；池结果加 `validated_at` 与时效窗；多池判定一次写入。
11. **风控收口**：`partial_reduce` 排除出冷却/连亏；浮亏金额改 `total_cost × pct`；`undo` 同步回滚 trade_log 与熔断状态。
12. **降级可见性**：`build_result_row` 带 `warnings`；`stock_analysis` 透传 `FinanceMeta`（含 `is_degraded/degraded_fields` 与财报时效）；`stock.py` 渲染对 `score=None` 防御；`--no-finance` 补测试。
13. **口径一致性**：`is_trading_hours`/`sentiment_panel`/`zt_pool` 统一改用 `market_now()`；`pe=None` 与 `pe=0` 语义在 `valuation_score` 与筛选归一化层统一；`volume_ratio` 改名或输出标准量比。
14. **接线补全**：`/stock` 把 `chan`/`limit_analysis`/`local_patterns`/`chip` 喂进 `features`；KDJ"金叉+超买"补 `*0.3` 分支；`technical.py` 的 `data_quality` 改按真实 K 线判级。
15. **组合风险度量**：VaR 传入真实波动或改历史模拟；z 值按 confidence 查表。
16. **`mine_risk` 质押**：显式传最近交易日 + 多候选回退 + `trade_date` 时效校验。
17. **情绪面板**：`_fetch_pool` 返回 `(list, ok)`，失败置 `None` 并加 `degraded_pools`；`seal_rate` 遇 None 返回 None。

### 阶段三（持续）— 清理假绿与死代码
18. 测试：`setup-test` 拆出 check-only；`scheduled_task` 用 `freeze_time`；4 个仓库外依赖模块改显式 fail 或标记 `@pytest.mark.external`；修 `chip.py` 冒烟不算数的分支；`test_install.sh` 改行为断言；`TestDrawdownOnEquityBasis`/`test_benchmark_date_alignment`（把补 0 断言成期望）需随修复同步改。
19. CI：Release 支持"publish skipped 时仍建 Release"；`validate` 补版本/契约门禁；`gen_changelog` 正则放宽并按条目去重，清掉重复的 `[Unreleased]`。
20. 死代码/死配置：`_chain_providers`、`dcf_score`、`compute_phase2_parts`、`long_term`（接通或删除）、`require_date`、`max_datalen`、`_PERIODS`、`SH9` 覆盖键、`parallel_timeout`、`stale_action`、`sentiment_panel:383-386`、`volume.py:89-90`、`astock` 同日校验（或改正为用 `fetch_time`）。
21. 契约统一：`market_breadth`/`monitor` 改用 `create_parser`（或补 `-j` 别名）；`strategy_performance`/`sentiment_panel` 子命令 `-j` 改 `default=argparse.SUPPRESS`；`calibration_sync`/`calibration_backfill`/`perf_bench` 实现 JSON 或显式报错"不支持 `-j`"。
22. 归档卫生：`graphify-out/` 与根目录 PNG 进 `.gitignore` 或移出仓库；统一 fetcher 数量口径（37/39/40 三处）；`docs/INDEX.md` 文档数 81→82。

---

## 7. 本次审查的局限（请按此打折阅读）

- **已由我（审查负责人）独立复现的结论**（可直接采信）：P0-1（干净 HEAD 实跑三条门禁）、P0-2（87 个缓存样本 46 个 `total_cap < circulating_cap` + 东财 f116/f117 对照）、P0-3（实跑 6.25% vs 真实 25%）、P0-4（读 `_calc_daily_returns` 与 `metrics` 口径）、P0-5（实跑 `block_trade -j`/`cb -j`/`backtest -j` 的 rc 与 stdout）、`fetch_time` 链路（grep 全 fetchers 目录零命中）、`is_trading_hours` 时区、循环导入可导入性、`require_date` 零调用方、`position_ratio` 倒挂（YELLOW 0.5 < ORANGE 0.6）、OOS 顶层状态透传、`load_universe` 5 个伪代码、`/stock` features 缺 `chan_theory`、`docs` 计数、未跟踪产物。
- **来自模块审查、经其自身复现/实跑但未经我二次复现的结论**：§4.3–§4.11 中标注"实测/复现"的多数 P1/P2（如 walk-forward 异构池错位、IS 池化 3.8 倍、涨跌停 22% 漏判、`--no-finance` 崩溃、VaR 恒 2.08%、`/api/trades` 取最旧、token 进 stderr、K 线半根、炸板池失败当 0、KDJ 高位金叉、`volume_ratio` 口径）。这些报告均给出了 `file:line` 与复现脚本路径，可信度较高，但**修复前建议各自再确认一次**。
- **覆盖完整度**：12 个模块均已审查；其中 `common`/`fetchers`/`backtest`/`portfolio`/`business`/`strategies`/`tests+CI`/`CLI`（42 脚本逐个）/`data`（核心路径）/`technical+chan`（31 文件）为深度覆盖；`monitor` 各通道适配器、`data` 的 `chip/lhb/event/flow` 为定向抽查。
- **环境限制**：本机 venv 缺 `pytest-timeout/jsonschema/ruff/mypy/pytest-cov`，覆盖率与 mypy 门禁的"实跑"改用临时安装或静态判断；**未联网**，凡涉及真实接口的结论均基于代码语义 + 仓内缓存数据推断（P0-2 已用 87 个真实缓存样本交叉验证，弥补了这一限制）。

---

## 8. 附录：上轮（2026-11-21）P0/P1 修复验证总表

> 口径：**已修复** = 代码级确认修复真实生效且无回退；**部分** = 主链路已修但存在未收口的旁路/边界；本轮无一项被判定为"未修复"。

| 上轮编号 | 内容 | 本轮结论 | 未收口之处 |
| :-- | :-- | :-- | :-- |
| P0-1 | walk-forward 窗口重叠 | 部分 | 等长 K 线下已修（有集成测试）；**异构历史长度下 OOS 仍跨股票错位**；IS 池化重复计入重叠训练段（虚高约 3.8 倍） |
| P0-2 | 不复权源被顶到最高优先级 | 部分 | sina 优先级已降（✅）；**`KlineBar.adjust` 隔离未闭环**：pytdx 不复权仍 priority=5 且不标口径，未知口径可写入指定口径缓存桶 |
| P1-1 | cache flock 伪互斥 | 已修复 | 固定 `.lock` inode + 锁内完成 check/write/replace |
| P1-2 | 空列表缓存真值判断 | 已修复 | `get_quote`/`get_finance` 主键与 zero_key 均 `is not None`；`get_kline:275` 仍是 `if cached:`（当前无空载荷，P3 隐患） |
| P1-3 | rate_limiter permit 泄漏 | 已修复 | 退避移到拿槽前 + try/finally |
| P1-4 | http 超限后连接回池 | 已修复 | 超限即 `_invalidate_connection` |
| P1-5 | 空降级链沿用旧血缘 | 已修复 | 空链也写 `[]` 覆盖 |
| P1-6 | provider 隐式推断错误 | 已修复 | provider/name 显式且熔断器拆分；**但 8 个域的 YAML 配置从未被加载**（新 P1） |
| P1-7 | THS 最小源标记被丢弃 | 已修复 | `Quote.is_minimal` + `neutralize_minimal_quotes` 全链路 |
| P1-8 | 东财 `"-"` 价变 0 | 已修复 | `f43` 无效即切源（其它非核心字段仍 0，已知遗留） |
| P1-9 | 腾讯涨跌停价字段未输出 | 已修复 | 47/48 段输出，`astock` 封板分支真实可达 |
| P1-10 | baostock 每次失败 sleep(60) | 已修复 | 改 5 分钟窗口节流 |
| P1-11 | 增减持方向缺失判减持 | 部分 | fetcher 四分支正确（✅）；**消费端 `data/event.py:87` 仍是二分**，`unchanged/unknown` 渲染成"减持" |
| P1-12 | 雪球代码后缀/跨市场 | 已修复 | 后缀/BJ/跨市场 NOT_HANDLED + 返回 code 校验 |
| P1-13 | 回测 PE 忽略 period_type | 部分 | 已复用 `compute_pe`；**累计期返回 None → 引擎置 pe=0 → `valuation_score` 当亏损股**（66% 交易日） |
| P1-14 | 回测市值/换手恒 0 | 部分 | 已由净资产反推股本并披露；换手仍按总股本近似且未进 `factor_degradation` |
| P1-15 | OOS n_stocks 用请求数 | 已修复 | `effective_universe_size` 全链透传 |
| P1-16 | 池宇宙指纹只打印不校验 | 部分 | 已纳入联合判定并复现拦截相同指纹；**空/缺失指纹被跳过**（实况 JSON 两池都无指纹）、不传指纹时整段跳过 |
| P1-17 | event 因子权重未归一 | 已修复 | 剔除 + 归一，overlay 后再剔除一次 |
| P1-18 | classifier 读旧 schema | 已修复 | 标准字段优先 + 旧字段回退 + None-aware |
| P1-19 | init_pool JSON 混流/失败仍 ok | 已修复 | 实测生效 |
| P1-20 | calibration 子命令 -j 覆盖 | 已修复 | 改 `SUPPRESS`；**但 `strategy_performance`/`sentiment_panel` 同类问题仍在**（新 P1） |
| P1-21 | refresh_pool/snapshots -j 混流 | 已修复 | diff→stderr；两种参数顺序等价 |
| P1-22 | 硬过滤警告把实际值当阈值 | 已修复 | `_goodwill_threshold()`/`_pledge_threshold()` |
| P1-23 | long_term 读不存在的 pe_percentile | 已修复 | 现场计算；**但该模块入口 `ModuleNotFoundError` 且无调用方** |
| P1-24 | market_breadth "-" 拼接降级 | 已修复 | 逐字段判空 |
| P1-25 | 清仓不传 sell_price 致熔断失效 | 部分 | `_resolve_sell_price` + `sync_breakers` 已接线；**但回撤侧缺初始权益点（P0-3）**、`partial_reduce` 被当清仓 |
| P1-26 | Web JSON 接受 NaN | 已修复 | `parse_constant` + `_parse_float/_int` 非有限数拒绝（facade 无此校验，另立 P2） |
| P1-27 | health_report None 格式化崩溃 | 已修复 | 破位表 `pnl_pct is None` → N/A |
| P1-28 | CI `\| tail` 吞退出码 | 已修复 | 管道已去 tail，阈值真实生效；**但 checks job 前置步骤恒红，覆盖率步骤仍到不了**（P0-1） |
| P1-29 | Release 未校验 test/publish | 已修复 | 三者 success 判断已补；新增边界：publish skipped 时 Release 永不创建 |
| P1-30 | `sync_version --check` 不判 missing | 已修复 | exit 条件含 `missing`，实测 exit 0 |
| P1-31 | setup-test 漏装 jsonschema | 已修复 | 已装；**但 setup-test 会在 --check 前跑写模式 sync**（新 P1） |

**统计**：已修复 26 / 部分 7 / 未修复 0。上轮修复的整体质量**明显高于同类项目**（无一项回退），但**7 项"部分"里有 3 项直接构成本轮 P0 或 P1**（P0-1、P0-2、P1-25），说明当时的修复偏向"修主路径 + 补测试"，缺少"旁路是否也走这条路"的收口检查——与本报告 §5 主题 1 完全一致。

---

## 9. 修复记录（2026-11-30 实施）

用户确认"进行修复后同步代码"后，本轮 P0 × 5 + P1 × 30 全部实施（未改业务语义之外的接口）。**验证基线：全量 `pytest tests/` → 3704 passed / 17 skipped**（修复前 3500 passed，新增 204 项回归用例）；`black --check`（549 文件）、`ruff`、`lint_silent_excepts --strict`、三层 `mypy`（目录层 242 / CLI 层 23 / experts 层 30）、`sync_version` / `sync_skill_test_versions` / `sync_skill_count` / `gen_script_catalog`（含 `--check-json`）/ `validate_contracts` / `gen_changelog --check` / `sync_ci_precommit` 全部通过。

### 9.1 P0 修复摘要

| 编号 | 修复摘要 | 新增回归 |
| :-- | :-- | :-- |
| P0-1 | `chan.py` 模块 docstring 移到文件首语句（catalog 描述不再是"（无描述）"）；2 处裸 `except` 补 `log_silent_fallback`；全仓 black；拆分 lint 三处根因后 mypy 与覆盖率门禁才真正可达；**补齐 mypy 层 27 处既有类型错误**（`market_breadth` 涨跌停 Optional、`xueqiu` NOT_HANDLED 哨兵、`data_quality` degraded 重名、`health_report`/`dispatch`/`macro`/`data`/`pytdx`/`sentiment_panel` 等） | 门禁本身即验证 |
| P0-2 | `TENCENT_FIELDS` 44/45 互换为流通/总市值；缓存数据格式版本 v4→v5 让旧脏值自动失效 | `test_fix_cap_and_net_returns_p2026.py`（7） |
| P0-3 | 新增 `build_equity_curve()`（含 t0 初始权益），`check_protections`/`sync_breakers` 共用；浮亏金额按持仓成本折算 | `test_fix_portfolio_risk_p2026.py`（10）+ 修正 `TestDrawdownOnEquityBasis` 的 55.56%→60% 错误断言 |
| P0-4 | `_calc_daily_returns` 按几何方式摊入往返成本，`Π(1+net)=Π(1+gross)×(1−cost)` 严格成立 | 同 `test_fix_cap_and_net_returns_p2026.py` |
| P0-5 | 新增 `cli_base.emit_error()`（JSON 错误 + 非 0 退出）；5 个脚本 + `quote`/`kline`/`finance` 空结果收敛；`backtest` 进度改 stderr、失败 exit 1 | `test_fix_cli_contract_p2026.py`（10） |

### 9.2 P1 修复摘要

**数据可信度**：`fetch_time` 缓存持久化（`_stamp_fetch_time`，仍缓存原始 dict 以规避二次归一化）；`is_trading_hours` 改北京时间 + 15:00 边界；`data_source.yaml` 对 8 个域真正生效（复用 `_apply_source_config`）；pytdx 标 `adjust="none"` 且 priority 5→0.5；`event.py` 四分支方向；`sentiment_panel` 失败池留 `None` + `degraded_pools`。
**验证机制**：OOS `get_validation` 用 pools 重算 + 空指纹判 in_sample + 90 天池时效；宏观 `position_ratio` 改单调不增（1.0/0.7/0.4/0.0）。
**组合风控**：`partial_reduce` 排除出冷却/连亏；`undo()` 同步回滚 `trade_log`（新增 `TradeLog.drop_last` / `OpLog.undo_entry`）并重算熔断。
**降级可见性**：入选行带 `warnings`；`FinanceMeta` + 财报时效透传到 `/stock` 信封；`features` 补 `chan_theory`/`limit_analysis`/`local_patterns`；KDJ 高位金叉 `*0.3`；`stock.py` 对 `score=None` 降级渲染。
**工程化**：`setup-test` 去写回；Release skipped 分支可建 Release + validate 补门禁；`gen_changelog` 条目级去重 + 唯一性 `--check`（并清理 CHANGELOG 尾部重复旧段）；pre-commit 自补 fixture；`scheduled_task` stale-running 判定与 deadline 告警；时间耦合测试改 `freeze_time`；**conftest 新增 fetcher 血缘重置 fixture**（根治"单独跑绿、全量跑红"）。
**契约**：`market_breadth`/`monitor` 支持 `-j`；`strategy_performance`/`sentiment_panel` 子命令 `-j` 改 `SUPPRESS`；`calibration_sync`/`calibration_backfill`/`perf_bench` 实现 JSON 输出。

### 9.3 本轮未处理的遗留（需产品或数据侧决策）

- **K 线半根 bar**：K 线 TTL 与"末根是否收线"仍解耦，`require_date` 已具备能力但未接到 screener/backtest 的收盘后跑批路径（属跨模块接线，需先确认跑批时刻口径）。
- **`evaluate_multi_pool` 裸调用**：不传 `pool_fingerprints`/`pool_timestamps` 时仍返回 `oos_verified`（保留旧调用兼容，note 提示"未校验"）。生产读路径 `get_validation` 已 100% 收紧。
- **`multi_stock_backtest._update_validation`** 写侧未传池时间戳，可能短暂写入"含陈旧池的 oos_verified"；读侧 TTL 重算已兜住，建议下一步补写侧参数。
- **技术指标口径**：`volume_ratio` 实为"5 日均量/前 15 日均量"却标为 A 股标准"量比"（与通达信口径差约 45%），改名/改口径会影响报告文案，待确认后处理。
- **`trend.py` 整数关口**：现价恰为关口时该关口被整体丢弃（`nearest_support=None` → 止损位整块不输出），修复会改变止损输出，待确认。
- **`/stock` 的 chip 因子**：需融资融券/股东户数等额外数据源，本轮显式中性 50 并留注释，未接线。
- **业务层 `print` 纪律**：`universe_loader` 已改 stderr，其余 business 模块的 print 未逐一排查。
- **`docs/INDEX.md` 文档数 81→82**、`graphify-out/`（30 MB）与根目录 PNG 未进 `.gitignore`：属文档/归档卫生，未在本轮代码修复范围。
