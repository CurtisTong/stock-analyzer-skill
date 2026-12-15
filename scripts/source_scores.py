#!/usr/bin/env python3
"""数据源评分：按五维给各数据源打分（只读，不改变 failover 顺序）。

用法:
  python3 scripts/source_scores.py                 # 全部数据源评分表
  python3 scripts/source_scores.py --domain quote  # 只看某个数据域
  python3 scripts/source_scores.py --json          # 结构化输出（供脚本消费）
  python3 scripts/source_scores.py --details       # 附 C/D 级的扣分理由

评分口径见 docs/developer-guide.md「数据源评分」与
scripts/common/source_scoring.py 的模块文档。

说明：指标来自本进程内的 MetricsCollector。单次命令运行时通常还没有采样，
此时可靠性/性能给中性分（70），可用性/质量/合规仍按真实状态计算。要让分数
反映线上表现，可在长驻进程（如 portfolio-web / screener）运行一段时间后再查，
或用 `python3 scripts/monitor.py` 观察同一套指标。
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common.source_scoring import score_all, summarize  # noqa: E402

_DIMENSION_LABELS = {
    "reliability": "可靠",
    "performance": "性能",
    "availability": "可用",
    "quality": "质量",
    "compliance": "合规",
}


def format_table(scores: list[dict]) -> str:
    """把评分结果格式化为对齐表格。"""
    if not scores:
        return "（无可评分数据源）"
    header = (
        f"{'评级':<4} {'总分':>6} {'数据源':<12} {'域':<22} "
        f"{'可靠':>6} {'性能':>6} {'可用':>6} {'质量':>6} {'合规':>6} {'样本':>6}"
    )
    lines = [header, "-" * len(header)]
    for item in scores:
        dims = item["dimensions"]
        domains = ",".join(item.get("domains") or [])
        if len(domains) > 21:
            domains = domains[:18] + "..."
        grade = item["grade"] if item.get("sampled") else "·"
        lines.append(
            f"{grade:<4} {item['total']:>6.1f} {item['provider']:<12} {domains:<22} "
            f"{dims['reliability']:>6.1f} {dims['performance']:>6.1f} "
            f"{dims['availability']:>6.1f} {dims['quality']:>6.1f} "
            f"{dims['compliance']:>6.1f} {item['samples']:>6}"
        )
    return "\n".join(lines)


def format_details(scores: list[dict]) -> str:
    """附上 C/D 级数据源的扣分理由（便于定位该调哪个 source）。"""
    weak = [item for item in scores if item.get("sampled") and item["grade"] in ("C", "D")]
    if not weak:
        return ""
    lines = ["", "--- 需关注（C/D 级）---"]
    for item in weak:
        lines.append(f"[{item['grade']}] {item['provider']}（{item['total']} 分）")
        for reason in item["reasons"]:
            lines.append(f"    - {reason}")
    return "\n".join(lines)


def build_report(domain: str | None = None) -> dict:
    """构造评分报告（JSON 友好，供 CLI / monitor / 测试复用）。"""
    scores = score_all(domain)
    return {
        "domain": domain,
        "summary": summarize(scores),
        "scores": scores,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="数据源五维评分")
    parser.add_argument("--domain", help="只看某个数据域（quote/kline/finance/...）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--details", action="store_true", help="附 C/D 级扣分理由")
    parser.add_argument("--min-grade", choices=("A", "B", "C", "D"), help="只显示该等级及以下")
    args = parser.parse_args()

    report = build_report(args.domain)
    scores = report["scores"]

    if args.min_grade:
        order = {"A": 0, "B": 1, "C": 2, "D": 3}
        limit = order[args.min_grade]
        scores = [item for item in scores if order[item["grade"]] >= limit]
        report["scores"] = scores

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    summary = report["summary"]
    print(f"📊 数据源评分（{summary['count']} 个）· 平均 {summary['average']} 分")
    if summary["sampled_count"]:
        grades = summary["grades"]
        print(
            f"   等级分布: A={grades['A']} B={grades['B']} C={grades['C']} D={grades['D']}"
            f"（有采样 {summary['sampled_count']} 个）"
        )
        if summary["attention"]:
            print(f"   需关注: {', '.join(summary['attention'][:8])}")
    else:
        print("   本进程尚无请求采样：评级显示为 ·，可靠/性能按中性分计入，")
        print("   可用/质量/合规按真实状态计算（长时间运行后再查更准）。")
    print()
    print(format_table(scores))
    if args.details:
        details = format_details(scores)
        if details:
            print(details)


if __name__ == "__main__":
    main()
