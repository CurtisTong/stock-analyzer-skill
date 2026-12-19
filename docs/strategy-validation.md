# 策略验证方法论

回测回答给定区间和交易假设下发生了什么。要判断表现能否外推，还需要检查数据在当时是否可见、交易是否可成交、股票池是否高度重合，以及评估区间是否参与过调参。

## 如何读验证结果

| 字段 | 能支持的结论 | 限制 |
| --- | --- | --- |
| `validation_status=in_sample` | 目前没有足够证据授予时间样本外认证 | 包括未运行、未达标及只有跨池检验的策略 |
| `cross_pool_verified=true` | 已记录的股票池达到指标门槛，且实际成分通过重合度检查 | 不能据此判断不同时间区间的稳定性 |
| `time_oos_verified=true` | 结构化 `time_oos` 证据通过门禁：`--train-weights` 训练选参+冻结测试、至少 3 个互不重叠有效窗口、实际入池 ≥30 只、由逐窗收益复算的累计收益 >0 / 胜率 ≥50% / 夏普 >0、证据未过期（90 天） | 不能单独证明未来收益；股票池静态幸存者偏差与未标注的财报修订仍需披露 |
| `time_oos_verified=false` | 没有可复核的时间样本外证据，或证据未通过/已过期 | 运行 `--walk-forward` 本身不会改写状态；须用 `scripts/dev/oos_time_refresh.py` 落盘结构化证据 |
| `oos_verified` | 读取侧由结构化 `time_oos` 证据复算通过后授予 | 手写顶层字段、跨池通过或失败回测都不会授予；旧文件中的标记会被重算 |
| `unknown` | 未注册策略 | 需先核对策略名称和实现 |

从 `strategies.get_validation(name)` 读取最新判定。筛选和回测报告关注 `_validation_status`、`_validation_note` 及数据完整性。未记录的新策略按注册表默认值展示。禁止把样本内胜率用于宣传或推算未来上涨概率。

## 选股、交易与净值

1. **排名**。回测按交易日对可用候选做截面归一化。历史财务披露口径、可交易集合、缺失因子和实时事件数据会影响排名。说明引擎返回的 `ranking_disclosure`，不要承诺逐只复现实时筛选。
2. **成交**。日线只能近似盘中成交。核实佣金、最低佣金、卖出印花税和滑点。提前退出的资金持有现金，延迟卖出可能推迟整个组合调仓。期末未平仓的估值需要单列。
3. **对账**。每日净值变动连乘应与各期净收益连乘一致，允许展示舍入误差。按同一净值路径计算回撤与风险调整指标。基准需注明是同期指数收益还是在指数上执行的交易策略。
4. **失败**。无行情、无有效回测期或引擎报错时报告原因。失败结果不能作为零收益参与排名、计算超额收益或覆盖有效记录。

## 跨股票池核验

[`evaluate_oos`](../scripts/strategies/oos_validation.py) 保留原函数名，仅判断单池门槛。至少 30 只有效股票、胜率在 50% 至 100% 之间且累计收益为正，才返回 `threshold_met`。其中股票数量是入池规模，胜率的分母是有效回测期数，两者不能混用。

[`evaluate_multi_pool`](../scripts/strategies/oos_validation.py) 要求至少两个池，所有池都达到门槛。每个池必须提供 `effective_universe_codes`，规范化去重后的数量必须与 `n_stocks` 一致。落盘证据需核对各池指纹与名单，并按各自的 `validated_at` 检查时效，默认有效期为 90 天。哈希只供审计，不能计算集合相似度。

对任意两池计算 `Jaccard = 交集数量 / 并集数量`，达到 0.8 即拒绝通过。两个 30 只的池只换一只，重合度为 29/31，约 93.55%。通过该门槛仍可能存在共同的行业、风格、日期和幸存者偏差。

## 按历史成分回测

用 `--universe-history .local-research/universe.json` 指定[完整快照](../tests/fixtures/universe_snapshots.json)或[增删记录](../tests/fixtures/universe_changes.json)。快照每次替换整份名单，空数组表示当日明确没有成员。增删记录从空名单开始，需包含期初成员的入池记录。两种格式都要求 `effective_date` 和 `known_date`，日期取两者较晚值才可使用。若公告在当日决策之后才发布，`known_date` 应填下一个可交易日。

