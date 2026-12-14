"""仅用临时校准库和合成行情测试预测复盘。"""

import json
from datetime import datetime

import pytest

from experts import calibration as cal

STOCK = "sh600001"
START = "2025-01-01"
SHORT = "2025-01-15"
MID = "2025-04-01"
LONG = "2025-06-30"
SCORES = {"topic_leader": 65, "emotion_tech": 35, "risk_manager": 50, "lynch": 75}


class Clock(datetime):
    today_str = LONG

    @classmethod
    def now(cls):
        return datetime.fromisoformat(cls.today_str)


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = tmp_path / "expert_calibration.json"
    monkeypatch.setattr(cal, "_CALIBRATION_FILE", path)
    monkeypatch.setattr(cal, "_get_calibration_threshold", lambda: 5.0)
    monkeypatch.setattr(cal, "datetime", Clock)
    monkeypatch.setattr(Clock, "today_str", LONG)
    return path


def test_late_verification_needs_both_trading_day_closes(monkeypatch):
    import data

    requested = []
    bars = [{"day": "2025-01-06", "close": 100}, {"day": "2025-01-09", "close": 110}]

    def get_kline(code, scale, datalen):
        requested.append(datalen)
        return bars

    monkeypatch.setattr(data, "get_kline", get_kline)
    # 请求从周末到周末，必须覆盖周一至周五，周四收盘不能替代周五。
    with pytest.raises(ValueError, match="覆盖不足"):
        cal.get_kline_return(STOCK, "2025-01-04", "2025-01-12")
    assert requested[0] > 120
    bars.append({"day": "2025-01-10", "close": 95})
    assert cal.get_kline_return(STOCK, "2025-01-04", "2025-01-12") == pytest.approx(-5.0)
    bars[-1]["close"] = 0
    with pytest.raises(ValueError, match="无有效价格"):
        cal.get_kline_return(STOCK, "2025-01-04", "2025-01-12")


def test_history_across_three_settlements(store):
    pred_id = cal.record_prediction(STOCK, SCORES, "谨慎看多", 64.5, timestamp=START)
    calls = []

    def price(stock, start, end):
        assert (stock, start) == (STOCK, START)
        calls.append(end)
        return {SHORT: 8.5, MID: 0.0, LONG: -9.0}[end]

    Clock.today_str = SHORT
    before = cal.get_prediction_history(STOCK)[0]
    assert before["id"] == pred_id
    assert before["expert_scores"] == SCORES
    assert before["composite_score"] == 64.5
    assert before["direction"] == "谨慎看多"
    assert before["pending_experts"] == sorted(SCORES)
    assert before["due_experts"] == ["emotion_tech", "topic_leader"]
    assert before["window_results"] == {}
    result = cal.verify_predictions(get_price_fn=price)
    assert result["verified"] == 0 and result["updated_experts"] == 2
    item = cal.get_prediction_history(STOCK)[0]
    assert not item["verified"]
    assert item["actual_return"] is item["actual_direction"] is item["correct"] is None
    assert item["settled_experts"] == before["due_experts"]
    assert item["pending_experts"] == ["lynch", "risk_manager"]
    assert item["due_experts"] == []
    assert item["window_results"] == {
        SHORT: {
            "actual_return": 8.5,
            "actual_direction": "上涨",
            "correct": True,
            "experts": {
                "topic_leader": {"score": 65, "direction": "看多", "correct": True},
                "emotion_tech": {"score": 35, "direction": "看空", "correct": False},
            },
        }
    }
    assert json.loads(store.read_text())["predictions"][0]["window_results"] == item["window_results"]

    # 已结算后重录不能换掉原判断或删除已入账的专家。
    cal.record_prediction(STOCK, {"lynch": 20}, "看空", 20, timestamp=START)
    assert cal.get_prediction_history(STOCK) == [item]
    Clock.today_str = MID
    cal.verify_predictions(get_price_fn=price)
    Clock.today_str = LONG
    assert cal.verify_predictions(get_price_fn=price)["verified"] == 1
    assert cal.verify_predictions(get_price_fn=price)["details"] == []
    assert calls == [SHORT, MID, LONG]
    final = cal.get_prediction_history(STOCK)[0]
    assert final["verified"] and final["pending_experts"] == []
    assert final["actual_window_end"] == LONG
    assert final["actual_direction"] == "下跌"
    assert final["actual_return"] == -9.0
    assert final["correct"] is False
    results = final["window_results"]
    assert list(results) == [SHORT, MID, LONG]
    assert results[SHORT] == item["window_results"][SHORT]
    assert results[MID]["actual_return"] == 0.0
    assert results[MID]["actual_direction"] == "横盘"
    assert results[MID]["experts"]["risk_manager"]["correct"] is True
    assert results[LONG]["experts"]["lynch"]["correct"] is False
    stats = cal.get_calibration()
    assert all(stats[name]["events"] == 1 for name in SCORES)
    assert len(stats["emotion_tech"]["lessons"]) == 1
    assert len(stats["lynch"]["lessons"]) == 1


