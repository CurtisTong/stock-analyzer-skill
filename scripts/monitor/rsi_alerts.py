"""RSI 事件提醒（P3）。

把 `technical.rsi.rsi_events` 的边沿事件转成可推送的提醒文本。
只负责"生成提醒 + 调 NotificationManager.send"，不内嵌任何通道逻辑。
"""

from typing import Any

from technical.rsi import rsi_events

# 需要推送的事件类型 -> 中文标签
_EVENT_LABELS = {
    "oversold_enter": "RSI 进入超卖区（需确认，不单独买入）",
    "divergence_bottom_confirmed": "RSI 底背离确认（辅助看多）",
    "trend_pullback_enter": "RSI 趋势回调（需 T+1 确认）",
    "overbought_enter": "RSI 进入超买区（仅短线避险，非中期卖出）",
    "divergence_top_confirmed": "RSI 顶背离确认（不追高，不作卖出信号）",
    "oversold_exit": "RSI 超卖解除",
    "overbought_exit": "RSI 超买解除",
}


def build_rsi_alerts(
    code: str,
    closes: list,
    *,
    config: dict | None = None,
    events: list | None = None,
    board: str = "",
    is_st: bool = False,
    bars: list | None = None,
) -> list[dict]:
    """把 RSI 事件转成提醒列表。

    Args:
        code: 股票代码
        closes: 收盘价序列（按时间升序）
        config: RSI 配置（可选）
        events: 预计算事件（可选；为空时内部调用 rsi_events）
        board/is_st/bars: 失真与数据质量判定所需的板块/ST/K线信息

    Returns:
        [{"code", "type", "title", "index", "value", "confirmed_at", "lag",
          "distorted", "degraded"}]

        提醒与技术报告共用事件的失真/质量标记：连续涨跌停或 RSI 触 100/0 时，
        标题显式追加失真警示，避免"报告有警告、提醒没有"导致误操作。
    """
    if events is None:
        events = rsi_events(closes, config=config, code=code, board=board, is_st=is_st, bars=bars)
    alerts = []
    for event in events:
        label = _EVENT_LABELS.get(event.get("type", ""))
        if not label:
            continue
        distorted = bool(event.get("distorted"))
        degraded = list(event.get("degraded") or [])
        title = f"{code} {label}"
        caveats = []
        if distorted:
            caveats.append("失真警示：反转信号不可靠")
        if degraded:
            caveats.append("数据降级")
        if caveats:
            title += f"（{'；'.join(caveats)}）"
        alerts.append(
            {
                "code": code,
                "type": event["type"],
                "title": title,
                "index": event.get("index"),
                "value": event.get("value"),
                "confirmed_at": event.get("confirmed_at"),
                "lag": event.get("lag", 0),
                "distorted": distorted,
                "degraded": degraded,
            }
        )
    return alerts


def format_rsi_alert(alerts: list[dict], *, name: str = "") -> tuple[str, str]:
    """把提醒列表格式化为 (title, content)。无提醒返回 ("", "")。"""
    if not alerts:
        return "", ""
    code = alerts[0].get("code", "")
    title = f"RSI 事件提醒：{name or code}"
    lines = []
    if any(a.get("distorted") for a in alerts):
        lines.append("⚠️ 失真警示：连续涨跌停或 RSI 触及 100/0，反转信号不可靠")
    if any(a.get("degraded") for a in alerts):
        lines.append("⚠️ 数据降级：复权/预热不足，RSI 结论可信度下降")
    for alert in alerts[:6]:
        lines.append(f"- {alert['title']}（值 {alert.get('value')}，确认延迟 {alert.get('lag', 0)} 根）")
    return title, "\n".join(lines)


def send_rsi_alerts(
    manager: Any,
    code: str,
    closes: list,
    *,
    name: str = "",
    config: dict | None = None,
    events: list | None = None,
    board: str = "",
    is_st: bool = False,
    bars: list | None = None,
) -> int:
    """生成并发送 RSI 提醒；返回发送条数（无事件返回 0）。

    manager 需提供 `send(title, content)`（NotificationManager 兼容）。
    """
    alerts = build_rsi_alerts(code, closes, config=config, events=events, board=board, is_st=is_st, bars=bars)
    title, content = format_rsi_alert(alerts, name=name)
    if not title:
        return 0
    manager.send(title, content)
    return len(alerts)


__all__ = ["build_rsi_alerts", "format_rsi_alert", "send_rsi_alerts"]
