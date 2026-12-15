"""单股决策日志。只追加 JSONL，正式预测仅用于核对归属。"""

import json
import os
import stat
from contextlib import contextmanager
from datetime import date, datetime
from uuid import uuid4

from experts import calibration

REVIEW_VERDICTS = {"active": "仍有效", "invalidated": "已证伪", "pending": "待核"}


def _required(value: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}不能为空")
    return value.strip()


def _day(value: str) -> str:
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("日期必须为有效的 YYYY-MM-DD")


def _check_prediction(pred_id: str, stock: str) -> None:
    matches = [p for p in calibration.read_prediction_snapshot() if p.get("id") == pred_id]
    if not matches:
        raise ValueError("本地未找到该 pred_id 对应的正式预测")
    if len(matches) != 1:
        raise ValueError("本地预测 ID 重复，无法核对归属")
    if calibration.normalize_history_stock(matches[0].get("stock", "")) != stock:
        raise ValueError("pred_id 对应的预测不属于该股票")


@contextmanager
def _journal(*, append: bool, create: bool = False):
    try:
        import fcntl
    except ImportError as exc:
        raise OSError("当前平台不支持决策日志所需的文件锁") from exc

    path = calibration._CALIBRATION_FILE.with_name("decision_journal.jsonl")
    flags = os.O_RDWR | os.O_APPEND if append else os.O_RDONLY
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        flags |= os.O_CREAT
    fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b" if append else "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("决策日志必须是独立的普通文件")
        fcntl.flock(fd, fcntl.LOCK_EX if append else fcntl.LOCK_SH)
        yield stream


def _append(stream, row: dict) -> None:
    data = (json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    os.fchmod(stream.fileno(), 0o600)
    stream.write(data)
    stream.flush()
    os.fsync(stream.fileno())


def _attach_review(decisions: dict, event: dict) -> None:
    """写入与回放共用校验，复核只能关联已经存在的同股决策。"""
    decision = decisions.get(_required(event["decision_id"], "决策 ID"))
    if decision is None:
        raise ValueError("未找到对应的决策 ID")
    if decision["stock"] != event["stock"]:
        raise ValueError("决策 ID 不属于该股票")
    reviews = decision["reviews"]
    if reviews and reviews[-1]["verdict"] == "invalidated":
        raise ValueError("该假设已证伪，不能再次复核")
    _required(event["evidence"], "复核证据")
    if not isinstance(event["verdict"], str) or event["verdict"] not in REVIEW_VERDICTS:
        raise ValueError("复核结论必须为 active、invalidated 或 pending")
    day = _day(event["reviewed_on"])
    if not decision["created_at"][:10] <= day <= event["created_at"][:10]:
        raise ValueError("复核日期不能早于决策建立日或晚于记录日")
    if reviews and day <= reviews[-1]["reviewed_on"]:
        raise ValueError("不能重复复核，日期须晚于上次复核日")
    next_date = event["next_review_date"]
    if event["verdict"] == "invalidated":
        if next_date is not None:
            raise ValueError("已证伪的假设不能设置下次复核日")
    elif next_date is None or _day(next_date) <= day:
        raise ValueError("仍有效或待核的假设须设置晚于本次复核日的下次复核日")
    reviews.append(event)


def _read_decisions(stream) -> dict[str, dict]:
    decisions = {}
    ids = set()
    for number, line in enumerate(stream, 1):
        try:
            if not line.endswith(b"\n"):
                raise ValueError
            row = json.loads(line.decode("utf-8"))
            key = _required(row["id"], "记录 ID")
            if key in ids:
                raise ValueError("记录 ID 重复")
            ids.add(key)
            datetime.fromisoformat(row["created_at"])
            row["stock"] = calibration.normalize_history_stock(row["stock"])
            if row.get("type") == "review":
                _attach_review(decisions, row)
                continue
            if row.get("type", "decision") != "decision":
                raise ValueError("未知记录类型")
            _required(row["reason"], "理由")
            _required(row["invalidation"], "失效条件")
            _day(row["review_date"])
            if row.setdefault("pred_id", None) is not None:
                _required(row["pred_id"], "预测 ID")
            decisions[key] = row | {"reviews": []}
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"决策日志第 {number} 行损坏，请核对后重试") from exc
    return decisions


