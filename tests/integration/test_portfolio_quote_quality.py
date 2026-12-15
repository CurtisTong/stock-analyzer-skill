"""组合只读入口共享报价，所有账户与行情均为离线样本。"""

import json
import sys
from copy import deepcopy
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

import data
import portfolio_review
from common import data_quality as dq
from data.types import KlineBar, Quote
from portfolio.daily import daily_review, format_daily_review
from portfolio.manager import PortfolioManager
from portfolio.web.app import Handler

HELD = "sh600001"
WATCH = "sz000002"
MISSING = "sh600003"


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr("portfolio.manager._data_dir", lambda: tmp_path)
    monkeypatch.setattr("portfolio.health_report._read_regime_state", lambda: {"age_minutes": 0})
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(data, "get_quotes", lambda *a, **kw: pytest.fail("不应另取行情"))
    monkeypatch.setattr(data, "get_kline", lambda *a, **kw: pytest.fail("不应另取日线"))
    path = tmp_path / "portfolio_virtual.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "total_assets": 10000,
                "positions": [{"code": HELD, "name": "甲", "cost": 10, "quantity": 100, "tags": ["医药"]}],
                "watchlist": [
                    {"code": WATCH, "name": "乙", "target_buy": 8, "target_sell": 12},
                    {"code": MISSING, "name": "丙", "target_buy": 12},
                ],
            }
        )
    )
    original = path.read_bytes()
    pm = PortfolioManager(path=str(path))
    before = deepcopy(pm.to_dict())
    yield pm
    assert pm.to_dict() == before
    assert path.read_bytes() == original


def _bars(code, *, datalen, **kwargs):
    return [
        KlineBar(
            day=(date.today() - timedelta(days=d)).isoformat(),
            open=10,
            high=11,
            low=9,
            close=10 + d % 2 * 0.1,
            volume=100,
            adjust="qfq",
            source="fixture",
        )
        for d in reversed(range(datalen))
    ]


def test_watchlist_issues_do_not_block_held_conclusions(account, monkeypatch):
    monkeypatch.setattr(data, "get_kline", _bars)
    quotes = {
        "600001": {"current_price": "11", "source": "held"},
        "SZ000002": {"price": 7, "change_pct": 10, "source": "watch", "is_minimal": True},
        "__as_of__": "显式时点",
    }
    original = deepcopy(quotes)
    report = daily_review(account, quotes)
    assert quotes == original
    assert report["conclusions_allowed"] and report["data_quality"]["requested_codes"] == [HELD]
    assert report["data_quality"]["winners_by_code"] == {HELD: "held"}
    health = report["health"]
    assert health["as_of"] == "显式时点" and health["totals"]["pnl"] == 100
    assert health["missing_quote_codes"] == health["degraded_quote_codes"] == []
    assert health["watchlist_quote_quality"]["degraded_codes"] == [WATCH]
    assert health["watchlist_quote_quality"]["missing_codes"] == [MISSING]
    for row in health["watchlist"]:
        assert row["status"] == "观望" and not row["quote_ok"]
        assert row["gap_to_buy_pct"] is row["gap_to_sell_pct"] is row["price"] is None
    assert "涨跌停" not in health["watchlist"][0]["tradeable_hint"]
    for text in (
        format_daily_review(report),
        account.health_summary_markdown(health),
        account.health_report_markdown(health),
    ):
        assert "自选行情" in text and WATCH in text and MISSING in text


def test_stale_holding_and_fresh_watch_share_one_batch(account, monkeypatch):
    monkeypatch.setattr(dq, "_now", lambda: "2026-12-15T10:00:00")
    monkeypatch.setattr(data, "get_kline", _bars)
    calls = []

    def quotes(codes):
        calls.append(codes)
        return [
            Quote(code=HELD, price=1, fetch_time="2026-12-14T10:00:00"),
            Quote(code=WATCH, price=7, fetch_time="2026-12-15T10:00:00"),
        ]

    monkeypatch.setattr(data, "get_quotes", quotes)
    report = daily_review(account, portfolio_review._quotes([HELD, "600001", WATCH, MISSING]))
    assert calls == [[HELD, WATCH, MISSING]]
    health = report["health"]
    assert health["degraded_quote_codes"] == [HELD] and not health["missing_quote_codes"]
    assert health["watchlist"][0]["status"].startswith("到达买点")
    assert not health["positions"][0]["is_suspended"] and not health["breakdown_positions"]
    assert health["totals"]["pnl"] is health["positions"][0]["price"] is None
    assert not report["conclusions_allowed"]
    assert report["attribution"]["portfolio"]["covered_value"] == report["stress"]["covered_value"] == 0
    assert all(row["loss_amount"] is None for row in report["stress"]["scenarios"])


def test_web_quote_script_parses_after_python_escaping():
    import shutil
    import subprocess

    from portfolio.web.templates import INDEX_HTML_TEMPLATE

    node = shutil.which("node")
    if not node:
        pytest.skip("本机未安装 Node.js")
    script = INDEX_HTML_TEMPLATE.split("<script>", 1)[1].split("</script>", 1)[0]
    subprocess.run([node, "--check", "-"], input=script, text=True, check=True)


