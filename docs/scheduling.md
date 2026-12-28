# 定时任务调度设计

> 版本：v0.2（P0 基础设施 + P3 槽位配置化）｜建立日期：2026-11-20｜复核：2026-12-19（槽位单一事实源与交互 skill 边界）

## 1. 为什么是「launchd 一条心跳 + runner 判槽」

本机没有 crontab、没有项目级 LaunchAgent，所有「定时」原本挂在 DSH 会话的
schedule 上。但 DSH 的 schedule 不能当钟用，实测与源码证据：

| 事实 | 证据 |
|---|---|
| 只补「最近一次」漏跑的 occurrence | DSH 工具描述原文：`each recurring task contributes only its latest missed occurrence` |
| 可能重复交付 | 同上：`Delivery can repeat after a crash` |
| 应用不运行则没有调度 | 调度在 Host 进程内；`~/.dsh/storages/schedule.json` 只是持久化状态 |
| 交付会唤醒 cold session | 每次触发生成 model 调用，有 token 成本 |

而 macOS `launchd` 的 `StartCalendarInterval` **在睡眠/关机期间错过的时点不会补跑**。
所以「每个时点一条 launchd」= N 份补跑逻辑。

**定稿形态**：launchd 只装 1 个心跳，runner 自己判断该跑什么。

```xml
<!-- ~/Library/LaunchAgents/com.curtis.stock-scheduler.plist -->
<key>ProgramArguments</key>
<array>
  <string>/Users/curtis/.dsh/bot/workspace/stock-team/.venv/bin/python</string>
  <string>/Users/curtis/.dsh/bot/workspace/stock-team/stock-analyzer/scripts/dev/scheduled_task.py</string>
  <string>--tick</string>
</array>
<key>StartInterval</key><integer>300</integer>
<key>RunAtLoad</key><true/>
<key>StandardOutPath</key><string>/tmp/stock-scheduler.log</string>
<key>StandardErrorPath</key><string>/tmp/stock-scheduler.err</string>
```

睡眠/关机错过的时间，唤醒后下一次 tick（≤5 分钟）自然补上；重复 tick 由幂等键吃掉。

## 2. 三层防护（缺一不可）

1. **`is_trading_day(d)` 前置**
   **禁止**用 `is_trading_hours()`：后者判「此刻是否在盘中」，08:45 / 15:05 / 18:30
   一律返回 `False`，拿它当前置会把盘前盘后任务静默跳过且不报错。
2. **幂等键 + 单实例锁**
   幂等键 `{date}__{task}__{slot}` → `scripts/data/.run/*.json`，`status=ok` 才算完成；
   锁用 `fcntl.flock` 非阻塞。锁防「同时」，幂等键防「先后重复」，只做一层都会被绕过。
3. **数据就绪断言（两层）**
   - **runner 层**：canary 抽样（3–5 只大票）判「整体是否就绪」，未就绪 exit 2 且
     **不写完成标记**，下个 tick 重试；
   - **screener 层（P1）**：每只实际用到的票断言末根日期 == 目标交易日，不等标
     `degraded` **但不剔除**，输出计数；**stale 比例 > 20% 整批 exit 2**。

   > ⚠️ **明文约束：跑批正确性禁止复用 `technical/core.py:stale_trading_days()`
   > 当门槛。** 它的 docstring 写明是 `SKILL guardrail：数据 stale（>3 个交易日）
   > 必须警告用户`——阈值 3 天是为「提示用户」设的，1 天滞后它会放行，正好放过
   > 2026-11-18 那次 sina 缓存停在 T-1、用旧 K 线算均线与 ATR 的事故。
   > 半年后不要图省事把它拿回来用。

**缓存陷阱（2026-11-20 源码核对，2026-11-22 复核更新）**：`get_kline()` 命中缓存时默认不比对末根日期，`kline_240m` TTL 为 3600s。两处空开关状态已变化，接线前须重新确认：

| 项 | 2026-11-20 状态 | 2026-11-22 复核 |
| :-- | :-- | :-- |
| `--no-cache` | 空开关（仅声明、零消费） | `scripts/kline.py` 已真正传 `use_cache=not args.no_cache`（见 §5） |
| `get_kline(require_date=...)` | 待实现 | 已在 `scripts/data/__init__.py` 实现，但 code-review 记录显示生产路径（screener）零调用，只有测试使用 |

