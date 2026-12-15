"""离线回归：实际返回的标的、数据源和个股结论必须与完整性一致。"""

import json
import sys
from datetime import date, datetime
from functools import partial
from unittest.mock import Mock

import pytest

import data
import quote
import stock
from business import finance_freshness, stock_analysis as analysis
from common import data_quality as dq
from data.types import FinanceMeta, FinanceRecord, KlineBar, Quote, QuoteEvidence

CODE = "sh600001"
OTHER = "sz000001"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(data, "get_last_fallback_chain", lambda domain, code: [])
    monkeypatch.setattr(data, "get_last_success_provider", lambda domain, code: None)


def test_only_requested_rows_can_supply_or_degrade_quotes():
    rows = [
        {"code": "sh000001", "price": 99, "source": "unrelated", "is_minimal": True},
        {"code": CODE, "price": 0, "source": "empty"},
        {"code": "600001", "price": 10, "source": "valid"},
        {"code": CODE, "price": 10, "source": "duplicate"},
        None,
    ]
    out = dq.envelope_rows(rows, expected_codes=[CODE, "600001"])
    quality = out["data_quality"]
    assert quality["status"] == "ok"
    assert quality["winners"] == {"quote": "valid"}
    assert out["rows"] == [{"code": CODE, "price": 10, "source": "valid"}]
    assert rows[2]["code"] == "600001"
    failed = dq.envelope_rows(rows, expected_codes=[OTHER])
    assert failed["rows"] == [] and failed["data_quality"]["winners"] == {}
    assert failed["data_quality"]["missing_codes"] == [OTHER]


@pytest.mark.parametrize("price", [0, -1, True, float("nan"), float("inf"), "--"])
def test_quote_cli_nulls_unusable_price_in_both_json_modes(monkeypatch, capsys, price):
    rows = [Quote(code=CODE, price=price, source="broken"), Quote(code=OTHER, price=15, source="ok-source")]
    monkeypatch.setattr(quote, "get_quotes", lambda codes, use_cache: rows)
    for flags in (["-j", "--json-envelope"], ["-j"], []):
        monkeypatch.setattr(sys, "argv", ["quote.py", f"{CODE},{OTHER}", *flags])
        quote.main()
        text = capsys.readouterr().out
        if not flags:
            assert "degraded 1/2 只报价" in text.splitlines()[0]
            assert "ok-source" in text.splitlines()[0] and "broken" not in text
            assert f"缺少有效报价：{CODE}" in text
            continue
        out = json.loads(text, parse_constant=pytest.fail)
        if isinstance(out, dict):
            assert out["data_quality"]["missing_codes"] == [CODE]
            assert out["data_quality"]["winners"] == {"quote": "ok-source"}
            out = out["rows"]
        assert out[0]["price"] is None and out[0]["change_pct"] is None
        assert out[1]["price"] == 15


def test_non_realtime_quote_is_factual_only():
    row = {"code": CODE, "price": 10, "is_realtime": False}
    assert dq.quote_flags([row]) == ((), ("quote",))
    out = dq.envelope_rows([row], expected_codes=[CODE])
    assert out["data_quality"]["status"] == "degraded"
    assert out["data_quality"]["missing_codes"] == []
    assert out["rows"][0]["price"] == 10


@pytest.fixture
def sample(monkeypatch):
    q = Quote(code=CODE, price=10, source="live")
    today = date(2026, 6, 15)
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 6, 15, 15))
    bars = [
        KlineBar(
            day=date(2026, 6, day).isoformat(),
            adjust="qfq",
            open=10,
            close=10,
            high=11,
            low=9,
            volume=100,
            source="bars",
        )
        for day in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12, 15)
    ]
    monkeypatch.setattr(analysis, "check_daily_kline", partial(analysis.check_daily_kline, today=today))
    monkeypatch.setattr(
        finance_freshness,
        "check_finance_freshness",
        partial(finance_freshness.check_finance_freshness, today=today),
    )
    fin = FinanceRecord(report_date="2026-03-31", period_type="quarterly", eps=0, source="report")
    meta = FinanceMeta(requested_periods=1, actual_periods=1)
    score = Mock(return_value={"score": 88, "buy_signals": ["买入"]})
    monkeypatch.setattr(analysis, "get_quote", lambda code: q if code == CODE else Quote(code=code, price=100))
    monkeypatch.setattr(analysis, "get_kline", lambda *args: bars)
    monkeypatch.setattr(analysis, "get_finance", lambda *a, **kw: ([fin], meta))
    monkeypatch.setattr(analysis, "profile_stock", lambda *a, **kw: {"industry": "测试"})
    monkeypatch.setattr(analysis, "_analyze_technical", lambda bars, **kwargs: {"ma": "多头"})
    monkeypatch.setattr(analysis, "_calculate_composite_score", score)
    return q, bars, fin, meta, score


@pytest.mark.parametrize("chain", [[], [{"provider": "first", "event": "empty", "detail": "无数据"}], None])
def test_stock_uses_request_chain_for_header_and_scoring(monkeypatch, sample, chain):
    sample[0].evidence = QuoteEvidence("live", chain, cache_hit=True)
    monkeypatch.setattr(
        data, "get_last_fallback_chain", lambda domain, code: [{"provider": "previous"}] if domain == "quote" else []
    )
    result = analysis.analyze(CODE, finance_periods=1)
    quality = result["data_quality"]
    assert "previous" not in json.dumps(result)
    assert "缓存" in result["data_sources"][0]
    assert quality["quote_cache_hit"] and quality["quote_chain_known"] is (chain is not None)
    assert quality["conclusions_allowed"] is (chain == [])
    assert sample[-1].called is (chain == [])
    if chain:
        assert quality["sources"]["quote"] == ["first"] and "first 无数据" in result["data_sources"][0]