def test_auto_health_and_web_filter_same_rows(account, monkeypatch):
    calls = []

    def quotes(codes):
        calls.append(codes)
        return [Quote(code=HELD, price=1, is_realtime=False), Quote(code=WATCH, price=7, is_minimal=True)]

    monkeypatch.setattr(data, "get_quotes", quotes)
    health = account.health_report()
    assert health["degraded_quote_codes"] == [HELD]
    assert health["watchlist"][0]["price"] is None
    payload = {}
    handler = SimpleNamespace(
        server=SimpleNamespace(portfolio=account), _write_json=lambda _, body: payload.update(body)
    )
    Handler._serve_list(handler)
    assert calls == [[HELD, WATCH, MISSING]] * 2
    result = payload["data"]
    assert result["watchlist_quote_quality"] == health["watchlist_quote_quality"]
    position = result["positions"][0]
    assert position["current_price"] is position["profit_amount"] is position["profit_pct"] is None
    assert position["quote_degraded"] and not position["quote_ok"]
    assert all(row["buy_gap_pct"] is row["sell_gap_pct"] is None for row in result["watchlist"])
    json.dumps(payload, allow_nan=False)


def test_auto_health_preserves_current_batch_evidence(account, monkeypatch):
    from data.types import QuoteBatch, QuoteEvidence

    fallback = [{"provider": "primary", "event": "failed", "detail": "timeout"}]
    failure = [{"provider": "other", "event": "failed", "detail": "no data"}]
    rows = QuoteBatch(
        [
            Quote(code=HELD, price=9, source="backup", evidence=QuoteEvidence("backup", fallback)),
            Quote(code=WATCH, price=7, source="direct", evidence=QuoteEvidence("direct", [])),
        ],
        {MISSING: failure},
    )
    monkeypatch.setattr(data, "get_quotes", lambda codes: rows)
    report = account.health_report(auto_technical=False)
    assert report["degraded_quote_codes"] == [HELD]
    assert report["totals"]["pnl"] is None
    assert report["data_quality"]["sources_by_code"][HELD] == ["primary"]
    assert report["watchlist_quote_quality"]["sources_by_code"][MISSING] == ["other"]
    assert report["watchlist"][0]["quote_ok"]
    assert not hasattr(rows[0], "is_degraded")

    monkeypatch.setattr(data, "get_quotes", lambda codes: QuoteBatch([], {HELD: failure}))
    failed = account.health_report(auto_technical=False)
    assert failed["missing_quote_codes"] == [HELD] and not failed["degraded_quote_codes"]
    assert failed["data_quality"]["sources_by_code"][HELD] == ["other"]


def test_unknown_cache_chain_is_scoped_to_its_code(account):
    from data.types import QuoteEvidence

    quotes = {
        HELD: Quote(code=HELD, price=11, evidence=QuoteEvidence("direct", [])),
        WATCH: Quote(code=WATCH, price=7, evidence=QuoteEvidence("old", None, cache_hit=True)),
    }
    report = account.health_report(quotes=quotes, auto_technical=False)
    assert report["totals"]["pnl"] == 100
    assert report["data_quality"]["unknown_chain_codes"] == []
    assert report["watchlist_quote_quality"]["unknown_chain_codes"] == [WATCH]
    assert report["watchlist_quote_quality"]["cache_hit_by_code"] == {WATCH: True}
    assert not report["watchlist"][0]["quote_ok"]


def test_numeric_mapping_and_aliases(account, monkeypatch):
    monkeypatch.setattr(data, "get_last_fallback_chain", lambda *a, **kw: pytest.fail("不能借用上批证据"))
    report = account.health_report(quotes={600001: 11, "000002": 12, "SH600003": 0}, auto_technical=False)
    assert report["totals"]["pnl"] == 100
    assert report["watchlist"][0]["status"] == "到达目标卖出价"
    assert report["watchlist_quote_quality"]["missing_codes"] == [MISSING]


@pytest.mark.parametrize("command", ["daily", "attribution", "stress"])
def test_no_cache_for_quotes_and_history(account, monkeypatch, capsys, command):
    requests = []

    def quotes(codes, use_cache=True):
        requests.append(("quotes", use_cache))
        return [Quote(code=HELD, price=11)]

    def bars(code, use_cache=True, **kwargs):
        requests.append((code, use_cache))
        return _bars(code, **kwargs)

    monkeypatch.setattr(data, "get_quotes", quotes)
    monkeypatch.setattr(data, "get_kline", bars)
    args = [command, "--no-cache"] if command == "daily" else ["--no-cache", command]
    monkeypatch.setattr(sys, "argv", ["portfolio_review.py", *args, "--virtual", "-j"])
    portfolio_review.main()
    report = json.loads(capsys.readouterr().out)
    assert report["account"] == "模拟盘"
    quality = report["data_quality"] if command == "daily" else report["quote_quality"]
    assert quality["requested_codes"] == [HELD] and quality["degraded_codes"] == []
    assert sorted(requests) == sorted([("quotes", False), (HELD, False), ("sh000300", False)])
