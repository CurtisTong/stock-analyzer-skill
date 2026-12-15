#!/usr/bin/env python3
"""多股票回测与基准对比。跨股票池复核不包含时间样本外验证。

用法：
  python3 scripts/multi_stock_backtest.py                    # 默认行业池 + 2 基准
  python3 scripts/multi_stock_backtest.py --top 30           # 自定义 top_n
  python3 scripts/multi_stock_backtest.py --codes sh600519,sz000807  # 指定股票
  python3 scripts/multi_stock_backtest.py --output docs/backtest-multi-stock.md

依赖：scripts/backtest/engine.py:simulate_strategy + data_fetcher_manager
（首次跑会从腾讯/东财拉 K 线，需要联网；缓存后离线可用）
"""

import json
import sys
from common.cli_base import create_parser
from datetime import datetime
from pathlib import Path
from common.exceptions.silent_fallback import log_silent_fallback
from strategies.oos_validation import (
    is_finite_number,
    normalize_universe,
    save_oos_result,
    universe_fingerprint as _universe_fingerprint,
)

PKG_ROOT = Path(__file__).resolve().parent.parent

# 50+ 只 A 股跨板块抽样（覆盖消费/医药/科技/金融/周期/能源/制造/材料 8 大类）
DEFAULT_CODES = [
    # 消费（白酒/家电/食品）
    "sh600519",
    "sz000858",
    "sz000333",
    "sz000651",
    "sh600887",
    "sh600690",
    "sz000418",
    "sh603288",
    # 医药
    "sh600276",
    "sz300760",
    "sh603259",
    "sh600196",
    "sz000538",
    "sz300015",
    "sh600085",
    # 科技（半导体/软件/通信）
    "sz002371",
    "sz300750",
    "sz002594",
    "sh688981",
    "sh600588",
    "sz000063",
    "sh600271",
    # 金融（银行/保险/证券）
    "sh601398",
    "sh601288",
    "sh600036",
    "sh601318",
    "sh600030",
    "sh601166",
    "sh601628",
    # 周期（钢铁/有色/化工/煤炭）
    "sh600019",
    "sh601899",
    "sh600585",
    "sh601088",
    "sh600010",
    "sh601225",
    "sh600111",
    # 能源（石油/电力/天然气）
    "sh601857",
    "sh600028",
    "sh600886",
    "sh600025",
    "sh600900",
    "sh600188",
    # 制造（汽车/工程机械/船舶）
    "sz000625",
    "sh600031",
    "sh601766",
    "sh601012",
    "sh600438",
    "sh600761",
    "sh600320",
    # 材料（建材/化工/造纸）
    "sh600176",
    "sh600309",
    "sh601992",
    "sh600219",
    "sh600801",
    "sh600585",
    "sh600352",
]

# 基准指数（沪深 300 / 中证 500）
BENCHMARKS = [
    ("sh000300", "沪深300"),
    ("sh000905", "中证500"),
]


def _dedup_codes(codes: list[str]) -> list[str]:
    """去重（跨类别有重复）。"""
    seen = set()
    deduped = []
    for c in codes:
        if c not in seen:
            seen.add(c)
            deduped.append(c)
    return deduped


def _load_sector_pool() -> list[str]:
    """全量 sector 池（scripts/data/sector_stocks.json，14 板块 × 20 = 280 只）。"""

    path = Path(__file__).resolve().parent / "data" / "sector_stocks.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    codes = []
    for value in data.values():
        if isinstance(value, list):
            codes.extend(value)
    return _dedup_codes(codes)


def load_codes(arg_codes: str | None, pool_type: str = "default") -> list[str]:
    """加载股票代码：CLI 参数 → 按 pool_type 绑定真实 universe（P1-1 修复）。

    --pool-type 此前只作为字符串写进 validation JSON，两个池跑的是同一批
    55 只代码——"双池联合判定"变成同一结果自我验证（2026-08-26 池效应
    复盘的核心问题）。现在：
      default → 全量 sector 池（~280 只）
      large   → 跨板块大票池（DEFAULT_CODES 55 只）

    空字符串或仅 ',' 时也走默认（防止 CLI 传空参数意外跑空股票池）。
    sector 池读取失败时回退 DEFAULT_CODES（不阻断回测）。
    """
    if arg_codes:
        parsed = [c.strip() for c in arg_codes.split(",") if c.strip()]
        if parsed:
            return parsed
    if pool_type == "large":
        return _dedup_codes(DEFAULT_CODES)
    return _load_sector_pool() or _dedup_codes(DEFAULT_CODES)


