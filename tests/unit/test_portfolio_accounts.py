"""用隔离账户验证落账、保护与健康检查在合并主干上的一致性。

仅保留合并后仍成立的不变量：账户级日志/熔断隔离、实际浮亏回撤、
首笔亏损熔断、缺资金时不伪造回撤、Web 只读当前账户。
"""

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
    monkeypatch.setattr("portfolio.manager._data_dir", lambda: tmp_path)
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
    other.add_position(CODE, "不同账户", 10, 100)
    assert [p["code"] for p in other.get_positions()] == [CODE]


def test_custom_accounts_expose_only_selected_history(tmp_path, monkeypatch):
    live = account(tmp_path)
    live.add_position(CODE, "账户一", 10, 100)
    paper = account(tmp_path, "portfolio_virtual.json")
    paper.add_position(OTHER, "账户二", 10, 100)
    paper.remove_position(OTHER, sell_price=10)
    assert not account(tmp_path, "custom.json").trade_log().query()
    assert not live.trade_log().query()

    monkeypatch.setattr(app, "_rebuild_allowed_origins", lambda *args: None)
    monkeypatch.setattr(app, "ThreadingHTTPServer", Mock(side_effect=lambda *args: SimpleNamespace()))
    server = app.make_server("127.0.0.1", 0, virtual=True)
    # make_server 会重置单例；显式绑定到模拟盘账户，验证只暴露该账户流水。
    monkeypatch.setattr(utils, "_pm", paper)
    handler = SimpleNamespace(server=server, _write_json=Mock())
    app.Handler._serve_trades(handler)
    data = handler._write_json.call_args.args[1]["data"]
    assert [t["code"] for t in data["history"]] == [OTHER]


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


def test_first_realized_loss_hits_threshold(tmp_path):
    pm = account(tmp_path, total_assets=100000)
    pm.add_position(CODE, "合成", 10, 10000)
    pm.remove_position(CODE, sell_price=8.5)
    assert guardrails.load_state(tmp_path / "guardrails_state.json")["breakers"][0]["kind"] == "drawdown"
    assert health(pm)["protections"]["drawdown"]["drawdown_pct"] == 15


@pytest.mark.parametrize("capital", [None, 0, -1, "nan", "Infinity", "未知", True])
def test_invalid_capital_does_not_fake_drawdown(tmp_path, capital):
    pm = account(tmp_path, total_assets=capital)
    for code, price in [(CODE, 10.1), (OTHER, 8)]:
        pm.add_position(code, "合成", 10, 100)
        pm.remove_position(code, sell_price=price)
    protections = health(pm)["protections"]
    assert protections["capital_basis"] == "missing"
    assert protections["drawdown"] is None
    assert not pm.guardrails_path.exists()


def test_missing_capital_keeps_loss_breaker(tmp_path):
    pm = account(tmp_path, "portfolio_virtual.json")
    for code in [CODE, OTHER, "sh600003"]:
        pm.add_position(code, "合成", 10, 100)
        pm.remove_position(code, sell_price=8)
    result = health(pm)
    assert result["protections"]["drawdown"] is None
    assert result["protections"]["losses"]["triggered"]
    with pytest.raises(ValueError, match="连续"):
        pm.add_position("sh600004", "合成", 10, 100)
    assert not (tmp_path / "guardrails_state.json").exists()


def test_long_history_uses_account_state(tmp_path):
    pm = account(tmp_path, total_assets=10000)
    tl = pm.trade_log()
    tl.record(CODE, cost=10, quantity=1000, sell_price=8, auto_save=False)
    for _ in range(101):
        tl.record(OTHER, cost=10, quantity=10, sell_price=10, reason="partial_reduce", auto_save=False)
    tl.save()
    assert len(tl.query()) == 100
    with pytest.raises(ValueError, match="冷却期"):
        pm.add_position(CODE, "合成", 10, 100)
    pm.add_position(OTHER, "合成", 10, 100)
