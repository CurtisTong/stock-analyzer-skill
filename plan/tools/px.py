#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""无缓存实时行情（腾讯 qt.gtimg.cn 直连）。

用途：DSH 定时任务 / 盘中节点检查时，绕开 scripts/quote.py 的磁盘缓存
（盘前或行情源异常时 quote.py 可能返回上一时点缓存，把旧价当实时价）。
本工具只做一件事：直连腾讯行情接口，返回当前快照 + 数据时间，方便判断新鲜度。

用法（项目根目录执行）：
    python3 plan/tools/px.py sh601225,sz002648,sh000300
    python3 plan/tools/px.py --json sh601225,sz002648

输出字段：代码 名称 现价 涨跌% 今开 最高 最低 成交额(亿) 换手% 量比 数据时间
说明：腾讯接口对 A 股/指数均支持；批量建议 ≤60 个代码。仅标准库。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime

UA = "Mozilla/5.0"
REFERER = "https://gu.qq.com/"
URL = "https://qt.gtimg.cn/q="
TIMEOUT = 12


def _fetch(codes: list[str]) -> dict[str, dict]:
    """直连腾讯行情，返回 {code: record}；失败抛 RuntimeError。"""
    out: dict[str, dict] = {}
    for i in range(0, len(codes), 60):
        chunk = codes[i:i + 60]
        url = URL + ",".join(chunk)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REFERER})
        try:
            raw = urllib.request.urlopen(req, timeout=TIMEOUT).read().decode("gbk", "ignore")
        except urllib.error.URLError as e:
            raise RuntimeError(f"腾讯行情请求失败: {e}") from e
        for line in raw.strip().split(";"):
            m = re.match(r'v_(\w+)="(.*)"', line.strip())
            if not m:
                continue
            code, payload = m.group(1), m.group(2)
            f = payload.split("~")
            if len(f) < 50:
                continue
            out[code] = {
                "code": code,
                "name": f[1],
                "price": _num(f[3]),
                "prev_close": _num(f[4]),
                "open": _num(f[5]),
                "high": _num(f[33]),
                "low": _num(f[34]),
                "change_pct": _num(f[32]),
                "amount_yi": round(_num(f[37]) / 1e4, 2) if _num(f[37]) is not None else None,
                "turnover_pct": _num(f[38]),
                "volume_ratio": _num(f[49]),
                "pe": _num(f[39]),
                "time": _fmt_time(f[30]),
                "raw_time": f[30],
                "is_trading": _is_trading_now(f[30]),
            }
    return out


def _num(text: str):
    try:
        v = float(text)
        return v if v != 0 or text.strip() in ("0", "0.0") else None
    except (TypeError, ValueError):
        return None


def _fmt_time(raw: str) -> str:
    """20261209113456 -> 2026-12-09 11:34:56"""
    if len(raw) == 14 and raw.isdigit():
        return f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]} {raw[8:10]}:{raw[10:12]}:{raw[12:14]}"
    return raw


def _is_trading_now(raw_time: str) -> bool:
    """用行情时间戳与本机时间判断快照是否属于今天（粗判，不做交易日历）。"""
    if len(raw_time) != 14:
        return False
    try:
        return raw_time[:8] == datetime.now().strftime("%Y%m%d")
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="无缓存实时行情（腾讯直连）")
    parser.add_argument("codes", help="代码列表，逗号分隔，如 sh601225,sz002648")
    parser.add_argument("--json", action="store_true", help="JSON 输出")
    args = parser.parse_args(argv)

    codes = [c.strip() for c in args.codes.split(",") if c.strip()]
    if not codes:
        print("错误：至少需要一个代码", file=sys.stderr)
        return 2
    try:
        data = _fetch(codes)
    except RuntimeError as e:
        print(f"⚠️ {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(list(data.values()), ensure_ascii=False, indent=1))
        return 0

    print(f"{'代码':<10}{'名称':<10}{'现价':>9}{'涨跌%':>8}{'今开':>9}{'最高':>9}{'最低':>9}{'额(亿)':>9}{'换手%':>7}{'量比':>6}  数据时间")
    print("-" * 106)
    for c in codes:
        r = data.get(c)
        if not r:
            print(f"{c:<10}⚠️ 行情缺失")
            continue
        def f(v, nd=2):
            return f"{v:.{nd}f}" if isinstance(v, (int, float)) else "-"
        print(f"{r['code']:<10}{r['name']:<10}{f(r['price']):>9}{f(r['change_pct']):>8}"
              f"{f(r['open']):>9}{f(r['high']):>9}{f(r['low']):>9}{f(r['amount_yi']):>9}"
              f"{f(r['turnover_pct']):>7}{f(r['volume_ratio']):>6}  {r['time']}")
    missing = [c for c in codes if c not in data]
    if missing:
        print(f"\n⚠️ 缺失: {', '.join(missing)}")
    print("\n数据源: 腾讯 qt.gtimg.cn（无缓存直连）｜ 本工具为量化研判参考，不构成投资建议。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
