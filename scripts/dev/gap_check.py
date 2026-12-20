#!/usr/bin/env python3
"""09:30 跳空检查 + breadth 槽位（runner 内容 owner）。

读取真实持仓（portfolio.json，拒绝示例持仓回退）、实时行情与可选条件单，
检查持仓跳空幅度、成本纪律线/止损参考线、自选目标价和条件单触发，并附市场宽度。
只写本地 JSON/Markdown 快照，不写持仓、不代下单。
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from webhook import push_content  # noqa: E402
from dev.position_slot import (  # noqa: E402
    EXIT_DATA_NOT_READY,
    POSITION_HEADER,
    DataNotReady,
    collect_snapshot,
    gap_alerts,
    position_table,
    reject_historical_target_date,
    render_markdown,
    write_outputs,
)

DEFAULT_JSON = _SCRIPTS_DIR / "data" / "gap_check.json"
DEFAULT_MD = _SCRIPTS_DIR / "data" / "gap_check.md"
logger = logging.getLogger(__name__)


def _default_breadth() -> dict[str, Any]:
    from market_breadth import get_market_breadth

    return get_market_breadth()


def capture(
    output_json: Path = DEFAULT_JSON,
    output_md: Path = DEFAULT_MD,
    *,
    manager_factory: Callable[[], Any] | None = None,
    quotes_fn: Callable[[list[str]], Any] | None = None,
    orders_path: Path | str | None = None,
    breadth_fn: Callable[[], dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    generated = now or datetime.now()
    reject_historical_target_date("gap_check", generated)
    snapshot = collect_snapshot(manager_factory=manager_factory, quotes_fn=quotes_fn, orders_path=orders_path)
    breadth: dict[str, Any] | None = None
    breadth_error = ""
    try:
        breadth = (breadth_fn or _default_breadth)()
    except Exception as exc:  # noqa: BLE001 - 宽度失败不阻断持仓检查
        logger.warning("gap_check 市场宽度获取失败: %s", exc)
        breadth_error = str(exc)
    alerts = gap_alerts(snapshot)
    record: dict[str, Any] = {
        "slot": "gap_check",
        "slot_at": "09:30",
        "target_date": generated.date().isoformat(),
        "generated_at": generated.isoformat(timespec="seconds"),
        "source": "portfolio.json + QuoteSnapshot + conditional_orders.json + market_breadth",
        **snapshot,
        "breadth": breadth,
        "breadth_error": breadth_error,
        "alerts": alerts,
    }
    markdown = render_markdown(
        record,
        title="09:30 跳空检查",
        columns=POSITION_HEADER,
        rows=position_table(snapshot["positions"]),
        alerts=alerts,
    )
    record["markdown"] = markdown
    write_outputs(record, output_json, output_md)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="09:30 跳空检查 + 市场宽度")
    parser.add_argument("--output-json", default=str(DEFAULT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_MD))
    args = parser.parse_args(argv)
    try:
        record = capture(Path(args.output_json), Path(args.output_md))
    except DataNotReady as exc:
        print(f"DATA-NOT-READY gap_check: {exc}", flush=True)
        return EXIT_DATA_NOT_READY
    except Exception as exc:  # noqa: BLE001 - CLI 顶层必须给非零退出与原因
        logger.exception("gap_check 失败: %s", exc)
        print(f"gap_check 失败: {exc}", file=sys.stderr)
        return 3
    print(
        f"gap_check ok date={record['target_date']} positions={len(record['positions'])} "
        f"alerts={len(record['alerts'])} orders={record['conditional_orders_status']}",
        flush=True,
    )
    push_content(record["markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
