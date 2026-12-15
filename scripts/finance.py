#!/usr/bin/env python3
"""
财务数据查询（多数据源自动切换）。
数据源: 东方财富 → efinance → akshare
用法:
  finance.py SH600989                       # 单只，默认最近 4 季
  finance.py SH600989 --periods 8           # 取最近 8 期（full/debate 推荐）
  finance.py -c SH600989,SZ000807           # 批量
  finance.py -j SH600989                    # JSON 输出
  finance.py --sources                      # 显示可用数据源
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
from business.finance_quality import finance_report
from common import data_quality as dq, normalize_finance_code, parallel_map
from common.cli_base import attach_disclaimer, create_parser, emit_error, handle_errors
from data import get_finance


def fetch(code: str, use_cache: bool = True, periods: int = 4) -> list:
    """返回最近 N 期财务数据（dict 列表，兼容旧接口）。

    Args:
        code: 股票代码
        use_cache: 是否使用磁盘缓存
        periods: 返回期数（默认 4；full/debate 模式调用方传 8）
    """
    records, _meta = get_finance(code, use_cache=use_cache, periods=periods)
    return [r.to_dict() for r in records]


def render_table(records: list) -> str:
    if not records:
        return "(无数据)"
    fields = [
        ("eps", "每股收益"),
        ("roe", "ROE%"),
        ("total_revenue", "营收亿"),
        ("parent_net_profit", "归母净利亿"),
        ("deducted_net_profit", "扣非亿"),
        ("revenue_yoy", "营收同比%"),
        ("net_profit_yoy", "净利同比%"),
        ("deducted_np_yoy", "扣非同比%"),
        ("deducted_np_q_yoy", "扣非单季同比%"),
        ("gross_margin", "毛利率%"),
        ("net_margin", "净利率%"),
        ("debt_ratio", "负债率%"),
        ("bps", "每股净资产"),
        ("ocf_per_share", "每股现金流"),
        ("current_ratio", "流动比率"),
        ("quick_ratio", "速动比率"),
        ("revenue_qoq", "营收环比%"),
        ("profit_qoq", "净利环比%"),
    ]
    lines = []
    header = " | ".join(["报告期"] + [label for _, label in fields])
    lines.append(header)
    lines.append("-" * len(header))

    # None 表示"未披露"——渲染为 "-"（避免 None 字面量）
    def _fmt(v):
        return "-" if v is None else str(v)[:8]

    for r in records:
        period = r.get("report_date", "?")
        values = [_fmt(r.get(key)) for key, _ in fields]
        lines.append(" | ".join([period] + values))
    return "\n".join(lines)


def main():
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    parser = create_parser(description="财务数据查询（多数据源自动切换）")
    parser.add_argument("code", nargs="?", help="股票代码（如 SH600989）")
    parser.add_argument("-c", "--codes", help="批量代码（逗号分隔）")
    parser.add_argument(
        "--periods",
        type=int,
        default=4,
        help="返回期数（默认 4 季；full/debate 模式建议 8 季）",
    )
    parser.add_argument(
        "--json-envelope", action="store_true", help="附逐股财报期数、时效、来源和数据质量（与 -j 合用）"
    )
    args = parser.parse_args()
    if args.json_envelope and not args.json_output:
        parser.error("--json-envelope 需与 -j 合用")
    if args.periods < 1:
        parser.error("--periods 至少为 1")
    if args.sources:
        from fetchers import get_finance_fetchers

        fetchers = get_finance_fetchers()
        if args.json_output:
            print(json.dumps([{"name": f.name, "priority": f.priority} for f in fetchers], ensure_ascii=False))
        else:
            print("可用财务数据源:")
            for f in fetchers:
                print(f"  - {f.name} (优先级 {f.priority})")
        return

    raw_codes = (args.codes or args.code or "").split(",")
    codes = list(dict.fromkeys(normalize_finance_code(c.strip()) for c in raw_codes if c.strip()))
    if not codes:
        parser.error("请提供股票代码或使用 --codes 批量查询")

    def query(code):
        records, meta = get_finance(code, use_cache=not args.no_cache, periods=args.periods)
        return [record.to_dict() for record in records], meta

    results = parallel_map(query, codes, timeout=30) if len(codes) > 1 else {codes[0]: query(codes[0])}
    report = attach_disclaimer(finance_report(codes, results, args.periods))
    records = report["records"]
    if not records:
        message = f"未获取到财务数据（{', '.join(codes[:3])}）"
        if args.json_envelope:
            print(json.dumps({**report, "error": message, "error_code": "no_data"}, ensure_ascii=False, indent=2))
        elif not args.json_output:
            print(dq.render_header(report["data_quality"]))
        emit_error(message, args.json_output and not args.json_envelope)
    if args.json_output:
        print(json.dumps(report if args.json_envelope else records, ensure_ascii=False, indent=2, allow_nan=False))
        return

    print(dq.render_header(report["data_quality"]))
    for code, info in report["finance_meta"].items():
        source = info["source"] or "来源未记录"
        print(f"\n=== {code} · {source} · {info['distinct_periods']}/{args.periods} 期 ===")
        if info["reasons"]:
            print("，".join(info["reasons"]))
        if code in records:
            print(render_table(records[code]))


if __name__ == "__main__":
    with handle_errors():
        main()
