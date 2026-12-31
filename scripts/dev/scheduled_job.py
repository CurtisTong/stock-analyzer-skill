#!/usr/bin/env python3
"""向后兼容别名 shim：主实现已迁至 ``scripts/scheduler/scheduled_job.py``（C1）。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_SCRIPTS_DIR = str(_Path(__file__).resolve().parent.parent)
if _SCRIPTS_DIR not in _sys.path:
    _sys.path.insert(0, _SCRIPTS_DIR)

from scheduler import scheduled_job as _impl  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(_impl.main())

_sys.modules[__name__] = _impl
