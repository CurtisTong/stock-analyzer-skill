# 后续任务与待办（TODO）

> 更新：2026-12-28｜适用版本：v1.40.1 已发版
> 关联文档：[调度设计](scheduling.md) · [发布流程](release-process.md) · [开发者指南](developer-guide.md)

## 当前已完成基线

- 调度契约：`handoff.schema.json`、market/portfolio schema 对齐、`check_skill_orchestration --ci`、跨 skill 权限与描述边界检查。
- 渐进披露：`portfolio` / `stock` / `research` / `screener` / `market` 正文拆分到 `references/`，正文规模门禁生效。
- 触发评估：`skills/_shared/evals/trigger_queries.json`（train/validation 各 20 条，3 次/条）+ `eval_skill_triggers.py` 离线校验、假 CLI 端到端测试；真实评估仅在本机执行（用户确认不需要 GitHub nightly/secret）。
- 安装路径：`bin/stock-analyzer` launcher、npm `bin`、`install.sh` 安装到 `~/.local/bin` 并提示 PATH；隔离 cwd/插件目录/软链测试通过。
- 定时调度配置化：`scripts/config/scheduling.yaml` 单一事实源，`gen_scheduling_docs.py --check` 校验文档表；三入口门禁同步（CI/pre-commit/release）。
- DSH 调度：旧 08:45/15:05 会话内容槽已清空并移交 runner；现由 18 个 `股票调度·*` DSH 自动化任务（工作日槽位 +1 分钟 + 补跑）驱动 `scheduled_task.py --tick`；另有 4 个 `plan/PLAN.md` 会话值守任务（09:00/14:30/15:20/周日20:00）：
  - 07:20 `overnight_external`（runner owner）
  - 08:45 `premarket`（runner owner，`premarket_card.py`）
  - 15:05 `close_snapshot`（runner owner，`close_snapshot.py`）
  - 16:30 `screener` / 17:00 `backtest` / 17:30 `factor_ic`（`scheduled_job.py` 落盘）
  - 18:30 `post_review`（复用 15:05 快照）
- 快照消费：`data/close_snapshot.py` 结构/新鲜度校验；`market_anchor.py --from-close-snapshot` 与 `screener --from-close-snapshot` 复用同日快照；`TARGET_DATE=上一交易日` 支持历史口径回补（非交易日/未来日显式拒绝）。
- 推送：`webhook.py` 告警/内容双通道，`--push` 只负责告警；内容通道 `STOCK_SCHEDULER_CONTENT_WEBHOOK_URL` 可选。2026-12-28 完成渠道兼容加固：按渠道字节上限分段（企业微信 2048/钉钉 20000）、关键词环境变量、HTTP 200 `errcode != 0` 校验、URL 脱敏日志、`--check`/`--test --dry-run` CLI；待真实 webhook 做实测。
- 2026-12-20 体检修复：K 线备用源通过质量校验时仅以 `fallback_domains` 披露、不再误杀技术面/综合评分；清理过期入库 `regime_state.json` 与死路提示；quote/kline 单源重试收敛降低冷启动延迟；18:45 `calibration` 槽位自动结算到期专家预测；外部 monitor 测试移出默认收集；明确调度脚本仅随仓库 runner 运行（npm 仅分发 skill 运行时入口）；文档版本与测试数字同步。

## P0 / 阻塞项（需用户数据或凭据）

- [x] **09:30 `gap_check` / 14:30 `tail_decision` / 15:10 `stop_review` 接入（2026-12-20）**
  - 真实持仓 `scripts/data/portfolio.json` 已就绪（不入库）；新增共享 `scripts/dev/position_slot.py` 与三个只读槽位脚本，`scheduling.yaml` 三个槽位均切为 `owner` 并配置 `runner_command`/deadline/回退；条件单口径定义为可选 `scripts/data/conditional_orders.json`（见 `docs/scheduling.md §10`），未配置时明示跳过。
  - 验收：新增 `tests/unit/test_position_slots.py` 覆盖跳空/尾盘/止损/条件单/示例持仓拒绝/格式错误；`tests/unit/test_scheduled_task.py` 覆盖槽位配置与 `gen_scheduling_docs --check`；`conclusions_allowed=false` 时仅列事实不生成交易结论。
