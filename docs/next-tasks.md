# 后续任务与待办（TODO）

> 更新：2026-12-20｜适用版本：v1.38.0（未发版改动累计中）  
> 关联文档：[调度设计](scheduling.md) · [发布流程](release-process.md) · [开发者指南](developer-guide.md)

## 当前已完成基线

- 调度契约：`handoff.schema.json`、market/portfolio schema 对齐、`check_skill_orchestration --ci`、跨 skill 权限与描述边界检查。
- 渐进披露：`portfolio` / `stock` / `research` / `screener` / `market` 正文拆分到 `references/`，正文规模门禁生效。
- 触发评估：`skills/_shared/evals/trigger_queries.json`（train/validation 各 20 条，3 次/条）+ `eval_skill_triggers.py` 离线校验、假 CLI 端到端测试与 `.github/workflows/skill-eval-nightly.yml`。
- 安装路径：`bin/stock-analyzer` launcher、npm `bin`、`install.sh` 安装到 `~/.local/bin` 并提示 PATH；隔离 cwd/插件目录/软链测试通过。
- 定时调度配置化：`scripts/config/scheduling.yaml` 单一事实源，`gen_scheduling_docs.py --check` 校验文档表；三入口门禁同步（CI/pre-commit/release）。
- DSH 旧调度已清空并完成内容权移交：
  - 07:20 `overnight_external`（runner owner）
  - 08:45 `premarket`（runner owner，`premarket_card.py`）
  - 15:05 `close_snapshot`（runner owner，`close_snapshot.py`）
  - 16:30 `screener` / 17:00 `backtest` / 17:30 `factor_ic`（`scheduled_job.py` 落盘）
  - 18:30 `post_review`（复用 15:05 快照）
- 快照消费：`data/close_snapshot.py` 结构/新鲜度校验；`market_anchor.py --from-close-snapshot` 复用同日快照；`TARGET_DATE` 历史日误用显式拒绝。
- 推送：`webhook.py` 告警/内容双通道，`--push` 只负责告警；内容通道 `STOCK_SCHEDULER_CONTENT_WEBHOOK_URL` 可选。
- 2026-12-20 体检修复：K 线备用源通过质量校验时仅以 `fallback_domains` 披露、不再误杀技术面/综合评分；清理过期入库 `regime_state.json` 与死路提示；quote/kline 单源重试收敛降低冷启动延迟；18:45 `calibration` 槽位自动结算到期专家预测；外部 monitor 测试移出默认收集；明确调度脚本仅随仓库 runner 运行（npm 仅分发 skill 运行时入口）；文档版本与测试数字同步。

## P0 / 阻塞项（需用户数据或凭据）

- [x] **09:30 `gap_check` / 14:30 `tail_decision` / 15:10 `stop_review` 接入（2026-12-20）**
  - 真实持仓 `scripts/data/portfolio.json` 已就绪（不入库）；新增共享 `scripts/dev/position_slot.py` 与三个只读槽位脚本，`scheduling.yaml` 三个槽位均切为 `owner` 并配置 `runner_command`/deadline/回退；条件单口径定义为可选 `scripts/data/conditional_orders.json`（见 `docs/scheduling.md §10`），未配置时明示跳过。
  - 验收：新增 `tests/unit/test_position_slots.py` 覆盖跳空/尾盘/止损/条件单/示例持仓拒绝/格式错误；`tests/unit/test_scheduled_task.py` 覆盖槽位配置与 `gen_scheduling_docs --check`；`conclusions_allowed=false` 时仅列事实不生成交易结论。
- [x] **真实触发评估（本机 Claude Code + OpenCode Go，2026-12-20）**
  - 本机通过 Claude Code CLI 接入 OpenCode Go（`stream-json` + `--tools Skill --max-turns 1`）实跑 validation；首轮 19/20，修正 `stock-help`/`backtest` description 边界后复跑 20/20。
  - 若需 nightly 自动化，仍需在 GitHub 仓库配置 secret `ANTHROPIC_API_KEY`（或等价网关配置）并手动触发 `.github/workflows/skill-eval-nightly.yml`。
