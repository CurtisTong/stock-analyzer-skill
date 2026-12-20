#!/usr/bin/env python3
"""15:10 止损复核槽位（runner 内容 owner）。

收盘后按真实持仓成本复核：成本纪律线（-5%）、止损参考线（-8%）、报价完整性
与条件单触发；输出只读复核结果，不写持仓、不代下单、不生成交易指令。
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
    position_table,
    reject_historical_target_date,
    render_markdown,
    stop_rows,
    write_outputs,
)

DEFAULT_JSON = _SCRIPTS_DIR / "data" / "stop_review.json"
DEFAULT_MD = _SCRIPTS_DIR / "data" / "stop_review.md"
logger = logging.getLogger(__name__)


def capture(
    output_json: Path = DEFAULT_JSON,
    output_md: Path = DEFAULT_MD,
    *,
    manager_factory: Callable[[], Any] | None = None,
    quotes_fn: Callable[[list[str]], Any] | None = None,
    orders_path: Path | str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    generated = now or datetime.now()
    reject_historical_target_date("stop_review", generated)
    snapshot = collect_snapshot(manager_factory=manager_factory, quotes_fn=quotes_fn, orders_path=orders_path)
    rows, alerts = stop_rows(snapshot)
    record: dict[str, Any] = {
        "slot": "stop_review",
        "slot_at": "15:10",
        "target_date": generated.date().isoformat(),
        "generated_at": generated.isoformat(timespec="seconds"),
        "source": "portfolio.json + QuoteSnapshot + conditional_orders.json",
        **snapshot,
        "positions": rows,
        "alerts": alerts,
        "summary": {
            "positions": len(rows),
            "stop_loss": sum(1 for row in rows if row["status"] == "stop_loss"),
            "cost_discipline": sum(1 for row in rows if row["status"] == "cost_discipline"),
            "quote_missing": sum(1 for row in rows if row["status"] == "quote_missing"),
            "triggered_orders": len(snapshot["triggered_orders"]),
        },
    }
    markdown = render_markdown(
        record,
        title="15:10 止损复核",
        columns=POSITION_HEADER,
        rows=position_table(rows),
        alerts=alerts,
    )
    record["markdown"] = markdown
    write_outputs(record, output_json, output_md)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="15:10 止损复核（成本口径）")
    parser.add_argument("--output-json", default=str(DEFAULT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_MD))
    args = parser.parse_args(argv)
    try:
        record = capture(Path(args.output_json), Path(args.output_md))
    except DataNotReady as exc:
        print(f"DATA-NOT-READY stop_review: {exc}", flush=True)
        return EXIT_DATA_NOT_READY
    except Exception as exc:  # noqa: BLE001
        logger.exception("stop_review 失败: %s", exc)
        print(f"stop_review 失败: {exc}", file=sys.stderr)
        return 3
    summary = record["summary"]
    print(
        f"stop_review ok date={record['target_date']} positions={summary['positions']} "
        f"stop_loss={summary['stop_loss']} cost_discipline={summary['cost_discipline']} "
        f"orders={record['conditional_orders_status']}",
        flush=True,
    )
    push_content(record["markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