因此：

- runner 的 canary 探针**必须 `use_cache=False`**（3 只票，成本可忽略），否则
  「未就绪」会一直成立到 TTL 过期；
- 选股槽依赖 `require_date` 穿透重拉（命中缓存但末根日期不符 → 重拉），**接入前先验证 screener 生产路径已传该参数**；不能指望 `--no-cache` 解决（它只作用于 kline.py CLI）；
- **重跑成本自动收敛**：`require_date` 形态下，已就绪的票在重试时命中缓存校验直接返回，
  只有未就绪的票真正发请求。所以 16:00–19:00 每 15 分钟整批重跑是安全的，不需要维护
  「待重试清单」；
- 15:05 收盘快照与 16:30 选股共用同一份 K 线缓存，两条槽必须串起来设计，
  否则快照会把盘中不完整的当日 K 线喂给选股。

个别票 stale 只记日志不阻塞：全池 284 只里总有停牌、退市、新股，「一只不齐就全场停」
会变成天天误报，最后告警被关掉——那比静默算错更糟。

## 3. 告警时点：判「仍未开始跑」，不判「未跑完」

18:50 数据就绪 → 18:50 开跑 → 19:25 结束，是正常长任务。若按「19:00 未完成」告警，
会天天误报。因此：

- 19:00（各槽 `deadline`）检查的是状态里**有没有 `started_at`**；
- 任务成功/失败/超时只从幂等键的 exit code 读，**不与就绪告警共用一个时点**。

## 4. 次日兜底

上一交易日的槽没跑成 → 次日 08:00 窗口内（`backfill_at`，到 08:45 前）对该交易日重跑一次，
带 `TARGET_DATE=上一交易日`。补跑出的清单**必须在标题与正文标明「T 日收盘口径」**，
不得与当日盘前风偏混排；执行顺序固定 **08:00 补跑 → 08:45 盘前**，不并行。

## 5. 退出码与可见性

| 退出码 | 含义 | 后续动作 |
|---|---|---|
| 0 | 成功 / 已跳过 / 未到点 | 无 |
| 2 | 数据未就绪 | 不写完成标记，下个 tick 重试，deadline 后告警 |
| 3 | 执行失败 | 写 `failed`，推微信告警（P1 接线） |

状态文件 `scripts/data/.run/<key>.json` 保留 `status / exit / started_at / finished_at /
canary / data_date`，失败现场可回看。目录已进 `.gitignore`。

`--no-cache` 曾经是**空开关**（只在 `common/cli_base.py` 声明、零处消费，加了照样命中
缓存）；2026-11-20 已让 `scripts/kline.py` 真正传 `use_cache=False`。照旧笔记用之前先确认。

`degraded` **必须写成日志字段**，不许变成「习惯性缺省」——例如美股指数当前无源
（yfinance 429、雪球 400），要显式记 `degraded: ["us_index"]`，等源补上才去掉标注。

## 6. 槽位表（P1 接入计划，一个槽一个 commit）

<!-- BEGIN GENERATED: slots -->
| 时点 | 任务 | 谁 | 槽位 | 备注 |
|---|---|---|---|---|
| 07:20 | 隔夜外盘 | 宏观 | 3min | 美股/VIX 可选源失败只标注 degraded，不阻塞后续槽位 |
| 08:00 | 上一交易日兜底 | runner | 5min | 必须早于 08:45 |
| 08:45 | 盘前策略卡 | 宏观 | 5min | DSH 旧 stock-analyzer 调度已清空；runner 接管盘前策略卡，数据缺失显式降级 |
| 09:30 | 跳空检查 + breadth | 操盘/宏观 | 5min | 读取 portfolio.json 持仓/自选、可选 conditional_orders.json 与市场宽度；只读提醒，不写持仓、不代下单 |
| 14:30 | 尾盘决策 + breadth | 操盘/宏观 | 5min | 读取真实持仓与行情复核日内波动/止损距离/条件单触发；只读，不写持仓、不代下单 |
| 15:05 | 收盘快照（合并 job） | 宏观+研判 | 5min | 指数+宽度+ETF 一次取数落 scripts/data/close_snapshot.json，供宏观与选股消费；DSH 旧内容槽已清空 |
| 15:10 | 止损复核 | 操盘 | 10min | 成本纪律线 -5% / 止损参考线 -8% 与条件单触发复核；与条件单判定分开，只读，不写持仓、不代下单 |
| 16:30 | 全池选股 | 策略 | 35min | 16:00–19:00 探测窗口；JSON 落 scripts/data/scheduled/screener.json；不支持历史 TARGET_DATE 故不启用次日兜底 |
| 17:00 | OOS 回测 | 策略 | 15min | 落 scripts/data/scheduled/backtest.json，不推送 |
| 17:30 | 因子 IC | 策略 | 5min | 落 scripts/data/scheduled/factor_ic.json，并 --save 写入 scripts/data/factor_ic.json 供 overlay 消费，不推送 |
| 18:30 | 盘后复盘 | 宏观 | 10min | 复用同日 close_snapshot.json；快照缺失/过期返回 exit 2（data_not_ready），不重复取数 |
| 18:35 | RSI 证据刷新 | 策略 | 25min | 抓 Baostock core/extended/expanded 快照→更新 rsi-decision.json/rsi.yaml→严格复核；先 pull 同步 GitHub Actions 刷新结果，需无 tracked 未提交改动 |
| 18:45 | 专家预测校准 | 策略 | 5min | 结算到期专家预测并更新校准库；无到期预测时幂等跳过，无真实样本时不改权重 |
<!-- END GENERATED: slots -->

