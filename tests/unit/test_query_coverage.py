"""从真实命令入口验证请求覆盖率、缺数和跨查询隔离。"""

import json
import sys

import pytest

import data
import kline
import quote
import sector
from common import data_quality as dq
from data.types import Quote

CODES = ["sh600001", "sz000001"]


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(data, "get_last_fallback_chain", lambda domain, code: [])
    monkeypatch.setattr(data, "get_last_success_provider", lambda domain, code: None)


def run(monkeypatch, capsys, module, *args, no_data=False):
    monkeypatch.setattr(sys, "argv", [module.__name__, *args])
    if no_data:
        with pytest.raises(SystemExit) as exc:
            module.main()
        assert exc.value.code == 1
    else:
        module.main()
    output = capsys.readouterr().out
    if no_data and "-j" in args:
        assert json.loads(output)["error_code"] == "no_data"
    return output


@pytest.mark.parametrize("count,status", [(0, "failed"), (1, "degraded"), (2, "ok")])
@pytest.mark.parametrize("entry", ["quote", "测试行业", "000001"])
def test_requested_universe(monkeypatch, capsys, entry, count, status):
    rows = [Quote(code=c, price=10, source="test") for c in CODES[:count]]
    if entry == "quote":
        monkeypatch.setattr(quote, "get_quotes", lambda codes, use_cache: rows)
        args = (quote, ",".join(CODES + ["600001"]))
        extra = ["--json-envelope"]
    else:
        monkeypatch.setattr(sector, "_load_sector_stocks", lambda: {"测试行业": CODES, "重复板块": CODES})
        monkeypatch.setattr(sector, "fetch_sector_quotes", lambda codes: [q.to_dict() for q in rows])
        monkeypatch.setattr(sector, "fetch_sector_finance", lambda codes: {})
        args = (sector, entry)
        extra = []
    no_data = entry == "quote" and count == 0
    payload = json.loads(run(monkeypatch, capsys, *args, "-j", *extra, no_data=no_data))
    quality = payload["data_quality"]
    assert quality["status"] == status
    assert quality["conclusions_allowed"] is (count == 2)
    assert set(quality["missing_codes"]) == set(CODES[count:])
    first = run(monkeypatch, capsys, *args, no_data=no_data).splitlines()[0]
    assert f"{status} {count}/2 只报价" in first


@pytest.mark.parametrize("status,expected", [("failed", None), ("partial", None), ("empty", 50)])
def test_event_factor_distinguishes_missing_from_empty(monkeypatch, status, expected):
    from data import event
    from strategies.factors.registry import compute_all_factors, compute_phase_factors

    statuses = {kind: {"status": "empty"} for kind in event.EVENT_TYPES}
    statuses["lockup"]["status"] = status
    monkeypatch.setattr(event, "get_events", lambda code, days: {"event_status": statuses})
    args = ({}, {}, {}, "", CODES[0])
    assert compute_phase_factors(1, *args, weights={"event": 1}) == {"event": expected}
    assert compute_all_factors(*args, weights={"event": 1}) == {"event": expected}


def test_unrelated_or_duplicate_rows_do_not_fill_gaps():
    rows = [{"code": c, "price": 10} for c in (CODES[0], CODES[0], "sh000001")]
    quality = dq.envelope_rows(rows, expected_codes=CODES)["data_quality"]
    assert quality["missing_codes"] == ["sz000001"]
    assert quality["status"] == "degraded"
    assert dq.envelope_rows([])["data_quality"]["status"] == "ok"


def test_batch_does_not_inherit_unrelated_sources(monkeypatch):
    monkeypatch.setattr(
        data, "get_last_fallback_chain", lambda domain, code: [{"provider": "other"}] if not code else []
    )
    monkeypatch.setattr(data, "get_last_success_provider", lambda domain, code: "other" if not code else None)
    quality = dq.envelope_rows([{"price": 10}])["data_quality"]
    assert quality["status"] == "ok" and not quality["winners"]
    assert dq.envelope({}, required=("quote",))["data_quality"]["status"] == "ok"


def test_matching_fallback_is_disclosed(monkeypatch):
    monkeypatch.setattr(
        data, "get_last_fallback_chain", lambda domain, code: [{"provider": "a"}] if code == CODES[0] else []
    )
    rows = [{"code": c, "price": 10, "source": "b"} for c in CODES]
    quality = dq.envelope_rows(rows, expected_codes=CODES)["data_quality"]
    assert quality["status"] == "degraded"
    assert quality["sources"]["quote"] == ["a"]
    assert not quality["conclusions_allowed"]


def test_quote_no_cache_and_legacy_list(monkeypatch, capsys):
    calls = []

    rows = [Quote(code=CODES[0], price=10)]

    def get_quotes(codes, use_cache):
        calls.append(use_cache)
        return rows

    monkeypatch.setattr(quote, "get_quotes", get_quotes)
    result = json.loads(run(monkeypatch, capsys, quote, CODES[0], "--no-cache", "-j"))
    assert isinstance(result, list) and result[0]["code"] == CODES[0]
    rows.clear()
    run(monkeypatch, capsys, quote, CODES[0], "--no-cache", "-j", no_data=True)
    assert calls == [False, False]


@pytest.mark.parametrize("prices,status", [([], "failed"), ([10, None], "degraded"), ([10, 11], "ok")])
def test_kline_reports_bars_not_stocks(monkeypatch, capsys, prices, status):
    bars = [dict(day="2026-01-02", open=10, high=11, low=9, close=p, volume=100) for p in prices]
    monkeypatch.setattr(kline, "fetch", lambda *a, **kw: bars)
    text = run(monkeypatch, capsys, kline, CODES[0], "-j", "--json-envelope", no_data=not prices)
    quality = json.loads(text)["data_quality"]
    assert quality["required"] == ["kline"]
    assert quality["status"] == status
    assert quality["conclusions_allowed"] is (status == "ok")
    first = run(monkeypatch, capsys, kline, CODES[0], no_data=not prices).splitlines()[0]
    assert status in first and "只报价" not in first
    assert "根K线" in first if prices else "kline（缺失）" in first


@pytest.mark.parametrize("value", [True, float("inf"), float("nan"), "-inf"])
def test_invalid_price(value):
    assert not dq.usable_price(value)