例如，3 月 4 日生效、3 月 6 日才可知的新增成员，最早在 3 月 6 日的调仓中入选。回测用沪深 300 日线确定交易日，首条可用记录之前保持空仓。退池只影响后续选股，原有持仓按成交规则退出。持仓缺价时沿用上次估值，期末未成交的估值仍有清算风险。

基础回测核对 `survivorship_bias_disclosure.universe_history`。滚动回测逐窗核对 `train_universe_history` 和 `test_universe_history`，重点查看未覆盖日期、调仓时的缺价、持有期缺口与期末未平仓。开启 `--train-weights` 后，训练与测试各自按当时可知名单运行。历史成分模式不套用当前 ST 名单，不沿用其他股票池的认证。成分漏报、历史涨跌停规则、行情缺失及退市清算仍可能造成偏差。

## 时间样本外检查

用 `/backtest --walk-forward` 检查滚动窗口。先固定策略、参数搜索范围、可见数据、成本、基准和评估区间，再比较各窗口的样本内与样本外表现。核对有效窗口、缺失窗口、训练与测试边界及是否重复利用测试结果调参。调参后应保留新的独立区间。多个历史窗口或两个股票池本身都不能证明时间隔离。

### 训练窗选权重与冻结测试

`--walk-forward` 默认沿用固定策略。显式加 `--train-weights` 时，每窗单独预热 60 根日线，训练期和测试期均包含各自的首末日，训练最后一日早于测试第一日。测试窗口之间不得重叠。训练窗口可以滚动使用之前已经发生的数据。

1. 以质量、估值、动量、流动性、波动和分红的正权重归一化为基准。每次只给其中一个因子增加 0.05，再重新归一化，连同基准最多 7 组。候选共享本次取数结果和缺口。
2. 仅按训练窗扣费后复合收益选优。同分时优先保留先出现的候选，基准最先。若基准失败或有效候选少于两组，跳过该窗。胜出权重随后固定，在测试期运行一次。测试失败不会重新选参。
3. 核对试验的真实起止日、有效候选和权重。财报最早于法定截止日和已知披露日中较晚者的次日可见。缺少可见财报的证券分别列在 `train_missing_finance_codes`、`test_missing_finance_codes`。日线口径不一致时中止该次试验。
4. 训练模式不使用实时 ST 名单、市场权重叠加、情绪、事件和筹码快照。涨跌幅按板块估计，历史股票池、实际停牌和后续财务修订仍可能影响外推。测试结果不写入验证历史，不自动授予 `oos_verified`。

### 时间样本外证据落盘（`scripts/dev/oos_time_refresh.py`）

手工跑 `--walk-forward --train-weights` 只打印结果，不会自动修改策略注册状态。需要把一次可复核的时间样本外验证固化为证据时，使用：

```bash
# 先看计划与命令（不触网/不写文件）
python3 scripts/dev/oos_time_refresh.py --dry-run -j
# 对 large 池逐个策略跑 train 120 / test 60 × 3 个不重叠窗口
python3 scripts/dev/oos_time_refresh.py --strategies balanced,quality_value,growth_momentum,defensive,turning_point,ma_volume_momentum \
  --pool-type large --train-days 120 --test-days 60 --n-windows 3 --top 5
```

脚本调用 `scripts/backtest.py --walk-forward --train-weights -j`，把结果转成 `data/strategy_oos_validation.json` 中该策略的 `time_oos` 证据（逐窗测试日期、冻结权重、`oos_returns`、实际入池名单与指纹、汇总指标），再由读取侧 `evaluate_time_oos` 复算：

- 要求 `--train-weights` 训练选参 + 冻结测试且 `weight_selection.status=complete`；
- 至少 3 个有效窗口，测试段按日期严格递进且互不重叠，逐窗有有效收益；
- 实际入池（所有窗口最小值）≥30 只，去重名单/数量与指纹一致；
- 逐窗收益复算的累计收益、胜率、夏普与汇总字段一致（容差 0.05/0.15/0.05）；
- 门槛：累计收益 >0、胜率 ≥50%、夏普 >0；证据有效期 90 天。

通过时才写入 `oos_verified` / `time_oos_verified=true`；未通过仍记录证据但保持 `in_sample` 并在 `validation_note` 说明原因。写入 `pools` 跨池结果时保留已有 `time_oos` 证据并重新复核。静态股票池与未标注修订带来的偏差仍须披露，不能仅凭认证省略。

### 时间样本外试点（2026-12-14）

