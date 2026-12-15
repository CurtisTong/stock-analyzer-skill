"""合成日估值与断网 CLI，禁止行情或财报补样本。"""

import json
import sys
from datetime import date, timedelta
from unittest.mock import Mock

import pytest

from business.valuation_history import analyze_valuation_history
from common import rate_limiter
from data.config import is_trading_day
from tests.helpers.offline_cli import run_offline_cli

AS_OF = "2026-12-11"
CODE = "sh600519"
ARGS = (CODE, "--valuation-history", "--as-of", AS_OF)


@pytest.fixture(autouse=True)
def _fixed_time(freeze_time, monkeypatch):
    freeze_time("2026-12-11 16:00:00")
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)


def _history(start="2016-12-11", end=AS_OF):
    day = date.fromisoformat(start)
    rows = []
    while day <= date.fromisoformat(end):
        if is_trading_day(day):
            rows.append({"date": day.isoformat(), "pe_ttm": 12, "pb": 2, "dividend_yield": 0})
        day += timedelta(days=1)
    return rows


def _report(tmp_path, rows, end=AS_OF):
    path = tmp_path / "daily.json"
    path.write_text(json.dumps(rows), encoding="utf-8")
    return analyze_valuation_history(CODE, end, path)


def test_equal_daily_weights_midrank_and_calendar_windows(tmp_path):
    rows = _history()
    rows[-2]["pe_ttm"] = 16
    rows[-3]["pe_ttm"] = 11
    rows[-4]["pe_ttm"] = 11
    rows[-5]["pe_ttm"] = -8
    rows[-6]["pe_ttm"] = 0
    result = _report(tmp_path, rows[::-1])
    assert result["data_quality"]["status"] == "ok"
    assert result["data_quality"]["staleness_seconds"] == 0
    assert result["observation_date"] == AS_OF
    pe = result["metrics"]["pe_ttm"]
    assert pe["excluded"]["out_of_range"] == 2
    for n in (3, 5, 10):
        window = pe["windows"][f"{n}y"]
        start = f"{2026-n}-12-11"
        count = sum(row["date"] > start for row in rows) - 2
        assert window["start_date"] == start
        assert window["end_date"] == window["last_date"] == AS_OF
        assert window["first_date"] > start
        assert window["sample_count"] == count
        assert window["below_count"] == 2 and window["equal_count"] == count - 3
        assert window["percentile"] == round(100 * (2 + (count - 3) / 2) / count, 2)
        for key in ("pb", "dividend_yield"):
            assert result["metrics"][key]["windows"][f"{n}y"]["percentile"] == 50


def test_observation_day_is_shared_without_backfill_or_future_leak(tmp_path):
    rows = _history("2023-12-11")
    rows[-1].update(pe_ttm=-1, pb=None, dividend_yield=0)
    rows.extend(
        [
            {"date": "2026-12-14", "pb": 3},
            {"date": "2026-12-05", "pb": 3},
            {"date": "2026-02-30", "pb": 4},
            {"date": "2016-12-11", "pb": 4},
            dict(rows[-1]),
        ]
    )
    result = _report(tmp_path, rows)
    for key in ("invalid_dates", "non_trading", "duplicates", "before_window", "after_as_of"):
        assert result["diagnostics"][key] == 1
    assert result["observation_date"] == AS_OF
    pe, pb, dividend = (result["metrics"][k] for k in ("pe_ttm", "pb", "dividend_yield"))
    assert pe["value"] == -1 and "非正" in pe["windows"]["3y"]["reason"]
    assert pb["value"] is None and pb["windows"]["3y"]["last_date"] < AS_OF
    assert pe["windows"]["3y"]["percentile"] is pb["windows"]["3y"]["percentile"] is None
    assert dividend["value"] == 0 and dividend["windows"]["3y"]["percentile"] == 50
    assert dividend["windows"]["5y"]["percentile"] is None
    assert not result["data_quality"]["conclusions_allowed"]


