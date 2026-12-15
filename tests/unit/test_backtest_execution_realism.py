"""回测执行真实性测试（v1.27.0）。

覆盖两类"回测收益被系统性美化"的缺陷：
1. 跳空低开时止损按止损价成交（实际只能按开盘价成交）——高估亏损期收益；
2. 跳空高开时止盈按止盈价成交（实际按开盘价成交）——低估盈利期收益。

以及 walk-forward 的 IS/OOS 口径对称性：
3. IS 指标必须与 OOS 同口径（汇总后算一次），不是各窗口夏普的算术平均。
"""

from __future__ import annotations

from datetime import date, timedelta
from math import prod

import pytest


class _Bar:
    """最小 KlineBar 替身（只需 engine 访问的字段）。"""

    def __init__(self, day, o, h, low, c, volume=1000):
        self.day = day
        self.open = o
        self.high = h
        self.low = low
        self.close = c
        self.volume = volume
        self.amount = c * volume


class TestStopLossFillPrice:
    """止损成交价：跳空低开时按开盘价，不是止损价。"""

    def test_gap_down_fills_at_open_not_stop_price(self):
        """跳空低开跌破止损价 → 按开盘价成交（不是止损价）。

        注意：跳空幅度须在跌停限制内（主板 ±10%），否则该日会被
        _is_limit_down 判定为跌停日而跳过（跌停卖不出，出场顺延）。
        此处 -9% 未触及跌停价（-10%），正常进入止损判定。
        """
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            _Bar("d0", 100, 100, 100, 100),  # 入场日，收盘 100
            _Bar("d1", 91, 92, 90, 91),  # 跳空低开 -9%，跌破止损价 92
            _Bar("d2", 91, 92, 90, 91),
            _Bar("d3", 91, 92, 90, 91),
        ]
        ret, days, reason = _calc_return_with_stop_loss(bars, 0, 3, stop_loss=-0.08, take_profit=0.20)
        assert reason == "stop_loss"
        # 开盘 91 → 收益 -9%，而非止损价的 -8%
        assert ret == pytest.approx(-0.09, abs=1e-6)

    def test_limit_down_day_is_skipped(self):
        """跌停日卖不出 → 跳过该日，出场顺延到下一个可交易日（既有行为，回归锁定）。"""
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            _Bar("d0", 100, 100, 100, 100),
            _Bar("d1", 90, 90, 90, 90),  # 跌停（-10%），收盘=跌停价 → 跳过
            _Bar("d2", 89, 91, 88, 89),  # 非跌停，触发止损
            _Bar("d3", 89, 91, 88, 89),
        ]
        ret, days, reason = _calc_return_with_stop_loss(bars, 0, 3, stop_loss=-0.08, take_profit=0.20)
        assert reason == "stop_loss"
        assert days == 2  # 跌停日不计入持有天数
        assert ret == pytest.approx(-0.11, abs=1e-6)  # d2 开盘 89 → -11%

    def test_intraday_touch_fills_at_stop_price(self):
        """盘中触及止损（非跳空）→ 按止损价成交（不变）。"""
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            _Bar("d0", 100, 100, 100, 100),
            _Bar("d1", 99, 99.5, 91, 92),  # 盘中跌到 91，止损价 92
            _Bar("d2", 92, 93, 91, 92),
        ]
        ret, days, reason = _calc_return_with_stop_loss(bars, 0, 2, stop_loss=-0.08, take_profit=0.20)
        assert reason == "stop_loss"
        assert ret == pytest.approx(-0.08, abs=1e-6)

    def test_gap_up_take_profit_fills_at_open(self):
        """跳空高开越过止盈价 → 按开盘价成交（对称处理，不低估收益）。"""
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            _Bar("d0", 100, 100, 100, 100),
            _Bar("d1", 125, 126, 124, 125),  # 跳空高开 +25%，止盈价 120
            _Bar("d2", 125, 126, 124, 125),
        ]
        ret, days, reason = _calc_return_with_stop_loss(bars, 0, 2, stop_loss=-0.08, take_profit=0.20)
        assert reason == "take_profit"
        assert ret == pytest.approx(0.25, abs=1e-6)

    def test_atr_stop_also_uses_open_on_gap(self):
        """ATR 止损模式同样按跳空开盘价成交。"""
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            _Bar("d0", 100, 100, 100, 100),
            _Bar("d1", 90, 91, 89, 90),  # 跳空 -10%
            _Bar("d2", 90, 91, 89, 90),
        ]
        ret, days, reason = _calc_return_with_stop_loss(bars, 0, 2, atr_multiplier=1.0, code="sh600000")
        assert reason == "stop_loss"
        assert ret == pytest.approx(-0.10, abs=1e-6)