用 large 池 54 只、train 120 日 / test 60 日、2 个滚动窗口、top 5、持有 5 日、固定策略权重（窗口内不调参）跑 `--walk-forward`。以下只是两个窗口的试点，不足以升级任何策略状态。

| 策略 | OOS 累计/胜率 | OOS 夏普/回撤 | IS 累计/夏普 | 有效窗口 |
| --- | --- | --- | --- | --- |
| balanced | −0.18% / 45.8% | −0.04 / 16.60% | +14.34% / 1.08 | 2/2 |
| quality_value | −17.65% / 37.5% | −1.97 / 29.33% | −15.63% / −1.81 | 2/2 |
| growth_momentum | −9.19% / 41.7% | −0.90 / 19.28% | +46.32% / 2.87 | 2/2 |
| defensive | −9.71% / 37.5% | −1.17 / 21.68% | −15.30% / −1.86 | 2/2 |
| ma_volume_momentum | −5.13% / 37.5% | −0.48 / 16.36% | +19.78% / 1.23 | 2/2 |
| turning_point | +12.28% / 70.0% | 2.48 / 3.49% | +1.00% / 0.23 | 1/2 |

- balanced、growth_momentum、ma_volume_momentum 在 IS 为正、OOS 为负，呈现明显的样本内/外落差；这比单看 IS 更有信息量。
- quality_value、defensive 在两个窗口的 IS/OOS 均为负，该区间没有表现出正向能力。
- turning_point 只有 1 个窗口可算，OOS 正收益来自 10 个观察期；窗口 1 因过滤拒绝全部候选失败，样本不足，不能视为通过。
- 滚动窗口数、起止时点与参数都会改变结论；要得到可引用结论，需要固定流程后跑更多不重叠窗口，并保留未参与调参的留出区间。当前所有策略仍保持 `in_sample`。

## 运行与复核

只读查看注册状态，不请求行情，也不修改验证文件。

```bash
PYTHONPATH=scripts python3 - <<'PY'
from strategies.registry import STRATEGIES, get_validation
for name in STRATEGIES:
    record = get_validation(name)
    print(name, record['validation_status'], record['validation_note'])
PY
```

日常比较可以省略 `--update-validation`。只有明确需要保存基线时，才运行以下写入命令。它们需要行情，按 `pool_type` 更新受 Git 跟踪的 `data/strategy_oos_validation.json`。

```bash
python3 scripts/multi_stock_backtest.py --update-validation --pool-type default
python3 scripts/multi_stock_backtest.py --update-validation --pool-type large
git diff -- data/strategy_oos_validation.json
```

同一轮比较应使用相同区间、持有期、成本和参数，避免把不同版本的结果拼成一次检验。策略、因子、费用、样本构造或成交逻辑变化后，应重新建立可比基线。季度复盘可检查绩效漂移，保留历史口径供追溯。读取旧文件时只在内存中重算验证状态，不重写历史指标。

## 已有证据与局限

2026-12-14 用修复后的引擎实跑双池复验（总窗口 60 日、每期持有 5 日、top 5）。effective 入池：default 224 只、large 54 只；同期沪深300 −15.00%、中证500 −17.50%。

| 策略 | default 累计/胜率 | large 累计/胜率 | 状态 |
| --- | --- | --- | --- |
| balanced | −14.18% / 16.7% | −7.12% / 50.0% | in_sample |
| quality_value | −9.99% / 33.3% | −10.07% / 41.7% | in_sample |
| growth_momentum | −22.77% / 25.0% | −3.54% / 41.7% | in_sample |
| defensive | −6.62% / 33.3% | −6.66% / 41.7% | in_sample |
| ma_volume_momentum | −24.37% / 25.0% | −1.11% / 50.0% | in_sample |
| turning_point | 无有效调仓期 | 无有效调仓期 | 未写入记录 |

五个有结果的策略两池累计收益均为负，未达到胜率 ≥50% 且累计收益 >0 的双池门槛，保持 `in_sample`。large 池两只胜率 50% 的策略累计收益仍为负。`turning_point` 的硬过滤在该窗口内没有形成足够候选，未生成记录，不能解释为中性或零收益。

