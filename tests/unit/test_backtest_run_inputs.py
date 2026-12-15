"""固定行情、财报和时钟，验证批量回测的调用次数与时序。"""

from collections import Counter
from datetime import datetime, timedelta
from math import sin
from types import SimpleNamespace

import pytest

import data
from backtest import cli, engine, metrics, walk_forward
from backtest._run_inputs import KlineRequest, reuse_inputs
from common.exceptions import DataNotReadyError
from data.types import KlineBar

CODES = ["sh600001", "sz000002", "sz000003"]
END = datetime(2026, 11, 20, 14)


class FrozenTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return END


@pytest.fixture
def inputs(monkeypatch):
    calls: list[tuple] = []
    history = {}
    for j, code in enumerate([*CODES, "sh000300"]):
        bars = []
        for i in range(360):
            day = (END - timedelta(days=359 - i)).date().isoformat()
            p = 10 + 0.01 * i + sin(i / (5 + j))
            bars.append(KlineBar(day, p, p + 0.1, p - 0.1, p, 10000 + i, 150000))
        history[code] = bars

    def kline(code, scale=240, datalen=30, require_date=None):
        calls.append(("kline", code, scale, datalen, require_date))
        return history[code][-datalen:]

    def finance(code):
        calls.append(("finance", code))
        return [{"report_date": day, "bps": 5, "eps": 1} for day in ("2026-09-30", "2026-06-30")], None

    def quote(code):
        calls.append(("quote", code))
        return SimpleNamespace(name="样本")

    def counted(*args, **kwargs):
        calls.append(("run", args[0], args[3]))
        return metrics.run_backtest(*args, **kwargs)

    monkeypatch.setattr("dev.clock.market_now", lambda: END)
    monkeypatch.setattr("business.screening_service.after_close_require_date", lambda scale: None)
    monkeypatch.setattr("strategies.thresholds.load_industry_thresholds", lambda: {})
    monkeypatch.setattr(engine, "datetime", FrozenTime)
    monkeypatch.setattr(metrics, "datetime", FrozenTime)
    monkeypatch.setattr(engine, "get_kline", kline)
    monkeypatch.setattr(data, "get_kline", kline)
    monkeypatch.setattr(engine, "get_finance", finance)
    monkeypatch.setattr(data, "get_quote", quote)
    monkeypatch.setattr(engine, "infer_industry", lambda *args: "manufacturing")
    monkeypatch.setattr(engine, "_chip_score", lambda *args, **kwargs: None)
    monkeypatch.setattr(engine, "_sentiment_score_at", lambda *args: None)
    monkeypatch.setattr(cli, "get_validation", lambda name: {"validation_status": "unknown", "validation_note": ""})
    monkeypatch.setattr(cli, "run_backtest", counted)
    return calls


def counts(calls):
    return Counter(call[0] for call in calls)


def compare():
    return cli.compare_strategies(
        CODES, top_n=1, benchmark="sh000300", scenarios=[{"label": "短", "days": 60}, {"label": "长", "days": 120}]
    )


def walk():
    config = walk_forward.WalkForwardConfig(
        "balanced", CODES, top_n=1, train_days=90, test_days=15, n_windows=3, eval_end_date="2026-11-10"
    )
    return walk_forward.run_walk_forward(config).to_dict()


def test_grid_reuses_exact_trials_and_keeps_all_steps(inputs, monkeypatch):
    observed = []
    monkeypatch.setattr(cli, "deflated_sharpe_ratio", lambda trials, best, n: observed.append((trials, best, n)))
    result = cli.optimize_weights(CODES, "balanced", top_n=1)
    assert counts(inputs) == {"kline": 12, "finance": 3, "quote": 3, "run": 17}
    assert len(result["all_results"]) == 24
    assert result["trial_count"] == len(observed[0][0]) == 14
    assert observed[0][1:] == (result["best_sharpe"], 60)
    assert all(curve["steps"] == [-0.05, 0, 0.05] for curve in result["sensitivity"].values())
    assert all(w["available"] for w in result["cross_window_validation"].values())
    assert result["cross_window_validation"]["60"]["sharpe_ratio"] == result["best_sharpe"]


def test_comparison_matches_independent_backtests(inputs, monkeypatch):
    compute = engine.compute_indicators
    prefixes = []

    def spy(bars):
        prefixes.append((bars[0].day, len(bars), bars[-1].close))
        return compute(bars)

    monkeypatch.setattr(engine, "compute_indicators", spy)
    reports = compare()
    assert counts(inputs) == {"kline": 8, "finance": 3, "quote": 3, "run": 18}
    assert len(prefixes) == len(set(prefixes))
    assert {call[3] for call in inputs if call[0] == "kline"} == {130, 190}
    for name, report in reports.items():
        independent = metrics.run_backtest(name, CODES, 1, 60, 5, "sh000300")
        assert {key: report[key] for key in independent} == independent
    assert counts(inputs)["finance"] == 21


