"""隔离行情、财报和时钟，用合成截面验证训练选参与冻结测试。"""

import json
import socket
import sys
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from backtest import cli, engine, walk_forward as wf
from data.types import KlineBar

CODES = ["sh600001", "sz000002"]
END = datetime(2026, 11, 20, 14)
CONFIG = wf.WalkForwardConfig(
    "balanced", CODES, train_days=26, test_days=20, n_windows=1, top_n=1, train_weights=True, eval_end_date="2026-11-20"
)


@pytest.fixture
def market(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = Counter()
    history = {}
    finance = {}
    for j, code in enumerate(CODES):
        bars = []
        for i in range(180):
            day = (END - timedelta(days=179 - i)).date().isoformat()
            p = 10 + (1 if j else -1) * i * 0.01
            bars.append(KlineBar(day, p, p + 0.01, p - 0.01, p, 100000, 1000000, adjust="qfq"))
        history[code] = bars
        finance[code] = [
            {"report_date": day, "quality": 60 * j, "valuation": 100 * (1 - j)} for day in ("2026-09-30", "2026-06-30")
        ]

    def kline(code, scale, datalen, **kwargs):
        calls["bars", code] += 1
        return history[code][-datalen:]

    def reports(code):
        calls["finance", code] += 1
        return next(rows for key, rows in finance.items() if key[-6:] in code), None

    def forbidden(*args, **kwargs):
        pytest.fail("访问了未隔离的外部数据或市场权重叠加")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr("dev.clock.market_now", lambda: END)
    monkeypatch.setattr("business.screening_service.after_close_require_date", lambda scale: None)
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(cli, "_JSON_MODE", False)
    monkeypatch.setattr(engine, "get_kline", kline)
    monkeypatch.setattr(engine, "get_finance", reports)
    monkeypatch.setattr(engine, "infer_industry", lambda *args: "manufacturing")
    monkeypatch.setattr(engine, "quality_score", lambda fin, industry: fin.get("quality", 50))
    monkeypatch.setattr(engine, "valuation_score", lambda quote, fin, industry: fin.get("valuation", 50))
    monkeypatch.setattr(engine, "compute_indicators", lambda bars: {"price": bars[-1].close})
    for name in ("momentum_score", "liquidity_score", "_volatility_score", "_calc_dividend_score"):
        monkeypatch.setattr(engine, name, lambda *args: 50)
    for name in (
        "_detect_st_codes",
        "_chip_score",
        "_sentiment_score_at",
        "compute_overlay_weights",
        "_fetch_index_bars_for_backtest",
    ):
        monkeypatch.setattr(engine, name, forbidden)
    return history, finance, calls


def test_future_prices_and_reports_cannot_choose_the_winner(market, monkeypatch):
    history, finance, calls = market
    original = engine.get_strategy("balanced")
    observed = []
    build = engine._build_hist_quote

    def capture(bars, i, fin, code):
        observed.append((bars[i].day, bars[-1].day, fin.get("report_date")))
        return build(bars, i, fin, code)

    monkeypatch.setattr(engine, "_build_hist_quote", capture)
    result = wf.run_walk_forward(CONFIG).to_dict()
    assert result["n_valid_windows"] == 1, result
    first = result["windows"][0]
    assert first["train_end_date"] == "2026-10-31" < first["test_start_date"] == "2026-11-01"
    assert first["selected_trial"] == "quality"
    assert first["selected_score"] > first["baseline_score"]
    assert first["valid_trials"] == result["weight_selection"]["candidate_count"] == 7
    assert len(calls) == 4 and set(calls.values()) == {1}
    assert all(last <= "2026-10-31" and rd == "2026-06-30" for day, last, rd in observed if day < "2026-11-01")
    assert any(rd == "2026-09-30" for _, _, rd in observed)
    keys = ("selected_weights", "selected_score", "baseline_score", "trial_scores", "valid_trials", "is_returns")
    for bar in history[CODES[1]][-20:]:
        bar.close = 23.2 - bar.close
    prices = wf.run_walk_forward(CONFIG).windows[0]
    assert prices["oos_returns"] != first["oos_returns"]
    assert all(prices[k] == first[k] for k in keys)
    finance[CODES[1]][0]["quality"] = 0
    changed = wf.run_walk_forward(CONFIG).windows[0]
    assert all(changed[k] == first[k] for k in keys)
    assert changed["oos_returns"] != prices["oos_returns"]
    # 反转训练期行情，基准应能胜出，防止实现恒定选第一组。
    history[CODES[0]], history[CODES[1]] = history[CODES[1]], history[CODES[0]]
    assert wf.run_walk_forward(CONFIG).windows[0]["selected_trial"] == "baseline"
    assert original == engine.get_strategy("balanced")


def test_each_frozen_winner_is_used_once_in_next_disjoint_window(market, monkeypatch):
    seen = []
    ranked = []
    rank = engine._rank_candidates

    def capture(rows, weights):
        ranked.append(weights.copy())
        rank(rows, weights)

    def simulate(ctx):
        ranked.clear()
        report = engine.simulate_strategy(ctx)
        assert ranked and all(weights == ctx.weights for weights in ranked)
        seen.append(ctx)
        return report

    monkeypatch.setattr(engine, "_rank_candidates", capture)
    monkeypatch.setattr(wf, "simulate_strategy", simulate)
    result = wf.run_walk_forward(replace(CONFIG, n_windows=3))
    assert result.n_valid_windows == 3, result.errors
    trials = result.weight_selection["candidate_count"]
    assert len(seen) == (trials + 1) * 3
    for w in result.windows:
        start = w["window"] * (trials + 1)
        train = seen[start : start + trials]
        test = seen[start + trials]
        assert all(t.eval_start_date == w["train_start_date"] and t.eval_end_date == w["train_end_date"] for t in train)
        assert all(t.eval_end_date < test.eval_start_date for t in train)
        assert test.eval_start_date == w["test_start_date"] and test.eval_end_date == w["test_end_date"]
        assert test.weights == w["selected_weights"] and test.weights in [t.weights for t in train]
        assert sum(test.weights.values()) == pytest.approx(1)
        assert w["is_date_range"]["end"] < w["oos_date_range"]["start"]
        assert (datetime.fromisoformat(w["train_end_date"]) - datetime.fromisoformat(w["train_start_date"])).days == 25
        if start:
            assert seen[start - 1].eval_end_date < test.eval_start_date
    assert result.oos_returns == [r for w in result.windows for r in w["oos_returns"]]


def test_missing_or_late_disclosure_fails_closed(market):
    reports = [{"report_date": "2026-06-30", "notice_date": "2026-11-05"}, {"report_date": "bad"}, {}]
    assert engine._visible_fin_records(reports, "2026-11-05", strict=True) == {}
    assert engine._visible_fin_records(reports, "2026-11-06", strict=True) == reports[0]
    assert engine._visible_fin_records([{"eps": 1}], "2026-11-05") == {"eps": 1}


@pytest.mark.parametrize("failure", ["empty", "invalid", "no_axis", "short", "no_baseline"])
def test_no_valid_training_never_runs_oos(market, monkeypatch, failure):
    history, _, _ = market
    if failure == "empty":
        monkeypatch.setattr(wf, "_weight_candidates", lambda name: {})
    if failure == "no_axis":
        history.update(dict.fromkeys(CODES, []))
    if failure == "short":
        history.update({code: bars[-100:] for code, bars in history.items()})
    seen = []

    def simulate(ctx):
        seen.append(ctx)
        if failure == "invalid":
            return {"returns": [float("nan")]}
        if failure == "no_baseline" and len(seen) == 1:
            raise RuntimeError("基准失败")
        return engine.simulate_strategy(ctx)

    monkeypatch.setattr(wf, "simulate_strategy", simulate)
    result = wf.run_walk_forward(CONFIG).to_dict()
    window = result["windows"][0]
    assert not result["n_valid_windows"] and not result["oos_returns"]
    assert window["reason"] and window["selected_weights"] is None
    assert window["valid_trials"] == (6 if failure == "no_baseline" else 0)
    assert all(ctx.eval_end_date == "2026-10-31" for ctx in seen)
    assert result["weight_selection"]["status"] == "unavailable"
    assert not result.get("robust") and not result.get("oos_verified")
    json.dumps(result, allow_nan=False)


def test_failed_oos_cannot_trigger_reselection_or_pollute_summary(market, monkeypatch):
    calls = []

    def simulate(ctx):
        calls.append(ctx)
        if ctx.eval_end_date == "2026-11-20":
            return {"error": "测试窗口失败"}
        return engine.simulate_strategy(ctx)

    monkeypatch.setattr(wf, "simulate_strategy", simulate)
    result = wf.run_walk_forward(replace(CONFIG, n_windows=2))
    assert result.n_valid_windows == 1 and result.weight_selection["status"] == "partial"
    assert result.oos_returns == result.windows[0]["oos_returns"]
    assert result.windows[1]["status"] == "oos_error" and result.windows[1]["selected_weights"] == calls[-1].weights
    assert sum(ctx.eval_end_date == "2026-11-20" for ctx in calls) == 1
    with pytest.raises(ValueError, match="不能重叠"):
        wf.run_walk_forward(replace(CONFIG, n_windows=2, step_days=19))


def test_bad_period_cannot_win_and_missing_reports_are_frozen(market, monkeypatch):
    _, finance, calls = market
    finance[CODES[1]] = []
    candidates = wf._weight_candidates(CONFIG.strategy_name)

    def simulate(ctx):
        report = engine.simulate_strategy(ctx)
        if ctx.weights == candidates["quality"] and ctx.eval_end_date == "2026-10-31":
            report["period_dates"][-1]["end"] = "2026-11-01"
            report["returns"][-1] = 9000.0
        return report

    monkeypatch.setattr(wf, "simulate_strategy", simulate)
    result = wf.run_walk_forward(CONFIG)
    window = result.windows[0]
    assert window["valid_trials"] == len(window["trial_scores"]) == 6
    assert "超出" in window["trial_errors"]["quality"]
    assert window["selected_trial"] != "quality"
    assert result.n_valid_windows == 1 and result.weight_selection["status"] == "partial"
    assert sum(n for (kind, _), n in calls.items() if kind == "finance") == 2


def test_insufficient_warmup_only_invalidates_early_window(market):
    history, _, _ = market
    history.update({code: bars[-106:] for code, bars in history.items()})
    result = wf.run_walk_forward(replace(CONFIG, n_windows=2))
    assert result.n_valid_windows == 1 and result.windows[0]["status"] == "insufficient_data"
    assert result.windows[0]["valid_trials"] == 0
    assert result.windows[1]["test_end_date"] == "2026-11-20"
    assert result.oos_returns == result.windows[1]["oos_returns"]


def test_default_still_runs_one_fixed_pair_per_window(market, monkeypatch):
    seen = []

    def simulate(ctx):
        seen.append(ctx)
        return {"returns": [1.0]}

    monkeypatch.setattr(wf, "simulate_strategy", simulate)
    result = wf.run_walk_forward(
        wf.WalkForwardConfig("balanced", CODES, train_days=90, test_days=10, n_windows=2)
    ).to_dict()
    assert result["n_valid_windows"] == 2 and len(seen) == 4
    assert "weight_selection" not in result and "train_weights" not in result["config"]
    assert all(ctx.weights is None and not ctx.frozen_weights for ctx in seen)
    assert seen[0].eval_start_date == seen[2].eval_start_date
    assert seen[0].eval_end_date == seen[1].eval_start_date


def test_effective_universe_recorded_for_time_oos_evidence(market):
    """walk-forward 结果记录实际入池名单/最小窗口规模，供时间 OOS 证据核对。"""
    result = wf.run_walk_forward(replace(CONFIG, n_windows=2)).to_dict()
    assert result["n_valid_windows"] == 2
    assert result["effective_universe_codes"] == sorted(CODES)
    assert result["effective_universe_size"] == len(CODES)
    assert result["min_window_universe_size"] == len(CODES)


def test_cli_opt_in_and_failed_exit(market, monkeypatch, capsys):
    args = ["backtest", "--codes", ",".join(CODES), "--top", "1", "--train-weights", "-j"]
    monkeypatch.setattr(sys, "argv", args)
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    capsys.readouterr()
    args.extend(
        ["--walk-forward", "--train-days", "26", "--test-days", "20", "--n-windows", "1", "--commission", "0.002"]
    )
    cli.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["weight_selection"]["costs"]["commission"] == 0.002
    assert payload["weight_selection"]["status"] == "complete"
    market[0].update(dict.fromkeys(CODES, []))
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    failed = json.loads(capsys.readouterr().out)
    assert failed["oos_total_return_pct"] is None and failed["oos_max_drawdown_pct"] is None
    assert failed["error_code"] == "no_data" and failed["weight_selection"]["status"] == "unavailable"


def test_actual_finance_mapping_preserves_latest_disclosure():
    from data import _dict_to_finance

    record = _dict_to_finance(
        {"REPORT_DATE": "2026-06-30", "NOTICE_DATE": "2026-11-05 00:00:00", "ann_date": "20261106", "EPSJB": 1.5}
    )
    assert record.report_date == "2026-06-30" and record.disclosure_date == "2026-11-06"
    assert not engine._visible_fin_records([record], "2026-11-06", strict=True)
    assert engine._visible_fin_records([record], "2026-11-07", strict=True)["eps"] == 1.5
    unknown = _dict_to_finance({"NOTICE_DATE": "2026-09-30", "EPSJB": 1})
    assert not unknown.report_date and not engine._visible_fin_records([unknown], "2026-12-01", strict=True)
    for announcement in ("bad", "2026-06-29"):
        invalid = _dict_to_finance({"REPORT_DATE": "2026-06-30", "NOTICE_DATE": announcement, "EPSJB": 1})
        assert not engine._visible_fin_records([invalid], "2026-12-01", strict=True)


def test_bad_test_adjust_does_not_affect_training(market):
    history, _, _ = market
    before = wf.run_walk_forward(CONFIG).windows[0]
    history[CODES[0]][-1].adjust = "none"
    result = wf.run_walk_forward(CONFIG)
    after = result.windows[0]
    # 单票复权口径不可比只剔除该票并披露，不再让整个测试窗报错失败
    assert after["status"] == "ok"
    assert after["selected_weights"] == before["selected_weights"]
    assert after["trial_scores"] == before["trial_scores"]
    assert CODES[0] in after["quality_excluded"] and "复权" in after["quality_excluded"][CODES[0]]
    assert any("复权" in err and CODES[0] in err for err in result.errors)
    assert result.weight_selection["status"] == "partial"


def test_all_bad_adjust_still_fails_closed(market):
    history, _, _ = market
    for code in CODES:
        history[code][-1].adjust = "none"
    result = wf.run_walk_forward(CONFIG)
    assert result.n_valid_windows == 0
    window = result.windows[0]
    assert window["status"] == "oos_error" and "无法获取足够的 K 线数据" in window["reason"]
    assert set(window["quality_excluded"]) == set(CODES)


def test_missing_finance_prevents_full_validation(market):
    market[1][CODES[1]] = []
    result = wf.run_walk_forward(CONFIG).to_dict()
    assert result["weight_selection"]["status"] == "partial"
    assert result["windows"][0]["train_missing_finance_codes"] == [CODES[1]]
    assert not cli._with_data_quality(result)["data_quality"]["conclusions_allowed"]
