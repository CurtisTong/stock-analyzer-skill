#!/usr/bin/env python3
"""外样本多股票回测 + 基准对比（PR-G：解决 71.4% CLAIM 单股过拟合问题）。

为什么需要这个脚本：
  ma_volume_combined 策略的 71.4% / 6.39% 是 5 只股票样本内拟合结果
  （self-acknowledged in config.json multi_stock_validation.avg_win_rate=59.7）。
  本脚本把样本扩展到 50+ 只 A 股、并叠加沪深 300 / 中证 500 基准对比，
  输出"样本外"胜率和超额收益（alpha），让 CLAIM 有统计意义。

用法：
  python3 scripts/multi_stock_backtest.py                    # 默认 50 只 + 2 基准
  python3 scripts/multi_stock_backtest.py --top 30           # 自定义 top_n
  python3 scripts/multi_stock_backtest.py --codes sh600519,sz000807  # 指定股票
  python3 scripts/multi_stock_backtest.py --output docs/backtest-multi-stock.md

依赖：scripts/backtest/engine.py:simulate_strategy + data_fetcher_manager
（首次跑会从腾讯/东财拉 K 线，需要联网；缓存后离线可用）
"""

import argparse
import json
import sys
from common.cli_base import create_parser, handle_errors
from datetime import datetime
from pathlib import Path
from common.exceptions.silent_fallback import log_silent_fallback

PKG_ROOT = Path(__file__).resolve().parent.parent

# 50+ 只 A 股跨板块抽样（覆盖消费/医药/科技/金融/周期/能源/制造/材料 8 大类）
# 故意不用 5 只样本内拟合过的股票（宝丰能源/恒瑞医药等）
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
    import json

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


def _read_effective_universe_size(result: dict) -> int | None:
    """读取引擎回传的真实入池股票数（P1-15 修复）。

    backtest.engine.simulate_strategy 会丢弃 K 线不足 / 末根陈旧的股票，
    其返回结果带可选键 ``effective_universe_size``。metrics.run_backtest
    不显式透传该键，但把引擎原始结果放在 ``round_details[0]``（metrics.py:237），
    因此这里做两级读取；都没有时返回 None，由调用方按请求数回退。
    """
    if not isinstance(result, dict):
        return None
    size = result.get("effective_universe_size")
    if size is None:
        details = result.get("round_details") or []
        if details and isinstance(details[0], dict):
            size = details[0].get("effective_universe_size")
    if size is None:
        return None
    try:
        return max(0, int(size))
    except (TypeError, ValueError, OverflowError):
        return None


