"""独立决策日志只使用临时模拟数据。"""

import json
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime

import pytest

from experts import calibration
from experts.decision_journal import list_decisions, record_decision


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    path = tmp_path / "data" / "expert_calibration.json"
    monkeypatch.setattr(calibration, "_CALIBRATION_FILE", path)
    return path.with_name("decision_journal.jsonl")


def _record(**changes):
    fields = dict(stock_code="sh600519", reason="订单增长", invalidation="下季订单同比下降", review_date="2026-06-01")
    return record_decision(**(fields | changes))


def test_read_only_due_dates_and_stock_filter(store):
    assert list_decisions("600519") == []
    assert not store.parent.exists()
    first = _record(stock_code=" SH600519 ", reason="订单增长\n毛利改善")
    _record(stock_code="sz000001")
    second = _record(review_date="2026-06-02")
    assert first["stock"] == "sh600519"
    assert first["pred_id"] is None
    assert datetime.fromisoformat(first["created_at"]).tzinfo
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.parent.stat().st_mode) == 0o700
    assert list(store.parent.iterdir()) == [store]
    before = store.read_bytes()
    assert len(before.splitlines()) == 3
    due = first | {"due": True}
    assert list_decisions("600519", as_of="2026-06-01") == [due, second | {"due": False}]
    assert list_decisions("sh600519", as_of="2026-06-01", due_only=True) == [due]
    assert len(list_decisions("600519", as_of="2026-06-03", due_only=True)) == 2
    assert list_decisions("600519")[0]["due"] == (date.today() >= date(2026, 6, 1))
    assert store.read_bytes() == before


def test_same_prediction_append_only_and_check_actual_owner(store):
    path = calibration._CALIBRATION_FILE
    path.parent.mkdir()
    pred_id = "pred_20260501_sh600519"
    prediction = {"id": pred_id, "stock": "600519", "verified": True}
    original = json.dumps({"predictions": [prediction]}).encode()
    path.write_bytes(original)
    first = _record(pred_id=pred_id)
    before = store.read_bytes()
    second = _record(pred_id=pred_id, reason="补充复核依据")
    assert first["id"] != second["id"]
    assert first["pred_id"] == second["pred_id"] == pred_id
    assert store.read_bytes().startswith(before)
    assert [json.loads(line) for line in store.read_bytes().splitlines()] == [first, second]
    before = store.read_bytes()
    with pytest.raises(ValueError, match="不属于"):
        _record(stock_code="sz000001", pred_id=pred_id)
    with pytest.raises(ValueError, match="未找到"):
        _record(pred_id="pred_20260502_sh600519")
    assert store.read_bytes() == before
    assert path.read_bytes() == original


@pytest.mark.parametrize("raw", [b"{", b'{"predictions":{}}', b'{"predictions":[null]}', b"\xff"])
def test_missing_or_corrupt_calibration_never_creates_backup_or_journal(store, raw):
    path = calibration._CALIBRATION_FILE
    with pytest.raises(ValueError, match="未找到"):
        _record(pred_id="p1")
    assert not store.parent.exists()
    path.parent.mkdir()
    path.write_bytes(raw)
    with pytest.raises(ValueError, match="校准文件损坏"):
        _record(pred_id="p1")
    assert list(store.parent.iterdir()) == [path]
    assert path.read_bytes() == raw
    _record()
    assert len(list_decisions("600519")) == 1


@pytest.mark.parametrize(
    "changes",
    [
        {"stock_code": "bad"},
        {"reason": "  "},
        {"invalidation": "\n"},
        {"review_date": "2026-02-29"},
        {"review_date": "20260601"},
        {"pred_id": " "},
    ],
)
def test_invalid_arguments_do_not_create_files(store, changes):
    with pytest.raises(ValueError):
        _record(**changes)
    with pytest.raises(ValueError):
        list_decisions("600519", as_of="2026-02-30")
    assert not store.parent.exists()


@pytest.mark.parametrize("bad_line", [b"{", b"{}\n", b"\xff\n", b"null\n"])
def test_damaged_line_blocks_append_and_read_without_rewriting(store, bad_line):
    _record()
    damaged = store.read_bytes() + bad_line
    store.write_bytes(damaged)
    with pytest.raises(ValueError, match="第 2 行损坏"):
        list_decisions("600519")
    with pytest.raises(ValueError, match="第 2 行损坏"):
        _record()
    assert store.read_bytes() == damaged


def test_concurrent_writers_keep_all_records(store):
    reasons = [f"第 {i} 次复核" for i in range(24)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        written = list(pool.map(lambda reason: _record(reason=reason), reasons))
    rows = list_decisions("600519")
    assert len(rows) == len(reasons) == len({row["id"] for row in written})
    assert {row["reason"] for row in rows} == set(reasons)


def test_symlink_cannot_redirect_to_prediction_file(store):
    path = calibration._CALIBRATION_FILE
    path.parent.mkdir()
    path.write_bytes(b"")
    store.symlink_to(path)
    with pytest.raises(OSError):
        _record()
    assert path.read_bytes() == b""
