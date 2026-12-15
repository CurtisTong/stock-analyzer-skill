"""单次组合复盘中的行情校验与日线复用。"""

import math
from collections.abc import Callable, Mapping
from typing import Any

from common.exceptions.silent_fallback import log_silent_fallback
from common.kline_quality import bar_day, check_daily_kline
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

    def __init__(self, size: int, fetch: Callable | None = None, use_cache: bool = True):
        if fetch is None:
            from data import get_kline

            fetch = get_kline
        self.size = size
        self.fetch = fetch
        self.use_cache = use_cache
        self._cache: dict[str, list] = {}
        self.evidence: dict[str, dict] = {}

    def window(self, code: str, days: int) -> tuple[list, str]:
        key = normalize_quote_code(code)
        if key not in self._cache:
            reason = ""
            try:
                bars = list(self.fetch(key, scale=240, datalen=self.size, use_cache=self.use_cache, adjust="qfq") or [])
            except Exception as exc:
                log_silent_fallback("portfolio.review.get_kline", exc, extra_context={"code": key})
                bars, reason = [], "K线获取失败"
            # 归因和压力测试可复用历史区间，持仓健康检查另行判断时效。
            quality = check_daily_kline(bars, max_stale_days=None)
            reason = reason or quality["reason"]
            self.evidence[key] = {
                "sources": quality["sources"],
                "adjust": quality["adjusts"],
                "rows": quality["count"],
                "last_day": quality["last_day"] if bars else None,
                "reason": reason,
            }
            self._cache[key] = [] if reason else bars
        return self._cache[key][-days:], self.evidence[key]["reason"]

    day = staticmethod(bar_day)

    @staticmethod
    def _validate(bars: list) -> str:
        return check_daily_kline(bars, max_stale_days=None)["reason"]


MIN_RETURN_DAYS = 40


def daily_returns(history: DailyHistory, code: str, days: int) -> tuple[dict[tuple[str, str], float], str | None, str]:
    """用两个端点索引收益，缺价时不跨越缺失日拼出虚假单日收益。"""
    bars, error = history.window(code, days + 1)
    returns = {}
    for left, right in zip(bars, bars[1:]):
        previous = positive_amount(field(left, "close"))
        current = positive_amount(field(right, "close"))
        if previous and current:
            change = current / previous - 1
            if math.isfinite(change):
                returns[(history.day(left), history.day(right))] = change
    return returns, history.day(bars[-1]) if bars else None, error


def position_sector(position: Any, *, group: bool = False) -> str:
    """首个非状态标签作为行业，集中度与风险预算可统一按大类汇总。"""
    from portfolio.manager import PortfolioManager

    tags = field(position, "tags") or []
    if isinstance(tags, str):
        tags = [tags]
    if isinstance(tags, (list, tuple)):
        for value in tags:
            tag = value.strip() if isinstance(value, str) else ""
            if tag and tag not in PortfolioManager._STATUS_TAGS:
                return PortfolioManager._INDUSTRY_GROUP.get(tag, tag) if group else tag
    return "未分类"
