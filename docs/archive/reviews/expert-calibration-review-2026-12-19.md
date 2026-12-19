# 专家校准模块审查与 CR 闭环（2026-12-19）

> 范围：`experts/calibration.py`、`experts/adaptive.py`、`experts/decide.py`、`experts/vote_engine.py`、`experts/formatter.py`、`scripts/calibration.py`、`scripts/calibration_backfill.py`、`scripts/calibration_sync.py`。
> 外部对照：Good Judgment（Superforecasting）、Oaktree（Howard Marks 投资哲学）、Berkshire 股东手册/1984 致股东信、段永平 2025 浙大交流会、集思录社区复盘、Farnam Street 决策日志。
> 回归测试：`tests/unit/test_calibration_review_2026_12_19.py`（16 例）及原有校准测试集。

## 一、审查结论

工程可靠性（整事务文件锁、原子写入、损坏备份、按 horizon 分桶、合成数据隔离、弃权第四态、read-only adaptive）保留；
统计与投资理念口径按 CR 项逐条修复：

- 校准从“方向命中率 + 启发式因子”升级为：分窗口阈值、基准超额收益、系统级 Brier/LogLoss/可靠性/基线记分、Wilson 区间、经验贝叶斯收缩因子、scorecard 门禁与同步合并。
- 仍保留的口径边界：方向仍是离散标签而非完整概率分布；`confidence → 三分类概率`是透明初始映射，需持续用 scorecard 检验；历史样本不足时不宣称专家有效性。

## 二、CR 逐项闭环

| 编号 | CR 问题 | 处理 |
| --- | --- | --- |
| P0-1 | 固定 5% 阈值/绝对收益导致跨周期不可比 | `scoring.yaml` 增加 `calibration_thresholds_pct`（短线 3% / 中期 5% / 长线 8%）；`verify_predictions` 按窗口取阈值；支持 `benchmark_code`（默认 sh000300）超额收益判方向并回退留痕；`window_thresholds/window_scored_returns/window_benchmark_returns` 记录口径，不改变 `window_results` 历史结构 |
| P0-2 | n≥10 无区间、专家票相关 | 新增 `wilson_interval`；`adaptive` 输出 `hit_rate_ci_low_pct/high_pct`、`independent_predictions`、`prediction_days`；表格/报告带 Wilson 95% 区间与样本门槛 |
| P0-3 | 未校准概率/系统置信度 | `record_prediction` 落库 `confidence/probabilities/schema_version`；`run_debate` 自动传入综合信心；新增 `compute_system_scorecard`（Brier、LogLoss、可靠性分桶、恒多/恒空/恒横盘/多数类基线）与 `calibration.py scorecard` |
| P0-4 | 因子公式非对称、CV 惩罚专业化、重复扣分 | 删除跨专家 CV 惩罚，改 `(correct+0.5×prior)/(events+prior)` 对称收缩（prior 默认 20）；分组校准正负对称且总调整封顶 ±10 分；保留旧 `_calibration_factor_from_rates` 仅作兼容对照 |
| P0-5 | `calibration_sync --auto` 覆写丢记录 | 改为按预测 ID 合并：窗口/专家结果并集、结算状态合并、冲突抛 `SyncConflictError` 拒绝自动写入；同步后重算专家计数并保留旧格式差额；`--push` 标注仅用私人 Gist |
| P1-1 | 验证窗口/投资期限与理念错配 | `decide.md` 明确决策期限与能力评价期限分离、scorecard 门禁；价值类专家样本不足保持观察期 |
| P1-2 | 选择/弃权/覆盖偏差、同日无痕覆盖 | 记录 `abstained_experts`、`revision`、`superseded`（保留近 10 版）；新增 `get_recording_coverage` 暴露预测数/已验证数/弃权率/修订次数 |
| P1-3 | 教训模板化、单次结果驱动 | 教训增加 `cause_tags`、`horizon_bucket`、`recurrence`（同类错误复发次数），保留原文案兼容 |
| P1-4 | 赔率符号瑕疵、缺风险指标、报告口径不一致 | 仅方向性收益为负时计入 slugging 输侧；累计 `direction_return_sum/n` 与 `max_adverse_return`；报告与卡片统一最小样本门槛并展示区间 |
| P1-5 | 取价复权、待验证日期展示、回溯导入上下文、合成隔离 | `get_kline_return` 优先 `adjust="qfq"` 并对不复权降级告警；待验证按专家列出最早到期；backfill 导入保留 `market_state/horizon/confidence/probabilities/abstained_experts` 且 status 标记样本不足；`get_expert_profile` 排除合成预测/窗口并附 Wilson 区间 |
| P1-6 | 校准器本身未验证 | config `calibration.weights_enabled: auto`；`calibration_weights_allowed()` 仅在 scorecard 样本达标且 Brier Skill Score > 0 时允许校准因子影响默认 `aggregate_votes`（显式 true/false 可覆盖） |
| P2 | 文档漂移、legacy 双计、版本与输入校验、可观测性、隐私 | 修正 `--no-price` 文档；legacy 迁移对同 active 取贡献最大的子专家并合并 lessons；记录 `rubric_version/model_version/schema_version`；校验方向与有限评分数值；`factor -j` 增加样本区间/覆盖/scorecard；push 隐私提示；`commands.json` 与 `script-catalog.md` 刷新 |

## 三、验证

```bash
.venv/bin/pytest -q tests/unit/test_calibration_review_2026_12_19.py \
  tests/unit/test_adaptive_calibration.py tests/unit/test_calibration_factor.py \
  tests/unit/test_calibration_horizon.py tests/unit/test_calibration_history.py \
  tests/unit/test_calibration_lessons.py tests/unit/test_calibration_lessons_injection.py \
  tests/unit/test_calibration_card_samples.py tests/unit/test_expert_profile.py \
  tests/unit/test_experts_v1_26_p1_invariants.py tests/unit/test_experts_v1_26_invariants.py \
  tests/unit/test_experts_review_fixes.py tests/unit/test_calibration_ensure_active.py \
  tests/unit/test_vote_engine.py tests/unit/test_fix_cli_contract_p1_20_calibration.py \
  tests/unit/test_fix_cli_contract_review_p1.py tests/integration/test_decision_review_cli.py
python3 scripts/dev/gen_script_catalog.py --check
python3 scripts/dev/gen_script_catalog.py --check-json
```

## 四、尚需真实数据验证的事项

- 当前 `data/expert_calibration.json` 只有 2 条未结算预测，`scorecard` 状态为 `insufficient`；在积累足够独立预测前，默认 `weights_enabled: auto` 不会让校准因子影响决策。
- 基准超额收益依赖行情源对指数前复权的支持；不可得时回退绝对收益并在 `window_benchmark_returns` 中缺省留痕。
- 后续应基于真实结算样本评估 Brier Skill Score 与自适应权重是否优于等权基线，再决定是否将 `weights_enabled` 固定为 `true`。
