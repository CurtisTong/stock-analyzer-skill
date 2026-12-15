"""复核命令仅访问临时决策日志，历史命令仍可关联模拟预测。"""

import importlib.util
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from experts import calibration, decision_journal


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 6, 1)


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.combine(FixedDate.today(), cls.min.time()).astimezone(tz)


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(calibration, "_CALIBRATION_FILE", tmp_path / "data" / "expert_calibration.json")
    monkeypatch.setattr(sys, "path", sys.path.copy())
    spec = importlib.util.spec_from_file_location(
        "hypotheses_cli", Path(__file__).parents[2] / "scripts/calibration.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "date", FixedDate)
    monkeypatch.setattr(decision_journal, "date", FixedDate)
    monkeypatch.setattr(decision_journal, "datetime", FixedTime)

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


def test_empty_filters_and_errors_are_read_only(cli):
    assert json.loads(cli("hypotheses", "--as-of", "2026-05-01", "-j")) == {
        "as_of": "2026-05-01",
        "count": 0,
        "items": [],
    }
    assert "正整数" in cli("hypotheses", "--limit", "0", error=True)
    assert "日期" in cli("hypotheses", "--as-of", "2026-04-31", error=True)
    assert "股票代码" in cli("hypotheses", "--stock", "bad", error=True)
    cli("review", "--stock", "600519", error=True)
    assert not calibration._CALIBRATION_FILE.parent.exists()


def test_review_history_and_due_only(cli):
    today = FixedDate.today()
    tomorrow = (today + timedelta(days=1)).isoformat()
    path = calibration._CALIBRATION_FILE
    path.parent.mkdir()
    path.write_text(json.dumps({"predictions": [{"id": "p1", "stock": "600519", "verified": True}]}))
    original = path.read_bytes()
    note = decision_journal.record_decision("600519", "毛利改善", "毛利率下降", today.isoformat(), "p1")
    other = decision_journal.record_decision("sz000001", "现金流改善", "转负", today.isoformat())
    history = ("history", "--stock", "600519")
    review = (
        "review",
        "--stock",
        "SH600519",
        "--decision-id",
        note["id"],
        "--verdict",
        "active",
        "--evidence",
        "季报毛利率上升",
    )
    assert "下次复核日" in cli(*review, error=True)
    assert note["id"] in cli(*history)
    event = json.loads(cli("-j", *review, "--next-review-date", tomorrow))
    assert event["decision_id"] == note["id"] and event["reviewed_on"] == today.isoformat()
    assert "重复复核" in cli(*review, "--next-review-date", tomorrow, error=True)
    assert json.loads(cli(*history, "--due-only", "-j")) == {"stock": "sh600519", "decisions": [], "predictions": []}
    (row,) = json.loads(cli(*history, "-j"))["decisions"]
    assert row["reviews"] == [event] and row["pred_id"] == "p1"
    assert json.loads(cli("hypotheses", "--status", "active", "--limit", "1", "-j"))["items"] == [row]
    assert json.loads(cli("hypotheses", "--status", "due", "--as-of", tomorrow, "--json"))["count"] == 2
    text = cli(
        "review",
        "--stock",
        "000001",
        "--decision-id",
        other["id"],
        "--verdict",
        "invalidated",
        "--evidence",
        "季报转负",
    )
    assert "已证伪" in text and "季报转负" in text
    store = path.with_name("decision_journal.jsonl")
    before = (store.stat().st_mtime_ns, store.read_bytes())
    assert json.loads(cli("--json", "hypotheses", "--status", "due"))["items"] == []
    assert "复核结束" in cli("hypotheses", "--status", "invalidated")
    for output in (cli(*history), cli("hypotheses", "--stock", "600519")):
        for field in (note["id"], "仍有效", "季报毛利率上升", "毛利率下降", tomorrow):
            assert field in output
    assert path.read_bytes() == original
    assert before == (store.stat().st_mtime_ns, store.read_bytes())


def test_legacy_without_pred_id_and_independent_of_calibration(cli):
    path = calibration._CALIBRATION_FILE
    path.parent.mkdir()
    path.write_text("{")
    old = dict(
        id="old",
        stock="600519",
        created_at="2025-01-01T10:00:00",
        reason="增长",
        invalidation="下降",
        review_date="2025-03-01",
    )
    store = path.with_name("decision_journal.jsonl")
    store.write_text(json.dumps(old) + "\n")
    (row,) = json.loads(cli("hypotheses", "--stock", "sh600519", "--as-of", "2025-03-01", "-j"))["items"]
    assert row["status"] == "pending" and row["pred_id"] is None and row["due"]
    event = json.loads(
        cli(
            "review",
            "--stock",
            "600519",
            "--decision-id",
            "old",
            "--verdict",
            "invalidated",
            "--evidence",
            "公告确认下降",
            "--reviewed-on",
            "2025-03-01",
            "--json",
        )
    )
    assert event["next_review_date"] is None and event["reviewed_on"] == "2025-03-01"
    assert path.read_text() == "{"
