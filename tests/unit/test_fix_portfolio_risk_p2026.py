"""回归：组合风控与 undo 的 P0/P1 修复（2026-11-27 审查）。

覆盖 4 处结论性缺陷：
- P0-3：回撤熔断权益曲线缺 t0 初始权益点（早期连亏被低估）
- P1：浮亏金额按持仓成本折算，不按总资产放大
- P1：部分减仓（partial_reduce）不得进入冷却期/连亏熔断
- P1：undo 必须同步回滚 trade_log，否则"撤销误清仓"后仍被硬阻止
"""

from __future__ import annotations

import pytest

from portfolio.guardrails import (
    build_equity_curve,
    check_cooldown,
    check_consecutive_losses,
    check_protections,
)
from portfolio.manager import PortfolioManager


def _trade(code: str, profit: float, sell_date: str, reason: str = "manual") -> dict:
    return {"code": code, "profit": profit, "profit_pct": None, "sell_date": sell_date, "reason": reason}


class TestEquityCurveInitialPoint:
    """P0-3：曲线必须含交易前的初始权益点。"""

    def test_curve_starts_with_initial_capital(self):
        curve = build_equity_curve([_trade("A", -20000, "2026-10-01")], 100000.0)
        assert curve == [100000.0, 80000.0]

    def test_opening_losses_trigger_drawdown(self):
        trades = [_trade("A", -20000, "2026-10-01"), _trade("B", -5000, "2026-10-02")]
        r = check_protections(trades, initial_capital=100000.0)
        assert r["drawdown"]["drawdown_pct"] == pytest.approx(25.0, abs=0.01)
        assert r["drawdown"]["triggered"] is True

    def test_no_capital_keeps_legacy_profit_basis(self):
        """无初始资金时退化为累计利润口径（向后兼容），但不得恒为 0。"""
        curve = build_equity_curve([_trade("A", -100, "2026-10-01"), _trade("B", -200, "2026-10-02")])
        assert curve == [-100.0, -300.0]
        assert check_protections([_trade("A", -100, "2026-10-01")])["drawdown"] is None


class TestPositionPnlScaling:
    """P1：浮亏金额 = 持仓成本 × 百分比，不是总资产 × 百分比。"""

    def test_scaled_by_position_cost(self):
        r = check_protections(
            [{"profit": 0.0, "sell_date": "2026-10-01", "reason": "manual"}],
            position_pnl_pct=-18.0,
            initial_capital=100000.0,
            position_cost=50000.0,
        )
        # 成本 5 万 × -18% = -9000，占 10 万权益 9%
        assert r["drawdown"]["drawdown_pct"] == pytest.approx(9.0, abs=0.01)

    def test_without_position_cost_falls_back_to_capital(self):
        r = check_protections([], position_pnl_pct=-10.0, initial_capital=100000.0)
        assert r["drawdown"]["drawdown_pct"] == pytest.approx(10.0, abs=0.01)


class TestPartialReduceNotAClose:
    """P1：部分减仓不是清仓，不能触发冷却/连亏。"""

    def test_partial_reduce_does_not_start_cooldown(self):
        trades = [_trade("sh600000", -100.0, "2026-11-28", reason="partial_reduce")]
        assert check_cooldown(trades, "sh600000") is None

    def test_partial_reduce_not_counted_as_loss(self):
        trades = [_trade("sh600000", -100.0, "2026-11-28", reason="partial_reduce")]
        r = check_consecutive_losses(trades)
        assert r["consecutive_losses"] == 0
        assert r["triggered"] is False

    def test_manual_close_still_starts_cooldown_and_counts(self):
        trades = [_trade("sh600000", -100.0, "2026-11-28", reason="manual")]
        # 显式注入 today：check_cooldown 内部读「现在」，写死日期 + 不注入会在 10 天
        # 冷却窗口过后稳定假红（本仓 2026-12-09 实测踩中，属 AGENTS.md「测试时点」类）。
        assert check_cooldown(trades, "sh600000", today="2026-11-29")["triggered"] is True
        assert check_consecutive_losses(trades)["consecutive_losses"] == 1

    def test_reduce_to_zero_counts_as_close(self):
        trades = [_trade("sh600000", -100.0, "2026-11-28", reason="reduce_to_zero")]
        assert check_cooldown(trades, "sh600000", today="2026-11-29")["triggered"] is True


class TestUndoRollsBackLedger:
    """P1：undo 必须同步回滚 trade_log 并重算熔断，否则买不回来。"""

    def test_undo_removes_trade_log_record(self, tmp_path):
        pm = PortfolioManager(path=str(tmp_path / "portfolio.json"))
        pm.add_position("sh600001", "测试", 100.0, 100)
        pm.remove_position("sh600001", sell_price=80.0)

        from portfolio.trade_log import TradeLog

        assert len(TradeLog().query()) == 1

        result = pm.undo()
        assert result["restored"] is True
        assert result["trade_log_rolled_back"] is True
        assert len(TradeLog().query()) == 0
        # 持仓已恢复
        assert pm.get_position("sh600001") is not None

    def test_undo_unpriced_reduction_preserves_earlier_trade(self, tmp_path):
        pm = PortfolioManager(path=str(tmp_path / "portfolio.json"))
        pm.add_position("sh600001", "测试", 100.0, 300)
        pm.reduce_position("sh600001", 100, sell_price=98.0)
        earlier = pm.trade_log().query()
        assert len(earlier) == 1
        pm.reduce_position("sh600001", 100)
        assert pm.undo()["trade_log_rolled_back"] is False
        assert pm.trade_log().query() == earlier
        assert pm.undo()["trade_log_rolled_back"] is True
        assert pm.trade_log().query() == []

    @pytest.mark.parametrize("auto_save", [True, False])
    def test_undo_full_reduction_restores_account_breakers(self, tmp_path, auto_save):
        from portfolio.guardrails import load_state, record_breaker

        pm = PortfolioManager(path=str(tmp_path / "portfolio_virtual.json"))
        pm.atomic_update(lambda data: data.update(initial_capital=10000))
        pm.add_position("sh600001", "测试", 100.0, 100)
        pm.reduce_position("sh600001", 100, sell_price=80.0, auto_save=auto_save)
        if not auto_save:
            pm.save()
        assert load_state(pm.guardrails_path)["breakers"][0]["kind"] == "drawdown"
        manual = record_breaker("manual", "手动暂停", state_path=pm.guardrails_path)
        assert pm.undo()["trade_log_rolled_back"] is True
        assert pm.trade_log().query() == []
        assert pm.get_position("sh600001")["quantity"] == 100
        assert load_state(pm.guardrails_path)["breakers"] == [manual]
        assert not (tmp_path / "trade_log.json").exists()
        assert not (tmp_path / "guardrails_state.json").exists()
