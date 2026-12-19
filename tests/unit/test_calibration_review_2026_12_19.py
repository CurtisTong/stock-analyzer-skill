"""专家校准模块 CR（2026-12-19）回归测试。

覆盖：分窗口阈值、基准超额收益、Wilson 区间/独立样本、对称收缩因子、
系统级概率记分、覆盖/修订审计、结构化教训、赔率符号修正、前复权取价、
合成数据隔离、回溯导入上下文、跨设备合并同步。
"""

from __future__ import annotations

import json
import logging
from datetime import date
from types import SimpleNamespace

import pytest

from experts import calibration as cal
from experts import adaptive


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "data" / "expert_calibration.json"
    monkeypatch.setattr(cal, "_CALIBRATION_FILE", path)
    monkeypatch.setattr(cal, "datetime", _FixedDateTime)
    _FixedDateTime.current = "2026-12-19"
    return path


class _FixedDateTime:
    current = "2026-12-19"

    @classmethod
    def now(cls, tz=None):
        from datetime import datetime

        return datetime.fromisoformat(cls.current).replace(tzinfo=tz)

    @classmethod
    def strptime(cls, value, fmt):
        from datetime import datetime

        return datetime.strptime(value, fmt)


def test_thresholds_differ_by_horizon():
    assert cal._threshold_bucket(14) == "short"
    assert cal._threshold_bucket(90) == "medium"
    assert cal._threshold_bucket(180) == "long"
    assert cal._get_calibration_threshold(14) == pytest.approx(3.0)
    assert cal._get_calibration_threshold(180) == pytest.approx(8.0)


def test_benchmark_excess_return_changes_classification(store):
    cal.record_prediction("sh600001", {"topic_leader": 70}, "看多", timestamp="2025-01-01")
    result = cal.verify_predictions(
        get_price_fn=lambda *_: 6.0,
        get_benchmark_fn=lambda *_: 4.0,
    )
    assert result["updated_experts"] == 1
    row = cal.read_prediction_snapshot()[0]
    window = row["window_results"]["2025-01-15"]
    assert window["actual_return"] == 6.0
    assert window["actual_direction"] == "横盘"
    assert row["window_benchmark_returns"]["2025-01-15"] == 4.0
    assert row["window_scored_returns"]["2025-01-15"] == 2.0
    assert row["window_thresholds"]["2025-01-15"] == 3.0
    assert cal.get_calibration()["topic_leader"]["correct"] == 0


def test_benchmark_failure_falls_back_to_absolute(store):
    cal.record_prediction("sh600001", {"topic_leader": 70}, "看多", timestamp="2025-01-01")

    def boom(*_):
        raise ValueError("no benchmark")

    cal.verify_predictions(get_price_fn=lambda *_: 6.0, get_benchmark_fn=boom)
    row = cal.read_prediction_snapshot()[0]
    assert row["window_results"]["2025-01-15"]["actual_direction"] == "上涨"
    assert "window_benchmark_returns" not in row


def test_shrunk_factor_is_symmetric_and_penalizes_small_samples():
    good = cal._calibration_factor_from_counts([(10, 10)])
    bad = cal._calibration_factor_from_counts([(0, 10)])
    assert good == pytest.approx(-bad)
    assert good < 1.0  # 收缩，不再把 10/10 直接当 100% 可信
    assert cal._calibration_factor_from_counts([(20, 20)]) > good
    assert cal._calibration_factor_from_counts([(0, 0)]) == 0.0
    # 均匀 60% 与 40% 对称
    hi = cal._calibration_factor_from_counts([(60, 100)])
    lo = cal._calibration_factor_from_counts([(40, 100)])
    assert hi == pytest.approx(-lo)


def test_wilson_interval_and_adaptive_fields(store):
    lo, hi = cal.wilson_interval(8, 10)
    assert 0.4 < lo < 0.6 and 0.9 < hi < 1.0
    assert cal.wilson_interval(0, 0) is None

    rows = []
    for i in range(10):
        end = "2026-01-15"
        rows.append(
            {
                "id": f"id-{i}",
                "stock": f"sh{600000 + i}",
                "date": "2026-01-01",
                "market_state": "牛市",
                "horizon": "short",
                "source": "debate",
                "expert_horizons": {"topic_leader": end},
                "settled_experts": ["topic_leader"],
                "window_settled_on": {end: "2026-02-01"},
                "window_results": {end: {"experts": {"topic_leader": {"correct": i < 8}}}},
            }
        )
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps({"predictions": rows}), encoding="utf-8")
    report = adaptive.adaptive_calibration(as_of="2026-02-01", market_state="牛市", horizon="short")
    item = next(r for r in report["items"] if r["expert"] == "topic_leader")
    assert item["hit_rate_pct"] == 80.0
    assert item["hit_rate_ci_low_pct"] == pytest.approx(49.0, abs=0.2)
    assert item["hit_rate_ci_high_pct"] == pytest.approx(94.3, abs=0.2)
    assert item["independent_predictions"] == 10
    assert item["prediction_days"] == 1
    assert "scorecard" in report


