"""P1 回归（2026-11-27 review §4.2）：炸板池拉取失败不得被记成 0 家（封板率 100%）。

修复前：``_fetch_pool`` 的 ``except Exception: return []`` 与"接口正常但今日无该池数据"
返回同一个值；``refresh_panel`` 只在两池同时为空时返 None。于是炸板池单边失败时
``broken_count=0`` → 消费端 ``sentiment_overlay.market_sentiment_metrics`` 算出
``seal_rate = 47/47 = 1.0``（封板率 100%），既丢掉 ``ice`` 判据，又会把 100% 写进
``sentiment_snapshots.json``（回测/IC 的数据源，污染会固化进历史）。

修复方式：``_fetch_pool`` 返回 ``(pool, ok)``；单边失败时对应计数为 ``None``、
面板带 ``degraded_pools`` 标记（与同函数 ``limit_down_count`` 的 None 口径一致）。
"""

from __future__ import annotations

import pytest

LIMIT_POOL = [
    {"c": "600519", "n": "茅台", "lbc": 2, "zdp": 10.0, "hybk": "白酒"},
    {"c": "600989", "n": "宝丰能源", "lbc": 1, "zdp": 10.0, "hybk": "煤炭"},
]
BROKEN_POOL = [
    {"c": "000001", "n": "平安", "lbc": 1, "zbc": 1, "zdp": 6.5, "hybk": "银行"},
]


@pytest.fixture(autouse=True)
def _reset_panel_cache():
    """面板缓存是模块级全局状态，测试间必须清空。"""
    import data.sentiment_panel as panel

    panel._cache = {}
    panel._cache_ts = 0.0
    yield
    panel._cache = {}
    panel._cache_ts = 0.0


def _patch_pools(monkeypatch, limit_result, broken_result):
    """按 (pool, ok) 契约替换 _fetch_pool。"""
    import data.sentiment_panel as panel

    def fake_fetch(endpoint, date):
        return limit_result if endpoint == "getTopicZTPool" else broken_result

    monkeypatch.setattr(panel, "_fetch_pool", fake_fetch)


# ──────────────────────────── 单边失败 ────────────────────────────


def test_broken_pool_failure_is_not_zero(monkeypatch):
    """炸板池失败：broken_count 必须是 None（不是 0），并标 degraded_pools。"""
    import data.sentiment_panel as panel

    _patch_pools(monkeypatch, (LIMIT_POOL, True), ([], False))
    snapshot = panel.refresh_panel(date="20261020")

    assert snapshot is not None
    assert snapshot["limit_up_count"] == 2, "涨停池成功，计数必须保留真实值"
    assert snapshot["broken_count"] is None, "炸板池失败必须留 None，不能伪装成 0 家（→ 封板率 100%）"
    assert snapshot["degraded_pools"] == ["broken"]

    # 注意（已知残留，文件域外）：消费端 strategies/regime/sentiment_overlay.py 目前用
    # `int(snapshot.get("broken_count") or 0)` 把 None 再折回 0，因此它自己的 seal_rate
    # 仍会是 1.0。本项只负责数据层"失败 ≠ 0"（panel 内已可区分），端到端封板率要在
    # overlay 侧改 None-aware（该文件不在本次文件域内，未改动）。这里断言的是
    # **panel 自身输出的口径**，不是 overlay 的下游结论。
    assert isinstance(snapshot.get("stocks"), dict) and len(snapshot["stocks"]) == 2


def test_limit_pool_failure_sets_none_and_degraded(monkeypatch):
    """涨停池失败：limit_up_count / max_height 必须为 None，炸板数据仍保留。"""
    import data.sentiment_panel as panel

    _patch_pools(monkeypatch, ([], False), (BROKEN_POOL, True))
    snapshot = panel.refresh_panel(date="20261020")

    assert snapshot is not None
    assert snapshot["limit_up_count"] is None
    assert snapshot["max_height"] is None
    assert snapshot["broken_count"] == 1
    assert snapshot["degraded_pools"] == ["limit_up"]


# ──────────────────────────── 真 0 与降级可区分 ────────────────────────────


def test_genuinely_empty_broken_pool_stays_zero(monkeypatch):
    """接口正常但今日无炸板：broken_count 是**真 0**，且不应出现 degraded 标记。"""
    import data.sentiment_panel as panel

    _patch_pools(monkeypatch, (LIMIT_POOL, True), ([], True))
    snapshot = panel.refresh_panel(date="20261020")

    assert snapshot is not None
    assert snapshot["broken_count"] == 0, "真无炸板时必须保留 0（不能也变成 None）"
    assert snapshot["degraded_pools"] == []


def test_both_pools_ok_keeps_counts_and_empty_degraded(monkeypatch):
    """两池都成功：计数正常、degraded_pools 为空（既有行为不回归）。"""
    import data.sentiment_panel as panel

    _patch_pools(monkeypatch, (LIMIT_POOL, True), (BROKEN_POOL, True))
    snapshot = panel.refresh_panel(date="20261020")

    assert snapshot is not None
    assert (snapshot["limit_up_count"], snapshot["broken_count"]) == (2, 1)
    assert snapshot["max_height"] == 2
    assert snapshot["degraded_pools"] == []


def test_both_pools_failed_returns_none(monkeypatch):
    """两池都拉取失败：仍返回 None（无法构造有效面板，不写全空快照）。"""
    import data.sentiment_panel as panel

    _patch_pools(monkeypatch, ([], False), ([], False))
    assert panel.refresh_panel(date="20261020") is None


def test_both_pools_genuinely_empty_returns_none(monkeypatch):
    """两池都成功但都为空（如休市日）：返回 None（保持既有语义）。"""
    import data.sentiment_panel as panel

    _patch_pools(monkeypatch, ([], True), ([], True))
    assert panel.refresh_panel(date="20261020") is None


# ──────────────────────────── 真实 _fetch_pool 的 ok 语义 ────────────────────────────


def test_fetch_pool_reports_failure_via_ok_flag(monkeypatch):
    """真实 _fetch_pool：HTTP 异常时返回 ([], ok=False)，而不是把失败伪装成空列表。"""
    import technical.sentiment as ts
    import data.sentiment_panel as panel

    def boom(url, params=None):
        raise OSError("模拟网络失败")

    monkeypatch.setattr(ts, "_http_get_json", boom)
    pool, ok = panel._fetch_pool("getTopicZBPool", "20261020")
    assert pool == []
    assert ok is False, "拉取失败必须与'今日无该池数据'可区分"


def test_fetch_pool_success_returns_ok_true(monkeypatch):
    """真实 _fetch_pool：正常返回 (pool, ok=True)，空池也是成功。"""
    import technical.sentiment as ts
    import data.sentiment_panel as panel

    monkeypatch.setattr(ts, "_http_get_json", lambda url, params=None: {"data": {"pool": []}})
    pool, ok = panel._fetch_pool("getTopicZTPool", "20261020")
    assert pool == []
    assert ok is True
