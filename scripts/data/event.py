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
    "invalid_code": "标的无有效行情",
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


def _code_has_quote(code: str) -> bool | None:
    """轻量标的校验：行情接口能否返回基础数据。

    P1-15（2026-11-30 审查）：事件 fetcher 对无效代码（如 sh999999）不会抛错，
    只会返回空 items——单看"全部为空"无法区分「标的无效」与「标的有效但近期
    确实无事件」。这里用一次行情探测做判别。

    Returns:
        True: 标的存在；False: 标的不存在/无行情；None: 探测不可用（网络异常），
        调用方不得据此判失败。
    """
    try:
        from data import get_quotes

        quotes = get_quotes([code], use_cache=True)
    except Exception as e:
        log_silent_fallback("event._code_has_quote", e)
        return None
    if not quotes:
        return False
    for q in quotes:
        checker = getattr(q, "has_basic_data", None)
        if callable(checker) and checker():
            return True
        if getattr(q, "price", None):
            return True
    return False


def get_events(code: str, days: int = 30, *, probe_invalid_code: bool = False) -> dict:
    """获取六类事件和逐类状态，只有全部成功时才能确认无事件。

    CLI 在无事件时额外探测标的行情，批量调用默认跳过探测。
    """
    statuses = {kind: {"status": "failed", "reason": "missing"} for kind in EVENT_TYPES}
    result: dict = {"code": code, "query_days": days, "event_status": statuses}
    result.update({kind: [] for kind in EVENT_TYPES})
    try:
        fetchers = _registry.get_all()
    except Exception as exc:
        log_silent_fallback("event.registry", exc)
        fetchers = []

    failed_domains: list[str] = []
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
            failed_domains.append(request.name or fetcher.__class__.__name__)
            if kind in EVENT_TYPES:
                statuses[kind] = {"status": "failed", "reason": request.reason or "unavailable"}
            continue
        if kind not in EVENT_TYPES:
            fallback_kind = data.get("type")
            if not isinstance(fallback_kind, str) or fallback_kind not in EVENT_TYPES:
                failed_domains.append(request.name or fetcher.__class__.__name__)
                continue
            kind = fallback_kind
        items = data.get("items")
        if data.get("type") != kind or not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            failed_domains.append(request.name or kind)
            statuses[kind] = {"status": "failed", "reason": "parse_error"}
            continue
        result[kind] = items
        reason = data.get("error") or ("truncated" if data.get("truncated") else None)
        if reason:
            statuses[kind] = {"status": "partial", "reason": reason}
        else:
            statuses[kind] = {"status": "ok" if items else "empty"}

    if not fetchers:
        failed_domains.append("event.no_fetchers")
    if all(info["status"] == "failed" for info in statuses.values()):
        status = "failed"
    elif failed_domains or any("reason" in info for info in statuses.values()):
        status = "degraded"
    else:
        status = "ok"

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
        # P1（2026-11-27 review §4.2/P1-11）：fetcher 端已按四分支返回
        # increase/decrease/unchanged/unknown（见 fetchers/event/eastmoney_event.py
        # 的 `direction` 赋值，其中 unchanged 注释明确写"真实 0：不变，不能误判减持"），
        # 而这里原实现是 `"增持" if direction == "increase" else "减持"` 的二分——
        # 把"持股不变"与"方向未知"都渲染成"大股东减持"，制造了不存在方向性结论。
        # 现在四分支渲染；unknown/缺失只报"方向未知"，不下任何增减持结论。
        direction = str(nearest.get("direction") or "").strip().lower()
        if direction == "increase":
            action = "增持"
        elif direction == "decrease":
            action = "减持"
        elif direction == "unchanged":
            action = "持股不变"
        else:
            action = "方向未知"
        summary_parts.append(f"👤 大股东{action}: {nearest.get('end_date', '?')}")
    if result["violation"]:
        nearest = result["violation"][0]
        summary_parts.append(f"⚠️ 违规: {nearest.get('punish_date', '?')}")
    if result["forecast"]:
        nearest = result["forecast"][0]
        ftype = nearest.get("forecast_type_raw", "") or nearest.get("forecast_type", "")
        summary_parts.append(f"📋 业绩预告({ftype}): {nearest.get('notice_date', '?')}")

    if not summary_parts and status != "failed" and probe_invalid_code and _code_has_quote(code) is False:
        status = "failed"
        failed_domains.append("event.invalid_code")
        for kind in EVENT_TYPES:
            statuses[kind] = {"status": "failed", "reason": "invalid_code"}

    issues = [
        f"{label}（{EVENT_REASONS.get(statuses[kind]['reason'], '未获取')}）"
        for kind, label in EVENT_TYPES.items()
        if "reason" in statuses[kind]
    ]
    if status != "ok":
        warning = "事件查询失败" if status == "failed" else "事件数据不完整"
        detail = "、".join(issues or failed_domains)
        summary_parts.append(f"{warning}，无法排除事件风险。取数失败或待核实：{detail}")
    result["summary"] = " | ".join(summary_parts) or f"近 {days} 日无重大事件"
    result["data_quality"] = {
        "status": status,
        "failed_domains": failed_domains,
        "total_fetchers": len(fetchers),
        "failed_count": len(failed_domains),
        "conclusions_allowed": status == "ok",
    }

    return result
