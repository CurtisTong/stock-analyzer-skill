"""单次组合复盘中的行情校验与日线复用。"""

from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from common.exceptions.silent_fallback import log_silent_fallback
from common.utils import normalize_quote_code
from portfolio.guardrails import positive_amount


def field(obj: Any, key: str, default=None):
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def degraded_quote(quote: Any) -> bool:
    quality = field(quote, "data_quality", {})
    return (
        not isinstance(quality, Mapping)
        or quality.get("status", "ok") != "ok"
        or quality.get("conclusions_allowed") is False
        or field(quote, "is_realtime") is False
        or any(field(quote, key) for key in ("is_minimal", "is_degraded", "_degraded", "degraded"))
    )


def quote_prices(quotes) -> dict[str, float]:
    """兼容价格映射、Quote 对象和记录列表。在提取价格前检查数据质量。"""
    prices = {}
    items = quotes.items() if isinstance(quotes, Mapping) else ((field(q, "code"), q) for q in quotes or [])
    for key, row in items:
        code = str(key or "").strip()
        if not code or code.startswith("__") or degraded_quote(row):
            continue
        price = positive_amount(field(row, "price", field(row, "current_price", row)))
        if price is not None:
            prices[normalize_quote_code(code)] = price
    return prices


class DailyHistory:
    """按本次请求的最大窗口取数，短窗口复用同一份末尾日线，失败也只取一次。"""

    def __init__(self, size: int, fetch: Callable | None = None):
        if fetch is None:
            from data import get_kline

            fetch = get_kline
        self.size = size
        self.fetch = fetch
        self._cache: dict[str, list] = {}
        self.evidence: dict[str, dict] = {}

    def window(self, code: str, days: int) -> tuple[list, str]:
        key = normalize_quote_code(code)
        if key not in self._cache:
            try:
                bars = list(self.fetch(key, scale=240, datalen=self.size, use_cache=True, adjust="qfq") or [])
            except Exception as exc:
                log_silent_fallback("portfolio.review.get_kline", exc, extra_context={"code": key})
                bars, reason = [], "K线获取失败"
            else:
                reason = self._validate(bars)
            self.evidence[key] = {
                "sources": sorted({str(field(bar, "source")) for bar in bars if field(bar, "source")}),
                "adjust": sorted({str(field(bar, "adjust") or "unknown") for bar in bars}),
                "rows": len(bars),
                "last_day": self.day(bars[-1]) if bars else None,
                "reason": reason,
            }
            self._cache[key] = [] if reason else bars
        return self._cache[key][-days:], self.evidence[key]["reason"]

    @staticmethod
    def day(bar) -> str:
        return str(field(bar, "day") or field(bar, "date") or "").strip()

    @classmethod
    def _validate(cls, bars: list) -> str:
        if not bars:
            return "缺少K线数据"
        previous = None
        for bar in bars:
            if field(bar, "adjust") != "qfq":
                return "日线非前复权或复权口径未知"
            try:
                day = date.fromisoformat(cls.day(bar))
            except ValueError:
                return "日线交易日期无效"
            if previous is not None and day <= previous:
                return "日线交易日期重复或倒序"
            previous = day
        return ""