def test_conflicts_are_per_metric_and_order_independent(tmp_path):
    rows = _history("2023-12-11")
    rows.append({"date": AS_OF, "pe_ttm": 55, "pb": "2.00"})
    first = _report(tmp_path, rows)["metrics"]
    assert first == _report(tmp_path, rows[::-1])["metrics"]
    assert first["pe_ttm"]["excluded"]["conflicting"] == 1
    assert first["pe_ttm"]["value"] is None
    assert "冲突" in first["pe_ttm"]["windows"]["3y"]["reason"]
    assert first["pb"]["windows"]["3y"]["percentile"] == 50
    assert first["dividend_yield"]["value"] == 0


@pytest.mark.parametrize("lag,stale", [(7, False), (8, True)])
def test_freshness_is_relative_to_requested_day(tmp_path, lag, stale):
    end = "2024-02-29"
    last = date.fromisoformat(end) - timedelta(days=lag)
    result = _report(tmp_path, _history("2021-03-01", last.isoformat()), end)
    assert result["diagnostics"]["age_days"] == lag
    assert result["data_quality"]["stale"] is stale
    assert result["data_quality"]["staleness_seconds"] == lag * 86400
    window = result["metrics"]["pb"]["windows"]["3y"]
    assert window["start_date"] == "2021-02-28"
    assert (window["percentile"] is None) is stale


def test_minimum_count_does_not_excuse_late_start_or_long_gap(tmp_path):
    rows = _history("2023-12-12")
    for row in rows:
        if row["date"] < "2024-03-01":
            row["pb"] = 0
        if "2025-01-01" <= row["date"] <= "2025-05-01":
            row["dividend_yield"] = -1
    metrics = _report(tmp_path, rows)["metrics"]
    for key, reason in (("pb", "起点"), ("dividend_yield", "中断")):
        window = metrics[key]["windows"]["3y"]
        assert window["sample_count"] >= window["min_samples"]
        assert window["percentile"] is None and reason in window["reason"]


def test_missing_and_nonfinite_fields_are_not_zero(tmp_path):
    result = _report(tmp_path, [{"date": AS_OF, "pe_ttm": True, "pb": "Infinity", "dividend_yield": "NaN"}])
    assert result["error_code"] == "no_data"
    assert result["data_quality"]["status"] == "failed"
    assert all(m["value"] is None for m in result["metrics"].values())
    json.dumps(result, allow_nan=False)


def test_conflicting_only_and_future_values_do_not_establish_history(tmp_path):
    rows = [{"date": AS_OF, "pb": 1}, {"date": AS_OF, "pb": 2}, {"date": "2026-12-14", "pb": 3}]
    result = _report(tmp_path, rows)
    assert result["error_code"] == "no_data" and result["data_quality"]["status"] == "failed"
    assert result["metrics"]["pb"]["windows"]["10y"]["sample_count"] == 0


def test_tushare_request_and_mapping_use_shared_breaker(monkeypatch):
    ts = Mock()
    frame = ts.pro_api.return_value.daily_basic.return_value
    frame.empty = False
    frame.to_dict.return_value = [
        {"ts_code": "000001.SZ", "trade_date": "20261211", "pe_ttm": None, "pb": 0.9, "dv_ttm": 2.5}
    ]
    monkeypatch.setitem(sys.modules, "tushare", ts)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-fixture")
    limiter = rate_limiter.RateLimiter()
    slot = Mock(wraps=limiter.slot)
    monkeypatch.setattr(limiter, "slot", slot)
    monkeypatch.setattr(rate_limiter, "get_rate_limiter", lambda: limiter)
    result = analyze_valuation_history("000001.SZ", AS_OF)
    slot.assert_called_once_with("tushare")
    ts.pro_api.return_value.daily_basic.assert_called_once_with(
        ts_code="000001.SZ", start_date="20161212", end_date="20261211", fields="ts_code,trade_date,pe_ttm,pb,dv_ttm"
    )
    ts.set_token.assert_not_called()
    assert result["source"] == "Tushare Pro daily_basic"
    assert result["observation_date"] == AS_OF
    assert result["metrics"]["dividend_yield"]["value"] == 2.5
    assert result["metrics"]["pb"]["value"] == 0.9
    assert result["data_quality"]["missing_domains"] == ["pe_ttm"]
    monkeypatch.setattr(rate_limiter, "is_provider_disabled", lambda provider: True)
    assert analyze_valuation_history("000001.SZ", AS_OF)["error_code"] == "no_data"
    assert ts.pro_api.call_count == 1


