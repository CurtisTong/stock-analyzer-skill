"""历史日（TARGET_DATE）回补数据层与 market_anchor/sector_etf_strength 离线单测。"""

from __future__ import annotations

from datetime import date, datetime

from data.types import KlineBar


def _bars(days: list[str], closes: list[float] | None = None) -> list[KlineBar]:
    closes = closes or [10.0 + i for i in range(len(days))]
    return [
        KlineBar(day=d, open=c, high=c * 1.01, low=c * 0.99, close=c, volume=1000 + i, amount=1e8)
        for i, (d, c) in enumerate(zip(days, closes))
    ]


def test_resolve_target_date_accepts_str_date_datetime_and_empty():
    from data.history import resolve_target_date

    assert resolve_target_date(None) is None
    assert resolve_target_date("") is None
    assert resolve_target_date("2026-12-18") == date(2026, 12, 18)
    assert resolve_target_date("2026-12-18T15:00:00") == date(2026, 12, 18)
    assert resolve_target_date(date(2026, 12, 18)) == date(2026, 12, 18)
    assert resolve_target_date(datetime(2026, 12, 18, 15, 5)) == date(2026, 12, 18)


def test_get_kline_until_filters_future_bars_and_enlarges_datalen(monkeypatch):
    from data.history import bar_on_target, get_kline_until

    calls = {}

    def fake_get_kline(code, scale=240, datalen=30, **kw):
        calls["datalen"] = datalen
        return _bars(["2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-22"])

    monkeypatch.setattr("data.get_kline", fake_get_kline)
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 22, 8, 0))

    bars = get_kline_until("sh000300", "2026-12-18", datalen=3)
    assert [b.day for b in bars] == ["2026-12-16", "2026-12-17", "2026-12-18"]
    assert calls["datalen"] > 3
    assert bar_on_target(bars, "2026-12-18").day == "2026-12-18"
    assert bar_on_target(bars, "2026-12-17") is None


def test_market_anchor_historical_helpers_rebuild_from_kline(monkeypatch):
    import market_anchor as anchor

    bars = _bars(["2026-12-17", "2026-12-18"], [100.0, 102.0])
    monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=30, **kw: list(bars))
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 21, 8, 0))

    quote = anchor._fetch_index_snapshot("sh000300", date(2026, 12, 18))
    assert quote is not None
    assert quote["price"] == 102.0
    assert quote["change_pct"] == 2.0
    assert quote["historical"] is True

    kline = anchor._fetch_index_kline("sh000300", datalen=5, target_date=date(2026, 12, 18))
    assert kline is not None and kline["closes"] == [100.0, 102.0]

    # 末根早于目标日 → 视为数据未就绪，不能用旧日冒充 T 日
    old_bars = _bars(["2026-12-16", "2026-12-17"], [99.0, 100.0])
    monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=30, **kw: list(old_bars))
    assert anchor._fetch_index_snapshot("sh000300", date(2026, 12, 18)) is None
    assert anchor._fetch_index_kline("sh000300", datalen=5, target_date=date(2026, 12, 18)) is None

    monkeypatch.setattr(
        "data.sentiment_panel.get_snapshot",
        lambda d: {"limit_up_count": 50, "limit_down_count": 2, "broken_count": 17, "max_height": 3},
    )
    breadth = anchor._fetch_breadth(date(2026, 12, 18))
    assert breadth["advance_ratio"] is None
    assert breadth["limit_up_count"] == 50
    assert breadth["_degraded"] is True and breadth["_historical"] is True

    assert anchor._fetch_macro_anchor(date(2026, 12, 18)) is None
    nb = anchor._fetch_northbound_pricer(days=20, target_date=date(2026, 12, 18))
    assert nb["data_quality"]["degraded_fields"] == ["northbound.historical_unavailable"]