- [x] **真实触发评估（本机 Claude Code + OpenCode Go，2026-12-20）**
  - 本机通过 Claude Code CLI 接入 OpenCode Go（`stream-json` + `--tools Skill --max-turns 1`）实跑 validation；首轮 19/20，修正 `stock-help`/`backtest` description 边界后复跑 20/20。
  - 2026-12-21 用户确认：评估在本机完成，不需要 GitHub nightly 自动化/secret；已移除 GitHub nightly 工作流。
- [x] **四种客户端真实冒烟（2026-12-20 完成）**
  - `./install.sh` 成功并安装 `~/.local/bin/stock-analyzer`；项目级/全局 12 个 skill 链接有效。
  - Claude Code：项目/全局 symlink 与插件 skill（`stock-analyzer:stock`）均触发成功。
  - DSH：项目 `.dsh/skills` 与 `~/.dsh/skills` 全局入口从 `/tmp` 触发 `/stock`，并成功调用 `stock-analyzer scripts/stock.py`（后续 `market_anchor` 因超时手动中止）。
  - Codex CLI 0.179.0：项目 `.codex/skills/learn/SKILL.md` 与全局 `/Users/curtis/.codex/skills/stock/SKILL.md` 均触发成功；从 `/tmp` 调用 `stock-analyzer scripts/quote.py sh600519 -j` 返回现价 1516.44（+2.02%）。

## P1 / 运行前核对与后续增强

- [x] **上线前核对策略槽位默认参数（2026-12-21 用户确认）**
  - 策略槽位的时间与默认参数由用户自行决定（修改 `scripts/config/scheduling.yaml` 的 `at` / `runner_command`，无需改代码）；默认保持 `screener` 16:30 `--strategy balanced --top 10 --snapshot`、`backtest` 17:00 `--strategy balanced --walk-forward --train-weights`、`factor_ic` 17:30 `--strategy balanced --days 120`；不做按 regime 自动切策略（如需先在脚本层定义并补测试）。
  - 文档已补充自定义说明；可用 `python3 scripts/dev/scheduled_task.py --list` / `--dry-run` 核对配置。
- [ ] **内容/告警推送绑定实际渠道（2026-12-21 用户确认：先记录待办；2026-12-28 代码侧完成，待真实 webhook 实测）**
  - [x] 代码侧（2026-12-28）：`webhook.py` 支持企业微信 2048 字节 / 钉钉 20000 字节长消息分段（`[i/n]` 前缀）、`STOCK_SCHEDULER_WEBHOOK_KEYWORD` / `STOCK_SCHEDULER_CONTENT_WEBHOOK_KEYWORD` 关键词补行、企业微信/钉钉 HTTP 200 响应 `errcode != 0` 判失败、URL 脱敏；新增 `--check` 与 `--test alert|content [--message ...] [--dry-run]` 通道自检；`tests/unit/test_webhook.py` 覆盖分段/关键词/errcode/脱敏/CLI，探针不推送既有用例保持通过。
  - [ ] 实测（需用户提供真实 webhook URL，可选关键词）：设置 `STOCK_SCHEDULER_WEBHOOK_URL` / `STOCK_SCHEDULER_CONTENT_WEBHOOK_URL` 后各执行一轮 `python3 scripts/dev/webhook.py --test alert` 与 `--test content`，确认群内收到且日志标注「已发送」。
  - 验收：一轮告警测试与一轮内容测试成功，日志标注发送结果（`--check` 脱敏显示渠道配置）。
- [x] **调度 runner 运行观测（2026-12-21 改为 DSH 任务驱动）**
  - 本机 runner 在 DSH；已在 `~/.dsh/storages/schedule.json` 配置 18 个 `股票调度·*` 自动化任务（12 个槽位任务 + 6 个补跑任务，工作日、槽位时间 +1 分钟），统一投递到 `session-stock-analyzer-scheduler` 执行 `python3 scripts/dev/scheduled_task.py --tick`；另核验原有 4 个 `plan/PLAN.md` 会话值守任务（09:00/14:30/15:20/周日20:00）保持 active。
  - 已验证 DSH 任务投递成功（2026-12-21 10:50 测试任务 deliveredAt 准时、创建 runner 会话并自动结束），测试任务已清理；修改前备份在 `~/.dsh/storages/schedule.json.bak-20261221-104741`。
  - 已完成代码侧：runner 子进程单任务硬超时（默认 1800s，`scheduling.yaml` 每槽 `timeout_seconds` 可覆盖；超时杀进程组、状态落 `status=timeout`/`timed_out=true`、告警一次且当日不再重试），补单测。
