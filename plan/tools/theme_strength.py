#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块多周期强度（同花顺行业指数）——判断主题是「启动/主升/退潮」。

数据源：akshare 同花顺行业指数历史（stock_board_industry_index_ths）+ 沪深 300 日线（sina）。
输出：每个行业 1/5/10/20 日涨幅、20 日相对沪深 300 超额、趋势判定。
用于每日盘后判断「主线是否延续」，补充 sector_summary 只看当日涨跌的不足。

用法（项目根目录）：
    python3 plan/tools/theme_strength.py
    python3 plan/tools/theme_strength.py --sectors 电机,自动化设备,影视院线
    python3 plan/tools/theme_strength.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta

DEFAULT_SECTORS = ["电机", "自动化设备", "旅游及酒店", "影视院线", "IT服务", "半导体", "银行", "煤炭开采加工"]


def _ret(closes: list[float], n: int) -> float | None:
    if len(closes) <= n or closes[-1 - n] == 0:
        return None
    return (closes[-1] / closes[-1 - n] - 1) * 100


def fetch_sector(sector: str, start: str, end: str) -> dict:
    import akshare as ak

    df = ak.stock_board_industry_index_ths(symbol=sector, start_date=start, end_date=end)
    closes = [float(x) for x in df["收盘价"].tolist()]
    dates = [str(x) for x in df["日期"].tolist()]
    return {
        "sector": sector,
        "last_date": dates[-1] if dates else "",
        "close": closes[-1] if closes else None,
        "ret_1d_pct": _ret(closes, 1),
        "ret_5d_pct": _ret(closes, 5),
        "ret_10d_pct": _ret(closes, 10),
        "ret_20d_pct": _ret(closes, 20),
        "series_closes": closes,
    }


def fetch_benchmark(start: str, end: str) -> dict:
    import akshare as ak

    df = ak.index_zh_daily_sina(symbol="sh000300")
    df = df[(df["date"].astype(str) >= start.replace("-", "")) | (df["date"].astype(str) >= start)]
    closes = [float(x) for x in df["close"].tolist()]
    # 取与行业指数同口径的最近 21 个收盘
    closes = closes[-22:]
    return {
        "name": "沪深300",
        "ret_1d_pct": _ret(closes, 1),
        "ret_5d_pct": _ret(closes, 5),
        "ret_10d_pct": _ret(closes, 10),
        "ret_20d_pct": _ret(closes, 20),
    }


def classify(row: dict, bench: dict) -> str:
    r5, r20 = row.get("ret_5d_pct"), row.get("ret_20d_pct")
    exc20 = (r20 - bench["ret_20d_pct"]) if (r20 is not None and bench.get("ret_20d_pct") is not None) else None
    if r5 is None or r20 is None:
        return "数据不足"
    if r5 > 3 and (exc20 or 0) > 3:
        return "主升"
    if r5 > 1 and (exc20 or 0) > 0:
        return "启动/延续"
    if r5 < -3 and r20 < 0:
        return "退潮"
    if r20 < 0 and r5 > 0:
        return "超跌反弹"
    return "震荡"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="板块多周期强度")
    ap.add_argument("--sectors", default=",".join(DEFAULT_SECTORS), help="行业列表，逗号分隔")
    ap.add_argument("--days", type=int, default=45, help="回溯自然日（默认 45）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    sectors = [s.strip() for s in args.sectors.split(",") if s.strip()]
    end = date.today()
    start = end - timedelta(days=args.days)
    s_start, s_end = start.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    bench = {}
    try:
        bench = fetch_benchmark(start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    except Exception as e:  # 基准失败不阻塞
        print(f"⚠️ 基准指数获取失败: {e}", file=sys.stderr)

    rows = []
    for sec in sectors:
        try:
            rows.append(fetch_sector(sec, s_start, s_end))
        except Exception as e:
            rows.append({"sector": sec, "error": str(e)[:120]})
    for r in rows:
        if "error" not in r:
            r["vs_bench_20d_pct"] = round(r["ret_20d_pct"] - bench["ret_20d_pct"], 2) if (r.get("ret_20d_pct") is not None and bench.get("ret_20d_pct") is not None) else None
            r["judge"] = classify(r, bench) if bench else "-"
            r.pop("series_closes", None)

    if args.json:
        print(json.dumps({"as_of": end.isoformat(), "benchmark": bench, "rows": rows}, ensure_ascii=False, indent=1))
        return 0

    last_dates = sorted({r.get("last_date", "") for r in rows if r.get("last_date")})
    data_date = last_dates[-1] if last_dates else end.isoformat()
    lag_note = ""
    if data_date and data_date < end.isoformat():
        lag_note = f"（数据截至 {data_date}，日线可能滞后 1 个交易日）"
    print(f"📊 板块多周期强度  {data_date}{lag_note}（同花顺行业指数，基准沪深300）")
    print("-" * 96)
    print(f"{'行业':<12}{'1日%':>8}{'5日%':>8}{'10日%':>8}{'20日%':>8}{'20日超额':>10}  判定")
    for r in rows:
        if "error" in r:
            print(f"{r['sector']:<12}⚠️ {r['error']}")
            continue
        def f(v):
            return f"{v:+.2f}" if isinstance(v, (int, float)) else "-"
        print(f"{r['sector']:<12}{f(r['ret_1d_pct']):>8}{f(r['ret_5d_pct']):>8}{f(r['ret_10d_pct']):>8}"
              f"{f(r['ret_20d_pct']):>8}{f(r.get('vs_bench_20d_pct')):>10}  {r['judge']}")
    if bench:
        print("-" * 96)
        print(f"基准 沪深300：1日 {bench['ret_1d_pct']:+.2f}% / 5日 {bench['ret_5d_pct']:+.2f}% / 20日 {bench['ret_20d_pct']:+.2f}%")
    print("\n判定口径：5日>3%且20日超额>3%→主升；5日>1%且超额>0→启动/延续；5日<-3%且20日<0→退潮；20日<0且5日>0→超跌反弹。")
    print("数据源：akshare 同花顺行业指数 + 新浪指数。本工具为量化研判参考，不构成投资建议。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