对 `turning_point` 的漏斗复核（large 池 12 个调仓日、646 个股票日）：超跌（20 日 ≤−10%）65 个，其中量能未萎缩 29 个、基本面达标 16 个，最终资金确认 0 个——16 个候选中 15 个为放量下跌（量价信号 −1），唯一放量上涨的成交量比仅 1.01，未达到 1.2。说明是过滤条件严格，不是取数或字段错误。引擎现会在零调仓时输出 `filter_stats`（评估数、拒绝数、主要原因），不再只报“无有效调仓期”。

上表是单一 60 日窗口的双池复验，不是时间样本外验证；策略、因子或费用变化后须重新建立基线。此前的 2026-10/11 记录使用旧版净值与排名口径，不能与本表拼成同一次检验。

自校准工具 `scripts/strategy_performance.py record` 对小池设置了最低样本量。该检查不能替代交易期数、独立性和时间样本外验证。更多背景见[历史复盘](archive/reviews/backtest-philosophy-review-2026-08-26.md)。

历史回测只用于研究，不构成投资建议或收益承诺。

## 刷新工具与历史窗口

### 一键重跑（脚本化，2026-12-01 第七轮新增；2026-12-02 第九轮补稳定性证据）

手工命令（上节）容易踩三个坑：收盘后立即跑拿到上游修订中的半根 bar、两个池被并行任务抢缓存、写完 JSON 没人校验池级时间戳/指纹是否真刷新。`scripts/dev/oos_refresh.py` 把「门禁 → 预热 → 串行两池 → 写后校验 → 末根抽样 → 复跑一致性 → 快照指纹」做成一条可复核命令（dev 工具，不进 `commands.json`）。

**适用时段**：北京时间**交易日 ≥ 15:00，建议 16:00 后**（等上游收盘 bar 修订稳定；15:00–16:00 之间跑仍可能拿到修订前数据）。**盘中（如 09:33）不可用**：默认门禁直接 exit 2，且盘中 bar 未收线、预热/快照会取到半根数据；**历史窗口不适用**：本脚本只认「最新一日」口径（`--eval-end-date` 等历史截止回放见下节，不得用于刷新 OOS JSON）。盘中只允许 `--dry-run` 预览计划；确需演练时 `--official --dry-run --force` 仅用于预览（不会真实跑池）。

```bash
python3 scripts/dev/oos_refresh.py --official --dry-run -j   # 收盘前预览 official 计划（含预热/复跑/快照）
python3 scripts/dev/oos_refresh.py --official                # 推荐正式刷新（收盘后 16:00+，串行，无并行重网络任务）
python3 scripts/dev/oos_refresh.py -j                        # 手工等价：串行两池 + 写后校验 + 末根抽样 + 快照指纹
python3 scripts/dev/oos_refresh.py --warmup --reproduce      # 只加预热 + 复跑（非严格）
python3 scripts/dev/oos_refresh.py --reproduce --strict-reproduce  # 复跑超容差即失败
python3 scripts/dev/oos_refresh.py --force                   # 应急绕过门禁（摘要标注风险）
```

**`--official` 预设与其覆盖规则（第九轮，第十轮补财务预热）**：`--official` 等价于 `--warmup --warmup-finance --reproduce --strict-reproduce --verify-last-bar 5`，其余参数仍可覆盖（如 `--snapshot-sample 20`、`--reproduce-pool large`）。与显式关闭参数 `--no-warmup` / `--no-warmup-finance` / `--no-reproduce` / `--no-strict-reproduce` 冲突时 argparse 明确报错（不静默覆盖）；`--force` 仅允许与 `--official --dry-run` 同用——正式刷新必须过收盘后门禁。

**门禁与校验语义**：

