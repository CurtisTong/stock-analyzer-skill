#!/usr/bin/env python3
"""向后兼容别名 shim：主实现已迁至 ``scripts/scheduler/position_slot.py``（C1）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_SCRIPTS_DIR = str(_Path(__file__).resolve().parent.parent)
if _SCRIPTS_DIR not in _sys.path:
    _sys.path.insert(0, _SCRIPTS_DIR)

from scheduler import position_slot as _impl  # noqa: E402
from scheduler.position_slot import (  # noqa: E402, F401
    DEFAULT_ORDERS,
    EXIT_DATA_NOT_READY,
    POSITION_HEADER,
    DataNotReady,
    collect_snapshot,
    gap_alerts,
    position_table,
    reject_historical_target_date,
    render_markdown,
    stop_rows,
    tail_alerts,
    write_outputs,
)

__all__ = [
    "DEFAULT_ORDERS",
    "EXIT_DATA_NOT_READY",
    "POSITION_HEADER",
    "DataNotReady",
    "collect_snapshot",
    "gap_alerts",
    "position_table",
    "reject_historical_target_date",
    "render_markdown",
    "stop_rows",
    "tail_alerts",
    "write_outputs",
]

_sys.modules[__name__] = _impl