## 7. 槽位归属表（一个槽只允许一个内容 owner）

2026-11-20 事故：DSH 会话定时与 launchd runner 两套并存会重复触发——同一个 08:45
可能推出两张卡。硬规则：

1. **每个时点只有一个「内容 owner」**，负责产出正文并推群；
2. 另一套如果要跑，只允许以**探针**形式存在：任务名带 `_probe` 后缀、不发群、`--push` 关，
   产出只进日志；
3. 移交内容权时，必须先删掉原 owner 的调度，再启用新的，**不许先开新的再关旧的**；
4. 幂等键与 owner 无关，两套都用同一格式，防止交接窗口内重复。

<!-- BEGIN GENERATED: owners -->
| 时点 | 任务 | 内容 owner | runner 侧 | 幂等键 |
|---|---|---|---|---|
| 07:20 | 隔夜外盘 | runner（隔夜外盘） | `overnight_external`（隔夜外盘落盘/按需推内容） | `{date}__overnight_external__0720` |
| 08:00 | 上一交易日兜底 | runner（兜底机制） | 通用兜底（不作为独立内容槽） | `{date}__backfill_prev_day__0800` |
| 08:45 | 盘前策略卡 | runner（盘前策略卡） | `premarket`（盘前策略卡落盘/按需推内容；DSH 旧调度已清空并移交） | `{date}__premarket__0845` |
| 09:30 | 跳空检查 + breadth | runner（跳空检查） | `gap_check`（跳空检查+条件单/breadth 落盘，不发群） | `{date}__gap_check__0930` |
| 14:30 | 尾盘决策 + breadth | runner（尾盘复核） | `tail_decision`（尾盘复核+条件单/breadth 落盘，不发群） | `{date}__tail_decision__1430` |
| 15:05 | 收盘快照（合并 job） | runner（收盘快照） | `close_snapshot`（合并快照落盘；DSH 旧调度已移除并移交） | `{date}__close_snapshot__1505` |
| 15:10 | 止损复核 | runner（止损复核） | `stop_review`（收盘后成本口径止损复核落盘，不发群） | `{date}__stop_review__1510` |
| 16:30 | 全池选股 | runner（策略选股） | `screener`（scheduled_job 落盘，不发群） | `{date}__screener__1630` |
| 17:00 | OOS 回测 | runner（策略回测） | `backtest`（scheduled_job 落盘，不发群） | `{date}__backtest__1700` |
| 17:30 | 因子 IC | runner（因子 IC） | `factor_ic`（scheduled_job 落盘，不发群） | `{date}__factor_ic__1730` |
| 18:30 | 盘后复盘 | runner（盘后复盘） | `post_review`（读取 15:05 快照落盘/按需推内容） | `{date}__post_review__1830` |
| 18:35 | RSI 证据刷新 | runner（RSI 证据刷新） | `rsi_refresh`（scheduled_job 落盘，不发群） | `{date}__rsi_refresh__1835` |
| 18:45 | 专家预测校准 | runner（专家校准） | `calibration`（到期预测结算与校准落盘，不发群） | `{date}__calibration__1845` |
<!-- END GENERATED: owners -->