def test_mark_only_then_partial_failure_and_retry():
    cal.record_prediction(STOCK, SCORES, "看多", timestamp=START)
    result = cal.verify_predictions(mark_only=True, get_price_fn=lambda *_: pytest.fail("仅标记不取价"))
    assert result["details"][0]["settled_experts"] == []
    assert result["updated_experts"] == 0
    assert not cal.verify_predictions(mark_only=True)["details"]
    item = cal.get_prediction_history(STOCK)[0]
    assert item["marked_experts"] == sorted(SCORES)
    assert item["window_results"] == {}

    def price(stock, start, end):
        if end == SHORT:
            raise ValueError("缺少行情")
        return 5.0 if end == MID else -8.0

    detail = cal.verify_predictions(get_price_fn=price)["details"][0]
    assert detail["settled_experts"] == ["lynch", "risk_manager"]
    assert detail["actual_return"] == 5.0
    item = cal.get_prediction_history(STOCK)[0]
    assert item["marked_experts"] == item["due_experts"] == ["emotion_tech", "topic_leader"]
    assert list(item["window_results"]) == [MID, LONG]
    assert item["window_results"][MID]["actual_direction"] == "横盘"
    calls = []

    def retry(stock, start, end):
        calls.append(end)
        return 6.0

    assert cal.verify_predictions(get_price_fn=retry)["verified"] == 1
    assert calls == [SHORT]
    item = cal.get_prediction_history(STOCK)[0]
    assert item["marked_experts"] == []
    assert list(item["window_results"]) == [SHORT, MID, LONG]
    assert item["actual_window_end"] == SHORT
    assert item["actual_return"] == 6.0
    assert cal.get_calibration()["lynch"]["events"] == 1


@pytest.mark.parametrize("value", [None, float("nan"), float("inf"), False])
def test_missing_or_invalid_price_never_creates_settlement(value):
    cal.record_prediction(STOCK, {"lynch": 50}, "中性", timestamp=START)
    assert cal.verify_predictions(get_price_fn=lambda *_: value)["skipped"] == 1
    item = cal.get_prediction_history(STOCK)[0]
    assert item["window_results"] == {}
    assert item["due_experts"] == ["lynch"]
    assert cal.get_calibration()["lynch"]["events"] == 0


def test_legacy_history_keeps_gaps_and_never_writes(store):
    old = {
        "stock": STOCK,
        "date": START,
        "verified": True,
        "verify_after": SHORT,
        "direction": "看空",
        "expert_scores": {"lynch": 35},
        "actual_return": -7.5,
        "actual_direction": "下跌",
    }
    store.write_text(json.dumps({"predictions": [old]}))
    original = store.read_bytes()
    row = cal.get_prediction_history(STOCK)[0]
    assert row["actual_return"] == -7.5 and row["correct"] is True
    assert row["window_results"] == row["expert_horizons"] == {}
    assert row["composite_score"] is row["actual_window_end"] is None
    assert row["pending_experts"] == row["settled_experts"] == []
    assert store.read_bytes() == original
    assert list(store.parent.iterdir()) == [store]


def test_legacy_single_window_only_settles_unprocessed_experts(store):
    old = {
        "id": "legacy",
        "stock": STOCK,
        "date": START,
        "verify_after": MID,
        "settled_experts": ["lynch"],
        "expert_scores": {"lynch": 75, "topic_leader": 65},
    }
    store.write_text(json.dumps({"predictions": [old]}))
    assert cal.get_prediction_history(STOCK)[0]["due_experts"] == ["topic_leader"]
    cal.verify_predictions(get_price_fn=lambda *_: 9.0)
    row = cal.get_prediction_history(STOCK)[0]
    assert row["verified"]
    assert row["correct"] is None
    assert list(row["window_results"][MID]["experts"]) == ["topic_leader"]
    assert cal.get_calibration()["lynch"]["events"] == 0


def test_partial_legacy_record_keeps_missing_short_result_after_long_settlement(store):
    old = {
        "id": "old-format",
        "stock": STOCK,
        "date": START,
        "direction": "看多",
        "verify_after": SHORT,
        "settled_experts": ["topic_leader"],
        "expert_scores": {"lynch": 75, "topic_leader": 65},
        "expert_horizons": {"topic_leader": SHORT, "lynch": LONG},
    }
    store.write_text(json.dumps({"predictions": [old]}))
    assert cal.record_prediction(STOCK, SCORES, "看空", timestamp=START) == old["id"]
    assert cal.verify_predictions(get_price_fn=lambda *_: -6.0)["updated_experts"] == 1
    (row,) = cal.get_prediction_history(STOCK)
    assert row["verified"] and row["actual_window_end"] == LONG
    assert list(row["window_results"]) == [LONG]
    assert row["window_results"][LONG]["correct"] is False
    assert row["settled_experts"] == ["lynch", "topic_leader"]


def test_history_filters_before_limit_and_preserves_latest_unsettled_prediction():
    for stock, date in [(STOCK, MID), (STOCK, LONG), ("sz000001", "2025-07-01"), (STOCK, START)]:
        cal.record_prediction(stock, SCORES, "看多", timestamp=date)
    cal.record_prediction(STOCK, {"lynch": 20}, "看空", 25, timestamp=LONG)
    rows = cal.get_prediction_history(" SH600001 ")
    assert [row["date"] for row in rows] == [LONG, MID, START]
    assert rows[0]["direction"] == "看空" and rows[0]["composite_score"] == 25
    assert cal.get_prediction_history(STOCK, limit=2) == rows[:2]
    assert cal.get_prediction_history("sh000001") == []
    for limit in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="limit"):
            cal.get_prediction_history(STOCK, limit=limit)


def test_history_does_not_create_files_for_missing_or_corrupt_store(store):
    assert cal.get_prediction_history(STOCK) == []
    assert not list(store.parent.iterdir())
    store.write_text("{broken")
    with pytest.raises(ValueError, match="校准文件损坏"):
        cal.get_prediction_history(STOCK)
    assert store.read_text() == "{broken"
    assert list(store.parent.iterdir()) == [store]
