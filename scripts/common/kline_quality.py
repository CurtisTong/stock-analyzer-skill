"""日线原始序列的复权、日期与时效检查。量价和最少样本数由调用方判定。"""

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, TypedDict

from dev import clock


class DailyKlineQuality(TypedDict):
    count: int
    sources: list[str]
    adjust: str
    adjusts: list[str]
    last_day: str
    stale_days: int | None
    degraded: list[str]
    reason: str


def _field(bar: Any, key: str) -> str:
    value = bar.get(key) if isinstance(bar, Mapping) else getattr(bar, key, None)
    return str(value or "").strip()


def bar_day(bar: Any) -> str:
    return _field(bar, "day") or _field(bar, "date") or _field(bar, "day_str")


def check_daily_kline(
    bars: Sequence[Any], *, today: date | None = None, max_stale_days: int | None = 3, valid_count: int | None = None
) -> DailyKlineQuality:
    """逐根检查前复权和严格升序，保留每类问题的首次位置，不排序或删除数据。

    历史窗口传 max_stale_days=None 可跳过相对今天的检查。未检查或末根日期无效时
    stale_days 为 None。交易日口径与技术分析共用，末根恰好达到阈值仍有效。
    valid_count 由评分入口按各自量价规则计算，传入时将剔除情况纳入诊断。
    """
    issues: dict[str, str] = {}
    sources: set[str] = set()
    adjusts: set[str] = set()
    previous = last = None
    last_day = ""
    if not bars:
        issues["empty"] = "缺少K线数据"
    for index, bar in enumerate(bars, 1):
        if source := _field(bar, "source"):
            sources.add(source)
        adjust = _field(bar, "adjust").lower() or "unknown"
        adjusts.add(adjust)
        if len(adjusts) > 1 and "mixed_adjust" not in issues:
            issues["mixed_adjust"] = f"第{index}根日线复权口径与首根不一致"
        if adjust in ("none", "raw"):
            issues.setdefault("raw_adjust", f"第{index}根日线不复权")
        elif adjust == "hfq":
            issues.setdefault("hfq_adjust", f"第{index}根日线为后复权")
        elif adjust != "qfq":
            issues.setdefault("unknown_adjust", f"第{index}根日线复权口径未知")

        last_day = bar_day(bar)
        try:
            last = date.fromisoformat(last_day)
        except ValueError:
            last = None
            issues.setdefault("invalid_date", f"第{index}根日线交易日期无效")
            continue
        if previous is not None and last <= previous:
            issues.setdefault("date_order", f"第{index}根日线交易日期重复或倒序")
        previous = last

    stale_days = None
    if last is not None and max_stale_days is not None:
        from technical.core import stale_trading_days

        today = today or clock.market_now().date()
        if last > today:
            issues["future_date"] = f"末根日线日期 {last_day} 晚于检查日 {today}"
        else:
            stale_days = stale_trading_days(last.isoformat(), today=today)
            if stale_days > max_stale_days:
                issues["stale"] = f"末根日线 {last_day} 已过期，距检查日 {stale_days} 个交易日"

    if valid_count is not None and valid_count < len(bars):
        issues["invalid_ohlcv"] = f"已剔除 {len(bars) - valid_count}/{len(bars)} 根量价无效日线"

    return {
        "count": len(bars),
        "sources": sorted(sources),
        "adjust": "mixed" if len(adjusts) > 1 else next(iter(adjusts), "unknown"),
        "adjusts": sorted(adjusts),
        "last_day": last_day,
        "stale_days": stale_days,
        "degraded": list(issues),
        "reason": "；".join(issues.values()),
    }
