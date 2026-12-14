"""get_expert_profile 的只读聚合测试。

全部用临时校准库构造 window_results，不触碰真实 data/expert_calibration.json，
也不访问网络。
"""

from __future__ import annotations

import json
import os

import pytest

from experts import calibration as cal


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "expert_calibration.json"
    monkeypatch.setattr(cal, "_CALIBRATION_FILE", path)
    return path


def _detail(direction: str, correct, score: int = 60) -> dict:
    return {"score": score, "direction": direction, "correct": correct}


def _prediction(date: str, windows: dict, *, stock: str = "sh600001", verified: bool = True) -> dict:
    return {
        "id": f"pred_{date.replace('-', '')}_{stock}",
        "stock": stock,
        "date": date,
        "direction": "看多",
        "expert_scores": {},
        "verified": verified,
        "settled_experts": [],
        "window_results": windows,
    }


def _write(store, predictions: list, *, source: str | None = None, experts: dict | None = None):
    payload = {"predictions": predictions, "experts": experts or {}}
    if source is not None:
        payload["_meta"] = {"source": source}
    store.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return store


def test_multi_expert_multi_horizon(store):
    pred_a = _prediction(
        "2025-01-01",
        {
            # 14 天 -> short，两位专家
            "2025-01-15": {
                "experts": {
                    "topic_leader": _detail("看多", True),
                    "emotion_tech": _detail("中性", False),
                }
            },
            # 59 天 -> mid
            "2025-03-01": {"experts": {"risk_manager": _detail("谨慎看空", True)}},
            # 104 天 -> long
            "2025-04-15": {"experts": {"lynch": _detail("强烈看多", False)}},
        },
    )
    pred_b = _prediction(
        "2025-02-01",
        {
            "2025-02-20": {"experts": {"topic_leader": _detail("看空", False)}},
            "2025-03-15": {"experts": {"risk_manager": _detail("看空", False)}},
            "2025-06-30": {"experts": {"lynch": _detail("看多", True)}},
        },
        stock="sh600002",
    )
    _write(store, [pred_a, pred_b])

    result = cal.get_expert_profile(min_samples=1)

    assert result["synthetic"] is False
    assert result["min_samples"] == 1
    assert result["note"] == ""
    assert set(result["experts"]) == {"emotion_tech", "lynch", "risk_manager", "topic_leader"}

    topic = result["experts"]["topic_leader"]
    assert topic["overall"] == {"events": 2, "correct": 1, "hit_rate_pct": 50.0, "status": "ok"}
    assert topic["by_horizon"]["short"] == {
        "events": 2,
        "correct": 1,
        "hit_rate_pct": 50.0,
        "status": "ok",
    }
    assert topic["by_horizon"]["mid"]["events"] == 0
    assert topic["by_horizon"]["mid"]["hit_rate_pct"] is None
    assert topic["by_direction"]["看多"]["hit_rate_pct"] == 100.0
    assert topic["by_direction"]["看空"]["hit_rate_pct"] == 0.0

    emotion = result["experts"]["emotion_tech"]
    assert emotion["overall"]["events"] == 1
    assert emotion["by_horizon"]["short"]["correct"] == 0
    assert emotion["by_direction"]["中性"]["hit_rate_pct"] == 0.0

    risk = result["experts"]["risk_manager"]
    assert risk["by_horizon"]["mid"]["events"] == 2
    assert risk["by_horizon"]["mid"]["correct"] == 1
    assert risk["by_horizon"]["mid"]["hit_rate_pct"] == 50.0
    assert risk["by_direction"]["谨慎看空"]["hit_rate_pct"] == 100.0

    lynch = result["experts"]["lynch"]
    assert lynch["by_horizon"]["long"]["events"] == 2
    assert lynch["by_horizon"]["long"]["hit_rate_pct"] == 50.0
    assert lynch["by_direction"]["强烈看多"]["hit_rate_pct"] == 0.0
    assert lynch["by_direction"]["看多"]["hit_rate_pct"] == 100.0


def test_horizon_boundaries(store):
    windows = {
        "2025-01-31": {"experts": {"sector_specialist": _detail("看多", True)}},  # 30 天
        "2025-02-01": {"experts": {"sector_specialist": _detail("看多", False)}},  # 31 天
        "2025-04-01": {"experts": {"sector_specialist": _detail("看空", True)}},  # 90 天
        "2025-04-02": {"experts": {"sector_specialist": _detail("看空", False)}},  # 91 天
    }
    _write(store, [_prediction("2025-01-01", windows)])

    profile = cal.get_expert_profile(min_samples=1)["experts"]["sector_specialist"]

    assert profile["by_horizon"]["short"] == {
        "events": 1,
        "correct": 1,
        "hit_rate_pct": 100.0,
        "status": "ok",
    }
    assert profile["by_horizon"]["mid"] == {
        "events": 2,
        "correct": 1,
        "hit_rate_pct": 50.0,
        "status": "ok",
    }
    assert profile["by_horizon"]["long"] == {
        "events": 1,
        "correct": 0,
        "hit_rate_pct": 0.0,
        "status": "ok",
    }


