---
name: backtest
description: 策略回测。用于实际执行回测：验证选股策略历史表现、对比基准、分析收益回撤、优化权重或滚动样本外验证。仅问命令或参数用法用 stock-help；问回测概念或指标含义用 learn；日常选股筛选用 screener。
version: 1.40.1
allowed-tools: Bash(python3 scripts/backtest.py *) Read(./workflow.md) Read(./skills/_shared/references/*.md) Read(./experts/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/backtest.py *)
---

# 策略回测

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

运行 `scripts/backtest.py` 进行多因子选股策略的历史回测。

## Usage

```text
/backtest                                    # 默认均衡精选策略，60 天回测
/backtest --strategy balanced                # 均衡精选
/backtest --strategy quality_value           # 质量价值
/backtest --strategy growth_momentum         # 成长动量
/backtest --strategy defensive               # 防守低波
/backtest --strategy turning_point           # 拐点修复
/backtest --strategy ma_volume_momentum      # 量价动量
/backtest --all                              # 比较所有策略
/backtest --benchmark sh000300               # 对比沪深300基准
/backtest --benchmark sh000300,sh000016      # 多基准对比（沪深300 + 上证50）
/backtest --all --benchmark sh000300         # 所有策略对比基准
/backtest --days 120                         # 回测 120 天
/backtest --top 10                           # 每轮选 10 只
/backtest --codes 600519,000858,300750       # 指定股票池
/backtest --optimize                         # 优化权重（目标最大化夏普比率）
/backtest --universe-history .local-research/universe.json --walk-forward --train-weights
/backtest --walk-forward --train-weights --train-days 120 --test-days 30 --n-windows 5
/backtest --walk-forward                     # Walk-forward 滚动窗口 OOS 验证
/backtest --walk-forward --oos-end-date 2026-11-27  # 历史截止（= --eval-end-date 同义别名）：日期轴与评估窗口只取到该日，不要求当日有收盘 bar
/backtest --all --scenarios                  # 各策略近 1/3/6 月的多窗口对比
/backtest --capital 100000 --commission 0.00025  # 成本参数（v1.25+：本金/佣金/印花税/滑点/最低佣金）
```

## 数据完整性字段（P0-4b）

`--json` 模式从标准输出解析 JSON，进度和警告查看标准错误。核对退出码、`error`、`data_quality` 和 `data_warnings`。有效结果按模式区分：单策略检查 `total_return_pct`；滚动验证要求有效窗口及 `oos_total_return_pct`；权重优化要求非空 `all_results` 和有效的 `best_sharpe`（`-999` 是失败标记）。`conclusions_allowed=false` 时只报告事实和缺口，不给仓位或交易判断。

`--optimize` 的 `all_results` 保留各扰动档，`trial_count` 按未舍入权重去重。跨窗口核对 `cross_window_validation` 各项的 `available`。基准或验证窗口不可用时查看 `errors`，`robust=null` 表示无法判断，禁止把缺失项填成零收益。60、120、240 日窗口可能重叠，不能当作三个独立样本外试验。

`--all --json` 成功时返回按策略名索引的对象和 `disclaimer`，不把免责声明当作策略。若无有效策略，程序以状态码 1 退出，检查 `error_code` 和 `strategies`。逐项核对失败、指标、降级和验证状态，失败项不当作零收益。

> 免责：AI 辅助生成，仅供参考，不构成投资建议。

## Instructions

用户有成分增删记录或历史快照时，使用 `--universe-history <JSON文件>`，按调仓日已知且已生效的成员筛选。不要同时传 `--codes`、`--all`、`--optimize`、`--scenarios`、`--validate` 或 `--no-validate`。历史池滚动验证用 `--train-days`、`--test-days`、`--n-windows` 设窗，不接受 `--benchmark`、`--days` 或 `--rounds`。核对沪深 300 日期轴、未覆盖区间、成员行情缺失、持有期缺口与期末未平仓。用户未提供历史名单时，说明静态股票池存在幸存者偏差，不自行补造历史成分。

用户要求滚动选参、训练后冻结验证时，使用 `--walk-forward --train-weights`。仅要求固定策略滚动验证时不加选参开关。先报告 `weight_selection.status`、成本、候选数量与有效窗口，再按窗核对 `train_end_date < test_start_date`、`selected_weights`、`trial_errors` 和 `oos_total_return_pct`。训练期最大化扣费后复合收益，权重仅对随后测试窗冻结。缺窗口或无可见财报时披露限制，不自动授予策略验证状态。

明确要求回测、验证历史表现或对比策略时，按用户给定的股票池、策略、区间、基准和成本运行 `scripts/backtest.py`。例如“回测均衡策略近 60 天，对比沪深 300”对应 `python3 scripts/backtest.py --strategy balanced --days 60 --benchmark sh000300`。缺省值在报告中说明。只问原理、参数或解读已有结果时直接解释，不启动新回测。

用中文说明实际区间、样本、成本、基准和关键指标。区分样本内、滚动样本外与策略验证状态，说明主要回撤和失效场景。只有用户需要时才比较全部策略、优化权重或运行额外场景。若同时要求多种独立模式，按 CLI 分支分别运行，不把未执行的模式写成已验证。

## Workflow Coordination

- 上游来自 `screener` 时，先核实股票池、筛选时点与持有期。按 `ranking_disclosure` 解释历史可见数据、事件因子和实时筛选的差异。
- 上游来自 `market`：选择"适用市场"匹配的策略进行回测。
- 下游到 `stock`：对回测表现最好的策略 Top 1-3 候选做五层验证。
- 下游到 `portfolio`：应用户要求分析组合影响，回测本身不改变持仓。

对比、优化权重和情景分析只展示实际执行的结果。

## 执行命令

```bash
python3 scripts/backtest.py [参数]
```

## Output Format

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。交接到下游时按 [handoff 契约](../_shared/contracts/handoff.schema.json) 写入 `validation`（状态、夏普、最大回撤、样本内外）；未执行或无效的验证写 `not_run` 或 `failed`，不得写成已验证。

**单策略模式**按问题选取下列实际返回的指标。展示 CLI 原文时保持字段和顺序：

- **总收益 / 平均收益 / 最大收益 / 最小收益**
- **胜率**：正收益轮次占比
- **夏普比率**：风险调整后收益
- **索提诺比率**按日均超额收益除以下行偏差后乘 √252。目标为年化无风险利率除以 252，达标日的下行缺口为零，分母包含全部评估日。
- **信息比率**（`--benchmark` 模式）：超额收益/跟踪误差；多基准在单策略模式下按 `信息比率({基准}): {值}` 每基准独立一行；样本不足输出 `N/A` 而非 0
- **最大回撤**、**卡玛比率**、**盈亏比**、**年化换手率**、**分位置胜率**（早期/中期/后期）
- 报告尾行：`📅 报告生成: ... | 🔌 数据源: ...`，数据降级时附 `⚠️ 存在数据降级`

固定止盈与止损先判断可成交的开盘价。盘中同时触及两条线且日线无法确认先后时，按先止损处理。缺失最低价不会单独触发止损。

**`--all` 模式**表头为 `策略 | 总收益% | 夏普 | 索提诺 | 信息比 | 最大回撤% | 胜率%`（无年化列；基准行在表格下方单独打印，`信息比` 列取第一个基准）：

```
📊 6 策略 60 日回测对比

策略                  总收益%    夏普  索提诺   信息比 最大回撤%   胜率%
--------------------------------------------------------------------------------
balanced              +12.50   1.80    2.10    0.42    -8.20   58.3
quality_value         +15.20   2.10    2.60    0.55    -7.50   61.9
...
--------------------------------------------------------------------------------
基准 sh000300         +10.00      -       -       -       -      -
```

> 注意：年化收益率在引擎内部计算（用于卡玛）但不打印；按模板渲染时**不得虚构「年化」列**。`--walk-forward` 核实有效窗口与错误。`--scenarios` 仅在 `--all` 分支比较多个时间窗口，不能将其直接标为牛、震、熊。

## 策略说明

6 策略定义详见 [`../_shared/references/strategies.md`](../_shared/references/strategies.md)。
回测场景下侧重看 `适用市场` 列选择对应策略。

## Guardrails

**⚠️ 核心限制：**
- 使用历史 K 线。质量因子按交易日筛选多期财报，优先按法定披露截止日判断可见性，并非逐笔核验实际公告日。报告期缺失或无法解析时仍存在前瞻偏差风险。
- 回测收益不代表未来表现，仅供参考。
- 默认使用股票池中的股票，可通过 `--codes` 指定。
- `--optimize` 可能过拟合历史数据，建议 cross-validate 后再用于实盘。
- 数据源失败时报告缺口，不臆造历史价格。`conclusions_allowed=false` 时仅列事实和待核项。
- 收益与回撤按含费用的每日净值解释。提前退出按现金计，延迟成交可能推迟组合调仓。注明期末未平仓估值、交易假设及基准口径，失败结果不能当作零收益。
- `cross_pool_verified` 表示股票池成员和表现通过跨池检查。两池重合度按实际名单交并比计算，达到 80% 即不通过。多股票脚本始终保留 `in_sample`，没有独立时间样本外证据。滚动验证单列有效窗口与失效情景，详见[策略验证](../../docs/strategy-validation.md)。
- 单一区间只说明该样本表现。判断跨市场稳健性需要不同市场环境的可核实样本和样本外结果。

## 辅助专家引用

`turning_point` 策略对应 [experts/momentum_trader.md](../../experts/momentum_trader.md)（v2.2.0 利弗莫尔 + 海龟法则）——回测入场/止损/止盈规则应与该人设对齐；策略 × 专家完整映射见 [experts/backtest_mapping.md](../../experts/backtest_mapping.md)。