- 门禁**单源复用** `business.screening_service.after_close_require_date(240)`（与 screener / backtest 引擎同一口径）：只有交易日且 ≥15:00 才放行；`--force` 放行但在摘要标注"可能受盘中半根 bar / 上游 bar 修订影响"。
- 串行执行 `multi_stock_backtest.py --strategies ... --update-validation --pool-type <p> -j`；stdout 必须能 `json.loads`，任一池失败（exit code 非 0 / 非纯 JSON / 策略指标缺失）**立即停止**，不继续写第二个池。
- 写后核验包括更新时间、股票池指纹、实际入池名单与策略状态。跨池通过单独记录为 `cross_pool_verified`，不能升级为时间样本外认证。
- 末根抽样 `--verify-last-bar N`（默认 5，0 关闭）：两池各抽 N 只代码，`get_kline(code, 240, 5, require_date=当日)` 校验末根 = 当日；不匹配默认只报告，`--strict` 才 exit 1。取不到池代码时跳过并在摘要说明。
- 复跑一致性 `--reproduce`：对 `--reproduce-pool`（默认 default）再跑一次**不带 `--update-validation`** 的回测（不写 JSON，因而无需备份/恢复），对比每策略收益/胜率；差异超过 `--tolerance-pp`（默认 0.5pp）**只警告**。复跑前后对 JSON 做 SHA256 对比，若被意外改写则判失败。
- 严格复跑 `--strict-reproduce`：在 `--reproduce` 基础上把"超容差"升级为失败（exit 1）；报告 `reproduce.ok` 收紧为"结构成功且（非严格模式或全部在容差内）"，并用 `structural_ok`（结构是否成功）与 `within_tolerance`（数值是否在容差内）区分两种语义——单用 `--reproduce` 时超差 `ok` 仍为 true，只有 `--strict-reproduce` 才 `ok=false`。
- 输出：默认 Markdown 摘要；`-j` 时 stdout 只有纯 JSON；报告始终落盘 `reports/oos_refresh_<timestamp>.json`（`reports/` gitignored）。`--report-dir` / `--timeout-sec` 可按需覆盖。

**稳定性证据（第九轮新增，针对第八轮"同日两次重跑差数 pp"问题）**：

| 能力 | 参数（默认） | 作用 | 报告字段 |
| --- | --- | --- | --- |
| K 线预热 | `--warmup`（关闭；`--official` 开启） | 正式跑池前对所选池**全部代码**（跨池按代码去重）做与回测同参数日 K 取数（`get_kline(code, 240, datalen)`，`datalen = MIN_HISTORY(60) + total_days(60) + 10 = 130`；收盘后门禁通过时传 `require_date=当日` 强制收线），复用项目 `parallel_fetch_dict` 受限并发。目的：让同一批代码在正式回测前处于同一取数时刻/同一收线状态，降低"缓存混有不同取数时刻 bar"导致的跨运行方差。 | `warmup`：`requested/ok/not_ready/failed`、`duration_sec`、`last_day_distribution`、`problems` |
| 财务预热 | `--warmup-finance`（关闭；`--official` 开启） | 与 K 线预热并列、在其后执行：对同一批池代码调用**与引擎完全同参**的 `get_finance(normalize_finance_code(code))`（periods 默认 4，与 `backtest/engine.py::_fetch_finance` 一致，缓存键含 periods），统计 `ok/degraded/failed`。根因（2026-12-02 实测）：`balanced` 因子含估值/质量，财务数据**冷缓存**时部分取数失败→中性化、热缓存时真实值，导致同一池两次回测排序不同（首跑 -5.32%/50.0% vs 复跑 -12.99%/42.9%）；只预热 K 线不足以消除。 | `warmup.finance`：`requested/ok/degraded/failed`、`duration_sec`、`problems`、`phase=after_kline_before_pools` |
| 严格复跑 | `--strict-reproduce`（关闭；`--official` 开启） | 复跑指标差异 > `--tolerance-pp` 即 exit 1；接受条件 = 结构成功（无 error / JSON 未被改写）**且**全部指标在容差内。 | `reproduce.strict/ok/structural_ok/within_tolerance/diffs` |
| 数据快照指纹 | `--snapshot-sample N`（默认 10；0 关闭） | 成功跑完后每池用 `sample_codes` 等距抽样 N 只（跨池按代码去重，顺序确定、无随机种子），取末根 `(code, last_day, close, source, adjust)` 排序后 SHA1 前 16 位。用于跨运行判断"两次回测看到的数据快照是否同一份"。 | 顶层 `snapshot_fingerprint` + `snapshot`（逐样本明细、`complete`、`previous` 对比） |

预热失败/末根分布不一致/快照抽样失败都**不阻断**（仅写入 `warnings` 与报告字段）；`--official` 下若预热仍有 not_ready/failed，说明数据源尚未稳定，应隔时段重跑而不是直接采用数字。快照指纹与 `--report-dir` 中**上一份报告**对比：不同则 warning「数据快照与上次刷新不同，跨运行数值差异需同时段复跑确认」；比较前提是同一 `--snapshot-sample`/同一池配置，否则样本集合变化本身就会让指纹不同。

