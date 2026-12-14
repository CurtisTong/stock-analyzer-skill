"""查询覆盖率、缺数与空结果的入口级回归（对齐合并后的主线接口）。"""

import json
import sys

import pytest

import data
import kline
import quote
import sector
from common import data_quality as dq

CODES = ["sh600001", "sz000001"]


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(data, "get_last_fallback_chain", lambda domain, code: [])
    monkeypatch.setattr(data, "get_last_success_provider", lambda domain, code: None)


def run(monkeypatch, capsys, module, *args):
    monkeypatch.setattr(sys, "argv", [module.__name__, *args])
    module.main()
    return capsys.readouterr().out


@pytest.mark.parametrize("count,status", [(0, "failed"), (1, "degraded"), (2, "ok")])
def test_requested_quote_universe(count, status):
    rows = [{"code": code, "price": 10} for code in CODES[:count]]
    quality = dq.envelope_rows(rows, codes=CODES)["data_quality"]
    assert quality["status"] == status
    assert quality["conclusions_allowed"] is (count == 2)
    assert quality["missing_codes"] == CODES[count:]


def test_duplicate_or_unrelated_rows_do_not_fill_gaps():
    rows = [{"code": CODES[0], "price": 10}, {"code": CODES[0], "price": 10}, {"code": "sh000001", "price": 10}]
    quality = dq.envelope_rows(rows, codes=CODES)["data_quality"]
    assert quality["missing_codes"] == ["sz000001"]
    assert quality["status"] == "degraded"
    # 未声明请求范围时，正常空结果不算失败。
    assert dq.envelope_rows([])["data_quality"]["status"] == "ok"


def test_quote_cli_reports_coverage(monkeypatch, capsys):
    from data.types import Quote

    monkeypatch.setattr(quote, "get_quotes", lambda codes, use_cache: [Quote(code=CODES[0], price=10)])
    payload = json.loads(run(monkeypatch, capsys, quote, ",".join(CODES), "-j", "--json-envelope"))
    assert payload["data_quality"]["status"] == "degraded"
    assert payload["data_quality"]["missing_codes"] == ["sz000001"]
    assert payload["data_quality"]["conclusions_allowed"] is False


def test_quote_no_data_emits_error(monkeypatch, capsys):
    monkeypatch.setattr(quote, "get_quotes", lambda codes, use_cache: [])
    with pytest.raises(SystemExit) as exc:
        run(monkeypatch, capsys, quote, CODES[0], "-j")
    assert exc.value.code != 0
    payload = json.loads(capsys.readouterr().out)
    assert payload.get("error") and payload.get("error_code") == "no_data"


def test_kline_empty_is_an_error(monkeypatch, capsys):
    monkeypatch.setattr(kline, "fetch", lambda *a, **kw: [])
    with pytest.raises(SystemExit):
        run(monkeypatch, capsys, kline, CODES[0], "-j")


def test_kline_envelope_counts_bars(monkeypatch, capsys):
    bars = [
        {"day": "2026-01-02", "open": 10, "high": 11, "low": 9, "close": 10, "volume": 100},
        {"day": "2026-01-03", "open": 10, "high": 11, "low": 9, "close": None, "volume": 100},
    ]
    monkeypatch.setattr(kline, "fetch", lambda *a, **kw: bars)
    payload = json.loads(run(monkeypatch, capsys, kline, CODES[0], "-j", "--json-envelope"))
    assert payload["data_quality"]["status"] == "degraded"
    assert payload["data_quality"]["row_counts"]["quote"] == {"missing_rows": 1, "total_rows": 2}
    text = run(monkeypatch, capsys, kline, CODES[0])
    assert "1/2" in text.splitlines()[0]


@pytest.mark.parametrize("count,status", [(0, "failed"), (1, "degraded"), (2, "ok")])
def test_sector_code_query_uses_all_members(monkeypatch, capsys, count, status):
    pool = {"测试行业": CODES, "重复板块": CODES}
    rows = [{"code": code, "name": "甲", "price": 10, "change_pct": 0} for code in CODES[:count]]
    monkeypatch.setattr(sector, "_load_sector_stocks", lambda: pool)
    monkeypatch.setattr(sector, "fetch_sector_quotes", lambda codes: rows)
    monkeypatch.setattr(sector, "fetch_sector_finance", lambda codes: {})
    payload = json.loads(run(monkeypatch, capsys, sector, CODES[0], "-j"))
    assert payload["data_quality"]["status"] == status
    assert payload["data_quality"]["missing_codes"] == CODES[count:]


@pytest.mark.parametrize("status,expected", [("failed", None), ("degraded", None), ("ok", 50)])
def test_event_factor_uses_event_quality(monkeypatch, status, expected):
    from data import event
    from strategies.factors.registry import compute_phase_factors

    monkeypatch.setattr(
        event,
        "get_events",
        lambda code, days: {"data_quality": {"status": status}, "event_status": {}},
    )
    args = ({}, {}, {}, "", CODES[0])
    assert compute_phase_factors(1, *args, weights={"event": 1}) == {"event": expected}


@pytest.mark.parametrize("value", [True, float("inf"), float("nan"), "-inf"])
def test_invalid_price(value):
    assert not dq.usable_price(value)
