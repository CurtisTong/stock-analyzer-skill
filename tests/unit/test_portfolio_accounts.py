"""用隔离账户验证落账、保护和健康检查的一致性。"""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from portfolio import PortfolioManager, guardrails
from portfolio.web import app, utils

CODE = "sh600001"
OTHER = "sh600002"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr("portfolio.manager.data_dir", lambda: tmp_path)
    monkeypatch.setattr("portfolio.health_report._read_regime_state", lambda: {})
    monkeypatch.setattr(utils, "__file__", str(tmp_path / "portfolio/web/utils.py"))


def account(tmp_path, filename="portfolio.json", **fields):
    path = tmp_path / filename
    path.write_text(json.dumps(dict(version=2, positions=[], watchlist=[], **fields)), encoding="utf-8")
    return PortfolioManager(str(path))


def health(pm, quotes=None):
    return pm.health_report(quotes=quotes, auto_technical=False)


@pytest.mark.parametrize("selling_virtual", [True, False])
def test_cooldown_oplog_and_breakers_do_not_cross_accounts(tmp_path, selling_virtual):
    live = account(tmp_path, total_assets=10000)
    paper = account(tmp_path, "portfolio_virtual.json", total_assets=10000)
    assert PortfolioManager(virtual=True).data_path == paper.data_path
    assert PortfolioManager(live.data_path, virtual=True).data_path == paper.data_path
    seller, other = (paper, live) if selling_virtual else (live, paper)
    seller.add_position(CODE, "合成", 10, 100)
    seller.remove_position(CODE, sell_price=10)
    with pytest.raises(ValueError, match="冷却期"):
        seller.add_position(CODE, "合成", 10, 100)
    assert not other.trade_log().query()
    assert not other.oplog_history()
    assert other.undo() is None
    other.add_position(CODE, "不同账户", 10, 100)
    seller.add_position(OTHER, "合成", 10, 1000)
    seller.remove_position(OTHER, sell_price=8)
    with pytest.raises(ValueError, match="回撤"):
        seller.add_position("sh600003", "合成", 10, 100)
    assert health(seller)["protections"]["active_breakers"]
    assert not health(other, {CODE: {"price": 10}})["protections"].get("active_breakers")
    other.add_position(OTHER, "合成", 10, 100)
    assert other.undo()["restored"]
    assert [p["code"] for p in other.get_positions()] == [CODE]
    assert seller.get_positions() == []


def test_custom_accounts_and_web_expose_only_selected_history(tmp_path, monkeypatch):
    live = account(tmp_path)
    live.add_position(CODE, "账户一", 10, 100)
    paper = account(tmp_path, "portfolio_virtual.json")
    paper.add_position(OTHER, "账户二", 10, 100)
    assert utils._collect_code_name_map(paper) == [(OTHER, "账户二")]
    paper.remove_position(OTHER, sell_price=10)
    assert not account(tmp_path, "custom.json").trade_log().query()
    assert not live.trade_log().query()
    for name in ("_pm", "_data_file", "_virtual_mode"):
        monkeypatch.setattr(utils, name, getattr(utils, name))
    monkeypatch.setattr(app, "_rebuild_allowed_origins", lambda *args: None)
    monkeypatch.setattr(app, "ThreadingHTTPServer", Mock(side_effect=lambda *args: SimpleNamespace()))
    server = app.make_server("127.0.0.1", 0, virtual=True)
    app.make_server("127.0.0.1", 0)
    handler = SimpleNamespace(server=server, _write_json=Mock())
    app.Handler._serve_trades(handler)
    data = handler._write_json.call_args.args[1]["data"]
    assert [t["code"] for t in data["history"]] == [OTHER]
    assert data["stats"]["total_trades"] == 1


def test_queries_never_touch_files_even_with_expired_breaker(tmp_path):
    pm = account(tmp_path, total_assets=10000)
    pm.guardrails_path.write_text(json.dumps({"breakers": [{"until": "2001-01-01", "message": "已过期"}]}))

    def snapshot():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in tmp_path.rglob("*") if p.is_file()}

    before = snapshot()
    pm = PortfolioManager()
    pm.reload()
    assert health(pm)["protections"] == {}
    assert pm.oplog_history() == []
    assert guardrails.is_trading_allowed(CODE, [CODE], state_path=pm.guardrails_path)[0]
    assert snapshot() == before


@pytest.mark.parametrize("quantity, expected", [(1000, 2), (10000, 20)])
@pytest.mark.parametrize("prior_sale", [False, True])
def test_actual_unrealized_amount(tmp_path, quantity, expected, prior_sale):
    pm = account(tmp_path, total_assets=80000, initial_capital=100000)
    if prior_sale:
        pm.trade_log().record(OTHER, cost=10, quantity=10, sell_price=10)
    pm.add_position(CODE, "合成", 10, quantity)
    result = health(pm, {CODE: {"price": 8}})["protections"]
    assert result["capital_basis"] == "initial_capital"
    assert result["position_pnl"] == -2 * quantity
    assert result["drawdown"]["drawdown_pct"] == expected
    assert result["drawdown"]["triggered"] == (expected >= 15)
    assert not pm.guardrails_path.exists()


def test_first_realized_loss_hits_threshold_and_legacy_paths(tmp_path):
    pm = account(tmp_path, total_assets=100000)
    pm.add_position(CODE, "合成", 10, 10000)
    pm.remove_position(CODE, sell_price=8.5)
    assert (tmp_path / "trade_log.json").exists()
    assert (tmp_path / "portfolio_oplog.json").exists()
    assert guardrails.load_state(tmp_path / "guardrails_state.json")["breakers"][0]["kind"] == "drawdown"
    assert health(pm)["protections"]["drawdown"]["drawdown_pct"] == 15


