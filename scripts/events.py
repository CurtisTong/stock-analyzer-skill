#!/usr/bin/env python3
"""个股事件日历查询。

查询指定股票的近期事件（财报披露、解禁、分红、增减持、违规），用于 stock 分析时附加事件提醒。

用法：
  python3 scripts/events.py sh600519              # 查询近 30 日事件
  python3 scripts/events.py sh600519 --days 60    # 查询近 60 日事件
  python3 scripts/events.py sh600519 -j           # JSON 输出
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from data.event import get_events
from common.cli_base import create_parser, emit_error, handle_errors
from common import normalize_quote_code


def format_events_text(events: dict) -> str:
    """格式化事件为人类可读文本。"""
    lines = []
    lines.append(f"📅 近 {events['query_days']} 日事件日历 ({events['code']})")
    lines.append("")

    if events["earnings"]:
        lines.append("📊 财报披露:")
        for item in events["earnings"]:
            lines.append(f"  {item.get('disclosure_date', '?')} - {item.get('name', '?')} ({item.get('code', '?')})")
        lines.append("")

    if events["lockup"]:
        lines.append("🔓 限售解禁:")
        for item in events["lockup"]:
            cap = item.get("lift_market_cap", 0)
            cap_str = f"{cap:.1f}亿" if cap > 0 else "?"
            lines.append(f"  {item.get('free_date', '?')} - {item.get('name', '?')} 解禁市值 {cap_str}")
        lines.append("")

    if events["dividend"]:
        lines.append("💰 分红:")
        for item in events["dividend"]:
            bonus = item.get("bonus_per_share", 0)
            bonus_str = f"每股 {bonus:.4f} 元" if bonus > 0 else "?"
            lines.append(f"  {item.get('ex_date', '?')} - {item.get('name', '?')} {bonus_str}")
        lines.append("")

    if events.get("shareholder"):
        lines.append("👤 大股东增减持:")
        for item in events["shareholder"][:3]:  # 最多显示 3 条
            direction = "增持" if item.get("direction") == "increase" else "减持"
            ratio = item.get("change_ratio", 0)
            lines.append(f"  {item.get('end_date', '?')} - {item.get('holder_name', '?')} {direction} {ratio:+.2f}%")
        lines.append("")

    if events.get("violation"):
        lines.append("⚠️ 监管处罚:")
        for item in events["violation"][:3]:  # 最多显示 3 条
            lines.append(f"  {item.get('punish_date', '?')} - {item.get('reason', '?')[:30]}")
        lines.append("")

    if events.get("forecast"):
        lines.append("📋 业绩预告:")
        for item in events["forecast"][:3]:  # 最多显示 3 条
            ftype = item.get("forecast_type_raw", "") or item.get("forecast_type", "")
            # 利润区间转亿元展示
            pmin = item.get("profit_min")
            pmax = item.get("profit_max")
            cmin = item.get("change_min")
            cmax = item.get("change_max")
            profit_str = f"{pmin / 1e8:.2f}-{pmax / 1e8:.2f}亿" if pmin is not None and pmax is not None else "?"
            change_str = f"{cmin:+.0f}%-{cmax:+.0f}%" if cmin is not None and cmax is not None else "?"
            lines.append(
                f"  {item.get('notice_date', '?')} - {item.get('name', '?')} {ftype} "
                f"归母 {profit_str} 同比 {change_str}"
            )
            content = item.get("content", "")
            if content:
                lines.append(f"    {content[:80]}")
        lines.append("")

    has_events = any(
        events.get(k)
        for k in [
            "earnings",
            "lockup",
            "dividend",
            "shareholder",
            "violation",
            "forecast",
        ]
    )
    fetch_status = (events.get("data_quality") or {}).get("status", "ok")
    if not has_events:
        # P1-15（2026-11-30 审查）：取数失败/标的无效不得渲染成"无重大事件"。
        if fetch_status == "failed":
            lines.append("❌ 事件取数失败，无法判断是否有重大事件")
        elif fetch_status == "degraded":
            lines.append("⚠️ 部分事件数据域取数失败，无法判断是否有重大事件")
        else:
            lines.append(f"近 {events['query_days']} 日无重大事件")

    lines.append(f"\n🎯 {events['summary']}")
    return "\n".join(lines)


# 上次取数是否降级（P0-4b：空结果 ≠ 降级，解析/网络失败才算）
_LAST_DEGRADED: dict = {"reason": None}


def _data_quality_payload(events: dict) -> dict:
    from common import data_quality as dq

    quality = events.get("data_quality") or {}
    status = quality.get("status", "ok")
    reason = _LAST_DEGRADED.get("reason")
    failed = ("event",) if (reason or status == "failed") else ()
    degraded = ("event",) if status == "degraded" else ()
    return dq.envelope(
        {"events": events},
        required=("event",),
        field_map={"event": ()},
        failed=failed,
        degraded=degraded,
    )


def main():
    parser = create_parser(description="个股事件日历查询")
    parser.add_argument("code", help="股票代码（如 sh600519）")
    parser.add_argument("--days", type=int, default=30, help="查询天数（默认 30）")
    parser.add_argument(
        "--json-envelope",
        action="store_true",
        help="JSON 输出加 {data_quality} 信封（默认裸对象，向后兼容）",
    )
    args = parser.parse_args()
    args.code = normalize_quote_code(args.code)

    _LAST_DEGRADED["reason"] = None
    events = get_events(args.code, args.days, probe_invalid_code=True)

    fetch_quality = events.get("data_quality") or {}
    fetch_status = fetch_quality.get("status", "ok")
    # P1-15：全失败/标的无效 → 失败契约（JSON + 非 0），不得输出"无重大事件"假绿。
    if fetch_status == "failed":
        failed_domains = fetch_quality.get("failed_domains") or []
        detail = ", ".join(str(d) for d in failed_domains) or "全部数据域失败"
        emit_error(
            f"事件取数失败：{args.code} 无有效事件数据（{detail}）",
            args.json_output,
            code="no_data",
        )
    if fetch_status == "degraded":
        _LAST_DEGRADED["reason"] = "events.partial"

    from common import data_quality as dq

    payload = _data_quality_payload(events)
    if args.json_output:
        if args.json_envelope:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(events, ensure_ascii=False, indent=2))
    else:
        print(dq.render_header(payload["data_quality"]))
        print(format_events_text(events))


if __name__ == "__main__":
    main()
