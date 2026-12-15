"""事件日历数据获取入口。

用法:
    from data.event import get_events

    events = get_events("sh600519", days=30)

分别查询六类事件并保留各自的覆盖状态，避免未查到数据时误报无事件。
"""

import sys
from pathlib import Path

# 直接运行本脚本时补齐 scripts/ 到 import 路径（供 common / fetchers 等同级包）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import BaseFetcher, fetch_with_breaker, LazyFetcherRegistry
from common.exceptions.silent_fallback import log_silent_fallback


def _get_event_fetchers_import():
    """fetcher 导入工厂函数。"""
    from fetchers import get_event_fetchers

    return get_event_fetchers()


_registry = LazyFetcherRegistry(_get_event_fetchers_import)


EVENT_TYPES = {
    "earnings": "财报披露",
    "lockup": "解禁",
    "dividend": "分红",
    "shareholder": "股东增减持",
    "violation": "违规",
    "forecast": "业绩预告",
}
_FETCHER_TYPES = {
    "earnings_calendar": "earnings",
    "lockup_calendar": "lockup",
    "dividend_calendar": "dividend",
    "shareholder_change": "shareholder",
    "performance_forecast": "forecast",
}
EVENT_REASONS = {
    "missing": "未配置",
    "unavailable": "未获取",
    "circuit_open": "熔断",
    "rate_limited": "限流",
    "parse_error": "解析失败",
    "fetch_failed": "请求失败",
    "truncated": "分页截断",
}


class _EventRequest(BaseFetcher):
    """按调用保留被公共熔断器转换为 None 的原因，避免在共享 fetcher 上存状态。"""

    def __init__(self, fetcher):
        self.fetcher = fetcher
        self.name = getattr(fetcher, "name", "")
        self.provider = getattr(fetcher, "provider", "")
        self.reason: str | None = "unavailable"

    def is_available(self):
        available = self.fetcher.is_available()
        if available:
            # 通过熔断检查后，退避窗口会在进入 fetch 前直接返回 None。
            self.reason = "rate_limited"
        elif getattr(self.fetcher, "enabled", True):
            self.reason = "circuit_open"
        return available

    def fetch(self, *args, **kwargs):
        from fetchers.event.eastmoney_event import event_error_reason

        try:
            data = self.fetcher.fetch(*args, **kwargs)
        except Exception as exc:
            self.reason = event_error_reason(exc)
            raise
        self.reason = data.get("error") if isinstance(data, dict) else "unavailable"
        return data

    def on_failure(self):
        self.fetcher.on_failure()

    def on_success(self):
        # 后页失败仍有可用记录，不能因此清零失败计数。429 沿用公共限流语义。
        if not self.reason:
            self.fetcher.on_success()
        elif self.reason != "rate_limited":
            self.fetcher.on_failure()


def get_events(code: str, days: int = 30) -> dict:
    """获取六类事件列表和逐类状态，只有全部成功时才能确认无事件。"""
    statuses = {kind: {"status": "failed", "reason": "missing"} for kind in EVENT_TYPES}
    result = {"code": code, "query_days": days, "event_status": statuses}
    result.update({kind: [] for kind in EVENT_TYPES})
    try:
        fetchers = _registry.get_all()
    except Exception as exc:
        log_silent_fallback("event.registry", exc)
        fetchers = []

    for fetcher in fetchers:
        request = _EventRequest(fetcher)
        kind = _FETCHER_TYPES.get(request.name, request.name)
        try:
            data = fetch_with_breaker(request, code, days=days, include_empty=True)
        except Exception as exc:
            log_silent_fallback("event.get_events", exc)
            request.reason = "fetch_failed"
            data = None
        if not isinstance(data, dict):
            if kind in EVENT_TYPES:
                statuses[kind] = {"status": "failed", "reason": request.reason or "unavailable"}
            continue
        if kind not in EVENT_TYPES:
            fallback_kind = data.get("type")
            if not isinstance(fallback_kind, str) or fallback_kind not in EVENT_TYPES:
                continue
            kind = fallback_kind
        items = data.get("items")
        if data.get("type") != kind or not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            statuses[kind] = {"status": "failed", "reason": "parse_error"}
            continue
        result[kind] = items
        reason = data.get("error") or ("truncated" if data.get("truncated") else None)
        if reason:
            statuses[kind] = {"status": "partial", "reason": reason}
        else:
            statuses[kind] = {"status": "ok" if items else "empty"}

    # 生成摘要
    summary_parts = []
    if result["earnings"]:
        nearest = result["earnings"][0]
        summary_parts.append(f"📊 财报披露: {nearest.get('disclosure_date', '?')}")
    if result["lockup"]:
        nearest = result["lockup"][0]
        summary_parts.append(f"🔓 解禁: {nearest.get('free_date', '?')}")
    if result["dividend"]:
        nearest = result["dividend"][0]
        summary_parts.append(f"💰 分红: {nearest.get('ex_date', '?')}")
    if result["shareholder"]:
        nearest = result["shareholder"][0]
        direction = "增持" if nearest.get("direction") == "increase" else "减持"
        summary_parts.append(f"👤 大股东{direction}: {nearest.get('end_date', '?')}")
    if result["violation"]:
        nearest = result["violation"][0]
        summary_parts.append(f"⚠️ 违规: {nearest.get('punish_date', '?')}")
    if result["forecast"]:
        nearest = result["forecast"][0]
        ftype = nearest.get("forecast_type_raw", "") or nearest.get("forecast_type", "")
        summary_parts.append(f"📋 业绩预告({ftype}): {nearest.get('notice_date', '?')}")

    issues = [
        f"{label}（{EVENT_REASONS.get(statuses[kind]['reason'], '未获取')}）"
        for kind, label in EVENT_TYPES.items()
        if "reason" in statuses[kind]
    ]
    if issues:
        failed = all(statuses[kind]["status"] == "failed" for kind in EVENT_TYPES)
        warning = "事件查询失败" if failed else "事件数据不完整"
        summary_parts.append(f"{warning}，无法排除事件风险。待核实：{'、'.join(issues)}")
    result["summary"] = " | ".join(summary_parts) or f"近 {days} 日无重大事件"
    return result
