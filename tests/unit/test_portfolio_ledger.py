"""成交复盘使用临时账户和本地报价，验证 CLI、严格读取和账户隔离。"""

import json
import sys
from datetime import datetime

import pytest

import portfolio_review as cli
from portfolio import manager
from portfolio.ledger import format_ledger, ledger_review

DAY = "2026-03-11"
A, B = "sh600001", "sz000002"
POSITIONS = [{"code": A, "quantity": 100, "cost": 10}, {"code": B, "quantity": 50, "cost": 20}]


def sell(**changes):
    return {
        "code": A,
        "sell_date": DAY,
        "quantity": 100,
        "cost": 10,
        "sell_price": 12,
        "sell_price_source": "provided",
        "reason": "partial_reduce",
        **changes,
    }


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr("dev.clock._now_func", lambda: datetime.fromisoformat(DAY + "T10:00:00"))
    monkeypatch.setattr(manager, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(cli, "_quotes", lambda *a, **kw: pytest.fail("不应取行情"))
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: pytest.fail("复盘不应清理缓存"))


@pytest.fixture
def account(tmp_path):
    def create(records, *, virtual=False, **snapshot):
        path = tmp_path / ("portfolio_virtual.json" if virtual else "portfolio.json")
        path.write_text(json.dumps({"positions": [], "initial_capital": 1000, **snapshot}))
        pm = manager.PortfolioManager(virtual=virtual)
        pm.trade_log_path.parent.mkdir(exist_ok=True, parents=True)
        pm.trade_log_path.write_text(json.dumps({"records": records}))
        return pm

    return create


def test_same_day_append_order_contributions_and_drawdown(account):
    pm = account(
        [
            sell(code=B, sell_price=9, reason="manual"),
            sell(sell_date="2026-03-10", sell_price=8),
            sell(sell_price=15),
            sell(code=B, sell_price=11, reason="reduce_to_zero"),
        ]
    )
    result = ledger_review(pm, as_of=DAY)
    assert result["summary"] == {
        "total_records": 4,
        "included_records": 4,
        "excluded_records": 0,
        "realized_pnl": 300,
        "gross_profit": 600,
        "gross_loss": -300,
    }
    assert [row["record_no"] for row in result["trades"]] == [2, 1, 3, 4]
    assert [row["realized_pnl"] for row in result["by_date"]] == [-200, 500]
    assert [(row["code"], row["realized_pnl"], row["profit_contribution_pct"]) for row in result["by_stock"]] == [
        (A, 300, 83.33),
        (B, 0, 16.67),
    ]
    curve = result["equity"]
    assert [row["equity"] for row in curve["points"]] == [1000, 800, 700, 1200, 1300]
    assert [row["drawdown_pct"] for row in curve["points"]] == [0, 20, 30, 0, 0]
    assert curve["peak_equity"] == 1300 and curve["max_drawdown_pct"] == 30 and curve["current_drawdown_pct"] == 0
    assert result["data_quality"]["conclusions_allowed"] is result["conclusions_allowed"] is False
    text = format_ledger(result)
    assert "数据完整性" in text.splitlines()[0]
    assert all(label in text for label in ("出入金", "手续费", "盈利贡献", "非逐日净值", "不构成投资建议"))


def test_full_history_and_read_only_cli_account_isolation(account, capsys, monkeypatch, tmp_path):
    real = account([])
    real.trade_log().record(code=A, cost=10, quantity=200, sell_price=9, sell_date=DAY, sell_price_source="provided")
    account([sell(trade_id=str(i)) for i in range(103)], virtual=True, initial_capital=2000)

    def files():
        return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in tmp_path.rglob("*") if p.is_file()}

    before = files()
    monkeypatch.setattr(sys, "argv", ["review", "-j", "ledger"])
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["account"] == "实盘" and result["summary"]["realized_pnl"] == -200
    assert result["by_stock"][0]["profit_contribution_pct"] is None
    monkeypatch.setattr(sys, "argv", ["review", "equity", "--virtual", "-j"])
    cli.main()
    result = json.loads(capsys.readouterr().out)
    assert result["account"] == "模拟盘" and result["summary"]["included_records"] == 103
    assert result["equity"]["points"][-1]["equity"] == 22600
    assert files() == before


def test_invalid_rows_estimates_missing_fields_and_duplicates(account):
    rows = [
        sell(),
        sell(code="600001"),
        sell(code=B, trade_id="x"),
        sell(code=B, trade_id="x"),
        sell(trade_id="y", sell_price=9),
        sell(trade_id="y", quantity=90),
        None,
        sell(cost=0),
        sell(sell_date=None),
        sell(sell_date="2026-02-29"),
        sell(sell_date="2026-03-12"),
        sell(buy_date="2026-03-12"),
        sell(code="aaa600001"),
        sell(quantity=True),
        sell(quantity=0),
        sell(quantity=-5),
        sell(quantity=1.5),
        sell(sell_price=float("nan")),
        sell(cost=float("inf")),
        sell(profit=0),
        sell(profit_pct=30),
        sell(reason="buy"),
        sell(sell_price_source="unknown"),
        sell(sell_price_source="cost_estimate"),
        sell(sell_price_source="current_quote"),
        sell(),
        sell(),
    ]
    del rows[-1]["cost"]
    del rows[-2]["sell_price_source"]
    result = ledger_review(account(rows), as_of=DAY)
    json.dumps(result, allow_nan=False)
    assert [t["record_no"] for t in result["trades"]] == [1, 3]
    assert result["summary"]["realized_pnl"] == 400
    assert result["summary"]["excluded_records"] == len(rows) - 2
    assert {r["record_no"] for r in result["excluded"]} == set(range(1, len(rows) + 1)) - {1, 3}
    assert "trade_log" in result["data_quality"]["degraded_domains"]
    assert "冲突" in format_ledger(result)