def test_walk_rechecks_disclosure_and_truncates_each_window(inputs, monkeypatch):
    visible = engine._visible_fin_records
    seen = {}

    def capture(records, day):
        current = visible(records, day)
        seen[day] = current.get("report_date")
        return current

    monkeypatch.setattr(engine, "_visible_fin_records", capture)
    result = walk()
    assert counts(inputs) == {"kline": 4, "finance": 3, "quote": 3}
    assert result["n_valid_windows"] == 3
    assert max(seen) < result["windows"][-1]["oos_end_date"] == "2026-11-10"
    assert set(seen.values()) >= {"2026-06-30", "2026-09-30"}
    assert all((day >= "2026-10-31") == (rd == "2026-09-30") for day, rd in seen.items())
    assert result == walk()
    assert counts(inputs) == {"kline": 8, "finance": 6, "quote": 6}


def test_request_keys_and_failure_isolation():
    day = "2026-11-20"
    bar = KlineBar(day=day, adjust="qfq")
    loads = []

    def load(codes):
        loads.extend(codes)
        return {code: [bar] for code in codes}

    request = KlineRequest(load, 100)
    with reuse_inputs():

        def fail(codes):
            raise RuntimeError("取数失败")

        with pytest.raises(RuntimeError):
            request.fetch(CODES, fail)
        assert request.fetch(CODES, lambda codes: {codes[0]: []}) == {CODES[0]: []}
        request.fetch(CODES[:1], load)
        request.fetch(CODES, load)
        assert loads == CODES
        for other in (
            KlineRequest(load, 101),
            KlineRequest(load, 100, scale=60),
            KlineRequest(load, 100, require_date=day),
            KlineRequest(load, 100, adjust="qfq"),
            KlineRequest(load, 100, adjust="qfq", strict_adjust=True),
            KlineRequest(data.get_kline, 100),
        ):
            other.fetch(CODES, load)
            other.fetch(CODES, load)
        assert loads == CODES * 7
    request.fetch(CODES, load)
    assert loads == CODES * 8


def test_after_close_retry_and_empty_finance_and_quote(inputs, monkeypatch):
    day = END.date().isoformat()
    kline = engine.get_kline
    quote = data.get_quote
    attempts = Counter()

    def delayed(code, scale, datalen, require_date=None):
        if require_date:
            attempts["kline"] += 1
            if attempts["kline"] <= 2:
                raise DataNotReadyError(code, scale, day, "2026-11-19")
        return kline(code, scale, datalen, require_date)

    def empty_once(code):
        attempts["finance"] += 1
        return ([], None) if attempts["finance"] == 1 else ([{"bps": 5}], None)

    def missing_once(code):
        attempts["quote"] += 1
        return None if attempts["quote"] == 1 else quote(code)

    monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", "1")
    monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
    monkeypatch.setattr("business.screening_service.after_close_require_date", lambda scale: day)
    monkeypatch.setattr(engine, "get_kline", delayed)
    monkeypatch.setattr(engine, "get_finance", empty_once)
    monkeypatch.setattr(data, "get_quote", missing_once)
    results = cli.compare_strategies(CODES[:1], top_n=1)
    assert results["balanced"]["error"]
    assert "error" not in results["quality_value"]
    assert attempts == {"kline": 3, "finance": 2, "quote": 2}


def test_partial_inputs_and_close_boundary_invalidate_grid_summary(inputs, monkeypatch):
    from backtest._run_inputs import fetch_many

    gates = []
    day = END.date().isoformat()
    closed = False

    def simulate(name, codes, top_n, days, rounds, weights=None):
        nonlocal closed
        if weights and weights["quality"] == 0.28:
            gates.append(closed)
            if len(gates) == 1:
                fetch_many("name", codes, lambda missing: {})
            elif len(gates) == 2:
                closed = True
        return {"sharpe_ratio": 1.0, "total_return_pct": 0.0, "win_rate_pct": 0.0}

    monkeypatch.setattr("business.screening_service.after_close_require_date", lambda scale: day if closed else None)
    monkeypatch.setattr(cli, "run_backtest", simulate)
    result = cli.optimize_weights(CODES, "balanced")
    assert gates == [False, False, True]
    assert result["robust"] is False
    assert not result.get("errors")
