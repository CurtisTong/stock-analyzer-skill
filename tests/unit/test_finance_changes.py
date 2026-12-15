"""财报对齐、变化标记和 CLI 契约。只用合成数据。"""

import json
import sys
from datetime import date, datetime

import pytest

import finance
from business.finance_changes import changes_report
from common.cli_base import DISCLAIMER_TEXT
from data.types import FinanceMeta, FinanceRecord

CODE = "SH600001"
TODAY = date(2026, 12, 15)
DATES = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30", "2025-03-31", "2024-12-31"]


@pytest.fixture
def rows():
    result = []
    for end, revenue, profit, deducted in zip(
        DATES, [350, 200, 100, 410, 300, 220, 100, 360], [36, 20, 10, 34, 32, 20, 8, 30], [21, 15, 8, 26, 24, 15, 7, 22]
    ):
        kind = {"03": "quarterly", "06": "cumulative", "09": "cumulative", "12": "annual"}[end[5:7]]
        result.append(
            dict(
                report_date=end,
                period_type=kind,
                total_revenue=revenue,
                parent_net_profit=profit,
                deducted_net_profit=deducted,
                gross_margin=22 if end == DATES[0] else 20,
                debt_ratio=31 if end == DATES[0] else 32,
                ocf_per_share=-0.5 if end == DATES[0] else 1,
                source="sample",
                fetch_time="2026-12-15T10:00:00",
            )
        )
    return result


def report(rows, *, today=TODAY, meta=None):
    return changes_report([CODE], {CODE: (rows, meta or FinanceMeta())}, len(rows), today=today)


def test_quarterly_and_cumulative_are_separate(rows):
    payload = report(rows)
    item = payload["changes"][CODE]
    assert payload["data_quality"]["conclusions_allowed"] and item["conclusions_allowed"]
    assert item["periods"] == dict(latest=DATES[0], previous=DATES[1], year_ago=DATES[4], previous_year_ago=DATES[5])
    assert item["quarters"]["latest"]["subtract_date"] == DATES[1]
    assert item["quarters"]["latest"]["total_revenue"] == 150
    comparisons = item["comparisons"]
    qoq = comparisons["qoq"]
    assert qoq["total_revenue"]["base"] == 100 and qoq["total_revenue"]["change_pct"] == 50
    assert qoq["debt_ratio"]["change_pp"] == -1 and qoq["debt_ratio"]["change_pct"] is None
    assert "gross_margin" not in qoq and "ocf_per_share" not in qoq
    assert comparisons["yoy"]["total_revenue"]["change_pct"] == 87.5
    cumulative = comparisons["cumulative_yoy"]
    assert cumulative["total_revenue"]["change_pct"] == pytest.approx(16.6667)
    assert cumulative["gross_margin"]["change_pp"] == 2 and cumulative["gross_margin"]["change_pct"] is None
    assert cumulative["ocf_per_share"]["transition"] == "正转负"
    assert any(
        f["metric"] == "total_revenue" and f["basis"] == "yoy_delta" and f["current"] == 70 and f["base"] == -20
        for f in item["flags"]
    )
    assert any("扣非未增加" in note for note in item["caveats"])
    assert any("现金流下降" in note for note in item["caveats"])


@pytest.mark.parametrize(
    "offset,today,current,prior,year_ago",
    [
        (1, date(2026, 8, 15), 100, 100, 120),
        (2, date(2026, 4, 20), 100, 110, 100),
        (3, date(2026, 3, 30), 110, 80, 90),
    ],
)
def test_quarter_boundaries(rows, offset, today, current, prior, year_ago):
    rows.extend(
        [
            dict(rows[4], report_date="2024-09-30", total_revenue=270),
            dict(rows[5], report_date="2024-06-30", total_revenue=180),
        ]
    )
    item = report(rows[offset:], today=today)["changes"][CODE]
    assert item["conclusions_allowed"]
    assert item["quarters"]["latest"]["total_revenue"] == current
    assert item["quarters"]["previous"]["total_revenue"] == prior
    assert item["quarters"]["year_ago"]["total_revenue"] == year_ago
    if offset == 2:
        assert item["quarters"]["latest"]["subtract_date"] is None
        assert item["quarters"]["previous"]["subtract_date"] == "2025-09-30"