def test_record_metadata_revision_and_validation(store):
    cal.record_prediction(
        "sh600001",
        {"lynch": 70},
        "看多",
        timestamp="2025-01-01",
        confidence=70,
        abstained_experts=["soros", "soros"],
        rubric_version="r1",
        model_version="m1",
    )
    row = cal.read_prediction_snapshot()[0]
    assert row["confidence"] == 70.0
    assert sum(row["probabilities"].values()) == pytest.approx(1.0, abs=1e-4)
    assert row["abstained_experts"] == ["soros"]
    assert row["rubric_version"] == "r1" and row["model_version"] == "m1"
    assert row["revision"] == 1 and row["superseded"] == []

    cal.record_prediction("sh600001", {"lynch": 30}, "看空", timestamp="2025-01-01", confidence=60)
    row = cal.read_prediction_snapshot()[0]
    assert row["revision"] == 2
    assert len(row["superseded"]) == 1
    assert row["superseded"][0]["direction"] == "看多"
    assert row["direction"] == "看空"

    with pytest.raises(ValueError, match="未知预测方向"):
        cal.record_prediction("sh600001", {"lynch": 70}, "随便", timestamp="2025-01-02")
    with pytest.raises(ValueError, match="有限数值"):
        cal.record_prediction("sh600001", {"lynch": float("nan")}, "看多", timestamp="2025-01-02")


def test_lessons_have_cause_tags_and_recurrence(store):
    cal.record_prediction("sh600001", {"topic_leader": 70}, "看多", timestamp="2025-01-01")
    cal.verify_predictions(get_price_fn=lambda *_: -12.0)
    rec = cal.get_calibration()["topic_leader"]
    lesson = rec["lessons"][0]
    assert "signal_decay" in lesson["cause_tags"]
    assert lesson["recurrence"] == 1

    cal.record_prediction("sh600002", {"topic_leader": 70}, "看多", timestamp="2025-01-02")
    cal.verify_predictions(get_price_fn=lambda *_: -12.0)
    rec = cal.get_calibration()["topic_leader"]
    assert rec["lessons"][-1]["recurrence"] == 2
    assert rec["direction_return_sum"] < 0
    assert rec["max_adverse_return"] < 0


def test_mild_miss_not_counted_as_loss_slug(store):
    cal.record_prediction("sh600001", {"topic_leader": 70}, "看多", timestamp="2025-01-01")
    cal.verify_predictions(get_price_fn=lambda *_: 1.5)  # 短线阈值 3%：横盘 → 看多判错，但方向收益为正
    rec = cal.get_calibration()["topic_leader"]
    assert rec["events"] == 1 and rec["correct"] == 0
    assert rec.get("slug_loss_n", 0) == 0
    assert rec.get("slug_loss_sum", 0) == 0


def test_get_kline_return_requests_qfq(store, monkeypatch, caplog):
    import data

    calls = []
    bars = [
        {"day": "2025-01-06", "close": 100.0, "adjust": "qfq"},
        {"day": "2025-01-10", "close": 110.0, "adjust": "qfq"},
    ]

    def fake_get_kline(code, **kwargs):
        calls.append(kwargs)
        return bars

    monkeypatch.setattr(data, "get_kline", fake_get_kline)
    assert cal.get_kline_return("sh600001", "2025-01-06", "2025-01-10") == pytest.approx(10.0)
    assert calls[0]["adjust"] == "qfq"


