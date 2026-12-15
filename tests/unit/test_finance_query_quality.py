"""财务查询的缓存、覆盖率和披露期证据。"""

import json
import sys
from datetime import datetime

import pytest

import data
import finance
from data.types import FinanceMeta, FinanceRecord


@pytest.fixture
def query(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(data.cache, "CACHE_DIR", tmp_path)
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 15, 10))

    def invoke(*args, exit_code=0):
        monkeypatch.setattr(sys, "argv", ["finance.py", *args])
        if exit_code:
            with pytest.raises(SystemExit) as exc:
                finance.main()
            assert exc.value.code == exit_code
        else:
            finance.main()
        return capsys.readouterr()

    return invoke


def test_cache_hit_preserves_truncation_and_time(query, monkeypatch):
    import fetchers.finance.akshare_balance as balance

    monkeypatch.setattr(balance, "enrich_with_balance_sheet", lambda rows, *a, **kw: rows)
    data._load_fetchers()
    calls = []

    def fetch(code, **kwargs):
        calls.append(code)
        return [{"REPORT_DATE": "2026-09-30", "EPSJB": "0.01", "source": "akshare_finance"}]

    monkeypatch.setattr(data._finance_manager, "fetch", fetch)
    monkeypatch.setattr(data, "_now_iso", lambda: "2026-12-15T09:31:00")
    _, live = data.get_finance("600519", periods=8)
    monkeypatch.setattr(data, "_now_iso", lambda: "2026-12-15T10:01:00")
    rows, cached = data.get_finance("SH600519", periods=8)
    assert calls == ["SH600519"]
    assert cached.cache_hit and not live.cache_hit
    assert cached.is_periods_truncated and cached.is_degraded
    assert cached.fallback_source == live.fallback_source == "akshare_finance"
    assert cached.fetch_time == live.fetch_time == rows[0].fetch_time == "2026-12-15T09:31:00"


def test_batch_reports_requested_symbols_in_order_and_respects_no_cache(query, monkeypatch):
    calls = []

    def fetch(code, use_cache=True, periods=4):
        calls.append((code, use_cache, periods))
        meta = FinanceMeta(requested_periods=periods, source="sample")
        if code == "SZ000001":
            return [], meta
        return [FinanceRecord(report_date="2026-09-30", eps=0, roe=1.0, source="sample")], meta

    monkeypatch.setattr(finance, "get_finance", fetch)
    result = query("-c", "600519,SH600519,000001", "-j", "--no-cache", "--json-envelope", "--periods", "1")
    payload = json.loads(result.out)
    assert sorted(calls) == [("SH600519", False, 1), ("SZ000001", False, 1)]
    assert list(payload["finance_meta"]) == ["SH600519", "SZ000001"]
    assert payload["records"]["SH600519"][0]["eps"] == 0
    quality = payload["data_quality"]
    assert quality["status"] == "degraded" and quality["conclusions_allowed"] is False
    assert quality["missing_codes"] == ["SZ000001"]
    assert quality["row_counts"]["finance"] == {"missing_rows": 1, "total_rows": 2}
    text = query("-c", "600519,000001", "--periods", "1").out
    assert "1/2" in text.splitlines()[0] and "SZ000001" in text


def test_legacy_json_and_explicit_coverage(query, monkeypatch):
    calls = []

    def fetch(code, use_cache=True, periods=4):
        calls.append(use_cache)
        return [FinanceRecord(report_date="2026-09-30", eps=0, roe=2)], FinanceMeta(source="sample")

    monkeypatch.setattr(finance, "get_finance", fetch)
    raw = json.loads(query("sh600519", "-j", "--no-cache").out)
    assert list(raw) == ["SH600519"] and calls == [False]
    full = json.loads(query("sh600519", "-j", "--json-envelope", "--periods", "1").out)
    assert full["data_quality"]["conclusions_allowed"]
    assert full["records"] == raw
    short = json.loads(query("sh600519", "-j", "--json-envelope", "--periods", "8").out)
    assert short["finance_meta"]["SH600519"]["is_periods_truncated"]
    assert short["data_quality"]["degraded_codes"] == ["SH600519"]


@pytest.mark.parametrize("report_date", ["2020-09-30", "2099-09-30", "2026-09-31", ""])
def test_bad_or_stale_period_does_not_authorize_conclusions(query, monkeypatch, report_date):
    row = FinanceRecord(report_date=report_date, roe=1.2, source="sample")
    monkeypatch.setattr(finance, "get_finance", lambda *a, **k: ([row], FinanceMeta()))
    output = json.loads(query("SH600519", "-j", "--json-envelope", "--periods", "1").out)
    assert not output["data_quality"]["conclusions_allowed"]
    assert output["finance_meta"]["SH600519"]["reasons"]


def test_no_data_json_failure_preserves_requested_coverage(query, monkeypatch):
    monkeypatch.setattr(finance, "get_finance", lambda *a, **k: ([], FinanceMeta()))
    payload = json.loads(query("600519", "-j", "--json-envelope", exit_code=1).out)
    assert payload["error_code"] == "no_data" and payload["data_quality"]["status"] == "failed"
    assert payload["data_quality"]["missing_codes"] == ["SH600519"]
    assert payload["records"] == {}


@pytest.mark.parametrize("dirty", [True, "nan", "INF", "broken"])
def test_bad_numbers_do_not_become_zero(dirty):
    row = data._dict_to_finance({"ROEJQ": dirty, "EPSJB": 0, "TOTAL_OPERATE_INCOME": "1,000,000,000"})
    assert row.roe is None and row.eps == 0
    json.dumps(row.to_dict(), allow_nan=False)
