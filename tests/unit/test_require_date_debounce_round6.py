"""require_date 与收盘后穿透防抖的交互回归（2026-12-01 第六轮实测缺陷）。

背景：第三轮加入"收盘后盘中日 K 缓存 → 穿透重拉"，并用 120s 防抖避免并行
批量重复拉取。但缓存命中分支在"防抖拒绝重拉"时，仍会因
`cached_bars[-1].day == require_date` 把**当日盘中半根 bar** 返回给显式
require_date 调用方（末根日期命中、但数据未收线）。第六轮收盘后重跑 OOS 时
实测：require_date 调用方 224/224 "命中"，末根仍是 14:30 的半根 K 线。

修复：显式 require_date 调用必须绕过防抖强制重拉；重拉失败时不得回退盘中缓存，
改为抛可重试的 DataNotReadyError（带 reason）。
"""

from __future__ import annotations

from datetime import datetime

import pytest

import data as data_mod
from common.exceptions import DataNotReadyError

TODAY = "2026-12-01"


class _FakeManager:
    def __init__(self, records=None, exc=None):
        self.records = records
        self.exc = exc
        self.calls = 0

    def fetch(self, code, **kwargs):
        self.calls += 1
        if self.exc is not None:
            raise self.exc
        return self.records


def _half_bar_cache() -> list:
    """当日 14:30 取的盘中半根日 K（fetch_time < 15:00）。"""
    return [
        {
            "day": TODAY,
            "open": 10.0,
            "high": 10.2,
            "low": 9.9,
            "close": 10.1,
            "volume": 1000,
            "source": "eastmoney",
            "fetch_time": f"{TODAY}T14:30:00",
        }
    ]


def _closed_records() -> list:
    """重拉后拿到的收盘 bar（fetch_time 由 _stamp_fetch_time 打当前时刻）。"""
    return [
        {
            "day": TODAY,
            "open": 10.0,
            "high": 10.5,
            "low": 9.8,
            "close": 10.4,
            "volume": 2000,
            "source": "eastmoney",
        }
    ]


@pytest.fixture()
def after_close(monkeypatch):
    """冻结为交易日 15:30（收盘后），清空防抖表。"""
    fixed = datetime(2026, 12, 1, 15, 30)
    monkeypatch.setattr("dev.clock.market_now", lambda: fixed)
    from data import _after_close_refetch_guard

    _after_close_refetch_guard.clear()
    yield fixed
    _after_close_refetch_guard.clear()


def _install(monkeypatch, manager, cached=None):
    monkeypatch.setattr(data_mod, "_kline_manager", manager)
    monkeypatch.setattr(data_mod, "_load_fetchers", lambda: None)
    monkeypatch.setattr(data_mod.cache, "get_json", lambda *a, **k: cached)
    written = {}
    monkeypatch.setattr(data_mod.cache, "set_json", lambda key, value: written.setdefault("key", key))
    from data import _after_close_refetch_guard

    _after_close_refetch_guard.clear()
    return written


def test_require_date_bypasses_debounce(after_close, monkeypatch):
    """防抖拒绝重拉时，require_date 调用仍必须强制重拉，不能返回盘中半根。"""
    manager = _FakeManager(_closed_records())
    _install(monkeypatch, manager, cached=_half_bar_cache())
    # 模拟"120s 内已经有人重拉过"：直接占位，返回 False
    monkeypatch.setattr(data_mod, "_claim_after_close_refetch", lambda key: False)

    bars = data_mod.get_kline("sh600519", scale=240, datalen=5, require_date=TODAY)
    assert manager.calls == 1, "require_date 调用必须穿透防抖执行重拉"
    assert bars[-1].day == TODAY
    assert bars[-1].close == 10.4, "应返回重拉后的收盘 bar，而非 14:30 盘中半根"


def test_no_require_date_still_uses_cache_during_debounce(after_close, monkeypatch):
    """普通调用（不要求 require_date）在防抖期仍可沿用缓存，保持既有性能语义。"""
    manager = _FakeManager(_closed_records())
    _install(monkeypatch, manager, cached=_half_bar_cache())
    monkeypatch.setattr(data_mod, "_claim_after_close_refetch", lambda key: False)

    bars = data_mod.get_kline("sh600519", scale=240, datalen=5)
    assert manager.calls == 0
    assert bars[-1].close == 10.1  # 盘中缓存（未收线）——不要求末根时允许沿用


def test_require_date_refetch_failure_raises_instead_of_half_bar(after_close, monkeypatch):
    """重拉失败时，require_date 调用不得回退盘中缓存，必须抛可重试错误。"""
    manager = _FakeManager(records=None)  # fetch 返回空 → 无数据
    _install(monkeypatch, manager, cached=_half_bar_cache())
    monkeypatch.setattr(data_mod, "_claim_after_close_refetch", lambda key: True)

    with pytest.raises(DataNotReadyError) as exc_info:
        data_mod.get_kline("sh600519", scale=240, datalen=5, require_date=TODAY)
    err = exc_info.value
    assert err.details.get("reason"), "应带 reason 说明未收线/重拉失败"
    assert "未收线" in err.message


def test_no_require_date_refetch_failure_falls_back_to_cache(after_close, monkeypatch):
    """不要求末根的调用方在重拉失败时仍可回退缓存（第三轮既有语义）。"""
    manager = _FakeManager(records=None)
    _install(monkeypatch, manager, cached=_half_bar_cache())
    monkeypatch.setattr(data_mod, "_claim_after_close_refetch", lambda key: True)

    bars = data_mod.get_kline("sh600519", scale=240, datalen=5)
    assert bars and bars[-1].close == 10.1