- [x] **历史日兜底（2026-12-21 落地）**
  - `market_anchor.analyze(target_date=...)` 与 `sector_etf_strength` 支持历史日指数/板块 ETF K 线重建（末根必须等于目标日）；历史日无公开源的实时宏观/涨跌家数/北向等显式降级或置空。
  - `close_snapshot` / `premarket_card` 支持 `TARGET_DATE=上一交易日` 重建并启用 `backfill_at: "08:00"`；回补记录 `backfill=true`，标题/正文标注「T 日收盘口径回补」/「T 日盘前口径回补」；非交易日/未来日显式报错。
- [x] **`close_snapshot` 下游消费扩展（2026-12-21 screener 快照入口）**
  - `screener` 新增 `--from-close-snapshot`（可选 `--close-snapshot PATH`）：消费同日快照 regime 并映射到 overlay 口径，文本输出口径行、JSON 信封带 `regime_source`；快照缺失/过期/日期不符/regime 未知 exit 2 `data_not_ready`，不静默回退实时检测；因子/K 线与宏观闸门仍独立计算。

## P2 / 发布收尾

- [x] **版本发布（v1.39.0，2026-12-20）**
  - 已按 [release-process.md](release-process.md) 完成 `CHANGELOG [Unreleased]` 整理、`scripts/dev/release.py 1.39.0` 版本/日期同步、门禁与 tag 推送（npm/GitHub Release 由 workflow 发布）。
- [x] **版本发布（v1.40.0，2026-12-21）**
  - 已按 [release-process.md](release-process.md) 完成 `CHANGELOG [Unreleased]` 整理、`scripts/dev/release.py 1.40.0` 版本/日期同步、门禁与 tag 推送；首次 tag 触发的测试因时间耦合用例失败，修复 `market_anchor` 注入市场时钟（`20db6b54`）后按 §4 `workflow_dispatch` 使用 tag `v1.40.0` 完成发布（run `50762289670`）。
  - npm `stock-analyzer-skill@1.40.0` 已可见（含 provenance attestation），GitHub Release `v1.40.0` 已创建并附带 tarball。
- [x] **发版后复跑检查（2026-12-21）**
  - 本地全部通过：`check_skill_orchestration.py --ci`、`eval_skill_triggers.py --check-dataset`、`gen_scheduling_docs.py --check`、`sync_ci_precommit.py --check`。
  - 本地全量 `pytest tests/ -q -m "not network"`：5782 passed / 13 deselected（163.6s）；CI 三版本矩阵（3.11/3.12/3.13）通过。

## 变更记录

| 日期 | 事项 |
| --- | --- |
| 2026-12-28 | 完成 webhook 渠道兼容代码侧（长消息分段/关键词/errcode 校验/脱敏/CLI 自检 + 单测），真实 webhook 实测待凭据；基线同步到 v1.40.1 |
| 2026-12-21 | 发布 v1.40.0（调度 DSH 驱动与快照回补 + 项目图标）：修复时间耦合测试后经 `workflow_dispatch` 完成 npm/GitHub Release；发版后复跑检查全绿 |
| 2026-12-21 | 配置 DSH 自动化任务驱动 `scheduled_task.py --tick`（12 个槽位任务，实测投递成功并清理测试任务） |
| 2026-12-21 | 按用户确认同步待办：策略槽位时间/参数由用户配置（默认 balanced + 16:30/17:00/17:30）；消息渠道先记待办；核验本机 DSH runner 4 个 plan 值守任务；移除 GitHub nightly 评估工作流（评估仅本机） |
| 2026-12-21 | 推进后续任务：runner 单任务硬超时、screener `--from-close-snapshot` 口径接入、历史日指数/板块 ETF 回补与 premarket/close_snapshot 次日兜底、待办状态同步 |
| 2026-12-20 | 建立本待办文档；记录 P0/P1/P2 阻塞与运行前核对项；完成体检 P1/P2 代码修复与回归测试；本机 Claude Code/DSH/Codex 实跑触发评估与客户端冒烟 |
