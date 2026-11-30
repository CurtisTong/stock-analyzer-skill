"""
性能压测脚本：测量 screener / backtest 端到端耗时。

用法:
  python3 scripts/perf_bench.py screener --codes sh600519,sh600989 --rounds 3
  python3 scripts/perf_bench.py backtest --codes sh600519,sh600989 --rounds 3
  python3 scripts/perf_bench.py all
  python3 scripts/perf_bench.py all -j     # 结构化 JSON（等价 -j all）

JSON 契约（review-2026-11-27 §4.11 P1）：本脚本通过 create_parser 继承了全局
`-j/--json`，但此前 0 处 `if args.json_output`——`-j` 被**接受却忽略**。
现在输出 {command, codes, rounds, results:{screener|backtest:{...}}}，
且 JSON 模式把 screener/backtest 的进度打印重定向到 stderr（同 screener
的"进度降级"写法），保证 stdout 只有合法 JSON。
"""

import argparse
import contextlib
import json
import statistics
import sys
import time
from pathlib import Path
from typing import List
from common import normalize_quote_code
from common.cli_base import create_parser, handle_errors

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _parse_codes(s: str) -> List[str]:
    return [normalize_quote_code(c) for c in s.split(",")]


def bench_screener(codes: List[str], rounds: int) -> dict:
    """对每只股票跑 screener.analyze_code，测量耗时。"""
    from screener import analyze_code
    import argparse

    args = argparse.Namespace(
        min_amount=5000,
        min_cap=40,
        exclude_loss=False,
        no_regime=True,
        no_normalize=True,
    )
    durations = []
    for i in range(rounds):
        t0 = time.perf_counter()
        for code in codes:
            quote = {"code": code, "name": f"Stock-{code}"}
            analyze_code(quote, "balanced", args)
        t1 = time.perf_counter()
        durations.append(t1 - t0)
    return {
        "module": "screener.analyze_code",
        "codes": len(codes),
        "rounds": rounds,
        "total_seconds": round(sum(durations), 3),
        "avg_per_round": round(statistics.mean(durations), 3),
        "stdev": round(statistics.stdev(durations), 3) if len(durations) >= 2 else 0,
        "per_stock_ms": round(statistics.mean(durations) * 1000 / max(len(codes), 1), 2),
    }


def bench_backtest(codes: List[str], rounds: int) -> dict:
    """对每只股票跑 backtest.run_backtest，测量耗时。"""
    from backtest.metrics import run_backtest

    durations = []
    for i in range(rounds):
        t0 = time.perf_counter()
        result = run_backtest("balanced", codes, top_n=3, days=20, rounds=2)
        t1 = time.perf_counter()
        durations.append(t1 - t0)
        if "error" in result:
            return {
                "module": "backtest.run_backtest",
                "error": result["error"],
                "durations": [round(d, 3) for d in durations],
            }
    return {
        "module": "backtest.run_backtest",
        "codes": len(codes),
        "rounds": rounds,
        "total_seconds": round(sum(durations), 3),
        "avg_per_round": round(statistics.mean(durations), 3),
        "stdev": round(statistics.stdev(durations), 3) if len(durations) >= 2 else 0,
    }


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 解析器（抽出为函数，测试可直接断言参数契约）。"""
    parser = create_parser(description="性能压测")
    sub = parser.add_subparsers(dest="command")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--codes", default="sh600519,sh600989,sh600000,sh600036,sh601318")
    common.add_argument("--rounds", type=int, default=3)
    # 子命令侧 `-j`（default=SUPPRESS 不覆盖父解析器的全局 -j）：
    # `perf_bench.py all -j` 与 `-j all` 两种顺序等价。
    common.add_argument(
        "-j",
        "--json",
        action="store_true",
        dest="json_output",
        default=argparse.SUPPRESS,
        help="JSON 输出（等价全局 -j）",
    )

    sub.add_parser("all", parents=[common], help="跑所有压测")
    sub.add_parser("screener", parents=[common], help="压测 screener")
    sub.add_parser("backtest", parents=[common], help="压测 backtest")
    sub.add_parser("save", parents=[common], help="压测并保存到 JSON")
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    codes = _parse_codes(args.codes)
    json_output = bool(getattr(args, "json_output", False))

    if not args.command:
        parser.print_help()
        return

    # JSON 模式下把被压测模块（screener / backtest）的进度行降级到 stderr，
    # 否则 stdout 会被进度污染、不是合法 JSON（review §4.11 的 DIRTY 清单）。
    redirect = contextlib.redirect_stdout(sys.stderr) if json_output else contextlib.nullcontext()
    results = []
    with redirect:
        if args.command in ("screener", "all", "save"):
            results.append(("screener", bench_screener(codes, args.rounds)))
        if args.command in ("backtest", "all", "save"):
            results.append(("backtest", bench_backtest(codes, args.rounds)))

    payload = {
        "command": args.command,
        "codes": codes,
        "rounds": args.rounds,
        "results": dict(results),
    }

    saved_to = None
    if args.command == "save":
        from common import DATA_DIR, atomic_write_json
        from common.version import __version__
        from datetime import datetime

        out_path = Path(DATA_DIR) / "perf_benchmarks.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "version": __version__,
            "timestamp": datetime.now().isoformat(timespec="microseconds"),
            "codes": codes,
            "rounds": args.rounds,
            "results": dict(results),
        }
        atomic_write_json(out_path, record)
        saved_to = str(out_path)
        payload["saved_to"] = saved_to

    if json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    for name, r in results:
        print(f"\n[{name}]")
        if "error" in r:
            print(f"  ERROR: {r['error']}")
        else:
            for k, v in r.items():
                print(f"  {k}: {v}")

    if saved_to:
        print(f"\n✅ 基准已保存到 {saved_to}")


if __name__ == "__main__":
    main()
