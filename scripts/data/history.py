"""历史日（TARGET_DATE）数据层辅助：按目标日截断 K 线。

历史日兜底（次日 08:00 重跑上一交易日槽位）只允许使用「截至 T 日收盘」的数据：
- 不允许把 T 日之后的 K 线/实时行情混入 T 日快照；
- 取数后由调用方校验末根 day == T（不满足按数据未就绪/降级处理，不静默用旧日冒充）。
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any


def resolve_target_date(value: str | date | datetime | None) -> date | None:
    """把 TARGET_DATE / 参数统一为 date；空值返回 None。"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if not text:
        return None
    return date.fromisoformat(text[:10])


def get_kline_until(
    code: str,
    target_date: str | date | datetime | None,
    *,
    datalen: int = 30,
    scale: int = 240,
) -> list[Any]:
    """获取截至 target_date（含）的最近 datalen 根 K 线。

    target_date 为 None 时行为与 data.get_kline 相同（向后兼容）。
    历史日按目标日与当前日历差放大 datalen 上限（1024），过滤掉目标日之后的 bar。
    """
    from data import get_kline

    target = resolve_target_date(target_date)
    if target is None:
        return get_kline(code, scale=scale, datalen=datalen)

    try:
        from dev.clock import market_now

        today = market_now().date()
    except Exception as exc:  # noqa: BLE001 - 时钟不可用时退回本机日期
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("data.history.get_kline_until.clock", exc)
        today = date.today()
    gap_days = max((today - target).days, 0)
    fetch_len = min(1024, max(datalen + 20, datalen + gap_days * 2 + 20))
    bars = get_kline(code, scale=scale, datalen=fetch_len)
    if not bars:
        return []
    cutoff = target.isoformat()
    return [b for b in bars if str(getattr(b, "day", "") or "") <= cutoff][-datalen:]


def bar_on_target(bars: list[Any], target_date: str | date | datetime | None) -> Any | None:
    """返回末根 K 线（仅当末根日期 == target_date；target_date 为 None 时返回末根）。"""
    if not bars:
        return None
    target = resolve_target_date(target_date)
    if target is None:
        return bars[-1]
    last = bars[-1]
    if str(getattr(last, "day", "") or "") != target.isoformat():
        return None
    return last