@pytest.mark.parametrize(
    "base,current,transition", [(-3, 2, "亏转盈"), (2, -3, "盈转亏"), (0, 2, None), (-5, -2, None)]
)
def test_nonpositive_base_and_sign_changes(rows, base, current, transition):
    rows[1]["parent_net_profit"] = 10 + base
    rows[0]["parent_net_profit"] = 10 + base + current
    item = report(rows)["changes"][CODE]
    metric = item["comparisons"]["qoq"]["parent_net_profit"]
    assert metric["change_pct"] is None and metric["transition"] == transition
    assert metric["delta"] == current - base and metric["reason"]
    assert [f["signal"] for f in item["flags"] if f["basis"] == "qoq"] == ([transition] if transition else [])


@pytest.mark.parametrize("missing", [1, 2, 4, 5, 6])
def test_missing_key_quarter_even_with_enough_rows(rows, missing):
    rows.pop(missing)
    rows.append(dict(rows[-1], report_date="2024-09-30", period_type="cumulative"))
    payload = report(rows)
    info = payload["finance_meta"][CODE]
    assert not info["is_periods_truncated"] and info["status"] == "degraded"
    assert any(DATES[missing] in reason for reason in info["reasons"])
    assert not payload["data_quality"]["conclusions_allowed"]
    item = payload["changes"][CODE]
    assert not item["conclusions_allowed"] and not item["flags"]
    key = {1: "latest", 2: "previous", 4: "year_ago", 5: "year_ago", 6: "previous_year_ago"}[missing]
    assert item["quarters"][key]["total_revenue"] is None


@pytest.mark.parametrize("value", [None, True, float("nan"), float("inf"), "bad"])
def test_dirty_amount_is_not_zero(rows, value):
    rows[1]["parent_net_profit"] = value
    payload = report(rows)
    json.dumps(payload, allow_nan=False)
    item = payload["changes"][CODE]
    assert not item["conclusions_allowed"] and not item["flags"]
    assert item["comparisons"]["qoq"]["parent_net_profit"]["delta"] is None
    assert item["comparisons"]["qoq"]["total_revenue"]["delta"] == 50


def test_no_blind_subtraction_of_single_quarter_or_unknown_type(rows):
    rows[1]["period_type"] = "quarterly"
    items = report(rows)["changes"][CODE]
    assert items["quarters"]["latest"]["total_revenue"] is None
    assert items["quarters"]["previous"]["total_revenue"] == 200
    assert not items["conclusions_allowed"]
    rows[0]["period_type"] = ""
    item = report(rows)["changes"][CODE]
    assert item["comparisons"]["cumulative_yoy"]["total_revenue"]["current"] is None
    assert item["quarters"]["latest"]["total_revenue"] is None


def test_rounding_and_flat_quarter_are_not_a_reversal(rows):
    rows[0].update(total_revenue=230, parent_net_profit=0.3, ocf_per_share=None)
    rows[1]["parent_net_profit"] = 0.2
    rows[2]["parent_net_profit"] = 0.1
    item = report(rows)["changes"][CODE]
    assert item["comparisons"]["qoq"]["parent_net_profit"]["delta"] == 0
    assert not any(flag["metric"] == "total_revenue" for flag in item["flags"])
    assert any("无法核对现金流" in note for note in item["caveats"])


def test_yoy_deterioration(rows):
    rows[0]["total_revenue"] = 240
    rows[2]["total_revenue"] = 60
    item = report(rows)["changes"][CODE]
    assert any(f["metric"] == "total_revenue" and f["signal"] == "单季同比差额由正转负" for f in item["flags"])


