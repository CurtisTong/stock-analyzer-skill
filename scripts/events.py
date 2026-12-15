#!/usr/bin/env python3
"""个股事件日历查询。

查询指定股票的近期事件（财报披露、解禁、分红、增减持、违规、业绩预告），用于 stock 分析时附加事件提醒。

用法：
  python3 scripts/events.py sh600519              # 查询近 30 日事件
  python3 scripts/events.py sh600519 --days 60    # 查询近 60 日事件
  python3 scripts/events.py sh600519 -j           # JSON 输出
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from data.event import EVENT_REASONS, EVENT_TYPES, get_events
from common.cli_base import create_parser, emit_error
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
            direction = {"increase": "增持", "decrease": "减持", "unchanged": "持股不变"}.get(
                item.get("direction"), "方向未知"
            )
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

    lines.append(f"\n🎯 {events['summary']}")
    return "\n".join(lines)


def _data_quality_payload(events: dict) -> dict:
    from common import data_quality as dq

    quality = events.get("data_quality") or {}
    if not events.get("event_status") and quality:
        return {"events": events, "data_quality": quality}
    statuses = events.get("event_status", {})
    failed = [kind for kind in EVENT_TYPES if statuses.get(kind, {}).get("status") not in ("ok", "empty", "partial")]
    degraded = [kind for kind in EVENT_TYPES if statuses.get(kind, {}).get("status") == "partial"]
    if quality.get("status") == "degraded" and not failed and not degraded:
        degraded = list(EVENT_TYPES)
    payload = dq.envelope(
        {"events": events},
        required=tuple(EVENT_TYPES),
        failed=failed,
        degraded=degraded,
    )
    payload["data_quality"] = {**quality, **payload["data_quality"]}
    return payload


def main():
    parser = create_parser(description="个股事件日历查询")
    parser.add_argument("code", help="股票代码（如 sh600519）")
    parser.add_argument("--days", type=int, default=30, help="查询天数（默认 30）")
    parser.add_argument(
        "--json-envelope",
        action="store_true",
        help="将事件对象放入 events 字段，与 data_quality 并列",
    )
    args = parser.parse_args()
    args.code = normalize_quote_code(args.code)

    events = get_events(args.code, args.days, probe_invalid_code=True)

    from common import data_quality as dq

    payload = _data_quality_payload(events)
    error = None
    if payload["data_quality"]["status"] == "failed":
        failed_domains = payload["data_quality"].get("failed_domains") or []
        detail = ", ".join(failed_domains) or "全部数据域失败"
        error = f"事件取数失败：{args.code} 无有效事件数据（{detail}）"
    if args.json_output:
        output = payload if args.json_envelope else {**events, "data_quality": payload["data_quality"]}
        if error:
            output.update(error=error, error_code="no_data")
        print(json.dumps(output, ensure_ascii=False, indent=2))
    else:
        header = dq.render_header(payload["data_quality"])
        reasons = dict.fromkeys(
            EVENT_REASONS.get(info["reason"], "未获取")
            for info in events.get("event_status", {}).values()
            if "reason" in info
        )
        print(f"{header} · {'、'.join(reasons)}" if reasons else header)
        print(format_events_text(events))
    if error:
        # stdout 已保留六类事件的诊断信息，统一错误出口仅写 stderr 并非零退出。
        emit_error(error, json_output=False)


if __name__ == "__main__":
    main()