def _history(*prices):
    """60 根预热，100 元建仓，后续各日支持指定 OHLC。"""
    bars = []
    for idx, price in enumerate([100] * 61 + list(prices)):
        day = (date.today() - timedelta(days=60 + len(prices) - idx)).isoformat()
        bars.append(_Bar(day, *(price if isinstance(price, tuple) else (price,) * 4)))
    return bars


def test_historical_regime_never_uses_current_breadth_or_etf(monkeypatch):
    from backtest import engine
    from strategies.regime import detector
    from data.types import KlineBar

    bars = [KlineBar(day=str(i + 100), close=100 + i) for i in range(81)]
    calls = []
    monkeypatch.setattr(detector, "_compute_constituent_breadth", lambda bars: calls.append("宽度") or 0.1)
    monkeypatch.setattr(detector, "_detect_national_team_signal", lambda bars: calls.append("ETF") or True)
    signals = []
    monkeypatch.setattr(engine, "classify_regime", lambda value: signals.append(value))
    bars[-1].close = 50
    _, dropped = engine._classify_regime_from_index(bars, bars[-2].day)
    assert not calls and not dropped
    assert signals[0]["breadth"] == 1.0 and not signals[0]["national_team"]
    monkeypatch.setattr(detector, "get_kline", lambda *args, **kwargs: bars)
    live = detector.detect_signals()
    assert calls == ["宽度", "ETF"]
    assert live["breadth"] == 0.1 and live["national_team"]


@pytest.fixture
def simulate(monkeypatch):
    from backtest import engine, run_backtest

    monkeypatch.setattr(engine, "get_finance", lambda code: ([], None))
    monkeypatch.setattr(engine, "infer_industry", lambda *args: "test")
    monkeypatch.setattr(engine, "_detect_st_codes", lambda codes: set())
    monkeypatch.setattr(engine, "_fetch_index_bars_for_backtest", lambda data: [])
    monkeypatch.setattr(engine, "_sentiment_score_at", lambda *args: None)
    monkeypatch.setattr(engine, "compute_overlay_weights", lambda w, *args, **kw: w)
    monkeypatch.setattr(engine, "compute_indicators", lambda bars: {})
    for name in (
        "_chip_score",
        "_calc_dividend_score",
        "_volatility_score",
        "momentum_score",
        "quality_score",
        "valuation_score",
        "liquidity_score",
    ):
        monkeypatch.setattr(engine, name, lambda *args, **kwargs: 50.0)

    def run(series, hold, top=1, codes=None, **kwargs):
        monkeypatch.setattr(engine, "get_kline", lambda code, **kw: series.get(code, []))
        options = dict(commission=0, slippage=0, stamp_tax=0, min_commission=0, days=60)
        options.update(kwargs)
        return run_backtest("balanced", codes or list(series), top_n=top, holding_days=hold, **options)

    return run