**当前结论**：本机采用 **DSH 自动化任务驱动** `scripts/dev/scheduled_task.py --tick`（2026-12-21 配置并实测投递成功）：
- 13 个 `股票调度·*` 槽位任务（工作日，槽位时间 +1 分钟）调用 `--tick`：07:21 隔夜外盘、08:01 上一交易日兜底、08:46 盘前策略卡、09:31 跳空检查、14:31 尾盘决策、15:06 收盘快照、15:11 止损复核、16:31 全池选股、17:01 OOS 回测、17:31 因子 IC、18:31 盘后复盘、18:36 RSI 证据刷新、18:46 专家预测校准；另配 7 个补跑任务（08:30、15:25、17:10、17:50、18:20、18:55、19:06）重试数据未就绪/失败槽位；统一投递到 `session-stock-analyzer-scheduler` 会话；
- 交易日判断/节假日跳过/幂等/超时仍由 `scheduled_task.py` 负责；DSH 需保持运行（DSH 只补最近一次漏投，错过槽位由 tick 按 deadline 规则补跑或告警）；
- DSH 中另有 4 个 `plan/PLAN.md` 会话值守任务 active（09:00 盘前值守、14:30 尾盘检查、15:20 盘后复盘、周日 20:00 复盘），它们是会话驱动的交易计划值守，不占 runner 槽位。

08:45 盘前策略卡、15:05 收盘快照与持仓类槽位内容权均已移交 runner（`runner_state=owner`）：
- 08:45 `premarket` 执行 `scripts/dev/premarket_card.py`，落 `scripts/data/premarket_card.{json,md}`；
- 15:05 `close_snapshot` 执行 `scripts/dev/close_snapshot.py`，落 `scripts/data/close_snapshot.json`；
- 09:30/14:30/15:10 执行 `gap_check.py` / `tail_decision.py` / `stop_review.py`，只读真实 `portfolio.json` 与可选 `conditional_orders.json`，落 `scripts/data/<slot>.{json,md}`。
其余槽位在归属定死前 runner 一律不接；交接前仍须先停旧 owner 调度。

## 8. 分期

- **P0（本提交）**：`is_trading_day()`、runner、幂等+锁、退出码与日志、本文件。
  **不接任何业务槽位**，空跑一天只打日志（`--push` 默认关）。
- **P1**：槽位已接入 runner：07:20 `overnight_external`、08:45 `premarket`、
  09:30 `gap_check`、14:30 `tail_decision`、15:05 `close_snapshot`、15:10 `stop_review`、
  16:30 `screener`、17:00 `backtest`、17:30 `factor_ic`、18:30 `post_review`、
  18:35 `rsi_refresh`、18:45 `calibration`；策略类槽位经 `scripts/dev/scheduled_job.py` 落
  `scripts/data/scheduled/<name>.json`（`calibration` 用 `--quiet` 单行摘要写 `.out`，
  并结算到期预测）。持仓类槽位读取真实 `scripts/data/portfolio.json`（不入库），
  找不到或回退示例持仓时 exit 2 `DATA-NOT-READY`，不使用示例数据冒充真实持仓。
- 前提：真实 `scripts/data/portfolio.json` 已就绪；条件单输入为可选文件
  `scripts/data/conditional_orders.json`，未配置时跳过条件单评估并在报告中明示。

## 9. 定时槽位配置化与交互 skill 边界

- 槽位单一事实源：`scripts/config/scheduling.yaml`。`scheduled_task.py` 只把
  `runner_command` 非空的槽位编译进 `TASKS`；`runner_state=not_connected` 的规划槽位
  不会被执行，避免 runner 抢内容权。
- 文档槽位表由 `python3 scripts/dev/gen_scheduling_docs.py` 生成并 `--check` 校验，
  禁止手改受管区域。
- 分发边界：调度 runner / 槽位脚本属于仓库本地运维工具，只在仓库环境运行，
  不进入 npm skill 分发包（npm 仅携带 skill 运行时入口、包初始化与市场时钟）。
- **定时调度 ≠ 交互 skill 调度**：launchd runner 执行确定性脚本（不加载 SKILL.md、
  不依赖会话模型、不读用户上下文）；交互 skill 仅在用户会话中按描述/命令触发。
  两套机制不共享触发入口、不互相调用，内容 owner 交接遵循 §7 的硬规则。
