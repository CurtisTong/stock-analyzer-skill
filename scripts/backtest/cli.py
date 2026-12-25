"""
回测 CLI 入口：策略比较、权重优化、命令行解析。
"""

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import normalize_quote_code, DATA_DIR
from common.cli_base import attach_disclaimer
from strategies import get_strategy, list_strategies, get_validation
from ._run_inputs import incomplete_batches, reuse_inputs
from .metrics import run_backtest, deflated_sharpe_ratio
from .universe_history import HISTORY_NOTE, UniverseHistory

# v1.24.0 过拟合诊断阈值：同因子最优档与基准档的夏普差（尖峰），
# 以及全局最优与试验中位数的夏普差（离群）
SENSITIVITY_SPIKE_THRESHOLD = 0.5
SENSITIVITY_OUTLIER_THRESHOLD = 1.0


def _sensitivity_by_key(results: list, base_keys: list) -> dict:
    """按扰动因子分组的夏普敏感性曲线。

    Returns:
        {factor_key: {"steps": [-0.05, 0, 0.05], "sharpes": [...]}}
        同因子 3 档的夏普曲线——平缓的平台说明结果对该因子不敏感（可信度高），
        尖峰说明最优解依赖恰好这一档参数（过拟合信号）。
    """
    sensitivity = {}
    for key in base_keys:
        rows = sorted((r for r in results if r.get("perturbed_key") == key), key=lambda r: r["step"])
        if rows:
            sensitivity[key] = {
                "steps": [r["step"] for r in rows],
                "sharpes": [r["sharpe"] for r in rows],
            }
    return sensitivity


def _distinct_trial_sharpes(results: list) -> list:
    """按权重向量去重后的试验夏普列表（DSR 的试验次数口径）。

    网格寻优里 step=0 对每个因子都产出与基准相同的权重向量，step=-0.05 对
    权重本就为 0.05 的因子是 no-op——重复行会虚增试验次数 N，抬高期望最大
    夏普（SR0），让 deflated Sharpe 失真。
    """
    seen = set()
    sharpes = []
    for r in results:
        key = tuple(sorted((r.get("weights") or {}).items()))
        if key in seen:
            continue
        seen.add(key)
        sharpes.append(r["sharpe"])
    return sharpes


def _overfit_warnings(results: list, best_score: float, base_score: float) -> list:
    """由网格试验形态产生过拟合警示（无警示返回空列表）。"""
    import statistics

    warnings = []

    # 尖峰检测：最优试验所在因子，其最优档与基准档（step=0）的夏普差
    best_row = max(results, key=lambda r: r["sharpe"], default=None)
    if best_row and best_row.get("step") != 0:
        same_key = [r for r in results if r.get("perturbed_key") == best_row["perturbed_key"]]
        baseline_row = next((r for r in same_key if r.get("step") == 0), None)
        if baseline_row:
            spike = best_row["sharpe"] - baseline_row["sharpe"]
            if spike > SENSITIVITY_SPIKE_THRESHOLD:
                warnings.append(
                    f"因子 {best_row['perturbed_key']} 出现尖峰：最优档夏普 "
                    f"{best_row['sharpe']:.2f} 比基准档 {baseline_row['sharpe']:.2f} 高 {spike:.2f}，"
                    "相邻档位差异大说明最优解依赖该档参数，建议扩大网格复验"
                )

    # 最优解相对基准的提升幅度：单一档位的偶然领先（相对基准无实质增益）
    if base_score and best_score - base_score > SENSITIVITY_SPIKE_THRESHOLD:
        warnings.append(
            f"最优夏普 {best_score:.2f} 相对基准 {base_score:.2f} 提升 "
            f"{best_score - base_score:.2f}，网格内单档扰动即有此幅度，"
            "建议用独立窗口复核而非直接采信"
        )

    # 离群检测：全局最优显著高于试验分布中心
    scores = [r["sharpe"] for r in results]
    if len(scores) >= 5:
        median = statistics.median(scores)
        if best_score - median > SENSITIVITY_OUTLIER_THRESHOLD:
            warnings.append(
                f"最优夏普 {best_score:.2f} 高于试验中位数 {median:.2f} 超过 "
                f"{SENSITIVITY_OUTLIER_THRESHOLD}，最优解疑似分布离群点"
            )

    return warnings


def _attach_validation(report) -> None:
    """给回测 JSON 输出挂上策略验证状态。

    透传 validation_status（in_sample / oos_verified / unknown）和
    validation_note（提示文本），让消费方区分 in_sample 拟合数字与
    外样本验证过的实盘表现。元数据从 STRATEGY_VALIDATION 读（与
    STRATEGIES 权重 dict 分离，避免污染因子加权计算）。

    Args:
        report: run_backtest 返回的 dict，会被原地修改。
    """
    if not isinstance(report, dict):
        return
    strategy_name = report.get("strategy")
    if not strategy_name:
        return
    if (report.get("survivorship_bias_disclosure") or {}).get("universe_history"):
        report["_validation_status"] = "unknown"
        report["_validation_note"] = "本次历史股票池未单独验证，不沿用其他股票池的验证结果。"
        return
    val = get_validation(strategy_name)
    report["_validation_status"] = val["validation_status"]
    report["_validation_note"] = val["validation_note"]


def _print_validation_line(report: dict) -> None:
    """文本模式透出 OOS 验证状态。

    _attach_validation 注入的字段此前只在 -j 模式存在，文档声称
    "用户看到 in_sample 警告"但默认文本路径不可达（2026-11-02 审查）。
    """
    status = report.get("_validation_status")
    if not status or status == "oos_verified":
        return
    if status == "in_sample":
        print("⚠️ 验证状态: in_sample（权重未经样本外 OOS 验证，回测数字为拟合内表现，勿当实盘预期）")
    elif status == "unknown":
        print("⚠️ 验证状态: unknown（无 OOS 验证记录）")
    note = str(report.get("_validation_note") or "")
    if note:
        print(f"   {note[:110]}")


