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
| 07:20 | 隔夜外盘 | 宏观 | 3min | 美股指数当前 degraded；内容权未定前 runner 不接 |
| 08:00 | 上一交易日兜底 | runner | 5min | 必须早于 08:45 |
| 08:45 | 盘前策略卡 | 宏观 | 5min | 内容权在 DSH，runner 只跑取数探针，不推送 |
| 09:30 | 跳空检查 + breadth | 操盘/宏观 | 5min | quote 带不出宽度，需单独调 `market_breadth.py` |
| 14:30 | 尾盘决策 + breadth | 操盘/宏观 | 5min |  |
| 15:05 | 收盘快照（合并 job） | 宏观+研判 | 5min | 指数+宽度+ETF 一次取数落 scripts/data/close_snapshot.json，供宏观与选股消费；DSH 旧调度已清空 |
| 15:10 | 止损复核 | 操盘 | 10min | 与条件单判定分开，口径不同 |
| 16:30 | 全池选股 | 策略 | 35min | 16:00–19:00 探测窗口，幂等键以 16:30 首槽为准；末根日期齐才跑 |
| 17:00 | OOS 回测 | 策略 | 15min | 落文件不推送 |
| 17:30 | 因子 IC | 策略 | 5min | 落文件不推送 |
| 18:30 | 盘后复盘 | 宏观 | 10min |  |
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
| 07:20 | 隔夜外盘 | 待定（宏观） | 未接 | `{date}__overnight_external__0720` |
| 08:00 | 上一交易日兜底 | runner（兜底机制） | 通用兜底（不作为独立内容槽） | `{date}__backfill_prev_day__0800` |
| 08:45 | 盘前策略卡 | DSH schedule（宏观） | `premarket_probe` 探针（Qu 取数冒烟） | `{date}__premarket_probe__0845` |
| 09:30 | 跳空检查 + breadth | 待定（DSH 现有） | 未接 | `{date}__gap_check__0930` |
| 14:30 | 尾盘决策 + breadth | 待定（DSH 现有） | 未接 | `{date}__tail_decision__1430` |
| 15:05 | 收盘快照（合并 job） | runner（收盘快照） | `close_snapshot`（合并快照落盘；DSH 旧调度已移除并移交） | `{date}__close_snapshot__1505` |
| 15:10 | 止损复核 | 待定（DSH 现有） | 未接 | `{date}__stop_review__1510` |
| 16:30 | 全池选股 | 待定（策略建议 runner/P1） | 未接 | `{date}__screener__1630` |
| 17:00 | OOS 回测 | 待定（策略） | 未接 | `{date}__backtest__1700` |
| 17:30 | 因子 IC | 待定（策略） | 未接 | `{date}__factor_ic__1730` |
| 18:30 | 盘后复盘 | 待定（DSH 现有） | 未接 | `{date}__post_review__1830` |
<!-- END GENERATED: owners -->

**当前结论**：08:45 内容权仍在 DSH（宏观那条 prompt 已带首行生成时间与交接），
runner 只跑 `premarket_probe` 探针（不发群）。15:05 的 DSH 旧调度已于 2026-12-19
清空（`~/.dsh/storages/schedule.json` 无 active 任务），内容权已移交给 runner：
`close_snapshot`（`runner_state=owner`）在 15:05 执行 `scripts/dev/close_snapshot.py`，
一次取数落 `scripts/data/close_snapshot.json`（指数/宽度/板块 ETF）供宏观与选股消费。
其余槽位在归属定死前 runner 一律不接；交接前仍须先停旧 owner 调度。

## 8. 分期

- **P0（本提交）**：`is_trading_day()`、runner、幂等+锁、退出码与日志、本文件。
  **不接任何业务槽位**，空跑一天只打日志（`--push` 默认关）。
- **P1**：按上表逐槽接入。15:05 收盘快照已完成 DSH 旧调度清理与内容权移交，
  runner 以 `close_snapshot`（owner）执行 `scripts/dev/close_snapshot.py`，落盘
  `scripts/data/close_snapshot.json`；其余槽位仍保持 `not_connected`。
- 前提：`scripts/data/portfolio.json` 尚未就绪，09:30 / 14:30 / 15:10 目前只能跑
  条件单，不得写依赖持仓的逻辑。

## 9. 定时槽位配置化与交互 skill 边界

- 槽位单一事实源：`scripts/config/scheduling.yaml`。`scheduled_task.py` 只把
  `runner_command` 非空的槽位编译进 `TASKS`；`runner_state=not_connected` 的规划槽位
  不会被执行，避免 runner 抢内容权。
- 文档槽位表由 `python3 scripts/dev/gen_scheduling_docs.py` 生成并 `--check` 校验，
  禁止手改受管区域。
- **定时调度 ≠ 交互 skill 调度**：launchd runner 执行确定性脚本（不加载 SKILL.md、
  不依赖会话模型、不读用户上下文）；交互 skill 仅在用户会话中按描述/命令触发。
  两套机制不共享触发入口、不互相调用，内容 owner 交接遵循 §7 的硬规则。
- **次日兜底顺序**：`tick` 先在 `BACKFILL_DEADLINE=08:45` 前串行补跑上一交易日未完成
  槽位（`TARGET_DATE=上一交易日`），再处理当日 08:45 盘前等槽位；`_probe` 任务永不
  外发推送。
- **告警推送（`--push`）**：仅 `--push` 且设置环境变量
  `STOCK_SCHEDULER_WEBHOOK_URL` 时发送兼容企业微信/钉钉的 text JSON webhook；
  未配置则只打印并跳过，失败只告警不覆盖任务状态。默认关闭，探针强制关闭。
- **收盘快照落盘**：`close_snapshot`（owner）运行 `scripts/dev/close_snapshot.py`，
  一次调用 `market_anchor.analyze(fetch_portfolio=False)` 并将
  `{slot, slot_at, target_date, captured_at, source, payload}` 原子写入
  `scripts/data/close_snapshot.json`（运行时文件已 gitignore）；宏观复盘与选股
  链路读取同一份快照，不重复取数。
