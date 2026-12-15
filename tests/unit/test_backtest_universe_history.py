"""用独立合成日历、行情和财务记录验证历史成员回测。"""

import json
import socket
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from backtest import cli, engine, walk_forward as wf
from backtest.universe_history import UniverseHistory
from data.types import KlineBar

A, B, C = "sh600001", "sz000002", "sh600003"
INDEX = "sh000300"
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
CHANGES = FIXTURES / "universe_changes.json"
SNAPSHOTS = FIXTURES / "universe_snapshots.json"
END = datetime(2024, 3, 21, 16)


def write_history(path, rows, mode="snapshots"):
    path.write_text(json.dumps({mode: rows}), encoding="utf-8")
    return UniverseHistory.load(path)


def snapshot(codes, day="2024-03-01", known=None):
    return {"codes": codes, "effective_date": day, "known_date": known or day}


@pytest.mark.parametrize("source", [CHANGES, SNAPSHOTS])
def test_entry_exit_late_announcement_and_reentry(source):
    history = UniverseHistory.load(source)
    expected = {1: {A}, 4: set(), 5: set(), 6: {B}, 10: {B}, 11: {A, B}, 15: {A, B}, 16: {A}}
    assert history.members_on("2024-02-29") == set()
    assert history.possible_codes("2024-03-05") == [A]
    assert history.possible_codes() == [A, B]
    assert {day: history.members_on(f"2024-03-{day:02}") for day in expected} == expected


@pytest.mark.parametrize("mode", ["changes", "snapshots"])
def test_delayed_old_record_cannot_undo_newer_effective_record(tmp_path, mode):
    rows = [snapshot([A], "2024-03-05"), snapshot([], "2024-03-02", "2024-03-10")]
    if mode == "changes":
        for row in rows:
            row.update(code="600001", action="add" if row.pop("codes") else "remove")
    hist = write_history(tmp_path / "history.json", rows, mode)
    assert hist.members_on("2024-03-11") == {A}


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"changes": [], "snapshots": []},
        {"changes": []},
        {"snapshots": [{"codes": [A], "effective_date": "2024-03-01"}]},
        {"snapshots": [snapshot([A], "2024-02-30")]},
        {"snapshots": [snapshot([A, "600001"])]},
        {"snapshots": [snapshot([A]), snapshot([B])]},
        {"snapshots": [snapshot(["not-a-code"])]},
        {"changes": [{"code": A, "action": "drop", "effective_date": "2024-03-01", "known_date": "2024-03-02"}]},
    ],
)
def test_malformed_file_rejected(tmp_path, data):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        UniverseHistory.load(path)