- [x] **四种客户端真实冒烟（2026-12-20 完成）**
  - `./install.sh` 成功并安装 `~/.local/bin/stock-analyzer`；项目级/全局 12 个 skill 链接有效。
  - Claude Code：项目/全局 symlink 与插件 skill（`stock-analyzer:stock`）均触发成功。
  - DSH：项目 `.dsh/skills` 与 `~/.dsh/skills` 全局入口从 `/tmp` 触发 `/stock`，并成功调用 `stock-analyzer scripts/stock.py`（后续 `market_anchor` 因超时手动中止）。
  - Codex CLI 0.179.0：项目 `.codex/skills/learn/SKILL.md` 与全局 `/Users/curtis/.codex/skills/stock/SKILL.md` 均触发成功；从 `/tmp` 调用 `stock-analyzer scripts/quote.py sh600519 -j` 返回现价 1516.44（+2.02%）。

## P1 / 运行前核对与后续增强

- [ ] **上线前核对策略槽位默认参数**
  - 当前配置为可运行默认值：`screener` 16:30 `--strategy balanced --top 10 --snapshot`，`backtest` 17:00 `--strategy balanced --walk-forward --train-weights`，`factor_ic` 17:30 `--strategy balanced --days 120`。请确认是否符合个人策略/资源预算；如需按 `close_snapshot` regime 映射策略，应先在脚本层定义并补测试。
  - 验收：在交易日非盘中手动 dry-run/单槽运行，检查 `scripts/data/scheduled/*.json` 结构与耗时。
- [ ] **内容/告警推送绑定实际渠道**
  - 目前只实现环境变量 webhook：`STOCK_SCHEDULER_WEBHOOK_URL`（告警）与 `STOCK_SCHEDULER_CONTENT_WEBHOOK_URL`（盘前/外盘/收盘/盘后正文）；未配置时仅跳过。
  - 步骤：按实际渠道（企业微信/钉钉）验证 text JSON、消息长度与关键词；确认探针不推送。
  - 验收：一轮告警测试与一轮内容测试成功，日志标注发送结果。
- [ ] **调度 runner 运行观测**
  - 检查 `scripts/data/.run/*.json` 状态（`status/exit/started_at/finished_at/canary/degraded`）与 `scripts/data/scheduled/*.log`；核对 08:00–08:45 次日兜底先于当日槽位。
  - 可选增强：为长任务增加单任务超时（当前 runner 子进程无硬超时，避免 `backtest` 等拖住整天心跳）。
- [ ] **历史日兜底（可选）**
  - `close_snapshot` / `premarket_card` 当前不支持 `TARGET_DATE=上一交易日` 重建，`backfill_at` 保持 `null`；若需要次日兜底，先在 `market_anchor` / 数据层支持历史日指数、宽度与板块 ETF 数据，再启用。
- [ ] **`close_snapshot` 下游消费扩展（按需）**
  - 目前 `market_anchor --from-close-snapshot` 与 `post_review` 已消费；`screener` 文档约定 16:30 可优先读快照 but 实际脚本仍按自身 regime/K 线计算。若要让 `screener` 自动消费快照，需要在 CLI 增加快照入口并补口径标注测试。

## P2 / 发布收尾

- [ ] **版本发布**
  - 当前累计改动尚未发版；按 [release-process.md](release-process.md) 整理 `CHANGELOG [Unreleased]`、用 `scripts/dev/release.py X.Y.Z` 同步版本/日期、跑门禁、打 tag 并推送触发 npm/GitHub Release。
  - 验收：`validate`/`test`/`publish`/`github-release` 全绿；npm 可见新版本。
- [ ] **发版后复跑检查**
  - `python3 scripts/dev/check_skill_orchestration.py --ci`
  - `python3 scripts/dev/eval_skill_triggers.py --check-dataset`
  - `python3 scripts/dev/gen_scheduling_docs.py --check`
  - `python3 scripts/dev/sync_ci_precommit.py --check`
  - `python3 -m pytest tests/ -q -m "not network"`（或 CI 三版本矩阵）

## 变更记录

| 日期 | 事项 |
| --- | --- |
| 2026-12-20 | 建立本待办文档；记录 P0/P1/P2 阻塞与运行前核对项；完成体检 P1/P2 代码修复与回归测试；本机 Claude Code/DSH/Codex 实跑触发评估与客户端冒烟 |