- **策略槽位自定义**：策略槽位的时间（`at`）与默认参数（`runner_command` 里的
  `--strategy` / `--top` / `--days` 等）由用户在 `scripts/config/scheduling.yaml`
  自行决定，默认保持 `balanced` 与 16:30 `screener` / 17:00 `backtest` / 17:30
  `factor_ic`；不自动按 `close_snapshot` regime 切换策略（如需要先在脚本层定义规则并补测试）。
  修改时间/参数后运行 `python3 scripts/dev/gen_scheduling_docs.py` 刷新文档表，
  并用 `python3 scripts/dev/scheduled_task.py --list` / `--dry-run` 核对。
- **本机驱动方式**：当前用 DSH 自动化任务（`~/.dsh/storages/schedule.json`）在每个槽位时间 +1 分钟投递指令执行 `python3 scripts/dev/scheduled_task.py --tick`；launchd 单心跳仍是可选替代方案。改动 DSH 任务后需重启 DSH 使其重新加载任务存储（修改前备份 `schedule.json`）。
- **次日兜底顺序**：`tick` 先在 `BACKFILL_DEADLINE=08:45` 前串行补跑上一交易日未完成
  槽位（`TARGET_DATE=上一交易日`），再处理当日 08:45 盘前等槽位；`_probe` 任务永不
  外发推送。`premarket` 与 `close_snapshot` 已启用 `backfill_at: "08:00"`。
- **单任务硬超时**：runner 子进程默认 1800s 超时（`scheduling.yaml` 每槽可用
  `timeout_seconds` 覆盖：backtest 2400s、screener 1800s、其余 300–900s）。
  超时后杀整个进程组（含 `scheduled_job.py` 孙进程），状态落 `status=timeout`
  + `timed_out=true` + `timeout_seconds`，告警一次并当日停止重试（`skip_timeout`），
  避免长任务拖住整天心跳。
- **告警推送（`--push`）**：仅 `--push` 且设置环境变量
  `STOCK_SCHEDULER_WEBHOOK_URL` 时发送兼容企业微信/钉钉的 text JSON webhook；
  未配置则只打印并跳过，失败只告警不覆盖任务状态。默认关闭，探针强制关闭。
- **webhook 通道加固**：按渠道限制拆分长消息（企业微信 2048 字节 / 钉钉 20000 字节 /
  其他默认 2048），多段带 `[i/n]` 前缀；钉钉/企业微信「自定义关键词」可由
  `STOCK_SCHEDULER_WEBHOOK_KEYWORD`（告警）与 `STOCK_SCHEDULER_CONTENT_WEBHOOK_KEYWORD`
  （内容）配置，正文不含时自动补一行；HTTP 200 响应解析 `errcode != 0` 视为发送失败；
  日志与 `--check`/错误信息均脱敏 URL 密钥。可用
  `python3 scripts/dev/webhook.py --check` 检查配置，用
  `--test alert|content [--message ...] [--dry-run]` 做一轮通道测试。
- **盘前策略卡落盘**：`premarket`（owner）运行 `scripts/dev/premarket_card.py`，
  落 `scripts/data/premarket_card.{json,md}`（运行时文件已 gitignore）；内容 webhook
  可选由 `STOCK_SCHEDULER_CONTENT_WEBHOOK_URL` 配置，未配置只跳过。07:20
  `overnight_external` 落 `scripts/data/overnight_external.{json,md}`。
- **策略类槽位落盘**：`screener`/`backtest`/`factor_ic` 通过
  `scripts/dev/scheduled_job.py --name <slot> -- <script> ...` 执行，stdout 为合法
  JSON 时写 `scripts/data/scheduled/<name>.json`，否则写 `.out`，stderr 写 `.log`；
  成功且为合法 JSON 时按 `TARGET_DATE` 另存一份逐日历史
  `scripts/data/scheduled/history/<name>/<date>.json`（同日重跑覆盖，主输出仍为最新一份）；
  不推送内容，退出码原样透传给 runner。18:30 `post_review` 只读复用同日
  `close_snapshot.json` 生成 `scripts/data/post_review_card.{json,md}`。
