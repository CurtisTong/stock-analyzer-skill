"""用临时账户验证组合复盘跨模块口径，不读取实盘和校准记录。"""

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import data
import portfolio_review
from data.types import KlineBar, Quote
from portfolio.daily import daily_review, format_daily_review
from portfolio.manager import PortfolioManager
from portfolio.review_data import DailyHistory
from portfolio.stress import stress_test

CODE = "sh600001"
INDEX = "sh000300"


def bars(n=121):
    return [
        KlineBar(
            day=(date.today() - timedelta(days=n - i - 1)).isoformat(),
            open=10,
            high=11,
            low=9,
            close=10.2 + 0.1 * (i % 2),
            volume=100,
            adjust="qfq",
            source="fixture",
        )
        for i in range(n)
    ]


@pytest.fixture
def account(tmp_path, monkeypatch):
    monkeypatch.setattr("portfolio.manager._data_dir", lambda: tmp_path)
    path = tmp_path / "portfolio_virtual.json"
    path.write_text(
        json.dumps(
            {
                "version": 2,
                "total_assets": 10000,
                "positions": [{"code": CODE, "name": "合成", "quantity": 100, "cost": 10, "tags": ["长线", "医药"]}],
                "watchlist": [{"code": CODE, "name": "合成"}],
            }
        )
    )
    return PortfolioManager(path=str(path))


def test_daily_cli_one_snapshot_and_real_support(account, monkeypatch, capsys):
    original = Path(account.data_path).read_bytes()
    requests = []

    def quotes(codes):
        requests.append(codes)
        return [Quote(code=CODE, price=9.9, source="sample", fetch_time="15:00")]

    def kline(code, **kwargs):
        requests.append((code, kwargs["datalen"], kwargs["adjust"]))
        return bars()

    monkeypatch.setattr(data, "get_quotes", quotes)
    monkeypatch.setattr(data, "get_kline", kline)
    monkeypatch.setattr(sys, "argv", ["portfolio_review.py", "daily", "--virtual", "-j"])
    portfolio_review.main()
    report = json.loads(capsys.readouterr().out)
    assert requests == [[CODE], (CODE, 121, "qfq"), (INDEX, 121, "qfq")]
    assert Path(account.data_path).read_bytes() == original
    assert report["account"] == "模拟盘"
    assert report["conclusions_allowed"] and report["data_quality"]["status"] == "ok"
    assert report["quote_times"][CODE] == "15:00"
    assert report["history"][CODE]["sources"] == ["fixture"]
    assert report["health"]["positions"][0]["breakdown_reason"] == "support_break"
    assert report["health"]["positions"][0]["nearest_support"] >= 9.9
    assert report["attribution"]["start"] == bars(20)[0].day
    assert report["stress"]["scenarios"][1]["impact_sector"] == "医药"
    assert report["stress"]["scenarios"][2]["sample_days"] == 120
    text = format_daily_review(report)
    assert "当前回撤" in text and "影响最大" in text
    assert "数据完整性" in text.splitlines()[0] and "破位" in text and "不构成投资建议" in text


@pytest.mark.parametrize(
    "flags", [{"is_minimal": True}, {"is_realtime": False}, {"data_quality": {"status": "failed"}}]
)
def test_unusable_quotes_are_never_counted_as_coverage(account, flags, monkeypatch):
    monkeypatch.setattr(data, "get_kline", lambda *a, **k: bars())
    result = daily_review(account, {CODE: {"price": 12, **flags}})
    assert result["health"]["totals"]["pnl"] is None
    assert result["attribution"]["portfolio"]["covered_value"] == result["stress"]["covered_value"] == 0
    assert result["attribution"]["portfolio"]["value"] == result["stress"]["base_value"] == 1000
    assert not result["conclusions_allowed"] and not result["data_quality"]["conclusions_allowed"]
    assert all(item["loss_amount"] is None for item in result["stress"]["scenarios"])
    assert "待核实" in format_daily_review(result)


