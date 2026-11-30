"""P1 回归（2026-11-27 review §4.2 / 上轮 P1-11）：event 摘要不得把 unchanged/unknown 说成"减持"。

修复前：``data/event.py`` 用 ``"增持" if direction == "increase" else "减持"`` 的二分，
而 fetcher 端已按四分支返回 increase/decrease/unchanged/unknown
（``fetchers/event/eastmoney_event.py`` 里 unchanged 的注释明确写"真实 0：不变，
不能误判减持"）——于是"持股不变"和"方向未知"都被渲染成"大股东减持"，
制造出不存在方向性结论。
"""

from __future__ import annotations

import pytest


class _OneShotRegistry:
    """只返回 1 个假 fetcher 的注册表替身（避免真实注册表加载与网络）。"""

    def __init__(self):
        self._fetcher = object()

    def get_all(self):
        return [self._fetcher]


def _run_summary(monkeypatch, shareholder_items) -> str:
    """走真实 get_events()，但把 fetcher 注册表与 fetch_with_breaker 换成离线替身。"""
    import data.event as event_mod

    monkeypatch.setattr(event_mod, "_registry", _OneShotRegistry())

    payload = {"type": "shareholder", "items": shareholder_items}

    def fake_fetch_with_breaker(fetcher, code, **kwargs):
        return payload

    monkeypatch.setattr(event_mod, "fetch_with_breaker", fake_fetch_with_breaker)
    result = event_mod.get_events("sh600989", days=30)
    return result["summary"]


@pytest.mark.parametrize(
    ("direction", "expected_label"),
    [
        ("increase", "增持"),
        ("decrease", "减持"),
        ("unchanged", "持股不变"),
        ("unknown", "方向未知"),
    ],
)
def test_shareholder_direction_rendered_by_four_branches(monkeypatch, direction, expected_label):
    """fetcher 的四个方向枚举必须各自渲染，不能退化成二分。"""
    summary = _run_summary(
        monkeypatch,
        [{"end_date": "2026-11-20", "direction": direction, "change_num": 0}],
    )
    assert f"大股东{expected_label}" in summary, summary


@pytest.mark.parametrize("direction", ["unchanged", "unknown", None, "", "weird_value"])
def test_non_directional_never_rendered_as_reduction(monkeypatch, direction):
    """unchanged/unknown/缺失一律不得产生"减持"结论（修复前的核心 bug）。"""
    item = {"end_date": "2026-11-20", "change_num": 0}
    if direction is not None:
        item["direction"] = direction
    summary = _run_summary(monkeypatch, [item])
    assert "减持" not in summary, f"direction={direction!r} 被误渲染成减持: {summary}"
    assert "增持" not in summary, f"direction={direction!r} 被误渲染成增持: {summary}"


def test_real_reduction_still_rendered(monkeypatch):
    """反证：真实减持仍必须渲染成"减持"（修复不能把方向信息一起丢掉）。"""
    summary = _run_summary(
        monkeypatch,
        [{"end_date": "2026-11-20", "direction": "decrease", "change_num": -1000000}],
    )
    assert "大股东减持: 2026-11-20" in summary
