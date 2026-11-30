"""P2 回归（2026-11-27 review §4.1）：is_trading_hours 必须用北京时间，且 15:00 起算收盘。

修复前：``is_trading_hours()`` 用 ``dev.clock.now()``（= ``datetime.now()``，**本机时区**），
而同模块 ``market_now()`` 的注释明确要求"交易日类口径必须用北京时间"。
后果（审查实测）：UTC 主机 UTC 02:00 = 北京 10:00 盘中，却被判成"非交易时段"，
``get_quote_cache_ttl()`` 返回盘后 TTL 900s → 盘中价格最多旧 15 分钟，
而 ``quote.py`` 又把这个 900 当 ``staleness_ttl``，等于自己给自己发"新鲜"证明。

另有边界缺陷：``13*60 <= t <= 15*60`` 把 15:00–15:00:59 判成盘中，
而 15:00:00 已是收盘时刻（连续竞价 14:57-15:00 的收盘集合竞价在 15:00 结束）。
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest


def _inject_utc_host_clock(monkeypatch, utc_dt: datetime) -> None:
    """模拟一台**本地时区为 UTC** 的主机。

    真实系统上 ``datetime.now()`` 返回本机 naive 时间、``datetime.now(tz)`` 返回按 tz
    换算后的 aware 时间；这里按同样语义注入，才能复现"海外主机盘中判成非盘中"。
    """

    def _now(tz=None):
        if tz is None:
            return utc_dt.replace(tzinfo=None)  # 本机（UTC）墙上钟
        return utc_dt.astimezone(tz)  # 指定时区换算

    from dev import clock

    monkeypatch.setattr(clock, "_now_func", _now)


def _inject_beijing_wall_clock(monkeypatch, naive_bj: datetime) -> None:
    """模拟注入"北京墙上钟"的 naive 时钟（conftest freeze_time 的形态）。"""

    def _now(tz=None):
        if tz is None:
            return naive_bj
        return naive_bj.replace(tzinfo=tz)

    from dev import clock

    monkeypatch.setattr(clock, "_now_func", _now)


def test_is_trading_hours_uses_beijing_time_on_utc_host(monkeypatch):
    """UTC 02:00（= 北京 10:00 盘中）必须判为交易时段（修复前为 False）。"""
    from data.config import is_trading_hours

    _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 2, 0, tzinfo=timezone.utc))  # 周五
    assert is_trading_hours() is True


def test_quote_ttl_follows_beijing_time_on_utc_host(monkeypatch):
    """连带修复：盘中缓存 TTL 必须是盘中值（90s），不能退回盘后 900s。"""
    from data.config import get_config, get_quote_cache_ttl

    _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 2, 0, tzinfo=timezone.utc))
    cfg = get_config()
    assert get_quote_cache_ttl() == cfg.intraday_quote_cache_ttl


def test_is_trading_hours_utc_host_after_close(monkeypatch):
    """UTC 07:30（= 北京 15:30 已收盘）必须判为非交易时段（修复前会因跨日/时区判错）。"""
    from data.config import is_trading_hours

    _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 7, 30, tzinfo=timezone.utc))
    assert is_trading_hours() is False


@pytest.mark.parametrize(
    ("hh", "mm", "expected"),
    [
        (14, 59, True),
        (15, 0, False),  # 15:00:00 起算收盘
        (15, 30, False),
        (11, 30, True),
        (11, 31, False),
        (12, 0, False),  # 午休
        (13, 0, True),
        (9, 29, False),
        (9, 30, True),
    ],
)
def test_is_trading_hours_boundaries(monkeypatch, hh, mm, expected):
    """收盘/午休边界：15:00 整点必须排除（原实现 `<= 15*60` 会判成盘中）。"""
    from data.config import is_trading_hours

    _inject_beijing_wall_clock(monkeypatch, datetime(2026, 11, 20, hh, mm))
    assert is_trading_hours() is expected


def test_market_now_typeerror_fallback_still_works(freeze_time):
    """conftest 的 freeze_time 注入**无参**时钟，market_now() 的 TypeError 回退不能被破坏。"""
    from data.config import is_trading_hours

    freeze_time("2026-11-20 10:00:00")  # 周五盘中
    assert is_trading_hours() is True
    freeze_time("2026-11-21 10:00:00")  # 周六
    assert is_trading_hours() is False
