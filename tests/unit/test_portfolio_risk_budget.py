"""以确定性收益序列验证 Euler 分解、缺口和组合入口。"""

import json
import math
import statistics
import sys
from datetime import datetime, timedelta

import pytest

import data
import portfolio_review as cli
from data.config import is_trading_day
from data.types import KlineBar, Quote
from portfolio.daily import daily_review, format_daily_review
from portfolio.manager import PortfolioManager
from portfolio.risk_budget import BudgetLimits, format_risk_budget, risk_budget

A = "sh600001"
B = "sz000002"
NOW = datetime(2026, 12, 15, 15, 30)
PRICES = {A: 10.0, B: 20.0}


def positions():
    return [
        {"code": A, "name": "甲", "quantity": 200, "cost": 9, "tags": ["长线", "银行"]},
        {"code": B, "name": "乙", "quantity": 50, "cost": 18, "tags": ["保险"]},
    ]


def bars(multiplier, n=65):
    days = []
    day = NOW.date()
    while len(days) <= n:
        if is_trading_day(day):
            days.append(day)
        day -= timedelta(days=1)
    price = 10.0
    rows = []
    for i, day in enumerate(reversed(days)):
        price *= 1 + multiplier * (-1 if i % 2 == 0 else 1) / 100
        rows.append(
            KlineBar(
                day=day.isoformat(),
                open=price,
                close=price,
                high=price,
                low=price,
                volume=100,
                source="mock",
                adjust="qfq",
            )
        )
    return rows


@pytest.fixture
def market(monkeypatch):
    monkeypatch.setattr("dev.clock._now_func", lambda: NOW)
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    rows = {A: bars(1), B: bars(-1), "sh000300": bars(0.5)}
    calls = []

    def kline(code, **kwargs):
        calls.append((code, kwargs))
        return rows[code][-kwargs["datalen"] :]

    monkeypatch.setattr(data, "get_kline", kline)
    monkeypatch.setattr(data, "get_quotes", lambda *a, **k: pytest.fail("不应访问未注入的报价"))
    return rows, calls


def test_signed_shares_reconcile_and_limits_are_explicit(market):
    report = risk_budget(positions(), PRICES, days=60, limits=BudgetLimits(90, 80, 3))
    assert report["conclusions_allowed"] and report["sample_days"] == 60
    assert report["end"] == "2026-12-15"
    expected = statistics.stdev([0.01 / 3, -0.01 / 3] * 30) * math.sqrt(252) * 100
    assert report["annual_vol_pct"] == pytest.approx(expected, abs=1e-6)
    assert [row["risk_share_pct"] for row in report["stocks"]] == [200, -100]
    assert sum(row["vol_contribution_pp"] for row in report["stocks"]) == pytest.approx(expected, abs=1e-6)
    assert [row["sector"] for row in report["sectors"]] == ["金融"]
    assert report["sectors"][0]["risk_share_pct"] == 100
    assert [item["scope"] for item in report["breaches"]] == ["stocks", "sectors", "portfolio"]
    assert "-100.00%" in format_risk_budget(report)
    assert report["data_quality"]["winners"]["kline"] == "mock"
    assert not risk_budget(positions(), PRICES, days=60)["breaches"]
    json.dumps(report, allow_nan=False)


def test_one_stock_and_equal_limit(market):
    report = risk_budget(positions()[:1], PRICES, days=40, limits=BudgetLimits(100, 100))
    assert report["stocks"][0]["risk_share_pct"] == 100 and not report["breaches"]
    assert report["stocks"][0]["weight_pct"] == 100


@pytest.mark.parametrize(
    "bad",
    [
        None,
        0,
        True,
        float("nan"),
        {"price": 10, "is_minimal": True},
        {"price": 10, "fetch_time": "2026-12-15T14:59:00"},
    ],
)
def test_no_reweighting_or_cost_substitution(market, bad):
    report = risk_budget(positions(), {A: bad, B: 20}, days=60, limits=BudgetLimits(1))
    assert not report["conclusions_allowed"] and not report["breaches"]
    assert report["annual_vol_pct"] is None and not report["stocks"]
    assert A in format_risk_budget(report) and not market[1]
    assert report["history"] == {} and "kline" not in report["data_quality"]["required"]


