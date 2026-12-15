"""动态权重只使用临时库的逐窗口结算，固定时钟且不取行情。"""

import json
import runpy
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

from experts import adaptive, calibration as cal
from experts.decide import run_debate


class Today(date):
    @classmethod
    def today(cls):
        return cls(2026, 7, 1)


class Clock(datetime):
    current = "2026-01-01"

    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat(cls.current).replace(tzinfo=tz)


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = tmp_path / "data" / "expert_calibration.json"
    monkeypatch.setattr(cal, "_CALIBRATION_FILE", path)
    monkeypatch.setattr(cal, "_get_calibration_threshold", lambda: 5)
    monkeypatch.setattr(cal, "datetime", Clock)
    monkeypatch.setattr(Clock, "current", "2026-01-01")
    monkeypatch.setattr(adaptive, "date", Today)
    monkeypatch.setattr(cal, "get_kline_return", lambda *a: pytest.fail("禁止取价"))
    return path


def write(store, rows, **extra):
    store.parent.mkdir(exist_ok=True)
    store.write_text(json.dumps({"predictions": rows, **extra}), encoding="utf-8")


def prediction(i=1, hit=True, **extra):
    end = "2026-01-15"
    return {
        "id": f"id-{i}",
        "stock": f"sh{600000 + i}",
        "date": "2026-01-01",
        "market_state": "牛市",
        "horizon": "short",
        "expert_horizons": {"topic_leader": end},
        "settled_experts": ["topic_leader"],
        "window_settled_on": {end: "2026-02-01"},
        "window_results": {end: {"experts": {"topic_leader": {"correct": hit}}}},
        **extra,
    }


def item(report, name="topic_leader", **filters):
    rows = [r for r in report["items"] if r["expert"] == name and all(r[k] == v for k, v in filters.items())]
    assert len(rows) == 1
    return rows[0]


@pytest.mark.parametrize(
    "events,hits,weight,rate",
    [(0, 0, 1, None), (9, 9, 1, None), (10, 8, 1.2, 80), (10, 10, 1.25, 100), (10, 0, 0.75, 0), (20, 10, 1, 50)],
)
def test_shrinkage_and_bounds(store, events, hits, weight, rate):
    rows = [prediction(i, i < hits) for i in range(events)]
    write(store, rows, experts={"topic_leader": {"events": 500, "correct": 490}})
    row = item(adaptive.adaptive_calibration())
    assert (row["events"], row["correct"], row["weight"], row["hit_rate_pct"]) == (events, hits, weight, rate)
    assert row["status"] == ("insufficient" if rate is None else "ok")


def test_separate_contexts_and_legacy_visibility(store):
    other_window = prediction(4, date="2025-12-16")
    legacy = prediction(5, market_state=None, horizon=None)
    legacy.pop("window_settled_on")
    rows = [prediction(), prediction(2, market_state="bear"), prediction(3, horizon="long"), other_window, legacy]
    write(store, rows)
    report = adaptive.adaptive_calibration()
    assert item(report, market_state="熊市")["events"] == 1
    assert item(report, horizon="long")["events"] == 1
    assert item(report, window_days=30)["events"] == 1
    assert item(report, market_state=None)["unknown_settlement_dates"] == 1
    assert item(report, market_state=None)["last_settled_on"] is None
    assert sum(row["events"] for row in report["items"]) == 5
    selected = adaptive.adaptive_calibration(market_state="bull", horizon="short", window_days=14)
    assert item(selected)["events"] == 1
    assert item(adaptive.adaptive_calibration(market_state="冰点"))["events"] == 0
    assert adaptive.adaptive_calibration(as_of="2026-06-30")["excluded"]["unknown_settlement_date"] == 1


def test_synthetic_replays_future_and_partial_windows(store):
    rows = [
        prediction(),
        prediction(2, id="id-1"),
        prediction(3, stock="600001", market_state="bear"),
        prediction(4, source="backtest_2026"),
        prediction(5, _meta={"source": "synthetic"}),
        prediction(6, synthetic=True),
        prediction(7, settled_experts=[]),
        prediction(8, hit=1),
        prediction(9, hit=None),
        prediction(10, window_results={}),
        prediction(11, date="2026-07-03"),
        prediction(12, expert_horizons={"topic_leader": "2026-01-30"}),
        prediction(13, window_settled_on={"2026-01-15": "2026-07-03"}),
        prediction(14, window_settled_on={"2026-01-15": "2026-01-01"}),
        prediction(15, date="2026-01-15"),
        prediction(16, window_results={"bad": []}),
        prediction(17, window_results={"2026-01-15": {"source": "seed", "experts": {}}}),
    ]
    write(store, rows)
    report = adaptive.adaptive_calibration()
    assert item(report)["events"] == 1
    assert report["excluded"] == {
        "duplicate": 2,
        "synthetic": 4,
        "unsettled": 3,
        "no_results": 1,
        "future": 2,
        "wrong_window": 1,
        "invalid": 3,
    }
    assert item(adaptive.adaptive_calibration(market_state="bear"))["events"] == 0
    write(store, [prediction(), prediction(2, source="debate")], _meta={"source": "backtest_seed"})
    assert item(adaptive.adaptive_calibration())["events"] == 1


