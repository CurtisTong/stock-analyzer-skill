"""合成行情验证开盘、盘中、收盘的先后顺序和组合下行风险。"""

from math import sqrt

import pytest

from backtest import engine, metrics
from data.types import KlineBar


def _bar(day, opening, high, low, close, volume=1000):
    return KlineBar(day=day, open=opening, high=high, low=low, close=close, volume=volume)


@pytest.mark.parametrize("low, close", [(118, 119), (91, 96), (84, 84)])
def test_opening_take_profit_is_independent_of_later_prices(low, close):
    # 创业板前收 105，当日价格范围 84 至 126。开盘已越过 120，之后可能收跌停。
    bars = [_bar("d0", 100, 100, 100, 100), _bar("d1", 100, 106, 99, 105), _bar("d2", 121, 123, low, close)]
    ctx = engine.SimContext("balanced", ["sz300001"], commission=0, stamp_tax=0, slippage=0, min_commission=0)
    trade = {"code": "sz300001"}
    nav = engine._position_values(trade, bars, [b.day for b in bars], 0, 2, 1000, ctx, False)
    assert trade["exit_reason"] == "take_profit"
    assert trade["exit_price"] == pytest.approx(121)
    assert nav == pytest.approx([1, 1.05, 1.21])


@pytest.mark.parametrize(
    "bar, expected, reason",
    [
        (_bar("d1", 91, 92, 90, 90), -0.09, "stop_loss"),
        (_bar("d1", 90, 90, 90, 90), -0.10, "unrealized"),
        (_bar("d1", 90, 96, 90, 95), -0.10, "stop_loss"),
        (_bar("d1", 91, 91, 91, 91, volume=0), -0.09, "unrealized"),
        (KlineBar(day="d1", close=103, volume=1000), 0.03, "normal"),
        (KlineBar(day="d1", close=91, volume=1000), -0.08, "stop_loss"),
    ],
)
def test_exit_requires_a_tradable_price(bar, expected, reason):
    bars = [_bar("d0", 100, 100, 100, 100), bar]
    result, day, exit_reason = engine._calc_return_with_stop_loss(bars, 0, 1, code="sh600001")
    assert (day, exit_reason) == (1, reason)
    assert result == pytest.approx(expected)


def test_unknown_intraday_order_keeps_conservative_stop():
    bars = [_bar("d0", 100, 100, 100, 100), _bar("d1", 101, 120, 91, 102)]
    assert engine._calc_return_with_stop_loss(bars, 0, 1, code="sz300001") == (-0.08, 1, "stop_loss")


@pytest.mark.parametrize(
    "excess, expected",
    [
        ([-0.01, -0.01], -sqrt(252)),
        ([0.03, -0.01], sqrt(2 * 252)),
        ([0.04, -0.01, -0.02], (0.01 / 3) / sqrt(0.0005 / 3) * sqrt(252)),
        ([0.01, 0.02], 0),
    ],
)
def test_sortino_uses_all_days_and_shortfalls_from_target(excess, expected):
    daily_returns = [r + 0.03 / 252 for r in excess]
    assert metrics._calc_sortino(daily_returns) == round(expected, 2)
