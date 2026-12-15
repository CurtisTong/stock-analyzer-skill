"""用固定本地日期和临时日志验证复核及历史回放。"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest

from experts import calibration, decision_journal as journal


class Clock(datetime):
    day_number = 1

    @classmethod
    def now(cls, tz=None):
        return cls(2026, 6, cls.day_number, 12).astimezone(tz)


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = tmp_path / "data" / "expert_calibration.json"
    monkeypatch.setattr(calibration, "_CALIBRATION_FILE", path)
    monkeypatch.setattr(journal, "datetime", Clock)
    monkeypatch.setattr(Clock, "day_number", 1)
    return path.with_name("decision_journal.jsonl")


def decision(code="sh600519"):
    return journal.record_decision(code, "订单增长", "订单同比下降", "2026-06-02")


def review(row, **changes):
    args = dict(
        stock_code="600519",
        decision_id=row["id"],
        evidence="6 月公告，订单同比增长 5%",
        verdict="active",
        next_review_date="2026-06-05",
    )
    return journal.record_review(**(args | changes))


def test_append_only_replay_and_filtering(store):
    row = decision()
    other = decision("sz000001")
    original = store.read_bytes()
    assert not journal.list_hypotheses(as_of="2026-05-31")
    assert not journal.list_hypotheses(status="due", as_of="2026-06-01")
    assert not journal.list_hypotheses(status="invalidated", as_of="2026-06-02")
    assert [r["id"] for r in journal.list_hypotheses(status="due", as_of="2026-06-02")] == [other["id"], row["id"]]
    Clock.day_number = 3
    first = review(row, reviewed_on="2026-06-02")
    assert store.read_bytes().startswith(original)
    (before,) = journal.list_hypotheses("600519", status="pending", as_of="2026-06-02")
    assert before["due"] and not before["reviews"]
    assert not journal.list_decisions("600519", as_of="2026-06-03", due_only=True)
    (active,) = journal.list_hypotheses("SH600519", status="active", as_of="2026-06-05")
    assert active == row | {"reviews": [first], "status": "active", "due": True, "next_review_date": "2026-06-05"}
    Clock.day_number = 5
    second = review(row, verdict="pending", evidence="6 月月报未披露签约金额", next_review_date="2026-06-10")
    Clock.day_number = 6
    last = review(row, verdict="invalidated", evidence="6 月更正公告，订单同比下降 2%", next_review_date=None)
    saved = store.read_bytes()
    assert [json.loads(line) for line in saved.splitlines()] == [row, other, first, second, last]
    (closed,) = journal.list_hypotheses(status="invalidated", as_of="2026-06-30")
    assert closed["reviews"] == [first, second, last]
    assert closed["review_date"] == row["review_date"] and closed["next_review_date"] is None
    assert not closed["due"] and not journal.list_decisions("600519", due_only=True, as_of="2026-06-30")
    assert journal.list_hypotheses("600519", as_of="2026-06-05")[0]["status"] == "pending"
    Clock.day_number = 7
    with pytest.raises(ValueError, match="已证伪"):
        review(row, next_review_date="2026-06-15")
    assert store.read_bytes() == saved
    assert list(store.parent.iterdir()) == [store]


@pytest.mark.parametrize(
    "changes",
    [
        {"stock_code": "sz600519"},
        {"decision_id": "missing"},
        {"decision_id": " "},
        {"verdict": "due"},
        {"evidence": " \n"},
        {"reviewed_on": "2026-05-31"},
        {"reviewed_on": "2026-06-02"},
        {"reviewed_on": "20260601"},
        {"next_review_date": "2026-06-31"},
        {"next_review_date": "2026-06-01"},
        {"next_review_date": None},
        {"verdict": "pending", "next_review_date": None},
        {"verdict": "invalidated"},
    ],
)
def test_invalid_reviews_never_append(store, changes):
    row = decision()
    saved = store.read_bytes()
    with pytest.raises(ValueError):
        review(row, **changes)
    assert store.read_bytes() == saved


def test_missing_journal_and_invalid_filters_do_not_create_files(store):
    assert journal.list_hypotheses() == []
    with pytest.raises(ValueError, match="未找到"):
        review({"id": "missing"})
    with pytest.raises(ValueError):
        journal.list_hypotheses(status="bad")
    with pytest.raises(ValueError):
        journal.list_hypotheses(as_of="2026-02-29")
    assert not store.parent.exists()


def test_concurrent_reviews_claim_same_day_only_once(store):
    row = decision()
    Clock.day_number = 3

    def submit(i):
        try:
            return review(row, evidence=f"第 {i} 条公告")
        except ValueError as exc:
            assert "重复复核" in str(exc)

    with ThreadPoolExecutor(max_workers=8) as workers:
        events = [event for event in workers.map(submit, range(24)) if event]
    assert len(events) == 1
    assert [json.loads(line) for line in store.read_bytes().splitlines()] == [row, *events]
    with pytest.raises(ValueError, match="上次复核日"):
        review(row, reviewed_on="2026-06-02")


@pytest.mark.parametrize("damage", ["duplicate_id", "orphan", "stock", "same_day", "type", "partial"])
def test_replay_blocks_corrupt_chain_for_all_operations(store, damage):
    row = decision()
    first = review(row)
    bad = first | {"id": "copy"}
    if damage == "duplicate_id":
        bad = row
    elif damage == "orphan":
        bad["decision_id"] = "missing"
    elif damage == "stock":
        bad["stock"] = "sz000001"
    elif damage == "type":
        bad = row | {"id": "copy", "type": "unknown"}
    damaged = store.read_bytes() + (b"{" if damage == "partial" else json.dumps(bad).encode() + b"\n")
    store.write_bytes(damaged)
    for action in (journal.list_hypotheses, decision, lambda: review(row)):
        with pytest.raises(ValueError, match="第 3 行损坏"):
            action()
    assert store.read_bytes() == damaged