def test_actual_recording_and_late_settlement(store, monkeypatch):
    votes = [{"name": "topic_leader", "score": 70}, {"name": "lynch", "score": 70}]
    state = {"state": "bull", "long_weight": 0.4, "short_weight": 0.6}
    result = run_debate("sh600001", votes, market_state=state, horizon="long")
    assert result["_pred_id"] and "_adaptive_calibration" not in result
    row = cal.read_prediction_snapshot()[0]
    assert (row["market_state"], row["horizon"], row["source"]) == ("牛市", "long", "debate")
    monkeypatch.setattr(Clock, "current", "2026-02-01")
    cal.verify_predictions(mark_only=True)
    assert item(adaptive.adaptive_calibration())["events"] == 0
    cal.verify_predictions(get_price_fn=lambda *_: 8.5)
    assert not cal.read_prediction_snapshot()[0]["verified"]
    assert item(adaptive.adaptive_calibration(as_of="2026-01-31"))["events"] == 0
    report = adaptive.adaptive_calibration(as_of="2026-02-01")
    assert item(report)["last_settled_on"] == "2026-02-01"
    assert item(report)["correct"] == 1 and item(report, "lynch")["events"] == 0
    monkeypatch.setattr(Clock, "current", "2026-07-01")
    cal.verify_predictions(get_price_fn=lambda *_: -8.5)
    replay = adaptive.adaptive_calibration(as_of="2026-02-01")
    assert report["items"] == replay["items"]
    assert replay["excluded"] == {"future": 1}
    assert item(adaptive.adaptive_calibration(), "lynch")["events"] == 1
    assert cal.read_prediction_snapshot()[0]["window_settled_on"] == {
        "2026-01-15": "2026-02-01",
        "2026-06-30": "2026-07-01",
    }


def test_missing_environment_never_uses_default_or_previous_state(store):
    cal.record_prediction("sh600001", {"lynch": 70}, "看多", market_state="牛市", horizon="short")
    run_debate("sh600001", [{"name": "lynch", "score": 30}])
    row = cal.read_prediction_snapshot()[0]
    assert row["market_state"] is None and row["horizon"] == "medium"
    assert row["expert_scores"] == {"lynch": 30}


@pytest.mark.parametrize("group", [None, "short_term"])
def test_preview_only_updates_group_mean(store, group):
    write(store, [prediction(i) for i in range(10)])
    before = store.read_bytes()
    votes = [
        {"name": "topic_leader", "score": 80, "group": "short_term"},
        {"name": "momentum_trader", "score": 20, "group": "short_term"},
    ]
    state = {"state": "牛市", "long_weight": 0.4, "short_weight": 0.6}
    args = {
        "stock_code": "sh600002",
        "expert_results": votes,
        "market_state": state,
        "horizon": "short",
        "group": group,
    }
    base = run_debate(**args, record=False)
    assert "_adaptive_calibration" not in base
    trial = run_debate(**args, adaptive=True)
    key = "avg_score" if group else "short_avg"
    count = "votes" if group else "short_votes"
    assert base[key] == 50 and trial[key] == 53.3
    assert base[count] == trial[count]
    assert trial["_pred_id"] is None and trial["expert_results"] == base["expert_results"]
    assert trial["_adaptive_calibration"]["weights"] == {"topic_leader": 1.25, "momentum_trader": 1}
    for changes in ({"horizon": "long"}, {"market_state": None}):
        neutral = run_debate(**(args | changes), adaptive=True)
        assert neutral[key] == 50 and neutral["_pred_id"] is None
    assert store.read_bytes() == before
    assert list(store.parent.iterdir()) == [store]


@pytest.fixture
def cli(monkeypatch, capsys):
    monkeypatch.setattr(sys, "path", sys.path.copy())
    path = Path(__file__).parents[2] / "scripts" / "calibration.py"

    def invoke(*args, error=False):
        monkeypatch.setattr(sys, "argv", [str(path), *args])
        if error:
            with pytest.raises(SystemExit) as exc:
                runpy.run_path(str(path), run_name="__main__")
            assert exc.value.code == 2
            return capsys.readouterr().err
        runpy.run_path(str(path), run_name="__main__")
        return capsys.readouterr().out

    return invoke


