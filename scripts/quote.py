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


def fetch_batch(codes: list, use_cache: bool = True) -> list:
    """批量获取行情，返回 dict 列表（兼容旧接口）。"""
    quotes = get_quotes(codes, use_cache=use_cache)
    return [q.to_dict() for q in quotes]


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

    # #16: 修复 parallel_map unhashable type: list
    # parallel_map 要求 item 可哈希，batch（list）不可哈希。
    # 直接用 get_quotes 一次性并发获取，无需手动分批。
    quotes = get_quotes(codes, use_cache=True)
    # get_quotes 返回 Quote 对象，需归一化为 dict 以兼容 JSON 序列化与表格字段索引
    all_records = [q.to_dict() for q in quotes] if quotes else fetch_batch(codes)

    from common import data_quality as dq

    def _envelope(records):
        """行情信封：按行情缓存 TTL 判陈旧（盘中 90s / 盘后 900s）。

        缓存命中路径不经过 DataFetcherManager，既没有降级链也没有胜出源，
        只有行上的 fetch_time 能说明"这个价有多旧"——不判它就会把旧价渲染成 ok。

        P1-4（2026-11-30 review §13.5-2）：把**请求侧代码**与总数透传给信封，
        让"未返回标的"计入 missing_rows、降级链按标的归属；否则失败标的
        （如 sh999999）的链会被贴到成功行上，missing_rows 恒 0。
        """
        from data.config import get_quote_cache_ttl

        return dq.envelope_rows(
            records,
            staleness_ttl=get_quote_cache_ttl(),
            codes=codes,
            requested_count=len(codes),
        )

    # P0-5：无数据不再是「打印 (无数据) + exit 0」——JSON 模式给合法错误对象，
    # 两种模式都以非 0 退出，下游才能区分"没取到"与"取到了空"。
    if not all_records:
        emit_error(
            f"未获取到任何行情数据（{', '.join(codes[:5])}{'…' if len(codes) > 5 else ''}）",
            args.json_output,
            code="no_data",
        )

    if args.json_output:
        if args.json_envelope:
            print(json.dumps(_envelope(all_records), ensure_ascii=False, indent=2))
        else:
            print(json.dumps(all_records, ensure_ascii=False, indent=2))
        return

    # P0-4b：数据完整性首行固定在任何标题与结论之前
    print(dq.render_header(_envelope(all_records)["data_quality"]))

    print(f"{'代码':<10} {'名称':<10} {'现价':>8} {'涨跌%':>7} {'PE':>7} {'换手%':>6} {'市值亿':>8}")
    print("-" * 60)
    for r in all_records:
        print(
            f"{r['code']:<10} {r['name']:<10} {r['price']:>8} {r['change_pct']:>7} {r['pe']:>7} {r['turnover']:>6} {r['total_cap']:>8}"
        )


if __name__ == "__main__":
    with handle_errors():
        main()
