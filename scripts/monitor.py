#!/usr/bin/env python3
"""
数据源健康检查和缓存监控。
用法:
  python3 scripts/monitor.py              # 完整健康检查
  python3 scripts/monitor.py --cache      # 缓存状态
  python3 scripts/monitor.py --sources    # 数据源配置状态（enabled+熔断；**不探活**）
  python3 scripts/monitor.py --probe      # 真实探活：quote/kline/finance 各打一次真实请求
  python3 scripts/monitor.py --cleanup    # 清理过期缓存
  python3 scripts/monitor.py --json   # 输出结构化 JSON 日志
  python3 scripts/monitor.py -j       # 同上（-j/--json/--log-json 等价）
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import CACHE_DIR, cache_cleanup
from common.exceptions.silent_fallback import log_silent_fallback


def check_cache_status() -> dict:
    """检查缓存目录状态。返回结构化数据。"""
    result = {
        "total_files": 0,
        "total_size_kb": 0.0,
        "expired_files": 0,
        "by_prefix": {},
    }
    if not CACHE_DIR.exists():
        return result

    files = list(CACHE_DIR.glob("*.cache"))
    total_size = sum(f.stat().st_size for f in files)
    expired = sum(1 for f in files if time.time() - f.stat().st_mtime > 21600)

    result["total_files"] = len(files)
    result["total_size_kb"] = round(total_size / 1024, 1)
    result["expired_files"] = expired

    # 按前缀统计
    prefixes: dict[str, int] = {}
    for f in files:
        prefix = f.name.split("_")[0] if "_" in f.name else "other"
        prefixes[prefix] = prefixes.get(prefix, 0) + 1
    result["by_prefix"] = prefixes

    return result


def check_sources() -> dict:
    """检查数据源可用性，返回健康度矩阵。"""
    from fetchers import get_quote_fetchers, get_kline_fetchers, get_finance_fetchers

    domains = {
        "quote": get_quote_fetchers(),
        "kline": get_kline_fetchers(),
        "finance": get_finance_fetchers(),
    }

    result = {}
    for domain, fetchers in domains.items():
        domain_result = []
        for f in fetchers:
            cb = f.circuit_breaker
            domain_result.append(
                {
                    "name": f.name,
                    "priority": f.priority,
                    "available": f.is_available(),
                    "state": cb.state.value,
                    "failure_count": cb.failure_count,
                    "last_failure": cb.last_failure_time,
                }
            )
        result[domain] = domain_result

    return result


def check_probe() -> dict:
    """真实探活：对 quote / kline / finance 各打一次真实取数，返回可用性与耗时。

    2026-11-30 review §6.1 P1-2：``--sources`` 只读 `enabled + 熔断器状态`
    （新进程恒 CLOSED），腾讯 K 线恒 501、akshare 恒 AttributeError 时仍全绿，
    而 `skills/_shared/references/guardrails.md` 却指示 LLM 用它"探活"。
    本函数是**唯一**回答"这个源现在能不能出数"的入口（显式 --probe 才走网络）。
    """
    import time

    results: dict = {}
    from finance import fetch as fetch_finance
    from kline import fetch as fetch_kline
    from quote import fetch_batch

    steps = {
        "quote": lambda: fetch_batch(["sh600519"], use_cache=False),
        "kline": lambda: fetch_kline("sh600519", 240, 5, use_cache=False),
        "finance": lambda: fetch_finance("sh600519", use_cache=False),
    }
    for domain, fn in steps.items():
        started = time.time()
        try:
            payload = fn()
            rows = len(payload) if isinstance(payload, (list, tuple)) else (1 if payload else 0)
            source = ""
            if isinstance(payload, (list, tuple)) and payload:
                first = payload[0]
                if isinstance(first, dict):
                    source = str(first.get("source") or "")
                elif isinstance(first, (list, tuple)) and first:
                    source = str(getattr(first[0], "source", "") or "")
                else:
                    source = str(getattr(first, "source", "") or "")
            results[domain] = {
                "ok": rows > 0,
                "elapsed_s": round(time.time() - started, 2),
                "rows": rows,
                "source": source,
                "error": "" if rows > 0 else "empty（无数据）",
            }
        except Exception as e:  # noqa: BLE001 - 探活需报告任意失败原因
            log_silent_fallback(f"monitor.check_probe.{domain}", e)
            results[domain] = {
                "ok": False,
                "elapsed_s": round(time.time() - started, 2),
                "rows": 0,
                "source": "",
                "error": f"{type(e).__name__}: {e}"[:240],
            }
    ok_count = sum(1 for v in results.values() if v["ok"])
    return {
        "probed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "domains": results,
        "summary": {"total": len(results), "ok": ok_count, "failed": len(results) - ok_count},
    }


def format_probe(report: dict) -> str:
    """格式化真实探活结果。"""
    lines = [f"🔎 真实探活（{report['probed_at']}）"]
    lines.append("=" * 64)
    lines.append(f"  {'数据域':<10}{'结果':<8}{'耗时':<10}{'数据源':<12}说明")
    lines.append("-" * 64)
    for domain, info in report["domains"].items():
        status = "✅ ok" if info["ok"] else "❌ 失败"
        note = f"{info['rows']} 行" if info["ok"] else info["error"]
        lines.append(f"  {domain:<10}{status:<8}{info['elapsed_s']:<10}{info['source']:<12}{note}")
    summary = report["summary"]
    lines.append("-" * 64)
    lines.append(f"  合计: {summary['ok']}/{summary['total']} 可用，{summary['failed']} 失败")
    if summary["failed"]:
        lines.append("  ⚠️ 存在不可用数据域：依赖该域的分析会降级，请按错误原因换源或稍后重试")
    return "\n".join(lines)


def format_sources_table(sources: dict) -> str:
    """格式化数据源表格（配置状态，不探活）。"""
    lines = []
    for domain, fetchers in sources.items():
        lines.append(f"=== {domain} 数据源 ===")
        lines.append(f"{'名称':<25} {'优先级':>6} {'状态':<8} {'失败次数':>8} {'熔断状态':<10}")
        lines.append("-" * 65)
        for f in fetchers:
            status = "✅" if f["available"] else "❌"
            state_label = {"closed": "正常", "open": "熔断", "half_open": "试探"}.get(f["state"], f["state"])
            lines.append(f"  {f['name']:<23} {f['priority']:>6} {status:<8} {f['failure_count']:>8} {state_label:<10}")
        lines.append("")
    return "\n".join(lines)


def check_risk_groups() -> dict:
    """风控面冷却状态（403 封禁 / 连续网络失败触发的整组短时冷却）。"""
    from common.risk_group import stats as risk_group_stats

    return risk_group_stats()


def format_risk_groups(risk: dict) -> str:
    """格式化风控面状态为人类可读文本。"""
    lines = []
    cooling = risk.get("cooling") or {}
    failures = risk.get("consecutive_failures") or {}
    if not cooling and not failures:
        lines.append("  所有风控面正常（无冷却、无连续失败）")
        return "\n".join(lines)
    lines.append(f"  冷却窗口 {risk.get('cooldown')}s · 网络失败阈值 " f"{risk.get('network_failure_threshold')} 次")
    for group, remaining in sorted(cooling.items()):
        lines.append(f"  ⏸ {group}: 冷却中，剩余 {remaining}s")
    for group, count in sorted(failures.items()):
        lines.append(f"  ⚠ {group}: 连续网络失败 {count} 次（未达阈值）")
    return "\n".join(lines)


def check_source_scores() -> dict:
    """数据源五维评分（可靠/性能/可用/质量/合规）。"""
    from common.source_scoring import score_all, summarize

    scores = score_all()
    return {"summary": summarize(scores), "scores": scores}


def format_source_scores(report: dict) -> str:
    """格式化评分摘要（完整表格见 scripts/source_scores.py）。"""
    summary = report["summary"]
    scores = report["scores"]
    if not scores:
        return "  （无可评分数据源）"
    lines = [f"  共 {summary['count']} 个数据源 · 平均 {summary['average']} 分"]
    if summary["sampled_count"]:
        grades = summary["grades"]
        lines.append(
            f"  等级分布: A={grades['A']} B={grades['B']} C={grades['C']} D={grades['D']}"
            f"（有采样 {summary['sampled_count']} 个）"
        )
        if summary["attention"]:
            lines.append(f"  需关注: {', '.join(summary['attention'][:8])}")
    else:
        lines.append("  本进程尚无请求采样：可靠/性能按中性分，可用/质量/合规按真实状态")
    lines.append("  最低 3 个:")
    for item in sorted(scores, key=lambda x: x["total"])[:3]:
        grade = item["grade"] if item.get("sampled") else "·"
        lines.append(f"    [{grade}] {item['provider']}: {item['total']} 分")
    lines.append("  完整评分: python3 scripts/source_scores.py --details")
    return "\n".join(lines)


def run_health_check(log_json: bool = False) -> None:
    """完整健康检查。"""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    cache_info = check_cache_status()
    sources_info = check_sources()
    risk_info = check_risk_groups()
    score_info = check_source_scores()

    # 统计
    total_fetchers = sum(len(v) for v in sources_info.values())
    available_fetchers = sum(1 for v in sources_info.values() for f in v if f["available"])
    failed_fetchers = total_fetchers - available_fetchers

    result = {
        "timestamp": timestamp,
        "cache": cache_info,
        "sources": sources_info,
        "risk_groups": risk_info,
        "source_scores": score_info,
        "summary": {
            "total_fetchers": total_fetchers,
            "available": available_fetchers,
            "failed": failed_fetchers,
            "cache_files": cache_info["total_files"],
            "cache_size_kb": cache_info["total_size_kb"],
        },
    }

    if log_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"🔍 stock-analyzer-skill 健康检查 ({timestamp})\n")

        print("--- 缓存状态 ---")
        print(f"  文件数: {cache_info['total_files']}")
        print(f"  总大小: {cache_info['total_size_kb']} KB")
        print(f"  过期数: {cache_info['expired_files']}")
        if cache_info["by_prefix"]:
            print("  按类型分布:")
            for prefix, count in sorted(cache_info["by_prefix"].items()):
                print(f"    {prefix}: {count} 个")

        print(f"\n--- 数据源配置状态（{available_fetchers}/{total_fetchers} enabled 且未熔断）---")
        print("    ⚠️ 这是配置状态，不代表端点可用；真实探活用 `python3 scripts/monitor.py --probe`")
        print(format_sources_table(sources_info))

        print("--- 风控面冷却 ---")
        print(format_risk_groups(risk_info))

        print("--- 数据源评分 ---")
        print(format_source_scores(score_info))

        print("--- 行业阈值配置 ---")
        thresholds_path = Path(__file__).resolve().parent / "data" / "industry_thresholds.json"
        if thresholds_path.exists():
            thresholds = json.loads(thresholds_path.read_text(encoding="utf-8"))
            industries = [k for k in thresholds.keys() if not k.startswith("_")]
            print(f"  已配置 {len(industries)} 个行业: {', '.join(industries)}")
        else:
            print("  ⚠ 行业阈值配置文件不存在")

        print("\n✅ 健康检查完成")


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 解析器（独立函数便于测试直接断言参数契约，不触发缓存清理）。

    docs/code-review-2026-11-27.md §4.11 P2：本脚本同样被
    skills/_shared/references/guardrails.md（`monitor.py --sources --json`）
    直接调用，但此前只注册了 ``--json/--log-json``，``monitor.py -j`` →
    argparse rc=2。这里补 ``-j`` 并保留 ``--json`` / ``--log-json`` 两个历史
    写法（dest 仍是 log_json，语义不变：输出结构化 JSON 日志）。
    """
    parser = argparse.ArgumentParser(description="数据源健康检查和缓存监控")
    parser.add_argument("--cache", action="store_true", help="显示缓存状态")
    parser.add_argument(
        "--sources",
        action="store_true",
        help="显示数据源配置状态（enabled+熔断，不探活；探活用 --probe）",
    )
    parser.add_argument("--probe", action="store_true", help="真实探活 quote/kline/finance（真实网络请求）")
    parser.add_argument("--cleanup", action="store_true", help="清理过期缓存")
    parser.add_argument(
        "-j",
        "--json",
        "--log-json",
        action="store_true",
        dest="log_json",
        help="输出结构化 JSON 日志（推荐 -j/--json，--log-json 已废弃）",
    )
    return parser