@pytest.mark.parametrize("capital", [None, 0, -1, "nan", "Infinity", "未知", True])
def test_invalid_capital_never_hard_blocks_based_on_profit_curve(tmp_path, capital):
    pm = account(tmp_path, total_assets=capital)
    for code, price in [(CODE, 10.1), (OTHER, 8)]:
        pm.add_position(code, "合成", 10, 100)
        pm.remove_position(code, sell_price=price)
    r = health(pm)
    assert r["protections"]["capital_basis"] == "missing"
    assert r["protections"]["drawdown"] is None
    assert not r["protections"]["all_clear"]
    assert not pm.guardrails_path.exists()
    assert "回撤口径降级" in pm.health_report_markdown(r)
    pm.add_position("sh600003", "合成", 10, 100)


@pytest.mark.parametrize("extra", [{"is_minimal": True}, {"_degraded": True}, {"data_quality": {"status": "degraded"}}])
def test_degraded_quotes_are_not_used_as_current_equity(tmp_path, extra):
    pm = account(tmp_path, total_assets=10000)
    pm.add_position(CODE, "合成", 10, 1000)
    r = health(pm, {CODE: {"price": 8, **extra}})
    assert r["data_quality"]["status"] == "degraded"
    assert not r["data_quality"]["conclusions_allowed"]
    assert r["protections"]["drawdown"] is None
    assert r["totals"]["pnl"] is None
    assert r["position_ratio"]["position_ratio_mv"] is None
    assert not r["breakdown_positions"]
    assert "degraded" in pm.health_summary_markdown(r).splitlines()[0]
    assert health(pm, {CODE: {"price": 10}, OTHER: {"is_minimal": True}})["data_quality"]["status"] == "ok"


def test_missing_cost_or_partial_quote_cannot_be_marked_to_market(tmp_path):
    pm = account(tmp_path, total_assets=10000)
    pm.add_position(CODE, "合成", 10, 100)
    pm.add_position(OTHER, "合成", 0, 100)
    r = health(pm, {CODE: {"price": 8}})
    assert r["position_ratio"]["position_mv"] is None
    r = health(pm, {CODE: {"price": 8}, OTHER: {"price": 8}})
    assert r["totals"]["pnl"] is None
    assert r["positions"][1]["pnl"] is None
    assert r["protections"]["drawdown"] is None


def test_missing_capital_keeps_loss_breaker_and_warning(tmp_path):
    pm = account(tmp_path, "portfolio_virtual.json")
    for code in [CODE, OTHER, "sh600003"]:
        pm.add_position(code, "合成", 10, 100)
        pm.remove_position(code, sell_price=8)
    result = health(pm)
    assert result["protections"]["drawdown"] is None
    assert result["protections"]["losses"]["triggered"]
    assert "连续亏损" in result["risk_rating"]
    assert "回撤口径降级" in result["risk_rating"]
    with pytest.raises(ValueError, match="连续"):
        pm.add_position("sh600004", "合成", 10, 100)
    assert not (tmp_path / "guardrails_state.json").exists()


def test_recovery_keeps_maximum_without_rearming_expired_breaker(tmp_path):
    pm = account(tmp_path, total_assets=10000)
    trades = [{"profit": -2000, "sell_date": "2026-01-01"}, {"profit": 2100, "sell_date": "2026-02-01"}]
    assert guardrails.sync_breakers(trades, initial_capital=10000, state_path=pm.guardrails_path) == []
    dd = guardrails.check_protections(trades, initial_capital=10000, state_path=pm.guardrails_path)["drawdown"]
    assert dd["drawdown_pct"] == 0
    assert dd["max_drawdown_pct"] == 20
    assert not dd["triggered"]
    assert not pm.guardrails_path.exists()


def test_percentage_without_floating_amount_does_not_assume_full_investment(tmp_path):
    pm = account(tmp_path)
    result = guardrails.check_protections(
        [], initial_capital=100000, position_pnl_pct=-20, state_path=pm.guardrails_path
    )
    assert result["drawdown"] is None
    assert result["position_pnl_pct"] == -20
    assert not result["all_clear"]


def test_long_history_and_partial_sales(tmp_path):
    pm = account(tmp_path, total_assets=10000)
    tl = pm.trade_log()
    tl.record(CODE, cost=10, quantity=1000, sell_price=8, auto_save=False)
    for _ in range(101):
        tl.record(OTHER, cost=10, quantity=10, sell_price=10, reason="partial_reduce", auto_save=False)
    tl.save()
    assert len(tl.query()) == 100
    assert health(pm)["protections"]["drawdown"]["drawdown_pct"] == 20
    with pytest.raises(ValueError, match="冷却期"):
        pm.add_position(CODE, "合成", 10, 100)
    pm.add_position(OTHER, "合成", 10, 100)


def test_virtual_post_never_sends_live_notification(tmp_path, monkeypatch):
    pm = account(tmp_path, "portfolio_virtual.json")
    handler = SimpleNamespace(
        server=SimpleNamespace(portfolio=pm),
        path="/api/positions",
        headers={"Content-Type": "application/json"},
        _check_origin=lambda: True,
        _check_auth=lambda: True,
        _check_rate_limit=lambda: True,
        _read_body=lambda: json.dumps(
            {"action": "add_position", "code": CODE, "name": "合成", "cost": 10, "quantity": 100}
        ).encode(),
        _write_json=Mock(),
    )
    notify = Mock()
    monkeypatch.setattr(app, "_notify_async", notify)
    app.Handler.do_POST(handler)
    assert handler._write_json.call_args.args[1]["ok"]
    assert pm.get_position(CODE)["quantity"] == 100
    assert not (tmp_path / "portfolio.json").exists()
    notify.assert_not_called()