def _engine_value(result: dict, key: str):
    """兼容只在 round_details 中保留引擎结果的 metrics 版本。"""
    if result.get(key) is not None:
        return result[key]
    details = result.get("round_details")
    if isinstance(details, list) and details and isinstance(details[0], dict):
        return details[0].get(key)
    return None


def _effective_universe(row: dict) -> tuple[int | None, list[str]]:
    result = row["result"]
    codes = _engine_value(result, "effective_universe_codes")
    if codes is None:
        codes = row.get("effective_universe_codes")
    members = normalize_universe(codes)
    size = _engine_value(result, "effective_universe_size")
    if size is None:
        size = row.get("effective_universe_size")
    if size is None:
        return len(members) if members else None, members
    if type(size) is not int or size < 0:
        return None, []
    return size, members


def _backtest_error(row: dict) -> str | None:
    """统一识别包装层、指标和引擎返回的错误，防止失败被当成零收益。"""
    result = row.get("result")
    if "error" in row:
        return str(row["error"] or "回测失败")
    if not isinstance(result, dict):
        return "缺少回测结果"
    details = result.get("round_details")
    for detail in [result, *(details if isinstance(details, list) else [])]:
        if isinstance(detail, dict) and "error" in detail:
            return str(detail["error"] or "回测失败")
    win_rate = result.get("win_rate_pct")
    if (
        win_rate is None
        or not is_finite_number(win_rate)
        or not 0 <= win_rate <= 100
        or not is_finite_number(result.get("total_return_pct"))
    ):
        return "回测胜率或收益缺失或无效"
    return None


def _metric(value, places: int = 2) -> str:
    return f"{value:.{places}f}" if is_finite_number(value) else "-"


def run_one_strategy(
    strategy_name: str,
    codes: list[str],
    *,
    top_n: int = 5,
    holding_days: int = 5,
    total_days: int = 60,
) -> dict:
    """跑单个策略在指定股票池上的回测，返回结构化结果。"""
    try:
        from backtest.metrics import run_backtest
    except ImportError as e:
        return {"error": f"metrics import failed: {e}", "strategy": strategy_name}

    try:
        # 修复：改调 run_backtest（返回 total_return_pct/sharpe_ratio 等完整指标），
        # 而非 simulate_strategy（只返回原始收益序列，导致 format_report 读取不到字段而全零）。
        # v1.22.1 修复：透传 holding_days（此前被静默忽略，CLI 打印"持有 X 日"与实际不符）。
        result = run_backtest(
            strategy_name=strategy_name,
            codes=codes,
            top_n=top_n,
            days=total_days,
            holding_days=holding_days,
        )
        row = {"strategy": strategy_name, "codes_count": len(codes), "result": result}
        if error := _backtest_error(row):
            return {
                "strategy": strategy_name,
                "codes_count": len(codes),
                "error": error,
                # 拐点等两阶段策略零调仓时保留过滤漏斗，避免只看到"无有效调仓期"。
                "filter_stats": (result.get("filter_stats") if isinstance(result, dict) else None),
            }
        row["effective_universe_size"], row["effective_universe_codes"] = _effective_universe(row)
        return row
    except Exception as e:
        log_silent_fallback("multi_stock_backtest.run_one_strategy", e)
        return {
            "strategy": strategy_name,
            "codes_count": len(codes),
            "effective_universe_size": 0,
            "error": f"{type(e).__name__}: {e}",
        }


def run_benchmark(code: str, name: str, total_days: int = 60, holding_days: int | None = None) -> dict:
    """跑基准指数回测（用 balanced 策略权重在指数上）。"""
    try:
        from backtest.metrics import run_backtest
    except ImportError as e:
        return {"error": f"metrics import failed: {e}", "benchmark": name}

    try:
        result = run_backtest(
            strategy_name="balanced",
            codes=[code],
            top_n=1,
            days=total_days,
            holding_days=holding_days,
        )
        row = {"benchmark": name, "code": code, "result": result}
        if error := _backtest_error(row):
            return {"benchmark": name, "code": code, "error": error}
        return row
    except Exception as e:
        log_silent_fallback("multi_stock_backtest.run_benchmark", e)
        return {"benchmark": name, "code": code, "error": f"{type(e).__name__}: {e}"}