def test_system_scorecard_and_synthetic_exclusion(store):
    payload = {
        "_migrated": True,
        "experts": {},
        "predictions": [
            {
                "id": "p1",
                "stock": "sh600001",
                "date": "2025-01-01",
                "direction": "看多",
                "source": "debate",
                "confidence": 70,
                "probabilities": {"up": 0.7, "flat": 0.15, "down": 0.15},
                "window_results": {
                    "2025-01-15": {
                        "actual_return": 8.0,
                        "actual_direction": "上涨",
                        "correct": True,
                        "experts": {},
                    }
                },
            },
            {
                "id": "p2",
                "stock": "sh600002",
                "date": "2025-01-01",
                "direction": "看多",
                "source": "debate",
                "probabilities": {"up": 0.6, "flat": 0.2, "down": 0.2},
                "window_results": {
                    "2025-01-15": {
                        "actual_return": 5.0,
                        "actual_direction": "上涨",
                        "correct": True,
                        "experts": {},
                    }
                },
            },
            {
                "id": "synthetic",
                "stock": "sh600003",
                "date": "2025-01-01",
                "source": "backtest_2026",
                "direction": "看多",
                "window_results": {
                    "2025-01-15": {
                        "actual_return": 10.0,
                        "actual_direction": "上涨",
                        "correct": True,
                        "experts": {},
                    }
                },
            },
        ],
    }
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps(payload), encoding="utf-8")
    card = cal.compute_system_scorecard(min_samples=1)
    assert card["samples"] == 2
    assert card["probability_samples"] == 2
    assert card["brier"] is not None
    assert card["brier_skill_score"] > 0
    assert card["log_loss"] is not None
    assert card["baselines"]["actual_distribution"]["up"] == 1.0
    assert card["baselines"]["always_up_hit_rate_pct"] == 100.0
    assert card["reliability_bins"]


def test_recording_coverage_tracks_abstention_and_revisions(store):
    cal.record_prediction(
        "sh600001", {"lynch": 70}, "看多", timestamp="2025-01-01", abstained_experts=["soros", "topic_leader"]
    )
    cal.record_prediction(
        "sh600001",
        {"lynch": 30},
        "看空",
        timestamp="2025-01-01",
        abstained_experts=["soros", "topic_leader"],
    )
    coverage = cal.get_recording_coverage()
    assert coverage["predictions"] == 1
    assert coverage["abstentions"] == 2
    assert coverage["revisions"] == 1
    assert coverage["expert_votes"] == 1
    assert coverage["abstention_rate_pct"] == 66.7


def test_profile_intervals_and_expert_profile_synthetic(store):
    payload = {
        "predictions": [
            {
                "id": "p1",
                "stock": "sh600001",
                "date": "2025-01-01",
                "window_results": {
                    "2025-01-15": {"experts": {"lynch": {"score": 70, "direction": "看多", "correct": True}}}
                },
            }
        ]
    }
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text(json.dumps(payload), encoding="utf-8")
    profile = cal.get_expert_profile(min_samples=1)
    assert profile["experts"]["lynch"]["intervals"]["overall"] == {"low_pct": 20.7, "high_pct": 100.0}


def test_pending_summary_shows_per_expert_due(store):
    cal.record_prediction("sh600001", {"topic_leader": 70, "lynch": 70}, "看多", timestamp="2025-01-01")
    pending = cal.get_pending_predictions()
    assert pending
    summary = cal._pending_due_summary(pending[0], "2025-01-20")
    assert "topic_leader:2025-01-15" in summary
    assert "lynch:2025-06-30" in summary
    assert "已到期" in summary
    report = cal.get_calibration_report()
    assert "topic_leader" in report and "2025-01-15" in report


def test_legacy_migration_does_not_double_count(store):
    data = {
        "predictions": [],
        "experts": {
            "buffett": {"events": 10, "correct": 6, "lessons": [{"date": "2025-01-01", "lesson": "a"}]},
            "duan_yongping": {"events": 5, "correct": 3, "lessons": [{"date": "2025-01-02", "lesson": "b"}]},
        },
    }
    migrated = cal._migrate_legacy_experts(data)
    rec = migrated["experts"]["value_institution"]
    assert rec["events"] == 10  # 取贡献最大的 legacy，而不是 15
    assert rec["correct"] == 6
    assert len(rec["lessons"]) == 2