@pytest.mark.parametrize("end", ["", "invalid", "2026-09-31", "2026-08-31", "2027-03-31"])
def test_invalid_period_cannot_authorize_flags(rows, end):
    rows[0]["report_date"] = end
    payload = report(rows[:1])
    assert payload["finance_meta"][CODE]["reasons"]
    assert not payload["data_quality"]["conclusions_allowed"]
    assert not payload["changes"][CODE]["flags"]


def test_unsorted_duplicate_and_future_periods(rows):
    payload = report(rows[::-1])
    info = payload["finance_meta"][CODE]
    assert info["report_date"] == DATES[0] and not info["is_stale"] and info["is_degraded"]
    assert payload["changes"][CODE]["comparisons"]["qoq"]["total_revenue"]["delta"] == 50
    assert not payload["changes"][CODE]["flags"]
    rows.insert(0, dict(rows[0], total_revenue=999))
    rows.insert(0, dict(rows[0], report_date="2026-12-31"))
    item = report(rows)["changes"][CODE]
    assert item["periods"]["latest"] == DATES[0]
    assert item["quarters"]["latest"]["total_revenue"] is None and not item["flags"]


def test_stale_and_source_degradation_gate_flags(rows):
    for payload in (
        report(rows, today=date(2027, 5, 20)),
        report(rows, meta=FinanceMeta(is_stale=True)),
        report(rows, meta=FinanceMeta(fallback_source="other")),
    ):
        assert payload["data_quality"]["status"] == "degraded"
        item = payload["changes"][CODE]
        assert not item["conclusions_allowed"] and not item["flags"]
        assert item["comparisons"]["yoy"]["total_revenue"]["delta"] == 70


@pytest.fixture
def cli(monkeypatch, capsys, rows):
    calls = []

    def fetch(code, use_cache, periods):
        calls.append((code, use_cache, periods))
        return ([FinanceRecord(**r) for r in rows[:periods]] if code == CODE else []), FinanceMeta(source="sample")

    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 15, 11))
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(finance, "get_finance", fetch)

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["finance.py", "--changes", *args])
        finance.main()
        return capsys.readouterr().out

    return invoke, calls


def test_cli_single_request_and_text(cli):
    invoke, calls = cli
    payload = json.loads(invoke("600001", "-j", "--no-cache"))
    assert calls == [(CODE, False, 8)]
    assert payload["disclaimer"] == DISCLAIMER_TEXT
    assert payload["finance_meta"][CODE]["fetch_time"] == "2026-12-15T10:00:00"
    assert payload["changes"][CODE]["flags"]
    text = invoke(CODE)
    assert "数据完整性" in text.splitlines()[0] and "变化标记" in text and "个百分点" in text
    assert "sample" in text and "同年累计相减推算" in text and DISCLAIMER_TEXT in text
    short = json.loads(invoke(CODE, "-j", "--json-envelope", "--periods", "2"))
    assert calls[-1] == (CODE, True, 2) and not short["data_quality"]["conclusions_allowed"]


def test_batch_and_no_data(cli, capsys):
    invoke, calls = cli
    payload = json.loads(invoke("-c", "600001,SH600001,000001", "-j"))
    assert sorted(calls) == [(CODE, True, 8), ("SZ000001", True, 8)]
    assert payload["data_quality"]["missing_codes"] == ["SZ000001"]
    assert not payload["changes"][CODE]["flags"] and not payload["changes"][CODE]["conclusions_allowed"]
    assert payload["changes"]["SZ000001"]["comparisons"] == {}
    with pytest.raises(SystemExit) as exc:
        invoke("000001", "-j")
    payload = json.loads(capsys.readouterr().out)
    assert exc.value.code == 1 and payload["error_code"] == "no_data"
    assert payload["data_quality"]["status"] == "failed" and payload["disclaimer"] == DISCLAIMER_TEXT


def test_disclosure_date_later_than_review_day_blocks_flags(rows):
    rows[0]["disclosure_date"] = "2026-12-16"
    payload = report(rows)
    assert not payload["data_quality"]["conclusions_allowed"]
    assert payload["changes"][CODE]["flags"] == []
    assert "披露日期" in " ".join(payload["finance_meta"][CODE]["reasons"])
