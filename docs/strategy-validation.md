# 策略验证方法论

回测回答给定区间和交易假设下发生了什么。要判断表现能否外推，还需要检查数据在当时是否可见、交易是否可成交、股票池是否高度重合，以及评估区间是否参与过调参。

## 如何读验证结果

| 字段 | 能支持的结论 | 限制 |
| --- | --- | --- |
| `validation_status=in_sample` | 目前没有足够证据授予时间样本外认证 | 包括未运行、未达标及只有跨池检验的策略 |
| `cross_pool_verified=true` | 已记录的股票池达到指标门槛，且实际成分通过重合度检查 | 不能据此判断不同时间区间的稳定性 |
| `time_oos_verified=false` | 多股票脚本没有核验独立的时间留出区间 | 运行 `--walk-forward` 也不会自动修改策略注册状态 |
| `oos_verified` | 保留给经过独立时间样本外验证的状态 | 当前跨池脚本不会授予此状态，旧文件中的标记也要复核 |
| `unknown` | 未注册策略 | 需先核对策略名称和实现 |

从 `strategies.get_validation(name)` 读取最新判定。筛选和回测报告关注 `_validation_status`、`_validation_note` 及数据完整性。未记录的新策略按注册表默认值展示。禁止把样本内胜率用于宣传或推算未来上涨概率。

## 选股、交易与净值

1. **排名**。回测按交易日对可用候选做截面归一化。历史财务披露口径、可交易集合、缺失因子和实时事件数据会影响排名。说明引擎返回的 `ranking_disclosure`，不要承诺逐只复现实时筛选。
2. **成交**。日线只能近似盘中成交。核实佣金、最低佣金、卖出印花税和滑点。提前退出的资金持有现金，延迟卖出可能推迟整个组合调仓。期末未平仓的估值需要单列。
3. **对账**。每日净值变动连乘应与各期净收益连乘一致，允许展示舍入误差。按同一净值路径计算回撤与风险调整指标。基准需注明是同期指数收益还是在指数上执行的交易策略。
4. **失败**。无行情、无有效回测期或引擎报错时报告原因。失败结果不能作为零收益参与排名、计算超额收益或覆盖有效记录。

## 跨股票池核验

[`evaluate_oos`](../scripts/strategies/oos_validation.py) 保留原函数名，仅判断单池门槛。至少 30 只有效股票、胜率在 50% 至 100% 之间且累计收益为正，才返回 `threshold_met`。其中股票数量是入池规模，胜率的分母是有效回测期数，两者不能混用。

[`evaluate_multi_pool`](../scripts/strategies/oos_validation.py) 要求至少两个池，所有池都达到门槛。每个池必须提供 `effective_universe_codes`，规范化去重后的数量必须与 `n_stocks` 一致。有指纹时还需与名单相符。哈希只供审计，不能计算集合相似度。

对任意两池计算 `Jaccard = 交集数量 / 并集数量`，达到 0.8 即拒绝通过。两个 30 只的池只换一只，重合度为 29/31，约 93.55%。通过该门槛仍可能存在共同的行业、风格、日期和幸存者偏差。

## 时间样本外检查

用 `/backtest --walk-forward` 检查滚动窗口。先固定策略、参数搜索范围、可见数据、成本、基准和评估区间，再比较各窗口的样本内与样本外表现。核对有效窗口、缺失窗口、训练与测试边界及是否重复利用测试结果调参。调参后应保留新的独立区间。多个历史窗口或两个股票池本身都不能证明时间隔离。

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