@pytest.mark.parametrize("problem", ["short", "shifted", "duplicate", "none", "unknown", "failed"])
def test_attribution_never_compares_incompatible_windows(account, problem, monkeypatch):
    rows = bars(20)
    if problem == "short":
        rows = rows[1:]
    elif problem == "shifted":
        rows = bars(21)[:-1]
    elif problem == "duplicate":
        rows[2].day = rows[1].day
    elif problem == "none":
        rows[-1].adjust = "none"
    elif problem == "unknown":
        rows[0].adjust = ""
    calls = []

    def fetch(code, **kwargs):
        calls.append(code)
        if code == CODE and problem == "failed":
            raise TimeoutError
        return rows if code == CODE else bars()

    monkeypatch.setattr(data, "get_kline", fetch)
    result = daily_review(account, {CODE: {"price": 11}})
    attribution = result["attribution"]
    assert calls.count(CODE) == 1 and calls.count(INDEX) == 1
    assert not result["conclusions_allowed"] and attribution["missing"]
    assert attribution["portfolio"]["return_pct"] is None and attribution["excess_return_pct"] is None


def test_missing_session_never_paired_with_benchmark_one_day(account):
    def fetch(code, **kwargs):
        rows = bars(42)
        if code == CODE:
            del rows[10]
        return rows

    result = stress_test(account.get_positions(), {CODE: 10}, days=41, history=DailyHistory(42, fetch))
    assert "共同收益日 39 个" in "".join(result["scenarios"][0]["assumptions"])
    assert not result["conclusions_allowed"]


def test_sector_shock_defaults_to_largest_known_sector(account):
    result = stress_test(
        account.get_positions(),
        {CODE: 10},
        customs=[{"sector_shock": -0.2}],
        history=DailyHistory(121, lambda *a, **k: bars()),
    )
    assert result["scenarios"][-1]["sector"] == "医药"
    assert result["scenarios"][-1]["loss_amount"] == 200


def test_empty_account_returns_json_without_network(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("portfolio.manager._data_dir", lambda: tmp_path)
    (tmp_path / "portfolio_virtual.json").write_text('{"version": 2, "positions": [], "watchlist": []}')
    monkeypatch.setattr(data, "get_quotes", lambda *a, **k: pytest.fail("空账户不取报价"))
    monkeypatch.setattr(data, "get_kline", lambda *a, **k: pytest.fail("空账户不取日线"))
    for command in ("daily", "attribution", "stress"):
        monkeypatch.setattr(sys, "argv", ["portfolio_review.py", command, "--virtual", "-j"])
        portfolio_review.main()
        result = json.loads(capsys.readouterr().out)
        assert result["account"] == "模拟盘" and not result["conclusions_allowed"]


def test_profile_importable_outside_repo(tmp_path):
    script = Path(portfolio_review.__file__).resolve()
    code = "import runpy,sys; runpy.run_path(sys.argv[1]); from experts.calibration import get_expert_profile"
    subprocess.run([sys.executable, "-I", "-c", code, str(script)], cwd=tmp_path, check=True)


def test_unavailable_index_never_produces_market_loss(account):
    result = stress_test(
        account.get_positions(),
        {CODE: 10},
        customs=[{"market_shock": -0.1}, {"sector_shock": -0.2}],
        history=DailyHistory(121, lambda code, **kwargs: [] if code == INDEX else bars()),
    )
    assert result["betas"] == [{"code": CODE, "beta": None, "sample_days": 0}]
    assert not result["conclusions_allowed"]
    index, sector, _, market_custom, sector_custom = result["scenarios"]
    assert index["loss_amount"] is market_custom["loss_amount"] is None
    assert sector["loss_amount"] == 150 and sector_custom["loss_amount"] == 200


def test_duplicate_quote_does_not_override_real_time_price(monkeypatch):
    rows = [Quote(code=CODE, price=10), Quote(code=CODE, price=20, is_realtime=False), Quote(code=INDEX, price=100)]
    monkeypatch.setattr(data, "get_quotes", lambda codes: rows)
    result = portfolio_review._quotes([CODE])
    assert list(result) == [CODE] and result[CODE]["price"] == 10
