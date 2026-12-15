#!/usr/bin/env python3
"""
K 线数据查询（多数据源自动切换）。
数据源: 新浪 → 东方财富 → 腾讯 → efinance → akshare → tushare → 通达信 → baostock → yfinance
用法:
  kline.py sh600989                       # 日 K，30 根
  kline.py sh600989 5 48                  # 5 分钟 K，48 根
  kline.py sh600989 240 30 -j             # JSON
  kline.py --sources                      # 显示可用数据源
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import json
import argparse
from common import normalize_quote_code, err, DataError
from common.cli_base import create_parser, emit_error, handle_errors
from data import get_kline


def fetch(symbol: str, scale: int, datalen: int, use_cache: bool = True) -> list:
    """获取 K 线数据，返回 dict 列表（兼容旧接口）。"""
    bars = get_kline(symbol, scale, datalen, use_cache=use_cache)
    return [b.to_dict() for b in bars]


def aggregate_klines(records: list, period: str = "week") -> list:
    """将日 K 线聚合为周 K 线（或月 K 线）。

    Args:
        records: 日 K 线 dict 列表，每条需含 day/open/high/low/close/volume 字段
        period: 聚合周期，"week" 按 ISO 周聚合，"month" 按月聚合

    Returns:
        聚合后的 K 线 dict 列表，包含 day/open/high/low/close/volume 字段
    """
    if not records:
        return []

    from datetime import datetime

    def _group_key(day_str: str) -> str:
        """按周期生成分组键。"""
        try:
            dt = datetime.strptime(day_str[:10], "%Y-%m-%d")
        except (ValueError, TypeError):
            return day_str[:8]  # fallback: 按前8位分组
        if period == "month":
            return dt.strftime("%Y-%m")
        # week: ISO 年-周号
        iso_year, iso_week, _ = dt.isocalendar()
        return f"{iso_year}-W{iso_week:02d}"

    groups = []
    current_key = None
    current_bars = []

    for r in records:
        day = r.get("day", "")
        key = _group_key(day)
        if key != current_key:
            if current_bars:
                groups.append(current_bars)
            current_bars = [r]
            current_key = key
        else:
            current_bars.append(r)

    # 最后一组必须加入，不能遗漏
    if current_bars:
        groups.append(current_bars)

    result = []
    for bars in groups:
        agg = {
            "day": bars[-1]["day"],  # 取最后一天的日期作为聚合日期
            "open": bars[0].get("open", 0),
            "high": max(b.get("high", 0) for b in bars),
            "low": min(b.get("low", float("inf")) for b in bars),
            "close": bars[-1].get("close", 0),
            "volume": sum(b.get("volume", 0) for b in bars),
        }
        result.append(agg)

    return result


def render_table(records: list) -> str:
    if not records:
        return "(无数据)"
    lines = []
    for record in records:
        d = {key: value if value is not None else "-" for key, value in record.items()}
        lines.append(
            f"{d['day']} | O:{d['open']:>7} H:{d['high']:>7} L:{d['low']:>7} C:{d['close']:>7} V:{d['volume']:>12}"
        )
    return "\n".join(lines)


def main():
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    parser = create_parser(description="K 线数据查询（多数据源自动切换）")
    parser.add_argument("symbol", nargs="?", help="股票代码（如 sh600989）")
    parser.add_argument(
        "scale",
        nargs="?",
        type=int,
        default=240,
        help="K 线周期（240=日，5=5分钟），默认 240",
    )
    parser.add_argument("datalen", nargs="?", type=int, default=30, help="数据条数，默认 30")
    # #10: 添加 --days 别名，兼容用户直觉（等价于 datalen 位置参数）
    parser.add_argument("--days", type=int, default=None, help="数据条数别名（等价于 datalen）")
    parser.add_argument(
        "--json-envelope",
        action="store_true",
        help="JSON 输出加 {data_quality, rows} 信封（默认裸数组，向后兼容）",
    )
    args = parser.parse_args()

    # --days 覆盖 datalen 位置参数
    if args.days is not None:
        args.datalen = args.days

    if args.sources:
        from fetchers import get_kline_fetchers

        fetchers = get_kline_fetchers()
        print("可用 K 线数据源:")
        for f in fetchers:
            print(f"  - {f.name} (优先级 {f.priority})")
        return

    if not args.symbol:
        err("用法: kline.py <symbol> [scale=240] [datalen=30] [-j|--json]")

    symbol = normalize_quote_code(args.symbol)
    # --no-cache 曾经是空开关（只在 cli_base 声明、无人消费），这里真正接上
    records = fetch(symbol, args.scale, args.datalen, use_cache=not args.no_cache)
    from common import data_quality as dq

    if not records and not args.json_envelope and args.json_output:
        emit_error(f"未获取到 {symbol} 的 K 线数据", args.json_output, code="no_data")
    if args.json_output and not args.json_envelope:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return

    bad = sum(not dq.usable_price(row.get("close")) for row in records)
    payload = dq.envelope(
        {"rows": records},
        code=symbol,
        required=("kline",),
        failed=("kline",) if bad == len(records) else (),
        degraded=("kline",) if bad else (),
        row_stats={"kline": (bad, len(records))},
    )
    if not records:
        message = f"未获取到 {symbol} 的 K 线数据"
        if args.json_output:
            print(json.dumps({**payload, "error": message, "error_code": "no_data"}, ensure_ascii=False, indent=2))
        else:
            print(dq.render_header(payload["data_quality"]))
        emit_error(message, False, code="no_data")
    if args.json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(dq.render_header(payload["data_quality"]))
        print(render_table(records))


if __name__ == "__main__":
    with handle_errors():
        main()
