"""RSI 提醒 CLI 预热期过滤测试。"""

import rsi_alert


def test_filter_warmup_events_keeps_boundary_and_later():
    events = [
        {"index": 30, "confirmed_at": 30, "type": "oversold_enter"},
        {"index": 119, "confirmed_at": 119, "type": "overbought_enter"},
        {"index": 120, "confirmed_at": 120, "type": "oversold_enter"},
        {"index": 200, "confirmed_at": 200, "type": "divergence_bottom_confirmed"},
    ]
    kept = rsi_alert.filter_warmup_events(events, 120)
    assert [e["index"] for e in kept] == [120, 200]
    assert rsi_alert.filter_warmup_events(events, 0) == events


def test_warmup_bars_from_config():
    assert rsi_alert._warmup_bars() == 120


def test_scan_one_filters_warmup_by_default(monkeypatch):
    events = [
        {"index": 30, "confirmed_at": 30, "type": "oversold_enter", "value": 28.0, "lag": 0},
        {"index": 150, "confirmed_at": 150, "type": "trend_pullback_enter", "value": 35.0, "lag": 0},
    ]
    monkeypatch.setattr(rsi_alert, "get_kline", lambda *a, **k: [{"close": 10.0 + i * 0.1} for i in range(250)])
    monkeypatch.setattr(rsi_alert, "rsi_events", lambda *a, **k: list(events))
    monkeypatch.setattr(rsi_alert, "build_rsi_alerts", lambda *a, **k: [])
    item = rsi_alert.scan_one("sh600989")
    assert item["filtered_warmup"] == 1
    assert [e["index"] for e in item["events"]] == [150]


def test_scan_one_include_warmup(monkeypatch):
    events = [{"index": 30, "confirmed_at": 30, "type": "oversold_enter", "value": 28.0, "lag": 0}]
    monkeypatch.setattr(rsi_alert, "get_kline", lambda *a, **k: [{"close": 10.0 + i * 0.1} for i in range(250)])
    monkeypatch.setattr(rsi_alert, "rsi_events", lambda *a, **k: list(events))
    monkeypatch.setattr(rsi_alert, "build_rsi_alerts", lambda *a, **k: [])
    item = rsi_alert.scan_one("sh600989", include_warmup=True)
    assert item["filtered_warmup"] == 0
    assert len(item["events"]) == 1