@pytest.fixture
def market(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    prices = {}
    for code, slope in ((INDEX, 0.0), (A, 0.01), (B, -0.01), (C, 0.02)):
        bars = []
        for i in range(110):
            day = (END - timedelta(days=109 - i)).date().isoformat()
            p = 10 + i * slope
            bars.append(KlineBar(day, p, p, p, p, 10000, 100000, adjust="qfq"))
        prices[code] = bars

    def forbidden(*args, **kwargs):
        pytest.fail("历史池访问了实时名单、外部网络或未隔离的数据")

    def fetch(code, scale, datalen, **kwargs):
        assert not kwargs.get("require_date")
        return prices.get(code, [])[-datalen:]

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr("dev.clock.market_now", lambda: END)
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr("business.screening_service.after_close_require_date", lambda scale: "2024-03-21")
    monkeypatch.setattr(cli, "load_test_universe", forbidden)
    monkeypatch.setattr(cli, "get_validation", forbidden)
    monkeypatch.setattr(cli, "_JSON_MODE", False)
    monkeypatch.setattr(engine, "get_kline", fetch)
    monkeypatch.setattr(engine, "get_finance", lambda code: ([{"report_date": "2023-09-30"}], None))
    monkeypatch.setattr(engine, "infer_industry", lambda *args: "manufacturing")
    monkeypatch.setattr(engine, "compute_indicators", lambda bars: {})
    monkeypatch.setattr(engine, "compute_overlay_weights", lambda weights, *args, **kwargs: weights)
    monkeypatch.setattr(engine, "_classify_regime_from_index", lambda bars, date: ("stable", False))
    monkeypatch.setattr(engine, "_detect_st_codes", forbidden)
    monkeypatch.setattr(engine, "_fetch_index_bars_for_backtest", forbidden)
    monkeypatch.setattr(engine, "_sentiment_score_at", lambda *args: None)
    monkeypatch.setattr(engine, "_chip_score", lambda *args, **kwargs: None)
    for name in (
        "quality_score",
        "valuation_score",
        "momentum_score",
        "liquidity_score",
        "_volatility_score",
        "_calc_dividend_score",
    ):
        monkeypatch.setattr(engine, name, lambda *args: 50)
    return prices


def simulate(history, days=20):
    return engine.simulate_strategy(
        engine.SimContext("balanced", [C], universe_history=history, top_n=5, total_days=days)
    )


def detail(report):
    return report["survivorship_bias_disclosure"]["universe_history"]


def test_no_backfill_no_retroactive_exit_and_unaffected_past(market, tmp_path):
    changes = UniverseHistory.load(CHANGES)
    report = simulate(changes, 25)
    assert detail(report)["uncovered_dates"] == ["2024-02-25"]
    assert report["daily_returns"][:5] == [0.0] * 5
    assert [(r["date"], r["code"]) for r in report["selections"]] == [
        ("2024-03-01", A),
        ("2024-03-06", B),
        ("2024-03-11", A),
        ("2024-03-11", B),
        ("2024-03-16", A),
    ]
    assert report["selections"][0]["exit_date"] == "2024-03-06"
    assert report["selections"][0]["exit_price"] == pytest.approx(market[A][-16].close)
    before = simulate(write_history(tmp_path / "h.json", [snapshot([A])]), 25)
    assert report["returns"][0] == before["returns"][0]
    assert report["returns"] == simulate(UniverseHistory.load(SNAPSHOTS), 25)["returns"]


def test_old_tail_can_trade_and_suspended_or_missing_cannot(market, tmp_path):
    history = write_history(tmp_path / "h.json", [snapshot([A, B, C], "2024-02-01"), snapshot([B, C], "2024-02-10")])
    market[A] = [b for b in market[A] if b.day <= "2024-02-11"]
    market[B][-46].volume = 0
    market[C] = []
    report = simulate(history, 45)
    assert report["selections"][0]["code"] == A
    assert report["selections"][0]["exit_date"] == "2024-02-10"
    assert detail(report)["rebalances"][0]["suspended_codes"] == [B]
    assert detail(report)["missing_kline_codes"] == [C]
    assert report["is_degraded"] and "幸存者偏差" in report["survivorship_bias_disclosure"]["note"]


def test_delisted_during_holding_does_not_fabricate_exit(market):
    market[A] = market[A][:-18]
    report = simulate(UniverseHistory.load(CHANGES))
    assert report["open_positions"] == 1 and report["total_trades"] == 1
    assert report["selections"][0]["exit_date"] is None
    assert report["selections"][0]["sell_cost"] == 0
    assert detail(report)["unrealized_codes"] == [A]
    assert detail(report)["holding_gaps"][0]["missing_days"] == 18
    assert report["is_degraded"]


def test_unknown_until_after_evaluation_and_no_calendar(market, tmp_path):
    future = write_history(tmp_path / "h.json", [snapshot([A], known="2024-04-01")])
    report = simulate(future)
    assert report["error"] and not report["effective_universe_codes"]
    assert report["data_warnings"]
    market[INDEX] = []
    assert "交易日轴" in simulate(UniverseHistory.load(CHANGES))["error"]
    result = wf.run_walk_forward(wf.WalkForwardConfig("balanced", [], universe_history=future))
    assert not result.n_valid_windows and result.errors


@pytest.mark.parametrize("train_weights", [False, True])
def test_future_member_cannot_shift_training_or_change_trials(market, tmp_path, train_weights):
    def run(extra):
        hist = write_history(tmp_path / "h.json", [snapshot([A]), *extra])
        cfg = wf.WalkForwardConfig(
            "balanced",
            [],
            universe_history=hist,
            train_weights=train_weights,
            train_days=11,
            test_days=10,
            n_windows=1,
            eval_end_date="2024-03-21",
        )
        result = wf.run_walk_forward(cfg)
        assert result.n_valid_windows == 1, result.errors
        return result.windows[0]

    original = run([])
    market[B] = [b for b in market[B] if b.day != "2024-02-15"]
    changed = run([snapshot([B], "2024-03-02", "2024-03-12")])
    assert changed["oos_returns"] != original["oos_returns"]
    for key in ("is_returns", "train_universe_history", "train_start_date", "train_end_date"):
        assert changed[key] == original[key]
    if train_weights:
        for key in ("trial_scores", "selected_weights", "selected_score"):
            assert changed[key] == original[key]


@pytest.mark.parametrize(
    "args",
    [
        ["--codes", A],
        ["--all"],
        ["--optimize"],
        ["--scenarios"],
        ["--validate"],
        ["--no-validate"],
        ["--walk-forward", "--benchmark", INDEX],
        ["--walk-forward", "--days", "60"],
        ["--walk-forward", "--rounds", "5"],
        ["--train-days", "120"],
        ["--test-days", "30"],
        ["--n-windows", "5"],
    ],
)
def test_unsupported_cli_combinations_error(market, monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["backtest", "--universe-history", str(CHANGES), *args])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2


@pytest.mark.parametrize("walk", [False, True])
def test_missing_data_degrades_json_and_no_current_pool(market, monkeypatch, capsys, tmp_path, walk):
    path = tmp_path / "h.json"
    write_history(path, [snapshot([A, B])])
    market[B] = []
    args = ["--days", "20", "--rounds", "4"]
    if walk:
        args = ["--walk-forward", "--train-weights", "--train-days", "11", "--test-days", "10", "--n-windows", "1"]
    monkeypatch.setattr(sys, "argv", ["backtest", "--universe-history", str(path), "--json", *args])
    cli.main()
    payload = json.loads(capsys.readouterr().out)
    assert not payload["data_quality"]["conclusions_allowed"]
    if walk:
        assert payload["n_valid_windows"] == 1
        assert payload["weight_selection"]["status"] == "partial"
        assert payload["windows"][0]["test_universe_history"]["missing_kline_codes"] == [B]
    else:
        assert payload["meta"]["is_degraded"] and payload["data_warnings"]
        assert detail(payload)["missing_kline_codes"] == [B]
        assert payload["_validation_status"] == "unknown"


def test_member_gaps_outside_rebalances_and_closed_history(market, tmp_path):
    history = write_history(tmp_path / "history.json", [snapshot([C], "2024-01-01"), snapshot([A, B])])
    market[C] = []
    market[B] = [bar for bar in market[B] if bar.day != "2024-03-03"]
    report = engine.simulate_strategy(
        engine.SimContext("balanced", [], universe_history=history, top_n=1, total_days=20)
    )
    assert detail(report)["missing_kline_codes"] == []
    assert detail(report)["missing_member_days"] == {B: 1}
    assert detail(report)["holding_gaps"] == []
    assert report["is_degraded"]


def test_unmatched_removal_never_creates_a_past_member(market, tmp_path):
    rows = json.loads(CHANGES.read_text(encoding="utf-8"))["changes"]
    rows.append({"code": C, "action": "remove", "effective_date": "2024-03-13", "known_date": "2024-03-16"})
    history = write_history(tmp_path / "history.json", rows, "changes")
    assert history.unmatched_removals("2024-03-15") == []
    report = simulate(history)
    assert detail(report)["unmatched_removals"] == [C]
    assert C not in report["effective_universe_codes"] and report["is_degraded"]
    assert report["returns"] == simulate(UniverseHistory.load(CHANGES))["returns"]


def test_suspension_on_due_day_delays_exit_even_after_removal(market):
    market[A][-16].volume = 0
    report = simulate(UniverseHistory.load(CHANGES))
    assert report["selections"][0]["exit_date"] == "2024-03-07"
    assert report["selections"][1]["date"] == "2024-03-07"
    assert report["selections"][1]["code"] == B


def test_missing_all_quotes_fails_with_structured_disclosure(market, monkeypatch, capsys):
    market[A] = market[B] = []
    monkeypatch.setattr(sys, "argv", ["backtest", "--universe-history", str(CHANGES), "--json"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 1
    payload = json.loads(capsys.readouterr().out)
    assert not payload["data_quality"]["conclusions_allowed"]
    assert detail(payload)["missing_kline_codes"] == [A, B]