def format_report(
    strategy_results: list[dict],
    benchmark_results: list[dict],
    codes: list[str],
    total_days: int = 60,
    holding_days: int = 5,
) -> str:
    """生成 markdown 报告。

    显式披露持有期口径（v1.31 审查修复）：本脚本默认每期持有 5 日
    （60 日 ≈ 12 期），而 /backtest 默认 days=60/rounds=5 推导出
    holding_days=12（5 期）——两组数字不可直接对照，报告必须写明
    自己的口径。
    """
    lines = []
    lines.append("# 多股票回测报告\n")
    lines.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    lines.append(f"请求股票池: {len(codes)} 只 A 股\n")
    lines.append(
        f"回测口径: 总窗口 {total_days} 日，每期持有 {holding_days} 日"
        f"（约 {total_days // holding_days if holding_days else 0} 期）"
        f"——与 `/backtest` 默认口径（60 日/5 期，每期 12 日）**不可直接对照**\n"
    )
    lines.append("")

    lines.append("## 1. 策略回测结果\n")
    lines.append("| 策略 | 实际入池数 | 总收益% | 平均收益% | 夏普 | 最大回撤% | 胜率% |")
    lines.append("|------|--------|---------|-----------|------|-----------|-------|")
    for sr in strategy_results:
        if error := _backtest_error(sr):
            lines.append(f"| {sr.get('strategy', '?')} | - | 回测失败 {error[:40]} | - | - | - | - |")
            continue
        r = sr["result"]
        size, _ = _effective_universe(sr)
        lines.append(
            f"| {sr['strategy']} | {size if size is not None else '-'} | "
            f"{_metric(r['total_return_pct'])} | {_metric(r.get('avg_return_pct'))} | "
            f"{_metric(r.get('sharpe_ratio'))} | {_metric(r.get('max_drawdown_pct'))} | "
            f"{_metric(r['win_rate_pct'], 1)} |"
        )
    lines.append("")

    lines.append("## 2. 基准对比\n")
    lines.append("| 基准 | 代码 | 总收益% | 平均收益% | 夏普 | 最大回撤% |")
    lines.append("|------|------|---------|-----------|------|-----------|")
    for br in benchmark_results:
        if error := _backtest_error(br):
            lines.append(f"| {br.get('benchmark', '?')} | {br.get('code', '?')} | 回测失败 {error[:40]} | - | - | - |")
            continue
        r = br["result"]
        lines.append(
            f"| {br['benchmark']} | {br['code']} | "
            f"{_metric(r['total_return_pct'])} | {_metric(r.get('avg_return_pct'))} | "
            f"{_metric(r.get('sharpe_ratio'))} | {_metric(r.get('max_drawdown_pct'))} |"
        )
    lines.append("")

    lines.append("## 3. 同期收益对照\n")
    lines.append("基准行采用 balanced 规则在单一指数上模拟交易，含费用和退出条件。同期收益差不能解释为回归 Alpha。\n")
    for sr in strategy_results:
        if _backtest_error(sr):
            continue
        periods = _engine_value(sr["result"], "period_dates")
        for br in benchmark_results:
            if _backtest_error(br):
                continue
            pair = f"{sr['strategy']} 与 {br['benchmark']}"
            if not periods or periods != _engine_value(br["result"], "period_dates"):
                lines.append(f"- {pair}的调仓区间无法对齐，未计算收益差。\n")
                continue
            diff = sr["result"]["total_return_pct"] - br["result"]["total_return_pct"]
            lines.append(f"- {pair}的累计收益差为 {diff:+.2f} 个百分点。\n")

    lines.append("## 4. 重要提示\n")
    lines.append("- ⚠️ 本回测用于比较股票池表现，未做时间样本外验证，也未核实与原拟合样本完全隔离")
    lines.append("- ⚠️ 基准按沪深 300 / 中证 500 分别回测，数据不足时不计算超额收益")
    lines.append("- ⚠️ 历史业绩不代表未来收益")
    lines.append("- ⚠️ 数据来自腾讯/东财，存在数据缺失/接口调整风险")
    lines.append("")
    lines.append("生成命令：")
    lines.append("```bash")
    lines.append("python3 scripts/multi_stock_backtest.py")
    lines.append("```\n")

    return "\n".join(lines)