def test_insufficient_samples_not_zero(store):
    windows = {
        "2025-01-10": {
            "experts": {
                "lynch": _detail("看多", True),
                "risk_manager": _detail("看多", True),
            }
        },
        "2025-01-20": {
            "experts": {
                "lynch": _detail("看多", False),
                "risk_manager": _detail("看多", True),
            }
        },
        "2025-01-30": {"experts": {"risk_manager": _detail("中性", True)}},
    }
    _write(store, [_prediction("2025-01-01", windows)])

    result = cal.get_expert_profile(min_samples=3)

    lynch = result["experts"]["lynch"]
    assert lynch["overall"] == {
        "events": 2,
        "correct": 1,
        "hit_rate_pct": None,
        "status": "insufficient",
    }
    assert lynch["by_horizon"]["short"]["hit_rate_pct"] is None
    assert lynch["by_horizon"]["short"]["status"] == "insufficient"
    assert lynch["by_direction"]["看多"]["hit_rate_pct"] is None

    risk = result["experts"]["risk_manager"]
    assert risk["overall"] == {
        "events": 3,
        "correct": 3,
        "hit_rate_pct": 100.0,
        "status": "ok",
    }


def test_direction_groups_use_expert_direction(store):
    cases = {
        "看多": True,
        "看空": True,
        "中性": False,
        "谨慎看多": True,
        "强烈看空": False,
    }
    windows = {
        f"2025-01-{day:02d}": {"experts": {"momentum_trader": _detail(direction, correct)}}
        for day, (direction, correct) in enumerate(cases.items(), start=2)
    }
    _write(store, [_prediction("2025-01-01", windows)])

    profile = cal.get_expert_profile(min_samples=1)["experts"]["momentum_trader"]

    assert profile["overall"] == {"events": 5, "correct": 3, "hit_rate_pct": 60.0, "status": "ok"}
    assert set(profile["by_direction"]) == set(cases)
    for direction, correct in cases.items():
        bucket = profile["by_direction"][direction]
        assert bucket["events"] == 1
        assert bucket["hit_rate_pct"] == (100.0 if correct else 0.0)


def test_invalid_correct_is_not_counted(store):
    windows = {
        "2025-01-10": {
            "experts": {
                "lynch": _detail("看多", True),
                "soros": _detail("看空", False),
                "topic_leader": _detail("看多", 1),
                "emotion_tech": _detail("中性", "true"),
                "risk_manager": _detail("看空", None),
                "value_institution": {"score": 50, "direction": "看多"},
                "broken_entry": "not-a-dict",
            }
        }
    }
    _write(store, [_prediction("2025-01-01", windows)])

    result = cal.get_expert_profile(min_samples=1)

    assert set(result["experts"]) == {"lynch", "soros"}
    assert result["experts"]["lynch"]["overall"]["events"] == 1
    assert result["experts"]["soros"]["overall"]["events"] == 1


def test_legacy_records_without_window_results(store):
    legacy_verified = _prediction("2024-11-01", {}, stock="sh600002")
    legacy_verified.pop("window_results")
    legacy_pending = _prediction("2024-12-01", {}, stock="sh600003", verified=False)
    legacy_pending.pop("window_results")
    empty_windows = _prediction("2024-12-15", {}, stock="sh600004", verified=False)
    real = _prediction(
        "2025-01-01",
        {"2025-01-15": {"experts": {"lynch": _detail("看多", True)}}},
    )
    _write(store, [legacy_verified, legacy_pending, empty_windows, real])

    result = cal.get_expert_profile(min_samples=1)

    assert set(result["experts"]) == {"lynch"}
    assert "2 条旧记录缺少 window_results 明细，未计入" in result["note"]


def test_empty_store_returns_no_experts(store):
    result = cal.get_expert_profile()

    assert result["synthetic"] is False
    assert result["min_samples"] == cal.MIN_CALIBRATION_SAMPLES
    assert result["experts"] == {}
    assert result["note"] == ""


def test_synthetic_source_marked_in_note(store):
    _write(
        store,
        [_prediction("2025-01-01", {"2025-01-15": {"experts": {"lynch": _detail("看多", True)}}})],
        source="backtest_2026-06-16",
    )

    result = cal.get_expert_profile(min_samples=1)

    assert result["synthetic"] is True
    assert "回测初始化" in result["note"] and "不是真实预测结算" in result["note"]
    # synthetic 只影响口径提示，真实 window_results 明细仍然照常聚合。
    assert result["experts"]["lynch"]["overall"]["hit_rate_pct"] == 100.0


def test_read_only_does_not_modify_file(store):
    _write(
        store,
        [
            _prediction(
                "2025-01-01",
                {"2025-01-15": {"experts": {"lynch": _detail("看多", True)}}},
            )
        ],
    )
    os.utime(store, (1_700_000_000, 1_700_000_000))
    before_bytes = store.read_bytes()
    before_mtime = store.stat().st_mtime_ns

    cal.get_expert_profile(min_samples=1)

    assert store.read_bytes() == before_bytes
    assert store.stat().st_mtime_ns == before_mtime


def test_read_only_does_not_create_missing_file(store):
    assert not store.exists()

    result = cal.get_expert_profile()

    assert result["experts"] == {}
    assert not store.exists()
