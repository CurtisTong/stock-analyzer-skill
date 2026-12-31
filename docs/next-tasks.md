# 后续任务与待办（TODO）

> 更新：2026-12-31｜适用版本：v1.40.1 已发版
> 关联文档：[调度设计](scheduling.md) · [产品架构](product-architecture.md) · [策略验证](strategy-validation.md) · [发布流程](release-process.md)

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

- [x] **跨年 P0 止血与仓库小债清理（2026-12-31 全面审查后落地）**
  - 补齐 `data/a_share_holidays.json` 2027 年上交所/深交所 18 个工作日法定休市日，并补充 `tests/unit/test_data_p2_round2.py` 跨年回归测试。
  - 清零 `lint_silent_excepts.py` 2 处新增告警（`scripts/dev/scheduled_job.py`、`experts/veto_evaluator.py`）；修正 `docs/product-architecture.md` 错漏与过期版本表述；移除根目录 11 个无引用 `hkex_*.json` 临时文件。

## 2027 Q1 演进路线图（2026-12-31 项目审查确认）

> 核心判断：工程与门禁基座已高度成熟（5,856 项测试），下一阶段主线转向**吸收 `plan/` 实战痛点完成日常闭环回流（方向 A）**，配套推进**因子/策略实证破冰（方向 B 关键项）**与**边界/接口渐进治理（方向 C/D）**。

### Phase 1（优先主线）：实战闭环回流与仓库边界解耦（方向 A）

- [x] **A1. 盘中实时报价新鲜度门禁与直连模式（2026-12-31 完成）**
  - `common/parsers.py` 与 `data/types.py` 透传腾讯/新浪原始行情时间戳 `quote_time` 与量比 `volume_ratio`；`data/config.py` 新增早盘集合竞价窗口 `is_call_auction_hours()`（09:15–09:30 使用短 TTL）；`data/__init__.py` 新增同日跨时段缓存穿透（盘前→竞价→开盘→收盘）与 `max_age_sec` 校验；`scripts/quote.py` 新增 `--fresh` 与 `--max-age-sec`。
  - 验收：`tests/unit/test_quote_freshness.py` 覆盖时钟冻结、竞价/开盘/收盘穿透与 CLI 参数。
- [x] **A2. 板块多周期主题强度（启动 / 主升 / 退潮）回流 `/sector`（2026-12-31 完成）**
  - 新增 `scripts/business/theme_strength.py`（1/5/10/20 日涨幅、相对沪深 300 超额与 5 类生命周期阶段判定，同花顺失败自动降级行业代理 ETF 多源日 K），接入 `scripts/sector_summary.py --multi-horizon` 与 `skills/sector/SKILL.md`。
  - 验收：`tests/unit/test_theme_strength.py` 覆盖全部阶段、降级与 CLI JSON 信封。
- [x] **A3. 日常作战闭环通用化 + `plan/` 个人数据解耦工具（2026-12-31 代码侧完成）**
  - 新增 `scripts/portfolio/plan_tools.py` 与 `scripts/portfolio_plan.py`（`report` 绩效报告复用 2027 交易日历、`audit` 6 维账户-文档一致性审计、`migrate --dry-run` SHA256 安全迁移预览/复制，不删源目录）；`tests/unit/test_portfolio_plan_tools.py` 覆盖全部场景。
  - 注：按「保留用户已有改动」原则，未改动工作区现有 `plan/` 个人实战记录；待用户确认后可随时运行 `python3 scripts/portfolio_plan.py migrate --source plan --target .local-research/plan` 完成目录迁出。

### Phase 2（配套破冰）：因子与策略实证有效性（方向 B 关键项）

- [x] **B1. 根因修复定时 `factor_ic` 截面常数化（2026-12-31 完成）**
  - 定位并修复三层根因：`chip_score_static_optional` 缺历史户数时返回 `None` 而非伪中性 50；`strategies/factor/ic.py` 剔除全截面常数日不再稀释有效分化日 IC，新增 `valid_days` 与 `filter_informative_ic`（持久化 `factor_ic.json` 前剔除全常数退化因子）；`factor_ic.py` 改用跨代码等距抽样并输出部分常数日告警。
  - 验收：`tests/unit/test_factor_ic_constancy_fix.py` 验证常数日不稀释与持久化过滤。
- [x] **B2. RSI 自动提交降噪与 `turning_point` 漏斗诊断（2026-12-31 代码侧完成）**
  - `.github/workflows/rsi-refresh.yml` 从工作日每日降频为每周五收盘后一次（`30 10 * * 5` + `workflow_dispatch`）；`strategies/filters/turning_point.py` 参数化四层阈值并新增 `diagnose_turning_point_funnel` 漏斗诊断工具。
  - 待真实联网收盘后复跑 `scripts/dev/oos_time_refresh.py` 检验主策略 `time_oos_verified` 门槛。
