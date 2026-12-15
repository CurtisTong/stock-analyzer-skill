"""日线诊断与组合历史窗口的口径边界。"""

from datetime import date

import pytest

from common.kline_quality import check_daily_kline
from data.types import KlineBar
from portfolio.review_data import DailyHistory


@pytest.mark.parametrize(
    "end, code, days",
    [
        ("2026-12-10", None, 3),
        ("2026-12-09", "stale", 4),
        ("2026-12-16", "future_date", None),
        ("2026-11-31", "invalid_date", None),
        ("", "invalid_date", None),
    ],
)
def test_checked_against_last_date_only(end, code, days):
    rows = [{"date": "2026-10-13", "adjust": "qfq"}, KlineBar(day=end, adjust="qfq")]
    quality = check_daily_kline(rows, today=date(2026, 12, 15))
    assert quality["last_day"] == end and quality["stale_days"] == days
    assert quality["degraded"] == ([code] if code else [])
    assert bool(quality["reason"]) == bool(code)


def test_every_bar_contributes_to_diagnostics():
    rows = [
        {"day_str": "2026-12-11", "adjust": "qfq", "source": "a"},
        KlineBar(day="2026-12-12", adjust="none", source="b"),
        {"day": "2026-12-11", "adjust": "qfq", "source": "a"},
    ]
    quality = check_daily_kline(rows, today=date(2026, 12, 15))
    assert quality["sources"] == ["a", "b"]
    assert quality["adjust"] == "mixed" and quality["adjusts"] == ["none", "qfq"]
    assert set(quality["degraded"]) == {"mixed_adjust", "raw_adjust", "date_order"}
    assert "第2根" in quality["reason"] and "第3根" in quality["reason"]


@pytest.mark.parametrize("adjust", ["qfq", "hfq", "none", "", "unknown"])
def test_history_checks_whole_window_once_even_when_cache_disabled(adjust):
    rows = [KlineBar(day="2020-01-02", adjust=adjust), KlineBar(day="2020-01-03", adjust="qfq")]
    calls = []

    def fetch(code, **options):
        calls.append((code, options))
        return rows

    history = DailyHistory(2, fetch, use_cache=False)
    window, reason = history.window("sh600000", 1)
    assert history.window("sh600000", 2) == (rows if adjust == "qfq" else [], reason)
    assert window == (rows[-1:] if adjust == "qfq" else [])
    assert bool(reason) == (adjust != "qfq")
    assert calls == [("sh600000", {"scale": 240, "datalen": 2, "use_cache": False, "adjust": "qfq"})]
    assert history.evidence["sh600000"]["rows"] == 2
    assert history.evidence["sh600000"]["last_day"] == "2020-01-03"