def test_cli_is_read_only_and_preserves_json_order(store, cli):
    assert "样本不足" in cli("adaptive")
    assert not store.parent.exists()
    write(store, [prediction()])
    args = ["adaptive", "--as-of", "2026-02-01", "--market-state", "牛市", "--horizon", "short", "--window-days", "14"]
    before = store.read_bytes()
    result = json.loads(cli(*args, "-j"))
    assert result == json.loads(cli("-j", *args))
    assert item(result)["events"] == 1
    assert before == store.read_bytes()
    store.write_text("{")
    assert "损坏" in cli("adaptive", error=True)
    assert list(store.parent.iterdir()) == [store] and store.read_text() == "{"


@pytest.mark.parametrize(
    "args",
    [
        ("--as-of", "2026-02-30"),
        ("--as-of", "2026-07-02"),
        ("--market-state", "未知"),
        ("--window-days", "0"),
        ("--horizon", "mid"),
    ],
)
def test_invalid_cli_filters_do_not_create_files(store, cli, args):
    assert args[0] in cli("adaptive", *args, error=True)
    assert not store.parent.exists()


def test_cli_record_context(store, cli):
    cli(
        "record",
        "--stock",
        "sh600001",
        "--scores",
        '{"lynch": 70}',
        "--direction",
        "看多",
        "--market-state",
        "defensive",
        "--horizon",
        "long",
    )
    row = cal.read_prediction_snapshot()[0]
    assert (row["market_state"], row["horizon"]) == ("防御型", "long")


def test_experts_cli_trial_and_default_record(store, monkeypatch, capsys):
    monkeypatch.setattr(sys, "path", sys.path.copy())
    from dev import experts_cli

    meta = {
        "market_anchor": {"regime": "bull", "long_weight": 0.4, "short_weight": 0.6},
        "quote": {"price": 10},
        "finance_raw": {"sh600099": [{}]},
        "tech": {"trend": 1},
    }
    monkeypatch.setattr(experts_cli, "build_stock_data", lambda _: ({}, meta))
    monkeypatch.setattr(
        experts_cli, "score_expert_precise", lambda *_: {"score": 66, "direction": "看多", "method": "fixture"}
    )
    write(store, [prediction(i) for i in range(10)])
    before = store.read_bytes()

    def invoke(*args):
        monkeypatch.setattr(sys, "argv", ["experts_cli.py", "sh600099", *args])
        assert experts_cli.main() == 0
        return capsys.readouterr().out

    with pytest.raises(SystemExit):
        invoke("--adaptive")
    trial = json.loads(invoke("--debate", "--adaptive", "--horizon", "short", "-j"))[0]
    assert trial["_pred_id"] is None
    assert trial["_adaptive_calibration"]["weights"]["topic_leader"] == 1.25
    assert "未记录预测" in invoke("--debate", "--adaptive", "--short")
    assert store.read_bytes() == before and list(store.parent.iterdir()) == [store]
    regular = json.loads(invoke("--debate", "-j"))[0]
    assert regular["_pred_id"] and "_adaptive_calibration" not in regular
    row = cal.read_prediction_snapshot()[-1]
    assert (row["market_state"], row["horizon"]) == ("牛市", "medium")
    meta["market_anchor"] = {"regime": "defensive", "data_quality": {"degraded_fields": ["index_kline"]}}
    assert json.loads(invoke("--debate", "-j"))[0]["_pred_id"]
    assert cal.read_prediction_snapshot()[-1]["market_state"] is None


def test_dated_weight_requires_exact_original_context_and_window(store):
    rows = [prediction(i, horizon=None) for i in range(10)]
    rows += [prediction(i, date="2025-12-16") for i in range(10, 20)]
    rows += [prediction(i, market_state=None) for i in range(20, 30)]
    rows += [prediction(i, window_settled_on={}) for i in range(30, 40)]
    rows += [prediction(i, marked_experts=["topic_leader"]) for i in range(40, 50)]
    write(store, rows)
    state = {"state": "牛市", "long_weight": 0.4, "short_weight": 0.6}
    trial = run_debate(
        "sh600001", [{"name": "topic_leader", "score": 70}], market_state=state, horizon="short", adaptive=True
    )
    evidence = trial["_adaptive_calibration"]
    assert item(evidence)["events"] == 0
    assert evidence["weights"] == {"topic_leader": 1.0}
    assert evidence["excluded"]["unknown_settlement_date"] == 10
    assert evidence["excluded"]["unsettled"] == 10