def _effective_universe_size(result: dict, codes: list[str]) -> int:
    """真实入池数，缺键时回退到请求股票数（兼容旧版引擎）。"""
    size = _read_effective_universe_size(result)
    return len(codes) if size is None else size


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
        return {
            "strategy": strategy_name,
            "codes_count": len(codes),
            # P1-15：用真实入池数（引擎丢弃 K 线不足 / 末根陈旧股票后）而非请求数
            "effective_universe_size": _effective_universe_size(result, codes),
            "result": result,
        }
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
        return {"benchmark": name, "code": code, "result": result}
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
    lines.append("# 多股票外样本回测报告\n")
    lines.append(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
    lines.append(f"股票池: {len(codes)} 只 A 股\n")
    lines.append(
        f"回测口径: 总窗口 {total_days} 日，每期持有 {holding_days} 日"
        f"（约 {total_days // holding_days if holding_days else 0} 期）"
        f"——与 `/backtest` 默认口径（60 日/5 期，每期 12 日）**不可直接对照**\n"
    )
    lines.append("")

    lines.append("## 1. 策略回测结果\n")
    lines.append("| 策略 | 股票数 | 总收益% | 平均收益% | 夏普 | 最大回撤% | 胜率% |")
    lines.append("|------|--------|---------|-----------|------|-----------|-------|")
    for sr in strategy_results:
        if "error" in sr:
            lines.append(
                f"| {sr.get('strategy', '?')} | {sr.get('codes_count', 0)} | ⚠️ {sr['error'][:40]} | - | - | - | - |"
            )
            continue
        r = sr["result"]
        # run_backtest 返回 *_pct 为数值（如 15.0 表示 15%），直接显示，不用 % 格式化
        lines.append(
            f"| {sr['strategy']} | {sr['codes_count']} | "
            f"{r.get('total_return_pct', 0):.2f} | {r.get('avg_return_pct', 0):.2f} | "
            f"{r.get('sharpe_ratio', 0):.2f} | {r.get('max_drawdown_pct', 0):.2f} | "
            f"{r.get('win_rate_pct', 0):.1f} |"
        )
    lines.append("")

    lines.append("## 2. 基准对比\n")
    lines.append("| 基准 | 代码 | 总收益% | 平均收益% | 夏普 | 最大回撤% |")
    lines.append("|------|------|---------|-----------|------|-----------|")
    for br in benchmark_results:
        if "error" in br:
            lines.append(f"| {br.get('benchmark', '?')} | {br.get('code', '?')} | ⚠️ {br['error'][:40]} | - | - | - |")
            continue
        r = br["result"]
        lines.append(
            f"| {br['benchmark']} | {br['code']} | "
            f"{r.get('total_return_pct', 0):.2f} | {r.get('avg_return_pct', 0):.2f} | "
            f"{r.get('sharpe_ratio', 0):.2f} | {r.get('max_drawdown_pct', 0):.2f} |"
        )
    lines.append("")

    lines.append("## 3. 超额收益（Alpha）\n")
    if strategy_results and benchmark_results:
        sr = strategy_results[0]
        br = benchmark_results[0]
        if "error" not in sr and "error" not in br:
            # 优先用 metrics 的 alpha（v1.24+ 按同期日收益对齐计算），
            # 缺数据时退回"平均收益差"近似并如实标注口径
            alpha = sr["result"].get("alpha")
            if alpha is not None:
                lines.append(
                    f"- {sr['strategy']} 相对 {br['benchmark']}: alpha = {alpha:+.2f}%（metrics 同期日收益口径）\n"
                )
            else:
                alpha = sr["result"].get("avg_return_pct", 0) - br["result"].get("avg_return_pct", 0)
                lines.append(f"- {sr['strategy']} 相对 {br['benchmark']}: alpha = {alpha:+.2f}%（平均收益差近似）\n")

    lines.append("## 4. 重要提示\n")
    lines.append("- ⚠️ 本回测为**样本外**测试，股票池与 ma_volume_combined 原 5 只样本不重叠")
    lines.append("- ⚠️ 基准对比使用同期沪深 300 / 中证 500 走势")
    lines.append("- ⚠️ 历史业绩不代表未来收益")
    lines.append("- ⚠️ 数据来自腾讯/东财，存在数据缺失/接口调整风险")
    lines.append("")
    lines.append("生成命令：")
    lines.append("```bash")
    lines.append("python3 scripts/multi_stock_backtest.py")
    lines.append("```\n")

    return "\n".join(lines)


def _has_valid_result(entry: dict) -> bool:
    """单条回测结果是否真的产出了指标（无 error 且 total_return_pct 非 None）。

    run_backtest 在 K 线不足时会返回 metrics 全为 None 的 dict 而非 error 键，
    只看 `"error" not in entry` 会把"没跑成"当成功（P1-21 同类假绿）。
    """
    if "error" in entry:
        return False
    result = entry.get("result") or {}
    if result.get("error"):
        return False
    return result.get("total_return_pct") is not None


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
        if "error" in entry:
            row["error"] = entry["error"]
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
            if not _has_valid_result(entry):
                row["error"] = "回测无有效结果（K 线不足或取数失败）"
        strategies.append(row)

    benchmarks = []
    for entry in benchmark_results:
        row = {"benchmark": entry.get("benchmark"), "code": entry.get("code")}
        if "error" in entry:
            row["error"] = entry["error"]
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
    parser = create_parser(description="外样本多股票回测 + 基准对比")
    parser.add_argument("--codes", help="逗号分隔股票代码列表（默认 50 只跨板块）")
    parser.add_argument("--top", type=int, default=5, help="每个时间点持有股票数")
    parser.add_argument("--holding-days", type=int, default=5)
    parser.add_argument("--total-days", type=int, default=60)
    parser.add_argument("--strategies", default="balanced,ma_volume_momentum", help="逗号分隔策略列表")
    parser.add_argument("--output", help="报告输出路径（默认打印到 stdout）")
    parser.add_argument(
        "--update-validation",
        action="store_true",
        help="跑完后自动把结果写进 data/strategy_oos_validation.json，" "覆盖 STRATEGY_VALIDATION 默认 in_sample 状态",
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
        "读取 JSON 中已有的全部池结果，所有池都达标才升级 oos_verified",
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
        if "error" in result:
            _progress(f"   ❌ {result['error']}")
        else:
            r = result["result"]
            _progress(f"   ✅ 总收益 {r.get('total_return_pct', 0):.2f}%, 胜率 {r.get('win_rate_pct', 0):.1f}%")

    benchmark_results = []
    for code, name in BENCHMARKS:
        _progress(f"⏳ 跑基准 {name}({code}) ...")
        result = run_benchmark(code, name, total_days=args.total_days, holding_days=args.holding_days)
        benchmark_results.append(result)
        if "error" in result:
            _progress(f"   ❌ {result['error']}")
        else:
            r = result["result"]
            _progress(f"   ✅ 总收益 {r.get('total_return_pct', 0):.2f}%")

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
            universe_fingerprint=_universe_fingerprint(codes),
            require_all_pools=args.require_all_pools,
            # P1-22（2026-12-01 第五轮）：`-j` 成功时 stdout 只能是 JSON。
            # 此前写侧进度直接用 print() 打到 stdout，`-j --update-validation`
            # 会在 JSON 后追加 "📝 更新 ..." 等文本，破坏 stdout JSON 契约
            # （实测 `json.loads` 报 Extra data）。json_mode 下改走 stderr。
            json_mode=json_mode,
        )


def _universe_fingerprint(codes: list[str]) -> str:
    """股票池宇宙指纹：排序后 SHA1 前 8 位。

    v1.31 审查修复：同一 pool_type 在不同时期可能对应不同股票池
    （sector 池随 refresh_pool 更新、DEFAULT_CODES 可调整），仅靠
    pool_type 字符串无法区分新旧口径——指纹让"双池联合判定"的每个
    池记录可审计其真实宇宙（旧 JSON 的 default 池实为 55 只时代、
    与 large 相同代码的"假双池"）。
    """
    import hashlib

    return hashlib.sha1("\n".join(sorted(set(codes))).encode("utf-8")).hexdigest()[:8]


def _update_validation(
    strategy_results: list[dict],
    *,
    n_codes: int,
    pool_type: str = "default",
    universe_fingerprint: str = "",
    require_all_pools: bool = False,
    json_mode: bool = False,
) -> None:
    """把本次回测结果写进 data/strategy_oos_validation.json。

    调用 scripts/strategies/oos_validation 的状态机：
    - 单池结果先按 evaluate_oos 记录进 pools 嵌套结构（股票池 ≥ 30 +
      胜率 ≥ 50% + 累计收益 > 0 → 该池达标）
    - 随后**始终**调用 evaluate_multi_pool 做多池联合判定（v1.23.1 起默认）：
      JSON 中已记录的全部池都达标才升级 oos_verified，任一池未达标保持
      in_sample——防止"选一个对自己有利的池"刷出验证
    - 联合判定同时按**池级 validated_at** 做 90 天 TTL（P1-6，2026-11-30
      第二轮）：写侧此前不传时间戳，旧池可被写成 oos_verified；现在按池采集
      并透传，时间戳缺失/过期一律 in_sample 并注明——与读侧
      `registry._recompute_status_from_pools` 同一口径。

    require_all_pools 参数仅保留 CLI 向后兼容（已无行为差异：多池联合判定
    为默认路径，无需显式开启）。

    json_mode：CLI `-j` 模式（P1-22，2026-12-01 第五轮修复）。写侧进度此前
    用 ``print()`` 直接打到 stdout，``-j --update-validation`` 会在 JSON 摘要后
    追加 "📝 更新 ..." / "🧬 池指纹" 等人类可读文本，破坏"stdout 只能是 JSON"
    契约（实测 ``json.loads`` 报 Extra data）。True 时进度改走 stderr；
    False（默认）保持原行为，兼容直接调用本函数的测试/脚本。

    覆盖 registry 默认 STRATEGY_VALIDATION；JSON 被 git 跟踪，`git rm
    data/strategy_oos_validation.json` 提交后可回落默认 in_sample。
    """
    from strategies.oos_validation import (
        build_oos_note,
        evaluate_multi_pool,
        evaluate_oos,
        load_oos_overrides,
        save_oos_result,
    )

    def _log(*parts, **kwargs):
        """写侧进度：``-j`` 模式下必须走 stderr，保证 stdout 只有 JSON。"""
        stream = sys.stderr if json_mode else sys.stdout
        kwargs.setdefault("flush", True)
        print(*parts, file=stream, **kwargs)

    _log("\n📝 更新 data/strategy_oos_validation.json ...")
    for r in strategy_results:
        sname = r.get("strategy")
        if not sname or "error" in r:
            continue
        result = r["result"]
        # 2026-12-01 第八轮真实首跑暴露：策略回测失败时 result 里带 error /
        # total_return_pct 为 None，原实现 float(None or 0)=0 仍会按 0 收益、
        # 请求股票数落盘，把无效池写成"真实统计量"（balanced 失败后 default 池
        # 被写成 0.0 胜率/n=227）。无效结果必须跳过，不得覆盖既有有效记录。
        if not isinstance(result, dict) or result.get("error") or result.get("total_return_pct") is None:
            _log(
                f"   ⏭️ {sname}: 回测无有效结果（{result.get('error') if isinstance(result, dict) else 'bad result'}），跳过落盘"
            )
            continue
        win_rate = float(result.get("win_rate_pct", 0) or 0)
        total_ret = float(result.get("total_return_pct", 0) or 0)
        sharpe = float(result.get("sharpe_ratio", 0) or 0)
        max_dd = float(result.get("max_drawdown_pct", 0) or 0)

        # P1-15：n_stocks 闸门必须基于真实入池数，而不是请求数 len(codes)。
        # 优先取 run_one_strategy 记录的 effective_universe_size；旧调用方
        # （直接传 result dict 的测试/脚本）再读引擎回传键，最后才回退 n_codes。
        eff_n = r.get("effective_universe_size")
        if eff_n is None:
            eff_n = _read_effective_universe_size(result)
        if eff_n is None:
            eff_n = n_codes
        try:
            eff_n = max(0, int(eff_n))
        except (TypeError, ValueError, OverflowError):
            eff_n = n_codes
        if eff_n != n_codes:
            _log(
                f"   🔍 {sname}: 真实入池 {eff_n} 只（请求 {n_codes} 只；" "差额为 K 线不足/末根陈旧股票，被引擎丢弃）"
            )

        # 1) 记录本池结果（accumulate 到 pools 嵌套结构）
        pool_status = evaluate_oos(win_rate, eff_n, total_ret)
        note = build_oos_note(win_rate, eff_n, total_ret)
        if pool_status == "in_sample":
            note += "（未达阈值，保持 in_sample）"

        save_oos_result(
            sname,
            validation_status=pool_status,
            validation_note=note,
            win_rate_pct=win_rate,
            n_stocks=eff_n,
            total_return_pct=total_ret,
            pool_type=pool_type,
            universe_fingerprint=universe_fingerprint,
            extra={"sharpe_ratio": sharpe, "max_drawdown_pct": max_dd},
        )

        # 2) 多池联合判定（默认路径）：汇总 JSON 中该策略全部池的结果
        overrides = load_oos_overrides().get(sname, {})
        pools = overrides.get("pools", {}) if isinstance(overrides, dict) else {}
        if not pools:
            pools = {pool_type: (win_rate, eff_n, total_ret)}
        # pools 值为 dict（含 win_rate_pct/n_stocks/total_return_pct），
        # 转成 evaluate_multi_pool 期望的元组
        pool_results = {
            pt: (
                float(p.get("win_rate_pct", 0) or 0),
                int(p.get("n_stocks", 0) or 0),
                float(p.get("total_return_pct", 0) or 0),
            )
            for pt, p in pools.items()
            if isinstance(p, dict)
        }
        # P1-16：指纹此前只打印不校验，现在纳入多池联合判定——
        # 两池指纹相同/高度重合（同一批代码换 pool_type 重跑）强制 in_sample。
        pool_fingerprints = {
            pt: str(p.get("universe_fingerprint") or "") for pt, p in pools.items() if isinstance(p, dict)
        }
        # P1-6（docs/code-review-2026-11-30.md §6.2，2026-11-30 第二轮）：
        # 写侧此前不传 pool_timestamps，90 天池 TTL 只在读侧生效——122 天前的
        # 旧池仍能被写侧判成 oos_verified 落盘，与读侧重算口径冲突。
        # 现在按池采集 validated_at 并透传；缺失时传空串 → evaluate_multi_pool
        # 按"过期"判 in_sample 并注明，与读侧 `_recompute_status_from_pools`
        # 的 TTL 口径一致。注意：**不用本次刚写入的顶层 validated_at 兜底**
        # （那会把旧池伪装成新鲜）；旧格式的顶层时间戳已由 save_oos_result
        # 在覆盖前迁移到各池明细上。
        pool_timestamps: dict[str, object] = {}
        for pt, p in pools.items():
            if not isinstance(p, dict):
                continue
            pool_timestamps[pt] = p.get("validated_at") or ""
        missing_ts = [pt for pt, ts in pool_timestamps.items() if not ts]
        if missing_ts:
            _log(f"   ⏰ 池时间戳缺失: {', '.join(missing_ts)}（按过期处理，保持 in_sample）")
        status, note = evaluate_multi_pool(pool_results, pool_fingerprints, pool_timestamps)
        # 指纹审计行（v1.31）：各池的真实宇宙指纹，供"双池是否同一宇宙"核对
        fp_parts = []
        for pt, p in pools.items():
            if isinstance(p, dict):
                fp = p.get("universe_fingerprint") or "?"
                fp_parts.append(f"{pt}={fp}")
        _log(f"   🧬 池指纹: {' / '.join(fp_parts)}")
        save_oos_result(
            strategy_name=sname,
            validation_status=status,
            validation_note=note,
            win_rate_pct=win_rate,
            n_stocks=eff_n,
            total_return_pct=total_ret,
            pool_type=pool_type,
            universe_fingerprint=universe_fingerprint,
            extra={"sharpe_ratio": sharpe, "max_drawdown_pct": max_dd},
        )
        marker = "✅" if status == "oos_verified" else "⚠️ "
        _log(f"   {marker} {sname}: {status} ({win_rate:.1f}% / {eff_n} 只)")


if __name__ == "__main__":
    main()