- [x] **B3. 专家校准概率倒挂 Bug 修复与体检（2026-12-31 完成）**
  - 修复 `experts/calibration.py::_direction_probabilities` 在低信心时（如 `confidence=0.7/5.1`）将「强烈看空」错误映射为 `down=0.01 / up=0.495 / flat=0.495` 的概率倒挂缺陷，改为保序映射到 `[1/3, 0.99]`，保证主方向概率恒 ≥ 反方向且三类之和精确为 1.0；`tests/unit/test_b2_b3_strategy_and_calibration.py` 回归覆盖。

### Phase 3（渐进治理）：架构瘦身与 Agent 接入升级（方向 C / D）

- [x] **C1. 生产调度命名空间分层 `scripts/scheduler/`（2026-12-31 完成）**
  - 建立 `scripts/scheduler/` 承载 `webhook.py`、`scheduled_job.py`、`position_slot.py` 主实现；原 `scripts/dev/` 同名入口保留同模块对象别名 shim（`sys.modules[__name__] = _impl`），100% 兼容既有 DSH 任务与测试；同步纳入 CI / pre-commit mypy 双向白名单。
- [x] **C2. 超千行巨石拆解与 `mypy` 严格度推进（2026-12-31 完成第一批）**
  - 将 `scripts/data/__init__.py`（1,435 → ~1,040 行）的记录转换与归一化抽离至 `scripts/data/converters.py`；将 `scripts/dev/oos_refresh.py`（2,808 → ~2,320 行）的摘要构造与 Markdown 渲染抽离至 `scripts/dev/_oos_refresh_render.py`；`mypy.ini` 对 `scheduler.*`、`business.theme_strength`、`portfolio.plan_tools` 开启更严格检查，全仓 CI mypy 0 错误。
- [x] **D1. 扩展只读 MCP 工具集（6 → 10 个工具，2026-12-31 完成）**
  - `scripts/business/readonly_api.py` 新增 `get_portfolio_health`、`get_market_anchor`、`get_sector_strength`、`get_plan_performance`，并为 `get_quote` 透传 `max_age_sec`；`tests/unit/test_mcp_extended_tools.py` 与 `tests/integration/test_mcp_server_cli.py` 离线全覆盖。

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
| 2026-12-31 | 完成项目全面审查与 2027 Q1 演进全批落地：P0 止血包（2027 休市日历 + 静默异常清零 + 架构文档同步 + 清理 hkex 临时文件）+ A1（报价新鲜度/竞价 TTL/`--fresh`）+ A2（多周期主题强度回流 `/sector`）+ A3（通用计划绩效/审计/迁移 CLI）+ B1（因子 IC 常数日稀释与 chip 伪 50 根因修复）+ B2/B3（RSI 降频至每周五、`turning_point` 漏斗诊断、修复专家校准低信心概率倒挂）+ C1/C2（`scripts/scheduler/` 分层、拆分 `data/converters.py` 与 `_oos_refresh_render.py`）+ D1（只读 MCP 扩展至 10 工具） |
| 2026-12-28 | 完成 webhook 渠道兼容代码侧（长消息分段/关键词/errcode 校验/脱敏/CLI 自检 + 单测），真实 webhook 实测待凭据；基线同步到 v1.40.1 |
| 2026-12-21 | 发布 v1.40.0（调度 DSH 驱动与快照回补 + 项目图标）：修复时间耦合测试后经 `workflow_dispatch` 完成 npm/GitHub Release；发版后复跑检查全绿 |
| 2026-12-21 | 配置 DSH 自动化任务驱动 `scheduled_task.py --tick`（12 个槽位任务，实测投递成功并清理测试任务） |
| 2026-12-21 | 按用户确认同步待办：策略槽位时间/参数由用户配置（默认 balanced + 16:30/17:00/17:30）；消息渠道先记待办；核验本机 DSH runner 4 个 plan 值守任务；移除 GitHub nightly 评估工作流（评估仅本机） |
| 2026-12-21 | 推进后续任务：runner 单任务硬超时、screener `--from-close-snapshot` 口径接入、历史日指数/板块 ETF 回补与 premarket/close_snapshot 次日兜底、待办状态同步 |
| 2026-12-20 | 建立本待办文档；记录 P0/P1/P2 阻塞与运行前核对项；完成体检 P1/P2 代码修复与回归测试；本机 Claude Code/DSH/Codex 实跑触发评估与客户端冒烟 |