def test_market_anchor_analyze_historical_degrades_realtime_only_fields(monkeypatch):
    import market_anchor as anchor

    seen = {}
    monkeypatch.setattr(
        anchor,
        "_fetch_index_snapshot",
        lambda code, target=None: {"price": 100.0, "change_pct": 1.0, "pe_percentile": 50},
    )
    monkeypatch.setattr(
        anchor,
        "_fetch_index_kline",
        lambda code, datalen=30, target_date=None: {
            "closes": [100.0] * 30,
            "volumes": [1000] * 30,
            "ma20": 100.0,
        },
    )
    monkeypatch.setattr(anchor, "_fetch_breadth", lambda target=None: None)
    monkeypatch.setattr(anchor, "_compute_multi_timeframe", lambda code, target_date=None: None)
    monkeypatch.setattr(anchor, "_fetch_macro_anchor", lambda target_date=None: None)
    monkeypatch.setattr(anchor, "_fetch_liquidity_volatility", lambda stock, code, target_date=None: None)

    def fake_sector_analyze(**kw):
        seen["sector_kwargs"] = kw
        return {
            "etfs": [],
            "strong_sectors": [],
            "weak_sectors": [],
            "stock_sector_compare": None,
            "data_quality": {"degraded_fields": []},
        }

    def fake_rotation(window=5, target_date=None):
        seen["rotation_target"] = target_date
        return {"data_quality": {}}

    def fake_northbound(days=20, target_date=None):
        seen["northbound_target"] = target_date
        return {"data_quality": {}}

    monkeypatch.setattr(anchor.sector_etf_strength, "analyze", fake_sector_analyze)
    monkeypatch.setattr(anchor, "_fetch_sector_rotation", fake_rotation)
    monkeypatch.setattr(anchor, "_fetch_northbound_pricer", fake_northbound)
    result = anchor.analyze(
        fetch_sector=True,
        fetch_portfolio=False,
        fetch_rotation=True,
        fetch_northbound=True,
        target_date="2026-12-18",
    )
    assert result["as_of"] == "2026-12-18T15:00:00"
    assert result["target_date"] == "2026-12-18"
    assert result["historical"] is True
    assert result["macro"] is None and result["leverage"] is None
    assert "macro.historical_unavailable" in result["data_quality"]["degraded_fields"]
    assert "breadth" in result["data_quality"]["degraded_fields"]
    assert result["regime_confidence"] == "low"
    assert seen["sector_kwargs"]["target_date"] == date(2026, 12, 18)
    assert seen["rotation_target"] == date(2026, 12, 18)
    assert seen["northbound_target"] == date(2026, 12, 18)


def test_sector_etf_historical_quotes_and_analyze(monkeypatch):
    import sector_etf_strength as ses

    bars = _bars(["2026-12-17", "2026-12-18"], [1.0, 1.02])
    monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=30, **kw: list(bars))
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 21, 8, 0))

    quotes = ses._fetch_etf_quotes(["sh512690"], target_date=date(2026, 12, 18))
    q = quotes["sh512690"]
    assert q["price"] == 1.02
    assert q["change_pct"] == 2.0
    assert q["turnover"] is None and q["total_cap"] is None and q["pe"] is None
    assert set(q["missing_fields"]) == {"turnover", "total_cap", "pe"}

    # 末根不是目标日 → 该 ETF 不计入有效行情
    monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=30, **kw: list(bars[:1]))
    assert ses._fetch_etf_quotes(["sh512690"], target_date=date(2026, 12, 18)) == {}
    monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=30, **kw: list(bars))

    monkeypatch.setattr(
        ses,
        "_load_sector_etfs",
        lambda: [{"code": "sh512690", "name": "白酒ETF", "category": "消费", "bk_code": None}],
    )
    monkeypatch.setattr(ses, "_fetch_etf_quotes", lambda codes, target_date=None: quotes)
    out = ses.analyze(stock_code=None, fetch_index=False, target_date="2026-12-18")
    assert out["as_of"] == "2026-12-18T15:00:00"
    assert out["etfs"][0]["code"] == "sh512690"
    assert out["data_quality"]["etf_quotes_ok"] is True


def test_compute_rotation_strength_historical_uses_target_bars(monkeypatch):
    import sector_etf_strength as ses

    metas = [
        {"code": "sh512690", "name": "白酒ETF", "category": "消费", "bk_code": None},
        {"code": "sh512480", "name": "半导体ETF", "category": "科技", "bk_code": None},
    ]
    days = ["2026-12-12", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"]
    bars_by_code = {
        "sh512690": _bars(days, [1.0, 1.01, 1.02, 1.03, 1.04]),
        "sh512480": _bars(days, [1.0, 1.05, 1.10, 1.12, 1.15]),
    }
    monkeypatch.setattr(ses, "_load_sector_etfs", lambda: metas)
    monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=30, **kw: list(bars_by_code[code]))
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 21, 8, 0))

    res = ses.compute_rotation_strength(window=4, target_date="2026-12-18")
    assert res is not None
    assert [r["code"] for r in res["etfs"]] == ["sh512690", "sh512480"]
    assert res["data_quality"]["degraded_fields"] == []