def main() -> None:
    from common.cache import cleanup_tmp_files, cleanup_by_size

    cleanup_tmp_files()
    cleanup_by_size(max_size_mb=500)  # 启动时惰性清理超限缓存

    args = build_parser().parse_args()

    if args.cache:
        cache_info = check_cache_status()
        if args.log_json:
            print(json.dumps(cache_info, ensure_ascii=False, indent=2))
        else:
            print(f"缓存文件数: {cache_info['total_files']}")
            print(f"缓存总大小: {cache_info['total_size_kb']} KB")
            print(f"过期文件数: {cache_info['expired_files']}")
            if cache_info["by_prefix"]:
                print("\n按类型分布:")
                for prefix, count in sorted(cache_info["by_prefix"].items()):
                    print(f"  {prefix}: {count} 个")
    elif args.probe:
        report = check_probe()
        if args.log_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(format_probe(report))
    elif args.sources:
        sources_info = check_sources()
        if args.log_json:
            print(json.dumps(sources_info, ensure_ascii=False, indent=2))
        else:
            print(format_sources_table(sources_info))
    elif args.cleanup:
        cleaned = cache_cleanup()
        # review §4.11：此前 -j 只覆盖真健康检查/cache/sources 三条分支，
        # --cleanup 在 JSON 模式下仍打中文行（"接受却忽略"）。补齐 JSON 分支。
        if args.log_json:
            print(json.dumps({"cleaned_files": cleaned}, ensure_ascii=False, indent=2))
        else:
            print(f"已清理 {cleaned} 个过期缓存文件")
    else:
        run_health_check(log_json=args.log_json)


if __name__ == "__main__":
    main()