def _print_factor_disclosure(report: dict) -> None:
    """P1-14 / P2：文本模式披露因子降维与幸存者偏差（JSON 已含同名字段）。"""
    if report.get("ranking_disclosure"):
        print(report["ranking_disclosure"])
    if report.get("open_positions"):
        print(f"期末仍有 {report['open_positions']} 个持仓无法卖出，按最后可用收盘价估值，未扣卖出费用。")
    degraded = report.get("factor_degradation") or []
    if degraded:
        print(f"⚠️  因子降维: {', '.join(degraded)} 无法从回测数据可靠推导，相关因子按缺失口径参与打分")
    disc = report.get("survivorship_bias_disclosure") or {}
    if disc.get("universe_history"):
        print(disc["note"])
    elif disc.get("excluded_count"):
        print(
            f"⚠️  幸存者偏差: 股票池请求 {disc.get('requested_count')} 只，实际纳入 "
            f"{disc.get('effective_count')} 只（末根距今 >{disc.get('stale_days')} 天或历史不足被排除）"
        )


@reuse_inputs()
def compare_strategies(
    codes: list,
    top_n: int = 5,
    days: int = 60,
    rounds: int = 5,
    benchmark=None,
    scenarios: list = None,
    **cost_kwargs,
):
    """比较所有策略的表现。

    Args:
        codes: 候选股票代码
        top_n: 每轮买入数量
        days: 回测天数
        rounds: 回测轮数
        benchmark: 基准指数代码
        scenarios: 情景列表
        **cost_kwargs: 成本模型参数（capital/commission/stamp_tax/slippage/min_commission）
    """
    results = {}
    for strategy_name in list_strategies():
        _progress(f"  回测策略: {get_strategy(strategy_name)['label']}...")
        report = run_backtest(strategy_name, codes, top_n, days, rounds, benchmark, **cost_kwargs)
        if scenarios:
            scenario_results = {}
            for sc in scenarios:
                label = sc.get("label", "未知")
                sc_days = sc.get("days", days)
                sc_rounds = sc.get("rounds", max(1, rounds // 2))
                sr = run_backtest(strategy_name, codes, top_n, sc_days, sc_rounds, benchmark, **cost_kwargs)
                scenario_results[label] = {
                    "total_return_pct": sr.get("total_return_pct"),
                    "sharpe_ratio": sr.get("sharpe_ratio"),
                    "max_drawdown_pct": sr.get("max_drawdown_pct"),
                    "win_rate_pct": sr.get("win_rate_pct"),
                }
            report["scenarios"] = scenario_results
        _attach_validation(report)
        results[strategy_name] = report
    return results


_WINDOW_FIELDS = ("total_return_pct", "sharpe_ratio", "win_rate_pct")


def _valid_metric(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _validation_window(report: dict) -> dict:
    error = report.get("error")
    metrics = {k: report.get(k) if not error and _valid_metric(report.get(k)) else None for k in _WINDOW_FIELDS}
    missing = [key for key, value in metrics.items() if value is None]
    if missing:
        return {**metrics, "available": False, "error": error or f"缺少有效指标 {', '.join(missing)}"}
    return {**metrics, "available": True}


@reuse_inputs()
def optimize_weights(
    codes: list,
    strategy_name: str,
    top_n: int = 5,
    days: int = 60,
    validate: bool = True,
    **cost_kwargs,
):
    """
    简单网格搜索优化策略权重。

    对各因子做 ±5% 网格搜索，敏感性曲线保留每一档。
    权重通过 run_backtest(weights=...) 参数传入，**不修改全局 STRATEGIES**，
    避免并发场景下的数据竞争（issue: backtest 直接修改全局字典）。

    validate=True 时（默认）：对 best_weights 在 60/120/240 三个窗口做
    跨窗口验证（单窗口优化会过拟合历史，优化结果必须在多个窗口同时为
    正收益才可信）。
    """
    # 全因子优化（修复：原只取 4 键，volatility/chip/dividend/event 合计
    # 34% 权重被置零，"优化"实为 4 因子策略 vs 7 因子基线的对比）
    strategy = get_strategy(strategy_name)
    original_weights = {k: v for k, v in strategy.items() if k not in ("label", "two_stage", "analyst")}
    base_keys = list(original_weights)
    best_score = -math.inf
    best_weights = original_weights.copy()
    best_days = days
    results = []
    trials = {}

    def evaluate(weights, window):
        from business.screening_service import after_close_require_date

        # 本轮代码、持有期规则和成本固定。跨收盘时不能复用盘中的试验结果。
        key = (window, after_close_require_date(240), tuple(sorted(weights.items())))
        if key in trials:
            return trials[key]
        before = incomplete_batches()
        report = run_backtest(strategy_name, codes, top_n, window, 3, weights=weights, **cost_kwargs)
        if (
            before == incomplete_batches()
            and not report.get("error")
            and all(_valid_metric(report.get(k)) for k in _WINDOW_FIELDS)
        ):
            # 只保留摘要，避免持有逐笔成交和全截面选股明细。
            trials[key] = {k: report.get(k) for k in (*_WINDOW_FIELDS, "evaluated_days")}
        return report

    # 默认策略携带 label，可能触发市场状态混合。不能把它等同于显式传入的数值权重。
    _progress(f"  基准权重: {original_weights}")
    base_report = run_backtest(strategy_name, codes, top_n, days, 3, **cost_kwargs)
    # 权重只影响排名，无法补齐输入日线。有效股票池为空时无需重复请求整组行情。
    if base_report.get("error") and base_report.get("effective_universe_size") == 0:
        return {**base_report, "strategy": strategy_name, "all_results": [], "trial_count": 0}
    base_score = base_report.get("sharpe_ratio")
    errors = []
    if base_report.get("error") or not _valid_metric(base_score):
        base_score = None
        errors.append(f"基准回测不可用，{base_report.get('error') or '缺少有效夏普'}")
        _progress(f"  {errors[-1]}")
    else:
        _progress(f"  基准夏普: {base_score:.2f}")

    for key in base_keys:
        for step in (-0.05, 0, 0.05):
            test_weights = original_weights.copy()
            test_weights[key] = max(0.05, test_weights[key] + step)

            # 用 math.fsum 而非内置 sum：Python 3.12+ 的 sum 对浮点采用补偿求和，
            # 3.11 仍是逐项相加。同权重的末位差异会改变试验去重结果与 DSR 次数。
            total = math.fsum(test_weights.values())
            test_weights = {k: v / total for k, v in test_weights.items()}

            report = evaluate(test_weights, days)
            score = report.get("sharpe_ratio")
            if report.get("error") or not _valid_metric(score) or not _valid_metric(report.get("total_return_pct")):
                continue

            results.append(
                {
                    "weights": test_weights,
                    "sharpe": score,
                    "return": report["total_return_pct"],
                    "perturbed_key": key,
                    "step": step,
                }
            )

            if score > best_score:
                best_score = score
                best_weights = test_weights.copy()
                best_days = report.get("evaluated_days") or days

    if not results:
        return {"strategy": strategy_name, "error": "权重优化无有效试验", "all_results": [], "trial_count": 0}

    # DSR 按未舍入向量去重。基准已在网格出现时取网格分数，不额外增加一次试验。
    baseline = [{"weights": original_weights, "sharpe": base_score}] if base_score is not None else []
    distinct_trials = _distinct_trial_sharpes(results + baseline)
    for row in results:
        row["weights"] = {k: round(v, 3) for k, v in row["weights"].items()}

    result: dict = {
        "strategy": strategy_name,
        "best_weights": {k: round(v, 3) for k, v in best_weights.items()},
        "best_sharpe": round(best_score, 3),
        "baseline_sharpe": round(base_score, 3) if base_score is not None else None,
        "improvement": round(best_score - base_score, 3) if base_score is not None else None,
        "all_results": results,
    }

    # v1.24.0 过拟合诊断：敏感性平台 + deflated Sharpe。
    # 网格寻优在 N 次试验里挑最大夏普，即使全部无效最大值也会"看起来不错"；
    # 这两个指标把选择偏差显式报告出来，而不是只给一个漂亮的最优数字。
    result["sensitivity"] = _sensitivity_by_key(results, base_keys)
    result["overfit_warnings"] = _overfit_warnings(results, best_score, base_score)
    dsr = deflated_sharpe_ratio(distinct_trials, best_score, best_days)
    result["trial_count"] = len(distinct_trials)
    if dsr is not None:
        result["deflated_sharpe"] = dsr
        if dsr < 0.95:
            result["overfit_warnings"].append(
                f"deflated Sharpe={dsr:.3f} < 0.95：{best_days} 日窗口 × {result['trial_count']} 次试验下，"
                "最优夏普很可能主要是选择偏差，不构成策略有效的证据"
            )

    # 跨窗口验证：best_weights 在 60/120/240 日窗口的表现
    if validate:
        validation = {}
        for vdays in (60, 120, 240):
            window = _validation_window(evaluate(best_weights, vdays))
            validation[str(vdays)] = window
            if not window["available"]:
                errors.append(f"{vdays} 日验证不可用，{window['error']}")
        result["cross_window_validation"] = validation
        result["robust"] = None if errors else all(v["total_return_pct"] > 0 for v in validation.values())

    if errors:
        result["errors"] = errors
    _attach_validation(result)
    return result


def _fetch_benchmark_return(benchmark_code: str, days: int) -> float | None:
    """拉取基准指数在最近 N 个交易日的累计涨跌幅。

    Args:
        benchmark_code: sh000300 / sh000016 / sz399006 等
        days: 回看天数（会比实际交易日略大，确保覆盖）

    Returns:
        累计涨跌幅（%），失败返回 None
    """
    try:
        from data import get_kline

        # 多取几天，确保覆盖 N 个交易日
        bars = get_kline(benchmark_code, scale=240, datalen=days + 10)
        if not bars or len(bars) < 2:
            return None
        # 取最后 days 根
        bars = bars[-days:] if len(bars) > days else bars
        first_close = bars[0].close
        last_close = bars[-1].close
        if first_close <= 0:
            return None
        return round((last_close / first_close - 1) * 100, 2)
    except Exception as e:
        print(f"⚠️  基准收益拉取失败: {e}", file=sys.stderr)
        return None


def load_test_universe():
    """加载测试股票池（过滤掉元数据 key 和非列表值）。"""
    path = DATA_DIR / "sector_stocks.json"
    if not path.exists():
        return []
    sectors = json.loads(path.read_text(encoding="utf-8"))
    all_codes = []
    for k, items in sectors.items():
        if isinstance(items, list):
            all_codes.extend(items)
    return sorted(set(all_codes))


def _print_report_meta(meta: dict | None):
    """统一输出报告尾部的时间戳/数据源标记（SKILL 硬约束）。"""
    if not meta:
        return
    ts = meta.get("generated_at", "-")
    sources = meta.get("data_sources") or ["K线(多源聚合)"]
    bench_src = meta.get("benchmark_source")
    is_deg = meta.get("is_degraded", False)
    parts = [f"📅 报告生成: {ts}", f"🔌 数据源: {', '.join(sources)}"]
    if bench_src:
        parts.append(f"基准: {bench_src}")
    if is_deg:
        parts.append("⚠️  存在数据降级")
    print(" | ".join(parts))


# P0-5（2026-11-27 审查）：JSON 模式下 stdout 必须是**纯 JSON**。
# 原实现把「回测股票池 / 回测策略 / 优化权重」等进度行直接 print 到 stdout，
# 且位于 json.dumps 之前，导致 `backtest.py -j` 的整段 stdout 无法被 json.loads。
# 进度一律走 stderr；文本模式仍走 stdout（保持人读体验不变）。
_JSON_MODE = False


def _progress(*parts, **kwargs):
    """进度/提示输出：JSON 模式写 stderr，文本模式写 stdout。"""
    stream = sys.stderr if _JSON_MODE else sys.stdout
    kwargs.setdefault("flush", True)
    print(*parts, file=stream, **kwargs)


def _iso_date_arg(value: str) -> str:
    """argparse 类型：校验并规范化 ``YYYY-MM-DD``（非法值直接报错，不静默忽略）。

    第六轮（§17.5-4）：``--eval-end-date`` 会决定日期轴截断与窗口锚定，格式错误
    若被静默放过会变成"按字符串比较的任意日期"，必须在入口拒绝。
    """
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"日期格式需为 YYYY-MM-DD，实际 {value!r}") from exc


def _payload_has_result(payload: dict) -> bool:
    """按**输出形状**判断本次回测是否真的拿到了结果（review P1，2026-11-27）。

    原实现只认 `total_return_pct`，而 walk-forward 的 to_dict() 顶层只有
    `oos_total_return_pct`、optimize 只有 `best_sharpe`——于是这两条最重要的
    反过拟合路径无论成功与否都被标成 `kline failed / conclusions_allowed=false`，
    成功的 OOS 结果被下游当"不可用"丢弃（而且 skills/backtest/SKILL.md 还把这个
    错误行为写成了契约）。
    """
    if payload.get("error"):
        return False
    if payload.get("total_return_pct") is not None:
        return True
    # walk-forward：有有效窗口且给出 OOS 收益即算成功
    if payload.get("n_valid_windows"):
        return payload.get("oos_total_return_pct") is not None
    # optimize：有最优夏普且试验列表非空。
    # P1-21（2026-11-30 审查）：best_sharpe=-999 是"没有任何有效试验"的哨兵值，
    # 旧实现只判 `is not None` 就返回 True，把全失败当成功（还会输出 -999）。
    if payload.get("best_sharpe") is not None:
        if payload.get("best_sharpe") == -999:
            return False
        return bool(payload.get("all_results"))
    return False


def _collect_kline_data_warnings(payload) -> list:
    """收集引擎写入的收盘后 K 线未就绪告警（§15.5-2 / audit-data P2-7）。

    引擎的 ``data_warnings`` 可能位于结果顶层，也可能随 ``round_details[0]``
    （metrics.run_backtest 组装报告时只透传披露字段）嵌套；两处都查，返回空列表
    表示本次没有未就绪剔除（盘中/非交易日/数据源已刷新）。
    """
    if not isinstance(payload, dict):
        return []
    warnings = payload.get("data_warnings")
    if not warnings:
        round_details = payload.get("round_details")
        if isinstance(round_details, list) and round_details and isinstance(round_details[0], dict):
            warnings = round_details[0].get("data_warnings")
    return [str(item) for item in (warnings or []) if item]


def _print_kline_data_warnings(payload) -> None:
    """把收盘后 K 线未就绪告警打到 stderr（JSON 模式不污染 stdout 纯 JSON）。"""
    for message in _collect_kline_data_warnings(payload):
        print(f"⚠️ {message}", file=sys.stderr, flush=True)


def _with_data_quality(payload):
    """P0-4b：回测结果加 data_quality（K 线域）。

    回测的输入只有 K 线：按输出形状判定是否拿到结果（见 _payload_has_result），
    拿不到才判 kline failed。列表型输出（多策略对比）保持裸数组，不在此包装。

    §15.5-2：把引擎的收盘后"日 K 未刷新到收盘"告警提升到输出顶层
    ``data_warnings``（原仅嵌在 round_details），JSON 消费方可直接看到剔除原因。
    """
    if not isinstance(payload, dict):
        return payload
    from common import data_quality as dq

    warnings = _collect_kline_data_warnings(payload)
    if warnings and not payload.get("data_warnings"):
        payload = {**payload, "data_warnings": warnings}
    failed = not _payload_has_result(payload)
    history = (payload.get("survivorship_bias_disclosure") or {}).get("universe_history")
    partial = not failed and bool(payload.get("errors") or (history and warnings))
    return dq.envelope(
        payload,
        required=("kline",),
        field_map={"kline": ()},
        failed=("kline",) if failed else (),
        degraded=("kline",) if partial else (),
    )


def main():
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    parser = argparse.ArgumentParser(description="多因子选股策略回测", add_help=False)
    from common.version import __version__

    parser.add_argument("-v", "--version", action="version", version=f"backtest {__version__}")
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("--strategy", choices=list_strategies(), default="balanced", help="回测策略")
    parser.add_argument("--all", action="store_true", help="比较所有策略")
    parser.add_argument("--optimize", action="store_true", help="优化权重")
    parser.add_argument(
        "--validate",
        action="store_true",
        default=None,
        help="优化后对 best_weights 做 60/120/240 日跨窗口验证（默认开启）",
    )
    parser.add_argument(
        "--no-validate",
        dest="validate",
        action="store_false",
        help="关闭跨窗口验证（不推荐）",
    )
    parser.add_argument("--top", type=int, default=5, help="每轮买入数量")
    parser.add_argument("--days", type=int, help="回测天数（默认 60）")
    parser.add_argument("--rounds", type=int, help="回测轮数（默认 5）")
    parser.add_argument(
        "--capital",
        type=float,
        default=100000,
        help="账户初始资金（元，默认 100000）。单笔名义金额=本金/每轮买入数，"
        "决定最低佣金是否触发——小资金账户的交易成本占比显著更高",
    )
    parser.add_argument(
        "--commission",
        type=float,
        default=0.00025,
        help="佣金费率（默认 0.00025 = 0.025%%，双边）",
    )
    parser.add_argument(
        "--stamp-tax",
        type=float,
        default=0.0005,
        help="印花税率（默认 0.0005 = 0.05%%，仅卖出侧，2023-08-28 减半后现行税率）",
    )
    parser.add_argument(
        "--slippage",
        type=float,
        default=0.001,
        help="滑点率（默认 0.001 = 0.1%%，双边）",
    )
    parser.add_argument(
        "--min-commission",
        type=float,
        default=5.0,
        help="单笔最低佣金（元，默认 5；传 0 关闭下限）",
    )
    parser.add_argument("--codes", help="自定义股票代码（逗号分隔）")
    parser.add_argument(
        "--universe-history",
        type=Path,
        metavar="FILE",
        help="历史成分 JSON，changes 增删或 snapshots 完整快照，每条含 effective_date 和 known_date",
    )
    parser.add_argument(
        "--benchmark",
        default=None,
        help="基准指数代码（如 sh000300 沪深300），多个用逗号分隔（如 sh000300,sh000016）",
    )
    parser.add_argument("--scenarios", action="store_true", help="运行情景分析")
    parser.add_argument(
        "--walk-forward",
        action="store_true",
        help="Walk-forward 回测（train+test 滚动窗口 OOS 验证）",
    )
    parser.add_argument(
        "--train-weights",
        action="store_true",
        help="仅配合 --walk-forward。各训练窗比较至多 7 组权重的扣费后复合收益，冻结后仅测试下一窗（起止日均含）",
    )
    parser.add_argument(
        "--train-days",
        type=int,
        help="Walk-forward 训练段天数（默认 120）",
    )
    parser.add_argument(
        "--test-days",
        type=int,
        help="Walk-forward 测试段天数（默认 30，OOS 窗口）",
    )
    parser.add_argument(
        "--n-windows",
        type=int,
        help="Walk-forward 窗口数量（默认 5）",
    )
    parser.add_argument(
        "--eval-end-date",
        # 第七轮（§17.5-4 补充）：OOS 视角的同义别名，argparse 同 dest=eval_end_date，
        # 两个 flag 完全等价（历史截止语义一致），非法日期/未配 walk-forward 的报错不变。
        "--oos-end-date",
        type=_iso_date_arg,
        default=None,
        metavar="YYYY-MM-DD",
        help="Walk-forward 评估截止日期（默认最新一日；历史截止场景日期轴与评估"
        "都不要求当日收盘 bar，最后一个 OOS 窗口末端 = 该日）。"
        "--oos-end-date 为同义别名",
    )
    parser.add_argument("-j", "--json", action="store_true", help="JSON 输出")
    args = parser.parse_args()
    if args.universe_history:
        if args.codes is not None or args.all or args.optimize or args.scenarios or args.validate is not None:
            parser.error("--universe-history 不可与 --codes、--all、--optimize、--scenarios 或 --[no-]validate 同用")
        if args.walk_forward and any(v is not None for v in (args.benchmark, args.days, args.rounds)):
            parser.error("--universe-history 配合 --walk-forward 时不支持 --benchmark、--days 或 --rounds")
        if not args.walk_forward and any(v is not None for v in (args.train_days, args.test_days, args.n_windows)):
            parser.error("--train-days、--test-days 和 --n-windows 仅用于 --walk-forward")
    # 先区分显式传入的互斥参数，再按原默认值填充。
    defaults = {"validate": True, "days": 60, "rounds": 5, "train_days": 120, "test_days": 30, "n_windows": 5}
    for name, default in defaults.items():
        if getattr(args, name) is None:
            setattr(args, name, default)

    # §17.5-4：--eval-end-date 只对 walk-forward 生效，其它分支静默忽略会误导
    # 用户以为回测按截止日跑了（实际没有），入口直接拒绝。
    if args.eval_end_date and not args.walk_forward:
        parser.error("--eval-end-date 仅用于 --walk-forward")
    if args.train_weights and (not args.walk_forward or args.optimize or args.all):
        parser.error("--train-weights 仅用于 --walk-forward，不可与 --optimize 或 --all 同用")
    if args.train_weights or args.universe_history:
        if min(args.n_windows, args.train_days, args.test_days, args.top) <= 0:
            parser.error("窗口数量、窗口天数和持股数必须为正")
        if (
            not math.isfinite(args.capital)
            or args.capital <= 0
            or any(
                not math.isfinite(x) or x < 0
                for x in (args.commission, args.stamp_tax, args.slippage, args.min_commission)
            )
        ):
            parser.error("回测要求有限正本金和有限非负费用")

    # P0-5：JSON 模式下进度输出必须离开 stdout，否则整段输出无法被 json.loads
    global _JSON_MODE
    _JSON_MODE = bool(args.json)

    history = None
    if args.universe_history:
        try:
            history = UniverseHistory.load(args.universe_history)
        except (OSError, ValueError) as exc:
            parser.error(f"--universe-history 读取失败，{exc}")
        codes = history.possible_codes(args.eval_end_date)
    elif args.codes:
        codes = [normalize_quote_code(c) for c in args.codes.split(",")]
    else:
        codes = load_test_universe()

    # 多基准解析：--benchmark sh000300,sh000016,sz399006
    benchmarks: list[str] = []
    if args.benchmark:
        benchmarks = [normalize_quote_code(b) for b in args.benchmark.split(",") if b.strip()]
    benchmark_arg = benchmarks[0] if len(benchmarks) == 1 else (benchmarks or None)

    if not codes and history is None:
        print("❌ 无可用股票池", file=sys.stderr)
        sys.exit(1)

    # 成本模型参数（v1.25：暴露为 CLI 参数——小资金账户的最低佣金占比显著更高，
    # 此前 initial_capital/min_commission 硬编码在引擎里，用户无法调整）
    cost_kwargs = {
        "initial_capital": args.capital,
        "commission": args.commission,
        "stamp_tax": args.stamp_tax,
        "slippage": args.slippage,
        "min_commission": args.min_commission,
    }
    if args.capital <= 0:
        print("❌ --capital 必须大于 0", file=sys.stderr)
        sys.exit(1)

    _progress(f"📊 回测股票池: {len(codes)} 只")

    if history is None and len(codes) < args.top:
        # P2 修复：原实现只打印提示却未修改 args.top，后续各分支仍按原值回测，
        # 指标（top_n / annual_turnover / total_trades）虚报。这里真正改值。
        original_top = args.top
        args.top = len(codes)
        _progress(
            f"⚠️  股票池 ({len(codes)}) 少于 top ({original_top})，自动调整为 top={args.top}",
        )

    if args.walk_forward:
        from .walk_forward import run_walk_forward, WalkForwardConfig

        _progress(
            f"\n🔄 Walk-forward 回测: {args.strategy} "
            f"(train={args.train_days}d, test={args.test_days}d, "
            f"windows={args.n_windows}, top={args.top}"
            + (f", eval_end={args.eval_end_date}" if args.eval_end_date else "")
            + ")",
        )
        config = WalkForwardConfig(
            strategy_name=args.strategy,
            codes=codes,
            train_days=args.train_days,
            test_days=args.test_days,
            n_windows=args.n_windows,
            top_n=args.top,
            # §17.5-4：历史截止场景的配置入口（默认 None = 最新一日，行为不变）
            eval_end_date=args.eval_end_date,
            train_weights=args.train_weights,
            universe_history=history,
            **(cost_kwargs if args.train_weights or history else {}),
        )
        wf_result = run_walk_forward(config)
        d = wf_result.to_dict()
        has_result = _payload_has_result(d)
        if args.json:
            # 合规口径（§13.5/§14.5-2）：机器可读输出顶层自带免责声明。
            payload = attach_disclaimer(_with_data_quality(d))
            if not has_result:
                payload["error"] = "Walk-forward 回测无有效窗口（全部窗口数据不足/取数失败）"
                payload["error_code"] = "no_data"
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            if not has_result:
                sys.exit(1)
        else:
            if has_result:
                print(f"\n{'指标':<20} {'OOS':>10} {'IS(参考)':>10}")
                print("-" * 42)
                print(f"{'总收益%':<20} {d['oos_total_return_pct']:>10.2f} {d['is_total_return_pct']:>10.2f}")
                print(f"{'夏普比率':<20} {d['oos_sharpe']:>10.2f} {d['is_sharpe']:>10.2f}")
                print(f"{'胜率%':<20} {d['oos_win_rate_pct']:>10.1f} {'-':>10}")
                print(f"{'最大回撤%':<20} {d['oos_max_drawdown_pct']:>10.2f} {'-':>10}")
            if history:
                print(HISTORY_NOTE)
            print(f"\n有效窗口: {d['n_valid_windows']}/{args.n_windows}")
            if d.get("errors"):
                print(f"错误窗口: {len(d['errors'])} 个")
                for e in d["errors"]:
                    print(f"  - {e}")
            if args.train_weights:
                selection = d["weight_selection"]
                print(f"训练目标为最大化扣费后复合收益，基准权重 {selection['baseline_weights']}")
                print(selection["note"])
                for window in d["windows"]:
                    print(
                        f"窗口 {window['window']} 训练 {window['train_start_date']} 至 {window['train_end_date']}，"
                        f"测试 {window['test_start_date']} 至 {window['test_end_date']}，"
                        f"有效试验 {window['valid_trials']}/{selection['candidate_count']}，"
                        f"胜出权重 {window['selected_weights']}，{window.get('reason', window['status'])}"
                    )
                    for trial, reason in window["trial_errors"].items():
                        print(f"  {trial} 训练失败，{reason}")
            else:
                print("\n💡 OOS = Out-of-Sample（策略未见过的数据），比全样本回测更可信")
            _print_factor_disclosure(
                {
                    "factor_degradation": sorted(
                        {f for w in wf_result.windows for f in (w.get("factor_degradation") or [])}
                    )
                }
            )
            _print_report_meta(
                {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "data_sources": ["K线(多源聚合)"],
                    "is_degraded": bool(history and d.get("errors"))
                    or any(w.get("status") != "ok" for w in wf_result.windows),
                }
            )
            # P1-21：全窗口失败（无有效 OOS 结果）必须非 0 退出，不得 rc0 假绿。
            if not has_result:
                print("❌ Walk-forward 回测无有效窗口（全部窗口数据不足/取数失败）", file=sys.stderr)
                sys.exit(1)

    elif args.optimize:
        _progress(f"\n🔧 优化策略权重: {args.strategy}")
        result = optimize_weights(codes, args.strategy, args.top, args.days, validate=args.validate, **cost_kwargs)
        has_result = _payload_has_result(result)
        if args.json:
            payload = attach_disclaimer(_with_data_quality(result))
            if not has_result:
                payload["error"] = result.get("error") or "权重优化无有效试验（全部回测失败或 K 线不足）"
                payload["error_code"] = "no_data"
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            if not has_result:
                sys.exit(1)
        else:
            if not has_result:
                print(result.get("error") or "权重优化无有效试验（全部回测失败或 K 线不足）", file=sys.stderr)
                sys.exit(1)
            print(f"\n最优权重: {result['best_weights']}")
            print(f"最优夏普: {result['best_sharpe']:.3f}")
            if result["baseline_sharpe"] is None:
                print("基准夏普和提升幅度不可用")
            else:
                print(f"基准夏普: {result['baseline_sharpe']:.3f}")
                print(f"提升: {result['improvement']:+.3f}")
            if "cross_window_validation" in result:
                print("\n📐 跨窗口验证（60/120/240 日）:")
                for vdays, v in result["cross_window_validation"].items():
                    if not v["available"]:
                        print(f"  {vdays}日不可用，{v['error']}")
                        continue
                    print(
                        f"  {vdays}日: 收益 {v['total_return_pct']:+.2f}% "
                        f"夏普 {v['sharpe_ratio']:.2f} 胜率 {v['win_rate_pct']:.1f}%"
                    )
                if result.get("robust") is None:
                    print("数据不完整，无法判断跨窗口稳健性")
                elif result["robust"]:
                    print("✅ 优化权重通过跨窗口验证（三窗口均为正收益）")
                else:
                    print("⚠️  优化权重未通过跨窗口验证（存在非正收益窗口），不建议实盘使用")
            # v1.24.0 过拟合诊断输出
            if result.get("deflated_sharpe") is not None:
                print(f"\n🧪 Deflated Sharpe: {result['deflated_sharpe']:.4f}（>0.95 才能排除选择偏差）")
            else:
                # DSR 未计算（试验数不足/样本不足/夏普无离散度）时必须说明，
                # 否则"没有警示"会被误读成"检查通过"
                print("\n🧪 Deflated Sharpe: 未计算（有效试验数不足 2 或样本不足 30 日，无法排除选择偏差）")
            warnings = result.get("overfit_warnings") or []
            if warnings:
                print("⚠️  过拟合警示:")
                for w in warnings:
                    print(f"  - {w}")
            elif not result.get("errors"):
                print("✅ 敏感性检查通过：无尖峰/离群警示")
            _print_report_meta(
                {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "data_sources": ["K线(多源聚合)"],
                    "is_degraded": bool(result.get("errors")),
                }
            )

    elif args.all:
        _progress(
            f"\n📈 比较所有策略 (top={args.top}, days={args.days}, rounds={args.rounds})",
        )
        scenarios = None
        if args.scenarios:
            scenarios = [
                {"label": "近1月", "days": 20, "rounds": 3},
                {"label": "近3月", "days": 60, "rounds": 3},
                {"label": "近6月", "days": 120, "rounds": 3},
            ]
        results = compare_strategies(
            codes,
            args.top,
            args.days,
            args.rounds,
            benchmark=benchmark_arg,
            scenarios=scenarios,
            **cost_kwargs,
        )
        # P1-21：全部策略都失败（无 total_return_pct/error 占满）不得 rc0 假绿。
        valid_reports = [r for r in results.values() if isinstance(r, dict) and _payload_has_result(r)]
        if args.json:
            if not valid_reports:
                payload = attach_disclaimer(
                    {
                        "error": "策略比较无有效结果（全部策略回测失败或 K 线不足）",
                        "error_code": "no_data",
                        "strategies": results,
                    }
                )
                print(json.dumps(payload, ensure_ascii=False, indent=2))
                sys.exit(1)
            # 合规口径（§13.5/§14.5-2）：--all 的成功输出也是顶层 dict，
            # 追加 disclaimer 键（各策略键不变，按 strategy 名取用不受影响）。
            print(json.dumps(attach_disclaimer(results), ensure_ascii=False, indent=2))
        else:
            header = (
                f"{'策略':<18} {'总收益%':>8} {'夏普':>6} {'索提诺':>7} {'信息比':>7} {'最大回撤%':>8} {'胜率%':>6}"
            )
            if scenarios:
                header += f" {'情景(收%)':>30}"
            print(header)
            print("-" * (len(header) + 10))
            for name, report in results.items():
                if "error" in report:
                    print(f"{name:<18} {'ERROR':>8}")
                else:
                    # information_ratio 可能为 None（样本不足算不出），
                    # 用 "N/A" 而不是 0——0 会被误读成"零超额"
                    ir_val = report.get("information_ratio")
                    ir_display = f"{ir_val:>7.2f}" if ir_val is not None else f"{'N/A':>7}"
                    line = (
                        f"{name:<18} {report['total_return_pct']:>8.2f} "
                        f"{report['sharpe_ratio']:>6.2f} "
                        f"{report.get('sortino_ratio', 0):>7.2f} "
                        f"{ir_display} "
                        f"{report['max_drawdown_pct']:>8.2f} "
                        f"{report['win_rate_pct']:>6.1f}"
                    )
                    if report.get("scenarios"):
                        scenario_str = "; ".join(
                            (f"{k}:{v['total_return_pct']}%" if v.get("total_return_pct") is not None else f"{k}:?")
                            for k, v in report["scenarios"].items()
                        )
                        line += f" {scenario_str[:30]:>30}"
                    print(line)
            disclosure = next((r["ranking_disclosure"] for r in results.values() if r.get("ranking_disclosure")), None)
            if disclosure:
                print(disclosure)
            # 基准对比行（多基准每个一行）
            if benchmarks:
                print("-" * (len(header) + 10))
                for bm in benchmarks:
                    bench_pct = _fetch_benchmark_return(bm, args.days)
                    if bench_pct is not None:
                        print(f"{'基准 ' + bm:<18} {bench_pct:>8.2f} {'-':>6} {'-':>7} {'-':>7} {'-':>8} {'-':>6}")
            # 报告尾行：时间戳 + 数据源
            any_meta = next((r.get("meta") for r in results.values() if r.get("meta")), None)
            _print_report_meta(any_meta)
            # P1-21：全部策略失败时文本模式同样以非 0 退出
            if not valid_reports:
                print("❌ 策略比较无有效结果（全部策略回测失败或 K 线不足）", file=sys.stderr)
                sys.exit(1)

    else:
        _progress(
            f"\n📈 回测策略: {args.strategy} (top={args.top}, days={args.days}, rounds={args.rounds})",
        )
        if benchmarks:
            # P1-22：进度行在 JSON 模式必须走 stderr（_progress 已按模式分流）
            _progress(f"   基准: {', '.join(benchmarks)}")
        report = run_backtest(
            args.strategy,
            codes,
            args.top,
            args.days,
            args.rounds,
            benchmark=benchmark_arg,
            universe_history=history,
            **cost_kwargs,
        )
        _attach_validation(report)
        # §15.5-2：收盘后日 K 未刷新到收盘而被剔除的标的（JSON 走 stderr）
        _print_kline_data_warnings(report)
        if args.json:
            # 合规口径（§13.5/§14.5-2）：顶层自带 disclaimer，消费方无需自行补齐。
            print(json.dumps(attach_disclaimer(_with_data_quality(report)), ensure_ascii=False, indent=2))
            if "error" in report:
                sys.exit(1)
        elif "error" in report:
            # M5: 错误模式仍输出 footer（SKILL.md 硬约束），
            # 让 SKILL 渲染层和 LLM caller 能看到降级标志。
            # P0-5：失败必须给非 0 退出码——原来只打印「❌ …」并 return 0，
            # 调度/CI/LLM 会把"没跑成"当"跑完了"。
            print(f"❌ {report['error']}", file=sys.stderr)
            _print_report_meta(
                {
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "data_sources": ["K线(多源聚合)"],
                    "is_degraded": True,
                }
            )
            sys.exit(1)
        else:
            _print_validation_line(report)
            _print_factor_disclosure(report)
            print(f"\n总收益: {report['total_return_pct']:.2f}%")
            print(f"平均收益: {report['avg_return_pct']:.2f}%")
            print(f"最大收益: {report['max_return_pct']:.2f}%")
            print(f"最小收益: {report['min_return_pct']:.2f}%")
            print(f"胜率: {report['win_rate_pct']:.1f}%")
            print(f"夏普比率: {report['sharpe_ratio']:.2f}")
            print(f"索提诺比率: {report.get('sortino_ratio', 0):.2f}")
            info_ratios = report.get("information_ratios") or {}
            if info_ratios:
                for bm, ratio in info_ratios.items():
                    print(f"信息比率({bm}): {ratio:.2f}")
            elif report.get("information_ratio") is not None:
                print(f"信息比率: {report['information_ratio']:.2f}")
            else:
                print("信息比率: N/A（样本不足，无法计算）")
            print(f"最大回撤: {report['max_drawdown_pct']:.2f}%")
            print(f"卡玛比率: {report.get('calmar_ratio', 0):.2f}")
            pl_ratio = report.get("profit_loss_ratio")
            print(f"盈亏比: {pl_ratio:.2f}" if isinstance(pl_ratio, (int, float)) else "盈亏比: N/A（无亏损交易）")
            print(f"年化换手: {report.get('annual_turnover', 0)} 次")
            if report.get("win_by_position"):
                wp = report["win_by_position"]
                print(
                    f"分位置胜率: 早期{wp.get('early', '-')}% / 中期{wp.get('mid', '-')}% / 后期{wp.get('late', '-')}%"
                )

            # ASCII 可视化
            try:
                from .visualize import render_return_curve, render_drawdown_chart

                # 从 round_details 提取收益序列
                round_details = report.get("round_details", [{}])
                returns = round_details[0].get("returns", []) if round_details else []
                if not returns:
                    returns = [report.get("avg_return_pct", 0)] * report.get("rounds", 1)

                print()
                print(render_return_curve(returns, width=50, height=10))
                print()
                # v1.27.0 修复：回撤图与标题的"最大回撤"必须同口径。
                # 标题用日收益序列算回撤（metrics.run_backtest 的 max_drawdown_pct，
                # 反映真实的日级回撤路径），而回撤图原先用**期收益**序列算，
                # 两者数值不同（如 32.17% vs 28.72%）——用户看到两个数会误判。
                # 现在图改用日收益序列，与标题一致；图上标注口径。
                daily_returns = round_details[0].get("daily_returns", []) if round_details else []
                if daily_returns:
                    print(render_drawdown_chart(daily_returns, width=50, height=6, is_daily=True))
                else:
                    print(render_drawdown_chart(returns, width=50, height=6))
            except Exception:
                pass  # 可视化失败不影响主流程

            _print_report_meta(report.get("meta"))


if __name__ == "__main__":
    main()
