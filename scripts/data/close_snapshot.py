"""收盘快照消费者契约：加载 / 新鲜度 / 结构校验（只读）。"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_PATH = Path(__file__).resolve().parent / "close_snapshot.json"
SNAPSHOT_PATH_ENV = "STOCK_CLOSE_SNAPSHOT_PATH"
REQUIRED_TOP = ("slot", "slot_at", "captured_at", "source", "payload")
REQUIRED_PAYLOAD = ("as_of", "regime", "regime_label_zh", "regime_confidence", "data_quality")
DEFAULT_MAX_AGE_HOURS = 24.0
_MARKET_TZ = timezone(timedelta(hours=8))


def snapshot_path(path: Path | str | None = None) -> Path:
    if path:
        return Path(path)
    env = os.environ.get(SNAPSHOT_PATH_ENV, "").strip()
    return Path(env) if env else DEFAULT_PATH


def _parse_ts(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_MARKET_TZ)
    return dt


def _as_market_dt(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(_MARKET_TZ)
    if value.tzinfo is None:
        return value.replace(tzinfo=_MARKET_TZ)
    return value


def load_close_snapshot(
    path: Path | str | None = None,
    *,
    now: datetime | None = None,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    expected_date: date | str | None = None,
) -> dict[str, Any]:
    """读取 close_snapshot.json 并校验结构与新鲜度；任何问题返回 ok=False + reason，不抛异常。"""
    target = snapshot_path(path)
    base: dict[str, Any] = {
        "ok": False,
        "path": str(target),
        "reason": "",
        "stale": False,
        "age_hours": None,
        "target_date": "",
        "captured_at": "",
        "payload": None,
        "data_quality": None,
    }
    if not target.exists():
        base["reason"] = "missing"
        return base
    try:
        record = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        base["reason"] = f"invalid_json:{exc}"
        return base
    if not isinstance(record, dict):
        base["reason"] = "invalid_root"
        return base
    missing_top = [key for key in REQUIRED_TOP if key not in record]
    if missing_top:
        base["reason"] = f"missing_fields:{','.join(missing_top)}"
        return base
    if record.get("slot") != "close_snapshot" or record.get("slot_at") != "15:05":
        base["reason"] = "slot_mismatch"
        return base
    payload = record.get("payload")
    if not isinstance(payload, dict):
        base["reason"] = "invalid_payload"
        return base
    missing_payload = [key for key in REQUIRED_PAYLOAD if key not in payload]
    if missing_payload:
        base["reason"] = f"missing_payload_fields:{','.join(missing_payload)}"
        return base
    try:
        captured = _parse_ts(str(record["captured_at"]))
    except (TypeError, ValueError):
        base["reason"] = "invalid_captured_at"
        return base
    now_dt = _as_market_dt(now)
    age_hours = (now_dt - captured).total_seconds() / 3600
    target_date = str(record.get("target_date") or captured.date().isoformat())
    base.update(
        {
            "age_hours": round(age_hours, 3),
            "target_date": target_date,
            "captured_at": str(record["captured_at"]),
            "payload": payload,
            "data_quality": payload.get("data_quality"),
        }
    )
    if age_hours > max_age_hours:
        base["stale"] = True
        base["reason"] = f"stale:{age_hours:.2f}h>{max_age_hours}h"
        return base
    if expected_date is not None:
        exp = expected_date.isoformat() if isinstance(expected_date, date) else str(expected_date)
        if target_date != exp:
            base["stale"] = True
            base["reason"] = f"date_mismatch:{target_date}!={exp}"
            return base
    base["ok"] = True
    return base