@pytest.mark.parametrize("raw", [None, "{", "{}", '{"records":1}', '{"records":[]}'])
def test_empty_or_corrupt_log_never_means_zero(account, raw):
    pm = account([])
    if raw is None:
        pm.trade_log_path.unlink()
    else:
        pm.trade_log_path.write_text(raw)
    report = ledger_review(pm, as_of=DAY)
    assert report["summary"]["realized_pnl"] is None
    assert report["equity"]["max_drawdown_pct"] is None
    assert "trade_log" in report["data_quality"]["missing_domains"]
    if raw and raw != '{"records":[]}':
        assert "损坏" in format_ledger(report)
        assert pm.trade_log_path.read_text() == raw


def test_mixed_identifiers_and_invalid_conflicting_id(account):
    pm = account([sell(), sell(trade_id="a"), sell(trade_id="b", sell_price=8), sell(trade_id="b", cost=0)])
    report = ledger_review(pm)
    assert [row["record_no"] for row in report["trades"]] == [2]
    assert report["summary"]["realized_pnl"] == 200


def test_example_never_mixed_with_account_log(tmp_path):
    (tmp_path / "portfolio_example.json").write_text(json.dumps({"positions": POSITIONS, "initial_capital": 9999}))
    (tmp_path / "trade_log.json").write_text(json.dumps({"records": [sell()]}))
    result = ledger_review(manager.PortfolioManager(), quote_loader=cli._quotes, as_of=DAY)
    assert result["equity"]["points"] == result["trades"] == []
    assert "示例" in format_ledger(result)


def test_missing_capital_and_explicit_legacy_basis(account, tmp_path):
    pm = account([sell()], initial_capital=None, total_assets=2000)
    report = ledger_review(pm, as_of=DAY)
    assert report["summary"]["realized_pnl"] == 200
    assert report["equity"]["points"] == [] and report["equity"]["max_drawdown_pct"] is None
    (tmp_path / "portfolio.json").write_text(json.dumps({"positions": [], "total_assets": 2000}))
    pm.reload()
    report = ledger_review(pm, as_of=DAY)
    assert report["equity"]["capital_source"] == "total_assets"
    assert report["equity"]["points"][-1]["equity"] == 2200
    assert "基数待核" in format_ledger(report)


def test_flat_sell_distinguished_from_unknown_and_extreme_values_excluded(account):
    pm = account([sell(sell_price=10), sell(sell_price=1e308, quantity=1)], initial_capital=1e-310)
    report = ledger_review(pm, as_of=DAY)
    assert report["summary"]["realized_pnl"] == 0
    assert report["summary"]["excluded_records"] == 1
    assert report["equity"]["points"] == []
    json.dumps(report, allow_nan=False)


def test_mark_only_when_explicit_and_complete(account, monkeypatch, capsys):
    account([sell()], positions=POSITIONS, virtual=True)

    def quotes(codes, *, use_cache):
        assert codes == [A, B] and not use_cache
        return {A: {"price": 8, "source": "mock"}, B: {"price": 18, "source": "mock"}}

    monkeypatch.setattr(cli, "_quotes", quotes)
    monkeypatch.setattr(sys, "argv", ["review", "ledger", "--include-current", "--virtual", "-j"])
    cli.main()
    report = json.loads(capsys.readouterr().out)
    assert report["quote_quality"]["winners_by_code"] == {A: "mock", B: "mock"}
    assert report["summary"]["realized_pnl"] == 200
    curve = report["equity"]
    assert curve["unrealized_pnl"] == -300 and curve["current_drawdown_pct"] == curve["max_drawdown_pct"] == 25
    assert curve["points"][-1]["kind"] == "current" and curve["points"][-1]["equity"] == 900


@pytest.mark.parametrize(
    "quote",
    [
        None,
        {"price": 0},
        {"price": float("nan")},
        {"price": 11, "is_realtime": False},
        {"price": 12, "fetch_time": "2026-03-10T10:00:00"},
        {"price": 20, "data_quality": {"conclusions_allowed": False}},
    ],
)
def test_missing_or_degraded_quote_omits_entire_mark(account, quote):
    pm = account([sell()], positions=POSITIONS)
    result = ledger_review(pm, quote_loader=lambda _: {A: 11, B: quote}, as_of=DAY)
    assert result["equity"]["unrealized_pnl"] is None and len(result["equity"]["points"]) == 2
    assert "current_valuation" in result["data_quality"]["missing_domains"]
    assert B in format_ledger(result)
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("positions", [[], [POSITIONS[0], POSITIONS[0]], [{"code": A, "quantity": 10}], [None]])
def test_bad_position_disables_current_mark(account, positions):
    result = ledger_review(account([sell()], positions=positions), quote_loader=cli._quotes, as_of=DAY)
    assert result["equity"]["unrealized_pnl"] is None
    assert len(result["equity"]["points"]) == 2


def test_ledger_reconciles_persisted_three_decimal_prices(account):
    pm = account([], virtual=True)
    saved = pm.trade_log().record(
        code=A, cost=10.12346, quantity=1000, sell_price=11.12354, sell_date=DAY, sell_price_source="provided"
    )
    result = ledger_review(pm, as_of=DAY)
    assert result["summary"]["realized_pnl"] == saved["profit"] == 1001
    assert not result["excluded"]
