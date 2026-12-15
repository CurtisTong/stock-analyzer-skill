"""单股决策日志。只追加 JSONL，正式预测仅用于核对归属。"""

import json
import os
import stat
from contextlib import contextmanager
from datetime import date, datetime
from uuid import uuid4

from experts import calibration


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
def _journal(*, append: bool):
    try:
        import fcntl
    except ImportError as exc:
        raise OSError("当前平台不支持决策日志所需的文件锁") from exc

    path = calibration._CALIBRATION_FILE.with_name("decision_journal.jsonl")
    if append:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND if append else os.O_RDONLY
    fd = os.open(path, flags | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b" if append else "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise OSError("决策日志必须是独立的普通文件")
        fcntl.flock(fd, fcntl.LOCK_EX if append else fcntl.LOCK_SH)
        if append:
            os.fchmod(fd, 0o600)
        yield stream


def _records(stream):
    for number, line in enumerate(stream, 1):
        try:
            if not line.endswith(b"\n"):
                raise ValueError
            row = json.loads(line.decode("utf-8"))
            _required(row["id"], "记录 ID")
            datetime.fromisoformat(row["created_at"])
            calibration.normalize_history_stock(row["stock"])
            _required(row["reason"], "理由")
            _required(row["invalidation"], "失效条件")
            _day(row["review_date"])
            if row["pred_id"] is not None:
                _required(row["pred_id"], "预测 ID")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"决策日志第 {number} 行损坏，请核对后重试") from exc
        yield row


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

    with _journal(append=True) as stream:
        for _ in _records(stream):
            pass  # 持锁校验旧记录，避免在损坏的末行后继续写入。
        row = {
            "id": uuid4().hex,
            "created_at": datetime.now().astimezone().isoformat(),
            "stock": stock,
            "reason": reason,
            "invalidation": invalidation,
            "review_date": review_date,
            "pred_id": pred_id,
        }
        stream.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
        stream.flush()
        os.fsync(stream.fileno())
    return row


def list_decisions(stock_code: str, *, as_of: str | None = None, due_only: bool = False) -> list[dict]:
    """按追加顺序只读查询单股决策，复核日当天及以后标为到期。"""
    stock = calibration.normalize_history_stock(stock_code)
    today = date.today().isoformat() if as_of is None else _day(as_of)
    results = []
    try:
        with _journal(append=False) as stream:
            for row in _records(stream):
                if row["stock"] == stock:
                    row["due"] = row["review_date"] <= today
                    if row["due"] or not due_only:
                        results.append(row)
    except FileNotFoundError:
        return []
    return results