def test_backfill_import_keeps_context_and_status_flags(tmp_path, monkeypatch):
    import calibration_backfill as cb

    path = tmp_path / "data" / "expert_calibration.json"
    monkeypatch.setattr(cal, "_CALIBRATION_FILE", path)
    source = tmp_path / "predictions.json"
    source.write_text(
        json.dumps(
            [
                {
                    "stock": "sh600001",
                    "date": "2025-01-01",
                    "direction": "看多",
                    "expert_scores": {"lynch": 70},
                    "market_state": "牛市",
                    "horizon": "long",
                    "confidence": 65,
                }
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    result = cb.cmd_import(SimpleNamespace(file=str(source), json_output=True))
    assert result["imported"] == 1
    row = cal.read_prediction_snapshot()[0]
    assert (row["market_state"], row["horizon"], row["confidence"]) == ("牛市", "long", 65.0)
    assert row["probabilities"] is not None


def test_sync_merge_union_conflict_and_auto(tmp_path, monkeypatch):
    import calibration_sync as cs

    local_path = tmp_path / "data" / "expert_calibration.json"
    local_path.parent.mkdir(parents=True)
    monkeypatch.setattr(cs, "_CALIBRATION_FILE", local_path)
    local = {
        "predictions": [
            {"id": "p1", "stock": "sh600001", "date": "2025-01-01", "expert_scores": {"lynch": 70}},
            {
                "id": "p2",
                "stock": "sh600002",
                "date": "2025-01-01",
                "expert_scores": {"topic_leader": 30},
                "window_results": {
                    "2025-01-15": {
                        "actual_return": 5.0,
                        "actual_direction": "上涨",
                        "correct": True,
                        "experts": {"topic_leader": {"score": 70, "direction": "看多", "correct": True}},
                    }
                },
                "settled_experts": ["topic_leader"],
                "verified": True,
            },
        ],
        "experts": {"topic_leader": {"events": 1, "correct": 1}},
    }
    remote = {
        "predictions": [
            {"id": "p1", "stock": "sh600001", "date": "2025-01-01", "expert_scores": {"lynch": 70}},
            {"id": "p3", "stock": "sh600003", "date": "2025-01-02", "expert_scores": {"soros": 60}},
        ],
        "experts": {"soros": {"events": 0, "correct": 0}},
    }
    merged = cs.merge_calibration_data(local, remote)
    assert [p["id"] for p in merged["predictions"]] == ["p1", "p2", "p3"]
    assert merged["experts"]["topic_leader"]["events"] == 1

    conflict_remote = {
        "predictions": [
            {
                "id": "p2",
                "stock": "sh600002",
                "date": "2025-01-01",
                "expert_scores": {"topic_leader": 30},
                "window_results": {
                    "2025-01-15": {"actual_return": 5.0, "actual_direction": "下跌", "correct": False, "experts": {}}
                },
                "settled_experts": ["topic_leader"],
                "verified": True,
            }
        ],
        "experts": {},
    }
    with pytest.raises(cs.SyncConflictError):
        cs.merge_calibration_data(local, conflict_remote)

    local_path.write_text(json.dumps(local, ensure_ascii=False), encoding="utf-8")
    pushed = {}

    monkeypatch.setattr(cs, "_find_gist", lambda: "g1")
    monkeypatch.setattr(cs, "_get_gist_content", lambda gid: remote)
    monkeypatch.setattr(cs, "_update_gist", lambda gid, data: pushed.setdefault("data", data) is not None)
    result = cs.auto(json_output=True)
    assert result["ok"] is True and result["decision"] == "merged"
    saved = json.loads(local_path.read_text(encoding="utf-8"))
    assert {p["id"] for p in saved["predictions"]} == {"p1", "p2", "p3"}
    assert {p["id"] for p in pushed["data"]["predictions"]} == {"p1", "p2", "p3"}

    # 冲突时自动同步不写本地、不推远程
    before = local_path.read_bytes()
    monkeypatch.setattr(cs, "_get_gist_content", lambda gid: conflict_remote)
    conflict_result = cs.auto(json_output=True)
    assert conflict_result["ok"] is False and conflict_result["decision"] == "conflict"
    assert local_path.read_bytes() == before


def test_calibration_weights_gate_auto(store, monkeypatch):
    # 空库 scorecard 样本不足 → 默认 auto 不启用
    assert cal.calibration_weights_allowed() is False
    monkeypatch.setattr(
        cal,
        "compute_system_scorecard",
        lambda: {"status": "ok", "brier_skill_score": 0.15, "samples": 50},
    )
    assert cal.calibration_weights_allowed() is True
    monkeypatch.setattr(
        cal,
        "compute_system_scorecard",
        lambda: {"status": "ok", "brier_skill_score": -0.1, "samples": 50},
    )
    assert cal.calibration_weights_allowed() is False