- **收盘快照落盘与复用**：`close_snapshot`（owner）运行 `scripts/dev/close_snapshot.py`，
  一次调用 `market_anchor.analyze(fetch_portfolio=False)` 并将
  `{slot, slot_at, target_date, backfill, captured_at, source, payload}` 原子写入
  `scripts/data/close_snapshot.json`（运行时文件已 gitignore）；盘后复盘使用
  `python3 scripts/market_anchor.py --from-close-snapshot -j`（或 `--close-snapshot PATH`）
  读取同日快照，不重新取数；结构/新鲜度校验在 `scripts/data/close_snapshot.py`，
  过期/日期不符返回错误（exit 2），不得静默复用旧数据。
- **策略槽位取数时点**：`screener` 16:30 若需要市场状态，可显式传
  `--from-close-snapshot`（可配 `--close-snapshot PATH`）消费同日 `close_snapshot`
  的 `regime` 并映射到 overlay 口径，输出文本口径行与 JSON 信封 `regime_source`
  标注快照 target_date/captured_at/confidence/degraded_fields；快照缺失/过期/日期不符
  或 regime 未知返回 exit 2 `data_not_ready`，不静默回退到实时检测。未传该参数时仍走
  自身 `detect_signals` 实时检测并标注取数时点；screener 自身评分用的 K 线/因子与
  宏观闸门仍独立计算，两者不混写为同一口径。
- **次日兜底边界**：`close_snapshot` 与 `premarket_card` 已支持 `TARGET_DATE=上一交易日`
  历史口径重建（`backfill_at: "08:00"`，需目标日为交易日且不晚于当日）：
  - `market_anchor.analyze(target_date=...)` 从截至 T 日收盘的指数/板块 ETF K 线重建，
    末根日期必须等于目标日（否则按未就绪/降级，不用旧日冒充 T 日）；
  - 历史日无公开源的字段显式降级/置空：涨跌家数仅从情绪历史快照保留涨停/跌停/炸板计数
    （`advance_ratio=None`，regime 走 MA20+量比退化判定）、实时宏观/杠杆/估值桥、
    北向资金、组合相关性、行业 beta 不重建（`*.historical_unavailable`）；
  - `premarket` 的 T 日口径使用 T-1 交易日收盘市场数据，隔夜外盘不重建；
  - 回补记录 `backfill=true`，标题与正文显式标注「T 日收盘口径回补」/「T 日盘前口径回补」；
    非交易日/未来日 TARGET_DATE 显式报错。

## 10. 持仓类槽位与条件单口径

- **脚本**：`scripts/dev/position_slot.py` 共享只读快照；`gap_check.py`（09:30）、
  `tail_decision.py`（14:30）、`stop_review.py`（15:10）分别落盘
  `scripts/data/<slot>.{json,md}`。三者均不写持仓、不代下单、不生成交易指令，
  Markdown 首行使用 `data_quality` 信封；行情全部缺失/示例持仓返回 exit 2，
  部分缺失/降级时保留事实并令 `conclusions_allowed=false`。
- **成本口径**（与 `portfolio/health_report.py` 一致）：成本纪律线 `cost × 0.95`
  （-5%）；止损参考线 `cost × 0.92`（-8%）。跳空幅度
  `(今开 - 昨收) / 昨收 × 100`，绝对值 ≥3% 提示；尾盘当日涨跌幅绝对值 ≥5% 或距
  止损参考线 ≤3% 进入复核清单。
- **条件单输入**（可选，`scripts/data/conditional_orders.json`，不入库）：

```json
{
  "version": 1,
  "orders": [
    {"id": "o1", "code": "sh600989", "side": "sell",
     "trigger": "lte", "price": 18.40, "qty": 500, "note": "止损观察"}
  ]
}
```

  `side` 仅 `buy`/`sell`，`trigger` 仅 `lte`/`gte`，`price` 必须 >0，`qty` 可选且 >0。
  文件不存在视为未配置；格式错误时报告明示错误并停止评估条件单，不猜测触发。
- **自选目标价**：`watchlist[].target_buy` / `target_sell` 仅做价位到达提示，沿用
  portfolio health 的 `reached_buy`/`reached_sell` 语义，不构成买卖指令。
- **市场宽度**：`gap_check` / `tail_decision` 调用 `market_breadth.get_market_breadth`；
  上游失败时只记录 `breadth_error`，不阻断持仓检查，不伪造宽度数值。
