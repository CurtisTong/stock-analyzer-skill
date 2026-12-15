#!/usr/bin/env python3
"""
实时行情查询（多数据源自动切换）。
数据源: 腾讯 → 东方财富 → 新浪 → efinance → akshare → tushare → 通达信
用法:
  quote.py sh600989                       # 单只，表格输出
  quote.py sh600989,sz000807,sh518880     # 批量（≤15/批）
  quote.py @codes.txt                     # 从文件读代码
  quote.py -j sh600989                    # JSON 输出
  quote.py --sources                      # 显示可用数据源
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import argparse
from common import (
    split_codes,
    batchify,
    normalize_quote_code,
    parallel_map,
    err,
    DataError,
)
from common.cli_base import create_parser, emit_error, handle_errors
from data import get_quotes
from data.types import QuoteBatch


def fetch_batch(codes: list, use_cache: bool = True) -> list:
    """批量获取行情，返回 dict 列表（兼容旧接口）。"""
    quotes = get_quotes(codes, use_cache=use_cache)
    rows = [q.to_dict() for q in quotes]
    return QuoteBatch(rows, quotes.failures) if isinstance(quotes, QuoteBatch) else rows


def main():
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    parser = create_parser(description="实时行情查询（多数据源自动切换）")
    parser.add_argument("code", nargs="?", help="股票代码（如 sh600989）或 @codes.txt 文件路径")
    parser.add_argument(
        "--json-envelope",
        action="store_true",
        help="JSON 输出加 {data_quality, rows} 信封（默认裸数组，向后兼容）",
    )
    args = parser.parse_args()
    if args.debug:
        import os

        os.environ["STOCK_DEBUG"] = "1"

    if args.sources:
        from fetchers import get_quote_fetchers

        fetchers = get_quote_fetchers()
        print("可用行情数据源:")
        for f in fetchers:
            print(f"  - {f.name} (优先级 {f.priority})")
        return

    if not args.code:
        err("用法: quote.py <代码|@文件> [-j|--json] [--sources]")

    codes = [normalize_quote_code(c) for c in split_codes(args.code)]
    if not codes:
        err("未提供代码")

    from common import data_quality as dq

    from data.config import get_quote_cache_ttl

    codes = list(dict.fromkeys(codes))
    records = fetch_batch(codes, use_cache=not args.no_cache)
    payload = dq.envelope_rows(records, codes=codes, requested_count=len(codes), staleness_ttl=get_quote_cache_ttl())
    all_records = payload["rows"]
    if not all_records:
        message = f"未获取到任何行情数据（{', '.join(codes[:5])}{'…' if len(codes) > 5 else ''}）"
        if args.json_output and args.json_envelope:
            print(json.dumps({**payload, "error": message, "error_code": "no_data"}, ensure_ascii=False, indent=2))
        elif not args.json_output:
            print(dq.render_header(payload["data_quality"]))
        emit_error(message, args.json_output and not args.json_envelope, code="no_data")
    if args.json_output:
        print(json.dumps(payload if args.json_envelope else all_records, ensure_ascii=False, indent=2, allow_nan=False))
        return

    print(dq.render_header(payload["data_quality"]))
    missing = payload["data_quality"]["missing_codes"]
    if missing:
        print("缺少有效报价：" + "、".join(missing))

    print(f"{'代码':<10} {'名称':<10} {'现价':>8} {'涨跌%':>7} {'PE':>7} {'换手%':>6} {'市值亿':>8}")
    print("-" * 60)
    for r in all_records:
        fields = ("price", "change_pct", "pe", "turnover", "total_cap")
        values = [r[key] if r.get(key) is not None else "-" for key in fields]
        print(
            f"{r['code']:<10} {r.get('name') or '-':<10} "
            + " ".join(f"{value:>{width}}" for value, width in zip(values, (8, 7, 7, 6, 8)))
        )


if __name__ == "__main__":
    with handle_errors():
        main()