def record_decision(
    stock_code: str, reason: str, invalidation: str, review_date: str, pred_id: str | None = None
) -> dict:
    """追加一条决策，允许同一预测多次记录。复核日期用 YYYY-MM-DD。"""
    stock = calibration.normalize_history_stock(stock_code)
    reason = _required(reason, "理由")
    invalidation = _required(invalidation, "失效条件")
    review_date = _day(review_date)
    if pred_id is not None:
        pred_id = _required(pred_id, "预测 ID")
        _check_prediction(pred_id, stock)

    with _journal(append=True, create=True) as stream:
        _read_decisions(stream)
        row = {
            "id": uuid4().hex,
            "created_at": datetime.now().astimezone().isoformat(),
            "stock": stock,
            "reason": reason,
            "invalidation": invalidation,
            "review_date": review_date,
            "pred_id": pred_id,
        }
        _append(stream, row)
    return row


def record_review(
    stock_code: str,
    decision_id: str,
    verdict: str,
    evidence: str,
    *,
    reviewed_on: str | None = None,
    next_review_date: str | None = None,
) -> dict:
    """同一决策每天最多复核一次。持独占锁回放、校验并追加，不修改原判断。"""
    stock = calibration.normalize_history_stock(stock_code)
    decision_id = _required(decision_id, "决策 ID")
    evidence = _required(evidence, "复核证据")
    try:
        with _journal(append=True) as stream:
            decisions = _read_decisions(stream)
            now = datetime.now().astimezone()
            event = {
                "type": "review",
                "id": uuid4().hex,
                "created_at": now.isoformat(),
                "stock": stock,
                "decision_id": decision_id,
                "reviewed_on": now.date().isoformat() if reviewed_on is None else reviewed_on,
                "verdict": verdict,
                "evidence": evidence,
                "next_review_date": next_review_date,
            }
            _attach_review(decisions, event)
            _append(stream, event)
    except FileNotFoundError as exc:
        raise ValueError("未找到对应的决策 ID") from exc
    return event


def _snapshots(stock: str | None, day: str, *, legacy: bool = False) -> list[dict]:
    try:
        with _journal(append=False) as stream:
            decisions = _read_decisions(stream)
    except FileNotFoundError:
        return []
    results = []
    for row in decisions.values():
        if stock is not None and row["stock"] != stock:
            continue
        # 旧接口允许用任意日期试算到期。历史清单只使用截至当日实际已录入的证据。
        if not legacy and row["created_at"][:10] > day:
            continue
        reviews = [event for event in row.pop("reviews") if event["created_at"][:10] <= day]
        next_date = reviews[-1]["next_review_date"] if reviews else row["review_date"]
        row["due"] = next_date is not None and next_date <= day
        if reviews or not legacy:
            row["reviews"] = reviews
            row["status"] = reviews[-1]["verdict"] if reviews else "pending"
            row["next_review_date"] = next_date
        results.append(row)
    return results


def list_decisions(stock_code: str, *, as_of: str | None = None, due_only: bool = False) -> list[dict]:
    """按追加顺序只读查询单股决策，未复核条目沿用旧字段。"""
    stock = calibration.normalize_history_stock(stock_code)
    day = date.today().isoformat() if as_of is None else _day(as_of)
    rows = _snapshots(stock, day, legacy=True)
    return [row for row in rows if row["due"] or not due_only]


def list_hypotheses(
    stock_code: str | None = None, *, as_of: str | None = None, status: str | None = None
) -> list[dict]:
    """按决策从新到旧列出假设。到期是独立的日程条件，不改变证据结论。"""
    stock = calibration.normalize_history_stock(stock_code) if stock_code is not None else None
    day = date.today().isoformat() if as_of is None else _day(as_of)
    if status is not None and status not in (*REVIEW_VERDICTS, "due"):
        raise ValueError("未知的假设筛选条件")
    rows = _snapshots(stock, day)
    if status == "due":
        return [row for row in reversed(rows) if row["due"]]
    return [row for row in reversed(rows) if status is None or row["status"] == status]
