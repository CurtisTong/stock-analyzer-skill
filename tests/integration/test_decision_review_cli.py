"""单股研究复盘，从命令行到隔离校准库和追加日志。"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from experts import calibration as cal


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    path = tmp_path / "data" / "expert_calibration.json"
    monkeypatch.setattr(cal, "_CALIBRATION_FILE", path)
    spec = importlib.util.spec_from_file_location("review_cli", Path(__file__).parents[2] / "scripts/calibration.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def invoke(*args, error=False):
        monkeypatch.setattr(sys, "argv", ["calibration.py", *args])
        if error:
            with pytest.raises(SystemExit) as exc:
                module.main()
            assert exc.value.code == 2
            return capsys.readouterr().err
        module.main()
        return capsys.readouterr().out

    return invoke


HISTORY = ("history", "--stock", "SH600519")
NOTE = (
    "decision",
    "--stock",
    "600519",
    "--reason",
    "经营现金流改善",
    "--invalidation",
    "连续两期现金流转负",
    "--review-date",
)


def test_empty_and_corrupt_are_distinct_and_read_only(cli, tmp_path):
    assert json.loads(cli(*HISTORY, "-j")) == {"stock": "sh600519", "decisions": [], "predictions": []}
    assert "正整数" in cli(*HISTORY, "--limit", "0", error=True)
    assert "股票代码" in cli("history", "--stock", "bad", error=True)
    assert not (tmp_path / "data").exists()
    path = cal._CALIBRATION_FILE
    path.parent.mkdir()
    path.write_text("{")
    assert "损坏" in cli(*HISTORY, error=True)
    assert list(path.parent.iterdir()) == [path] and path.read_text() == "{"


def test_round_trip_multiple_horizons_and_notes(cli, monkeypatch):
    monkeypatch.setattr(cal, "_get_calibration_threshold", lambda: 5.0)
    pred = cal.record_prediction("600519", {"topic_leader": 80, "lynch": 30}, "看多", 65, timestamp="2025-01-01")
    cal.record_prediction("sz000001", {"lynch": 80}, "看多", timestamp="2025-02-01")
    before = cal._CALIBRATION_FILE.read_bytes()
    first = json.loads(cli("-j", *NOTE, "2025-02-01", "--pred-id", pred))
    second = json.loads(cli(*NOTE, "2099-01-01", "-j"))
    assert first["id"] != second["id"] and second["pred_id"] is None
    assert cal._CALIBRATION_FILE.read_bytes() == before
    cal.verify_predictions(get_price_fn=lambda code, start, end: 8.0 if end == "2025-01-15" else -10.0)
    folder = cal._CALIBRATION_FILE.parent
    original = {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()}
    payload = json.loads(cli(*HISTORY, "--due-only", "--json"))
    assert [r["id"] for r in payload["decisions"]] == [first["id"]]
    (prediction,) = payload["predictions"]
    assert prediction["id"] == pred and prediction["verified"]
    assert list(prediction["window_results"]) == ["2025-01-15", "2025-06-30"]
    assert prediction["window_results"]["2025-06-30"]["experts"]["lynch"]["correct"]
    text = cli(*HISTORY)
    for expected in ("+8.00%", "-10.00%", "已到复核日", "尚未到期", "总体未命中", "连续两期现金流转负", pred):
        assert expected in text
    assert json.loads(cli("--json", *HISTORY, "--limit", "1"))["decisions"][0]["id"] == second["id"]
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes()) for p in folder.iterdir()} == original


def test_failed_link_and_missing_inputs_do_not_write(cli):
    pred = cal.record_prediction("sz000001", {"lynch": 70}, "看多", timestamp="2025-03-01")
    assert "不属于" in cli(*NOTE, "2026-01-05", "--pred-id", pred, error=True)
    assert "日期" in cli(*NOTE, "2026-02-30", error=True)
    cli("decision", "--stock", "600519", error=True)
    assert not cal._CALIBRATION_FILE.with_name("decision_journal.jsonl").exists()


def test_legacy_unknown_window_and_zero_are_not_confused(cli):
    path = cal._CALIBRATION_FILE
    path.parent.mkdir()
    old = {"stock": "sh600519", "date": "2025-01-01", "actual_return": 0, "verified": True}
    path.write_text(json.dumps({"predictions": [old]}))
    text = cli(*HISTORY)
    assert "+0.00%" in text and "分窗口结果未记录" in text and "评分未记录" in text
