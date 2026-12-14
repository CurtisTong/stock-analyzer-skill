"""拐点策略零调仓的诊断信息，区分过滤拒绝与数据不足。"""

from datetime import date, timedelta

import pytest

from backtest import engine
from data.types import KlineBar


def _bars():
    """前 69 根横盘、随后 20 根阴跌：20 日跌幅约 -15%，成交量不变。"""
    bars = []
    start = date.today() - timedelta(days=99)
    for i in range(100):
        close = 100.0 if i < 69 else 100.0 - (i - 68) * 0.75
        bars.append(
            KlineBar(
                day=(start + timedelta(days=i)).isoformat(),
                open=close,
                high=close,
                low=close,
                close=close,
                volume=1000,
            )
        )
    return bars


@pytest.fixture
def offline(monkeypatch):
    series = _bars()
    monkeypatch.setattr(engine, "get_kline", lambda code, **kwargs: series)
    monkeypatch.setattr(
        engine, "get_finance", lambda code: ([{"report_date": "2024-12-31", "roe": 20, "eps": 1}], None)
    )
    monkeypatch.setattr(engine, "infer_industry", lambda *args: "test")
    monkeypatch.setattr(engine, "_detect_st_codes", lambda codes: set())
    monkeypatch.setattr(engine, "_chip_score", lambda code, trade_day=None: 50.0)
    monkeypatch.setattr(engine, "_fetch_index_bars_for_backtest", lambda data: [])
    monkeypatch.setattr(engine, "_sentiment_score_at", lambda *args: None)
    monkeypatch.setattr(engine, "compute_overlay_weights", lambda weights, *args, **kwargs: weights)


def test_turning_point_all_rejected_reports_reasons(offline):
    ctx = engine.SimContext(strategy_name="turning_point", codes=["sh600001"], top_n=1, holding_days=5, total_days=10)
    result = engine.simulate_strategy(ctx)
    assert "无法计算收益" in result["error"]
    assert "拐点过滤拒绝全部" in result["error"] and "资金未确认" in result["error"]
    stats = result["filter_stats"]
    assert stats["evaluated"] >= 1 and stats["evaluated"] == stats["rejected"]
    assert stats["top_reasons"][0]["reason"] == "资金未确认"
    assert stats["top_reasons"][0]["count"] == stats["evaluated"]


def test_non_two_stage_result_has_no_filter_stats(offline):
    ctx = engine.SimContext(strategy_name="balanced", codes=["sh600001"], top_n=1, holding_days=5, total_days=10)
    result = engine.simulate_strategy(ctx)
    assert "error" not in result
    assert result["filter_stats"] is None