def _has_valid_result(entry: dict) -> bool:
    """与文本报告和验证落盘共用同一套失败判定。"""
    return _backtest_error(entry) is None


def build_json_summary(
    strategy_results: list[dict],
    benchmark_results: list[dict],
    codes: list[str],
    *,
    total_days: int = 60,
    holding_days: int = 5,
    top_n: int = 5,
) -> dict:
    """`-j` 模式的 JSON 摘要（P1-22：stdout 只能是 JSON，markdown 走 stderr）。

    只保留可机器消费的指标字段，不内嵌 markdown 正文；`has_result` 为 False
    表示全部策略回测失败（调用方据此以非 0 退出，不得 rc0 假绿）。
    """
    strategies = []
    for entry in strategy_results:
        row = {
            "strategy": entry.get("strategy"),
            "codes_count": entry.get("codes_count"),
            "effective_universe_size": entry.get("effective_universe_size"),
        }
        if error := _backtest_error(entry):
            row["error"] = error
        else:
            r = entry.get("result") or {}
            for key in (
                "total_return_pct",
                "avg_return_pct",
                "win_rate_pct",
                "sharpe_ratio",
                "max_drawdown_pct",
                "alpha",
            ):
                row[key] = r.get(key)
        strategies.append(row)

    benchmarks = []
    for entry in benchmark_results:
        row = {"benchmark": entry.get("benchmark"), "code": entry.get("code")}
        if error := _backtest_error(entry):
            row["error"] = error
        else:
            r = entry.get("result") or {}
            for key in ("total_return_pct", "avg_return_pct", "sharpe_ratio", "max_drawdown_pct"):
                row[key] = r.get(key)
        benchmarks.append(row)

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "codes_count": len(codes),
        "total_days": total_days,
        "holding_days": holding_days,
        "top_n": top_n,
        "has_result": any(_has_valid_result(entry) for entry in strategy_results),
        "strategies": strategies,
        "benchmarks": benchmarks,
    }