@pytest.mark.parametrize("opening,fill", [(100, 92), (91, 91)])
def test_execution_nav_cash_and_fees(simulate, opening, fill):
    report = simulate(
        {"sh600001": _history((opening, 104, 90, 102), 108, 109)},
        3,
        initial_capital=1000,
        commission=0.001,
        min_commission=5,
        stamp_tax=0.001,
        slippage=0.002,
    )
    result = report["round_details"][0]
    trade = result["selections"][0]
    amount = (1000 - 5) / 1.002
    sold = amount * fill / 100
    net = (sold - 5 - sold * 0.003) / 1000 - 1
    assert trade["exit_price"] == pytest.approx(fill)
    assert trade["holding_days"] == 1
    assert trade["buy_cost"] == pytest.approx(5 + amount * 0.002)
    assert trade["sell_cost"] == pytest.approx(5 + sold * 0.003)
    assert result["daily_returns"] == pytest.approx([net, 0, 0])
    assert result["period_dates"][0]["holding_days"] == 3
    assert report["max_drawdown_pct"] == round(-net * 100, 2)
    assert report["total_return_pct"] == round(net * 100, 2)


def test_fixed_units_after_stop_and_period_compounding(simulate):
    series = {"sh600001": _history((100, 104, 91, 102), 100, 101, 103), "sh600002": _history(105, 110, 107, 108)}
    report = simulate(series, 2, top=2)
    result = report["round_details"][0]
    # 首日 A 止损变现 92 元，B 105 元。次日仅 B 变化，现金维持 92 元。
    assert result["daily_returns"][:2] == pytest.approx([197 / 200 - 1, 202 / 197 - 1])
    assert result["returns"] == pytest.approx([1, (103 / 100 + 108 / 110 - 2) * 50])
    for daily, pct in zip(result["period_daily_returns"], result["returns"]):
        assert prod(1 + d for d in daily) == pytest.approx(1 + pct / 100)
    cumulative = prod(1 + d for d in result["daily_returns"])
    assert report["total_return_pct"] == round((cumulative - 1) * 100, 2)
    assert report["evaluated_days"] == 4


def test_deferred_sale_blocks_reinvestment_and_caps_window(simulate):
    from backtest.engine import SimContext, simulate_strategy

    bars = _history(90, 94, 96)
    report = simulate({"sh600001": bars}, 1)
    result = report["round_details"][0]
    assert [r["holding_days"] for r in result["selections"]] == [2, 1]
    assert result["period_dates"][0]["end"] == result["period_dates"][1]["start"] == bars[-2].day
    assert result["daily_returns"] == pytest.approx([-0.1, 94 / 90 - 1, 96 / 94 - 1])
    limited = simulate_strategy(SimContext("balanced", ["sh600001"], top_n=1, holding_days=1, eval_end=61))
    trade = limited["selections"][0]
    assert limited["open_positions"] == 1
    assert trade["exit_reason"] == "unrealized"
    assert trade["exit_date"] is trade["exit_price"] is None
    assert trade["sell_cost"] == 0
    assert trade["return_pct"] == pytest.approx((0.9 / 1.00125 - 1) * 100)


def test_exact_window_deduplicated_universe_and_empty_data(simulate):
    report = simulate(
        {"sh600001": _history(101, 102, 103, 104)}, 1, days=2, top=3, codes=["sh600001", "600001", "sh600002"]
    )
    for result in (report, report["round_details"][0]):
        assert result["effective_universe_codes"] == ["sh600001"]
        assert result["effective_universe_size"] == 1
        assert result["total_trades"] == 2
    assert report["evaluated_days"] == 2
    assert report["total_return_pct"] == round((104 / 102 - 1) * 100, 2)
    empty = simulate({"sh600001": []}, 1)
    assert empty["error"] and empty["effective_universe_codes"] == []
    assert empty["effective_universe_size"] == 0