**与手工命令的关系**：脚本内部就是上节两条手工命令的串行封装 + 校验层，走同一 `multi_stock_backtest.py` 入口、同一 `--update-validation` 写侧，产出的 JSON 结构与手工跑一致。手工命令仍可用于单池补跑/排查，但**正式升级/复盘请走脚本**，否则又会回到"两次复跑靠人肉对账、写后无人校验"的老路。

**失败排查**：

| 现象 | 常见原因 | 处理 |
| --- | --- | --- |
| exit 2 + "盘中/非交易日" | 未到 15:00 或非交易日 | 16:00 后再跑；应急可 `--force`（结果会标注风险） |
| exit 1 + 池失败 | 上游取数失败 / K 线不足 / stdout 非纯 JSON | 看报告 `runs[].error`；先手工跑该池命令复现，必要时清缓存重试 |
| exit 1 + 写后校验违规 | JSON 未刷新 / 指纹为空 / 旧池时间戳 | 确认上一轮写侧是否成功；重跑脚本，**不要手改 JSON 凑状态** |
| exit 1 + `--strict-reproduce` 超差 | 上游 bar 修订 / 缓存口径不一致 / 数据未稳定 | 看报告 `reproduce.diffs`；`--official` 重跑（含预热）或隔日再跑，不要放宽 tolerance 凑通过 |
| 末根抽样不匹配 | 收盘 bar 未就绪 / 停牌票 | 16:00 后重试；停牌/退市票不匹配属正常，勿据此改状态 |
| 复跑超容差 | 上游 bar 修订 / 缓存口径不一致 | 看报告 `diffs`；差异大说明数据未稳定，隔日重跑 |
| 预热有 `not_ready/failed` | 数据源未刷新到收盘 / 单票停牌 | 预热失败不阻断但会 warning；看 `warmup.problems`，隔时段重跑 |
| 快照指纹与上次不同 | 跨运行数据快照不同（新收盘/上游修订/取数时刻不同） | 看 `snapshot.previous`；同一时段复跑确认，别把跨时段差异当策略漂移 |
| 池失败 + `stdout 不是纯 JSON（首行 login success!）` | baostock 包在 login/logout 时 print 到 stdout（某次取数回落到 baostock 触发） | 已在 `fetchers/kline/baostock_kline.py` 把 login/logout 打印重定向到 stderr 并加回归测试；重跑即可 |
| 财务预热 `degraded/failed` 较多 | 财务源限流/降级（eastmoney/akshare），不代表数据正确或新鲜 | 看 `warmup.finance.problems`；预热只降低跨运行漂移概率，不替代复跑断言 |


### walk-forward 历史截止（`--eval-end-date` / `--oos-end-date`）

`/backtest --walk-forward` 默认锚定"最新一日"（日期轴主末根=最近可用交易日，收盘后会要求当日收盘 bar）。回放某个**历史时点**的 walk-forward 结论时，用 `--eval-end-date`（同义别名 `--oos-end-date`，同 dest/同校验）：

```bash
# 截止到 2026-11-27 的 walk-forward（日期轴与评估窗口都不越过该日）
python3 scripts/backtest.py --codes sh600519 --walk-forward -j --n-windows 3 --eval-end-date 2026-11-27
```

语义要点：

| 维度 | 默认（None=最新一日） | 显式 `--eval-end-date` |
| :-- | :-- | :-- |
| 日期轴主末根 | 最近可用交易日（收盘后=当日） | **≤ 截止日**（先截断再投票主末根） |
| 窗口布局 | 从历史起点向后锚定 | 从截止日向前锚定，最后一个 OOS 窗口末端=截止日 |
| `require_date` | 交易日 ≥15:00 时要求当日收盘 bar | **不要求**当日 bar（历史截止，`date_axis.after_close_require_date.enabled=false`） |
| 取数深度 | `MIN_HISTORY + max_total_days + 10` | 追加"截止日→今天"的日历日数，保证截止日前历史足够 |

JSON 观测：`config.eval_end_date`、`date_axis.eval_end_date`、`date_axis.main_end`、`date_axis.after_close_require_date`。非法日期 `exit 2`；未配 `--walk-forward` 时传该参数也 `exit 2`（不静默忽略）。

常见用途：复现旧报告/回归某次审查结论时固定历史截止，避免"最新一日变化导致同一命令结论漂移"；但**不要**用历史截止的结果去更新 `data/strategy_oos_validation.json`（OOS 刷新只认最新一日口径，见上节脚本门禁）。