def test_no_cache_reloads_sdk_and_file_and_never_mixes_sources(tmp_path, monkeypatch, capsys):
    import stock

    ts = Mock()
    frame = ts.pro_api.return_value.daily_basic.return_value
    frame.empty = False
    monkeypatch.setitem(sys.modules, "tushare", ts)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-fixture")
    monkeypatch.setattr(stock, "StockAnalysisService", lambda: pytest.fail("历史估值不应启动五层分析"))
    path = tmp_path / "history.json"
    for source in ([], ["--history-file", str(path)]):
        for value in (1.25, 1.75):
            frame.to_dict.return_value = [{"ts_code": "600519.SH", "trade_date": "20261211", "pb": value}]
            path.write_text(json.dumps([{"date": AS_OF, "pb": value + 1}]), encoding="utf-8")
            monkeypatch.setattr(sys, "argv", ["stock.py", *ARGS, *source, "--no-cache", "-j"])
            stock.main()
            result = json.loads(capsys.readouterr().out)
            assert result["metrics"]["pb"]["value"] == (value + 1 if source else value)
    assert ts.pro_api.return_value.daily_basic.call_count == 2


def test_optional_sdk_unavailable_with_token(monkeypatch):
    monkeypatch.setitem(sys.modules, "tushare", None)
    monkeypatch.setenv("TUSHARE_TOKEN", "offline-fixture")
    result = analyze_valuation_history(CODE, AS_OF)
    assert result["error_code"] == "no_data" and "安装 tushare" in result["error"]
    assert result["data_quality"]["status"] == "failed"


def test_csv_cli_keeps_zero_reports_short_history_and_disclaimer(tmp_path):
    path = tmp_path / "history.csv"
    path.write_text("code,date,pe_ttm,pb,dividend_yield\n600519,2026-12-11,12,,0\n", encoding="utf-8-sig")
    args = (*ARGS, "--history-file", str(path))
    cp = run_offline_cli("stock.py", *args, "-j")
    assert cp.returncode == 0, cp.stderr
    result = json.loads(cp.stdout)
    assert result["metrics"]["dividend_yield"]["value"] == 0
    assert result["metrics"]["pe_ttm"]["windows"]["3y"]["status"] == "insufficient"
    assert result["data_quality"]["missing_domains"] == ["pb"]
    assert "score" not in result and "history.csv" in result["source"]
    text = run_offline_cli("stock.py", *args)
    assert text.returncode == 0 and "数据完整性" in text.stdout.splitlines()[0]
    for phrase in ("股息率 0.0%", "3 年分位 缺口", "5 年分位", "10 年分位", "样本不足", result["disclaimer"]):
        assert phrase in text.stdout


@pytest.mark.parametrize(
    "args",
    [(CODE, "--valuation-history"), (CODE, "--as-of", AS_OF), (*ARGS, "--brief"), (*ARGS, "--as-of", "2026-12-12")],
)
def test_invalid_cli_flags_return_json_without_fetching(args):
    cp = run_offline_cli("stock.py", *args, "-j")
    assert cp.returncode == 2 and json.loads(cp.stdout)["error_code"] == "invalid_args"


def test_unavailable_source_still_reports_evidence():
    cp = run_offline_cli("stock.py", *ARGS, "-j")
    assert cp.returncode == 1
    result = json.loads(cp.stdout)
    assert result["error_code"] == "no_data" and "TUSHARE_TOKEN" in result["error"]
    assert result["observation_date"] is None and result["disclaimer"]
    assert all(w["percentile"] is None for m in result["metrics"].values() for w in m["windows"].values())


@pytest.mark.parametrize(
    "content",
    ['{"date":"2026-12-11"}', '[{"date":"2026-12-11","price":1}]', '[{"date":"2026-12-11","code":"sz000001","pb":1}]'],
)
def test_bad_file_rejected_without_fallback(tmp_path, content):
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError):
        analyze_valuation_history(CODE, AS_OF, path)