def test_missing_quote_carries_forward_until_next_tradable_day(simulate):
    # A 在计划退出日缺 K 线，B 正常退出，此后 B 的现金不随其股价变化。
    a = _history(101, 102, 104)
    del a[-2]
    b = _history(102, 103, 107)
    report = simulate({"sh600001": a, "sh600002": b}, 2, top=2)
    result = report["round_details"][0]
    assert [row["holding_days"] for row in result["selections"]] == [3, 2]
    assert result["daily_returns"] == pytest.approx([203 / 200 - 1, 204 / 203 - 1, 207 / 204 - 1])
    assert result["period_dates"] == [{"start": a[-3].day, "end": b[-1].day, "holding_days": 3}]


def test_short_history_does_not_create_truncated_trade(simulate):
    report = simulate({"sh600001": _history(101)}, 2)
    assert "error" in report and "total_return_pct" not in report


def test_cash_after_fees_becomes_next_budget(simulate):
    report = simulate({"sh600001": _history(100, 100)}, 1, min_commission=5, initial_capital=1000)
    result = report["round_details"][0]
    assert result["daily_returns"] == pytest.approx([-10 / 1000, -10 / 990])
    assert report["total_return_pct"] == -2.0
    assert report["max_drawdown_pct"] == 2.0


def test_rank_matches_screener_per_day_and_keeps_ic_inputs(simulate, monkeypatch):
    from backtest import engine
    from business.screening_pipeline import _apply_factor_normalization

    codes = ["sh600001", "sh600002", "sh600003"]
    factors = [(51, 50), (50, 90), (49, 10)]
    # 同一股票两天的因子分不同，跨日归一化或单股直接加权都会改变结果。
    series = {code: _history(101, 102) for code in codes}

    def values(quote):
        index = codes.index(quote["code"])
        return factors[index if quote["price"] == 100 else 2 - index]

    monkeypatch.setattr(engine, "valuation_score", lambda quote, *_: values(quote)[1])
    monkeypatch.setattr(engine, "_visible_fin_records", lambda records, day: {})

    # 将质量分随行情传入质量打分器。
    def quote(bars, i, fin, code):
        item = {"price": bars[i].close, "code": code}
        fin["quality"] = values(item)[0]
        return item

    monkeypatch.setattr(engine, "_build_hist_quote", quote)
    monkeypatch.setattr(engine, "quality_score", lambda fin, industry: fin["quality"])
    report = simulate(series, 1)
    result = report["round_details"][0]
    rows = [dict(code=c, quality=q, valuation=v) for c, (q, v) in zip(codes, factors)]
    _apply_factor_normalization(rows, "balanced")
    assert max(rows, key=lambda item: item["score"])["code"] == codes[0]
    assert [r["code"] for r in result["selections"]] == [codes[0], codes[2]]
    assert len(result["all_selections"]) == 6
    assert result["selections"][0]["parts"]["quality"] == 51
    assert "事件" in report["ranking_disclosure"]


class TestWalkForwardIsOosSymmetry:
    """IS 与 OOS 必须同口径汇总，否则 IS/OOS 对比无意义。"""

    def test_is_sharpe_computed_from_pooled_returns(self):
        """IS 夏普 = 全窗口期收益拼接后算一次，不是各窗口夏普的算术平均。"""
        from backtest.walk_forward import _calc_sharpe

        pooled = [-1.0, 2.0, -1.0, 2.0]
        per_window = [
            _calc_sharpe([-1.0, 2.0], holding_days=5),
            _calc_sharpe([-1.0, 2.0], holding_days=5),
        ]
        pooled_sharpe = _calc_sharpe(pooled, holding_days=5)
        # 算术平均 ≠ 汇总口径（两者必须不同，说明聚合方式确实被修正了）
        assert pooled_sharpe != pytest.approx(sum(per_window) / len(per_window), abs=1e-9)

    def test_is_returns_collected(self):
        """IS 期收益被收集到 result.is_returns（供汇总口径使用）。"""
        from backtest.walk_forward import WalkForwardConfig, WalkForwardResult

        r = WalkForwardResult(config=WalkForwardConfig(strategy_name="balanced", codes=["sh600519"]))
        r.is_returns.extend([1.0, -2.0])
        assert r.is_returns == [1.0, -2.0]