def test_suspension_excludes_both_intervals_and_intraday_close(market, monkeypatch):
    rows, _ = market
    del rows[B][-10]
    report = risk_budget(positions(), PRICES, days=60, limits=BudgetLimits(1))
    assert report["sample_days"] == 58 and not report["conclusions_allowed"]
    assert not report["breaches"] and report["annual_vol_pct"] is not None
    monkeypatch.setattr("dev.clock._now_func", lambda: NOW.replace(hour=10))
    rows[B] = bars(-1)
    rows[A][-1].close = 99999
    report = risk_budget(positions(), PRICES, days=60)
    assert report["sample_days"] == 60 and report["end"] == "2026-12-14"
    assert report["stocks"][0]["risk_share_pct"] == 200


@pytest.mark.parametrize(
    "reason", ["empty", "short", "mixed", "future", "flat", "duplicate", "bad_quantity", "unknown"]
)
def test_unavailable_or_incomplete_never_emits_breach(market, reason):
    rows, _ = market
    held = positions()
    if reason == "empty":
        held = []
    elif reason == "short":
        rows[B] = rows[B][-40:]
    elif reason == "mixed":
        rows[A][12].adjust = "none"
    elif reason == "future":
        rows[A][-1].day = "2026-12-16"
    elif reason == "flat":
        rows[B] = bars(-2)
    elif reason == "duplicate":
        held.append({**held[0], "code": "600001"})
    elif reason == "bad_quantity":
        held[0]["quantity"] = True
    elif reason == "unknown":
        held[1]["tags"] = ["长线"]
    report = risk_budget(held, PRICES, days=60, limits=BudgetLimits(1, 1, 1))
    assert not report["data_quality"]["conclusions_allowed"] and not report["breaches"]
    assert report["issues"]
    if reason != "unknown":
        assert report["annual_vol_pct"] is None and report["stocks"] == []
    json.dumps(report, allow_nan=False)


@pytest.mark.parametrize(
    "option,value", [("--days", "39"), ("--stock-limit", "101"), ("--sector-limit", "-1"), ("--vol-limit", "nan")]
)
def test_reject_bad_limits_before_loading_account(market, option, value, monkeypatch):
    monkeypatch.setattr(cli, "_load_account", lambda *a: pytest.fail("不能读账户"))
    monkeypatch.setattr(sys, "argv", ["portfolio_review.py", "risk-budget", option, value])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and not market[1]


def test_daily_rejects_oversized_budget_before_loading_account(market, monkeypatch):
    monkeypatch.setattr("portfolio.manager.PortfolioManager", lambda **kw: pytest.fail("不能读账户"))
    monkeypatch.setattr(sys, "argv", ["portfolio_review.py", "daily", "--with-risk-budget", "--risk-days", "2521"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and not market[1]


def test_cli_and_daily_share_current_snapshot(market, tmp_path, monkeypatch, capsys):
    _, calls = market
    path = tmp_path / "portfolio_virtual.json"
    path.write_text(json.dumps(dict(version=2, positions=positions(), watchlist=[], initial_capital=10000)))
    original = path.read_bytes()
    monkeypatch.setattr("portfolio.manager._data_dir", lambda: tmp_path)
    monkeypatch.setattr("portfolio.health_report._read_regime_state", lambda: {"age_minutes": None})
    requests = []

    def quotes(codes, use_cache):
        requests.append((codes, use_cache))
        return [Quote(code=c, price=PRICES[c], source="mock", fetch_time=NOW.isoformat()) for c in codes]

    monkeypatch.setattr(data, "get_quotes", quotes)
    monkeypatch.setattr(
        sys, "argv", ["portfolio_review.py", "risk-budget", "--virtual", "--no-cache", "--days", "60", "-j"]
    )
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["account"] == "模拟盘" and result["sample_days"] == 60
    assert requests == [([A, B], False)] and all(not kw["use_cache"] for _, kw in calls)
    calls.clear()
    report = daily_review(PortfolioManager(virtual=True), PRICES, risk_days=60, with_risk_budget=True)
    assert report["risk_budget"]["stocks"] == result["stocks"]
    assert sorted(c for c, _ in calls) == sorted([A, B, "sh000300"])
    assert "持仓年化波动率" in format_daily_review(report)
    assert path.read_bytes() == original
