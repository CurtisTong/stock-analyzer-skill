"""walk-forward 日期轴未就绪候选的 stale / invalid 语义（2026-12-01 第八轮）。

背景：第七轮把引擎/筛选侧的 not_ready 拆成 stale（数据源未刷新）与 invalid
（无效/长期停牌），但 walk-forward 的日期轴披露仍是笼统 `not_ready_count`。
本测试锁定日期轴也复用同一单源分类（120 个交易日阈值），并保留旧聚合字段。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from common.exceptions import DataNotReadyError

import backtest.walk_forward as wf

TODAY = "2026-12-01"


def _bars(n: int = 250, last_day: str = TODAY) -> list:
    return [SimpleNamespace(day=f"2025-01-{i % 28 + 1:02d}") for i in range(n - 1)] + [SimpleNamespace(day=last_day)]


def _not_ready(code: str, actual_date: str | None) -> DataNotReadyError:
    return DataNotReadyError(
        code=code,
        scale=240,
        require_date=TODAY,
        actual_date=actual_date,
        source="test",
    )


@pytest.fixture()
def axis_env(monkeypatch):
    """固定 require_date=当日，并让不同代码返回不同末根/异常。"""
    monkeypatch.setattr(wf, "_axis_require_date", lambda eval_end_date=None: TODAY)

    def _fake_fetch(code, datalen, require_date):
        if code == "sh600001":
            return _bars()
        if code == "sh600002":
            raise _not_ready(code, "2026-11-30")  # 1 个交易日 → stale
        if code == "sh600003":
            raise _not_ready(code, "2026-01-05")  # 远超 120 交易日 → invalid
        if code == "sh600004":
            raise _not_ready(code, None)  # 无末根 → invalid
        raise AssertionError(f"unexpected code {code}")

    monkeypatch.setattr(wf, "_fetch_axis_kline", _fake_fetch)
    return _fake_fetch


def test_date_axis_splits_stale_and_invalid(axis_env):
    errors: list[str] = []
    axis, disclosure = wf._build_pool_date_axis(["sh600001", "sh600002", "sh600003", "sh600004"], 250, errors=errors)
    assert axis and len(axis) == 250 and axis[-1] == TODAY
    not_ready = disclosure["after_close_require_date"]
    # 兼容字段仍在
    assert not_ready["not_ready_count"] == 3
    assert not_ready["not_ready_codes"] == ["sh600002", "sh600003", "sh600004"]
    # 新增拆分：stale 1（昨天）、invalid 2（半年前/空）
    assert not_ready["not_ready_stale_count"] == 1
    assert not_ready["not_ready_stale_codes"] == ["sh600002"]
    assert not_ready["not_ready_invalid_count"] == 2
    assert not_ready["not_ready_invalid_codes"] == ["sh600003", "sh600004"]
    assert not_ready["not_ready_stale_count"] + not_ready["not_ready_invalid_count"] == not_ready["not_ready_count"]
    joined = " ".join(errors)
    assert "未刷新 1/4 只" in joined
    assert "无效或长期停牌 2/4 只" in joined


def test_date_axis_all_ready_has_zero_split(axis_env, monkeypatch):
    monkeypatch.setattr(wf, "_fetch_axis_kline", lambda code, datalen, require_date: _bars())
    errors: list[str] = []
    axis, disclosure = wf._build_pool_date_axis(["sh600001", "sh600002"], 250, errors=errors)
    not_ready = disclosure["after_close_require_date"]
    assert not_ready["not_ready_count"] == 0
    assert not_ready["not_ready_stale_count"] == 0
    assert not_ready["not_ready_invalid_count"] == 0
    assert errors == []