def test_finance_fallback_uses_the_managers_exact_key(monkeypatch, sample):
    def chain(domain, code):
        return [{"provider": "primary", "detail": "无数据"}] if (domain, code) == ("finance", CODE.upper()) else []

    monkeypatch.setattr(data, "get_last_fallback_chain", chain)
    result = analysis.analyze(CODE, finance_periods=1)
    sample[-1].assert_not_called()
    assert "primary" in result["data_sources"][-1]
    quality = result["data_quality"]
    assert quality["sources"] == {"finance": ["primary"]}
    assert quality["winners"] == {"quote": "live", "kline": "bars", "finance": "report"}
    assert not quality["conclusions_allowed"] and not result.get("technical")


@pytest.mark.parametrize(
    "case", ["no_metrics", "invalid_eps", "truncated", "cache_short", "stale", "delayed", "minimal"]
)
def test_service_blocks_scoring_before_cli(sample, case):
    q, _, fin, meta, score = sample
    if case == "no_metrics":
        fin.eps = None
    if case == "invalid_eps":
        fin.eps, fin.roe = "--", 0
    if case == "truncated":
        meta.is_periods_truncated = True
    if case == "cache_short":
        meta.cache_hit, meta.requested_periods = True, 4
    if case == "stale":
        fin.report_date = "2025-09-30"
    if case == "delayed":
        q.is_realtime = False
    if case == "minimal":
        q.is_minimal = True
    result = analysis.analyze(CODE, finance_periods=meta.requested_periods)
    score.assert_not_called()
    assert not result.get("score") and not result.get("technical")
    assert result["data_quality"]["status"] == ("partial" if case == "no_metrics" else "degraded")
    if case == "stale":
        assert result["finance_meta"]["is_stale"]
    if case == "invalid_eps":
        assert result["finance"]["eps"] is None and result["finance"]["roe"] == 0
    assert "关注买入" not in stock.render_brief(result)


@pytest.mark.parametrize("dirty", [True, None, float("inf"), "10", 0])
def test_one_invalid_bar_degrades_even_above_minimum(sample, dirty):
    _, bars, _, _, score = sample
    bars[-1].close = dirty
    result = analysis.analyze(CODE, finance_periods=1)
    score.assert_not_called()
    assert result["kline_count"] == 10
    assert result["data_quality"]["degraded_domains"] == ["kline"]
    assert result["data_warnings"]


def test_disclosed_zero_is_real_and_missing_domains_have_no_winner(sample, monkeypatch):
    monkeypatch.setattr(data, "get_last_success_provider", lambda domain, code: "previous")
    result = analysis.analyze(CODE, finance_periods=1)
    assert result["score"]["score"] == 88
    assert result["data_quality"]["winners"]["finance"] == "report"
    sample[2].eps = None
    result = analysis.analyze(CODE, finance_periods=1)
    assert "finance" not in result["data_quality"]["winners"]
    assert "previous" not in stock.dq_header(result)


def test_invalid_valuation_and_change_never_leave_nonfinite_json():
    row = {"code": CODE, "price": "10.5", "change_pct": float("inf"), "pe": float("nan")}
    assert dq.quote_flags([row]) == ((), ("quote",))
    for expected in ([CODE], None):
        out = dq.envelope_rows([row], expected_codes=expected)
        assert out["rows"] == [{"code": CODE, "price": 10.5, "change_pct": None, "pe": None}]
        assert out["data_quality"]["status"] == "degraded"
        assert "rows.0.pe" in out["data_quality"]["degraded_fields"]
        json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("field,bad", [("code", OTHER), ("price", float("inf")), ("price", False)])
def test_bad_stock_quote_is_not_used_for_profile_or_scoring(sample, field, bad):
    setattr(sample[0], field, bad)
    out = analysis.analyze(CODE, finance_periods=1)
    assert out["price"] is out["change_pct"] is None
    assert "profile" not in out
    assert out["data_quality"]["missing_domains"] == ["quote"]
    assert "quote" not in out["data_quality"]["winners"]
    sample[-1].assert_not_called()


def test_stock_cli_keeps_facts_after_two_fetch_failures(monkeypatch, sample, capsys):
    def unavailable(*args):
        raise TimeoutError("模拟超时")

    monkeypatch.setattr(analysis, "get_quote", unavailable)
    monkeypatch.setattr(analysis, "get_kline", unavailable)
    monkeypatch.setattr(stock, "_known_code", lambda code: pytest.fail("仍有财务数据，无需查股票池"))
    monkeypatch.setattr(sys, "argv", ["stock.py", CODE, "-j"])
    stock.main()
    result = json.loads(capsys.readouterr().out, parse_constant=pytest.fail)
    assert result["data_quality"]["status"] == "partial"
    assert result["data_quality"]["winners"] == {"finance": "report"}
    assert result["finance"]["eps"] == 0 and result["score"] is None
    monkeypatch.setattr(sys, "argv", ["stock.py", CODE, "--brief"])
    stock.main()
    text = capsys.readouterr().out
    assert "partial 1/3" in text.splitlines()[0] and "EPS 0.00" in text
    assert "关注买入" not in text


def test_complete_failure_still_triggers_blackout(monkeypatch):
    monkeypatch.setattr(stock, "_known_code", lambda code: False)
    result = {"price": None, "data_failed": ["行情", "财务", "K线"]}
    assert "代码可能不存在" in stock._check_data_blackout(result, CODE)