def main() -> None:
    parser = create_parser(description="多股票回测 + 基准对比")
    parser.add_argument("--codes", help="逗号分隔股票代码列表（默认使用行业池）")
    parser.add_argument("--top", type=int, default=5, help="每个时间点持有股票数")
    parser.add_argument("--holding-days", type=int, default=5)
    parser.add_argument("--total-days", type=int, default=60)
    parser.add_argument("--strategies", default="balanced,ma_volume_momentum", help="逗号分隔策略列表")
    parser.add_argument("--output", help="报告输出路径（默认打印到 stdout）")
    parser.add_argument(
        "--update-validation",
        action="store_true",
        help="将有效结果写入跨池验证历史，未做时间样本外验证",
    )
    parser.add_argument(
        "--pool-type",
        default="default",
        choices=["default", "large"],
        help="本次回测的池类型标识（default=全量 sector 池 / large=跨板块大票池），"
        "写入 validation JSON 供双池联合判定",
    )
    parser.add_argument(
        "--require-all-pools",
        action="store_true",
        help="（v1.23.1 起为默认行为，本标志仅保留兼容）多池联合判定："
        "所有池指标达标且实际名单通过重合度核验才算跨池通过",
    )
    args = parser.parse_args()

    # P1-22（2026-11-30 审查）：`-j` 成功时 stdout 只能是 JSON。
    # 进度与 markdown 正文在 JSON 模式下一律写 stderr。
    json_mode = bool(args.json_output)

    def _progress(*parts, **kwargs):
        stream = sys.stderr if json_mode else sys.stdout
        kwargs.setdefault("flush", True)
        print(*parts, file=stream, **kwargs)

    codes = load_codes(args.codes, args.pool_type)
    strategies = [s.strip() for s in args.strategies.split(",") if s.strip()]

    _progress(f"📊 股票池: {len(codes)} 只")
    _progress(f"🎯 策略: {', '.join(strategies)}")
    _progress(f"⏱️  回测窗口: {args.total_days} 日 / 持有 {args.holding_days} 日 / top {args.top}")
    _progress()

    strategy_results = []
    for sname in strategies:
        _progress(f"⏳ 跑策略 {sname} ...")
        result = run_one_strategy(
            sname,
            codes,
            top_n=args.top,
            holding_days=args.holding_days,
            total_days=args.total_days,
        )
        strategy_results.append(result)
        if error := _backtest_error(result):
            _progress(f"   回测失败 {error}")
        else:
            r = result["result"]
            _progress(f"   ✅ 总收益 {r['total_return_pct']:.2f}%, 胜率 {r['win_rate_pct']:.1f}%")

    benchmark_results = []
    for code, name in BENCHMARKS:
        _progress(f"⏳ 跑基准 {name}({code}) ...")
        result = run_benchmark(code, name, total_days=args.total_days, holding_days=args.holding_days)
        benchmark_results.append(result)
        if error := _backtest_error(result):
            _progress(f"   回测失败 {error}")
        else:
            r = result["result"]
            _progress(f"   ✅ 总收益 {r['total_return_pct']:.2f}%")

    report = format_report(
        strategy_results,
        benchmark_results,
        codes,
        total_days=args.total_days,
        holding_days=args.holding_days,
    )

    summary = build_json_summary(
        strategy_results,
        benchmark_results,
        codes,
        total_days=args.total_days,
        holding_days=args.holding_days,
        top_n=args.top,
    )

    if args.output:
        out_path = PKG_ROOT / args.output
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
        _progress(f"\n📝 报告已写入: {args.output}")
    elif json_mode:
        # markdown 是给人看的正文，JSON 模式下不占 stdout
        print("\n" + report, file=sys.stderr)
    else:
        print("\n" + report)

    if json_mode:
        if not summary["has_result"]:
            summary["error"] = "多股票回测无有效结果（全部策略回测失败或 K 线不足）"
            summary["error_code"] = "no_data"
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        if not summary["has_result"]:
            sys.exit(1)
    elif not summary["has_result"]:
        print("❌ 多股票回测无有效结果（全部策略回测失败或 K 线不足）", file=sys.stderr)
        sys.exit(1)

    if args.update_validation:
        _update_validation(
            strategy_results,
            n_codes=len(codes),
            pool_type=args.pool_type,
            require_all_pools=args.require_all_pools,
            # P1-22（2026-12-01 第五轮）：`-j` 成功时 stdout 只能是 JSON。
            # 此前写侧进度直接用 print() 打到 stdout，`-j --update-validation`
            # 会在 JSON 后追加 "📝 更新 ..." 等文本，破坏 stdout JSON 契约
            # （实测 `json.loads` 报 Extra data）。json_mode 下改走 stderr。
            json_mode=json_mode,
        )


def _update_validation(
    strategy_results: list[dict],
    *,
    n_codes: int,
    pool_type: str = "default",
    universe_fingerprint: str = "",
    require_all_pools: bool = False,
    json_mode: bool = False,
) -> None:
    """只记录有效结果。旧请求指纹和 require_all_pools 参数仅保留调用兼容。"""

    def _log(message):
        print(message, file=sys.stderr if json_mode else sys.stdout, flush=True)

    _log("更新 data/strategy_oos_validation.json ...")
    for row in strategy_results:
        name = row.get("strategy")
        if not name:
            continue
        if error := _backtest_error(row):
            _log(f"   {name} 回测失败，跳过落盘。{error}")
            continue
        result = row["result"]
        size, members = _effective_universe(row)
        if size != n_codes:
            _log(f"   {name} 真实入池 {size if size is not None else '未知'} 只（请求 {n_codes} 只）")
        record = save_oos_result(
            name,
            win_rate_pct=result["win_rate_pct"],
            n_stocks=size,
            total_return_pct=result["total_return_pct"],
            pool_type=pool_type,
            universe_fingerprint=_universe_fingerprint(members),
            effective_universe_codes=members,
            extra={
                key: result[key] for key in ("sharpe_ratio", "max_drawdown_pct") if is_finite_number(result.get(key))
            },
        )
        fingerprints = " / ".join(
            f"{pool}={detail.get('universe_fingerprint') or '缺失'}"
            for pool, detail in record["pools"].items()
            if isinstance(detail, dict)
        )
        _log(f"   池指纹: {fingerprints}")
        _log(f"   {name} {record['validation_status']}，{record['validation_note']}")


if __name__ == "__main__":
    main()
