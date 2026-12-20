#!/usr/bin/env python3
"""14:30 尾盘复核槽位（runner 内容 owner）。

读取真实持仓与行情，汇总当日波动、距止损参考线距离、成本纪律线、自选目标价、
条件单触发与市场宽度，生成只读尾盘复核清单；不写持仓、不代下单、不生成交易指令。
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
    tail_alerts,
    write_outputs,
)

DEFAULT_JSON = _SCRIPTS_DIR / "data" / "tail_decision.json"
DEFAULT_MD = _SCRIPTS_DIR / "data" / "tail_decision.md"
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
    reject_historical_target_date("tail_decision", generated)
    snapshot = collect_snapshot(manager_factory=manager_factory, quotes_fn=quotes_fn, orders_path=orders_path)
    breadth: dict[str, Any] | None = None
    breadth_error = ""
    try:
        breadth = (breadth_fn or _default_breadth)()
    except Exception as exc:  # noqa: BLE001 - 宽度失败不阻断持仓复核
        logger.warning("tail_decision 市场宽度获取失败: %s", exc)
        breadth_error = str(exc)
    alerts = tail_alerts(snapshot)
    record: dict[str, Any] = {
        "slot": "tail_decision",
        "slot_at": "14:30",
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
        title="14:30 尾盘复核",
        columns=POSITION_HEADER,
        rows=position_table(snapshot["positions"]),
        alerts=alerts,
    )
    record["markdown"] = markdown
    write_outputs(record, output_json, output_md)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="14:30 尾盘复核 + 市场宽度")
    parser.add_argument("--output-json", default=str(DEFAULT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_MD))
    args = parser.parse_args(argv)
    try:
        record = capture(Path(args.output_json), Path(args.output_md))
    except DataNotReady as exc:
        print(f"DATA-NOT-READY tail_decision: {exc}", flush=True)
        return EXIT_DATA_NOT_READY
    except Exception as exc:  # noqa: BLE001
        logger.exception("tail_decision 失败: %s", exc)
        print(f"tail_decision 失败: {exc}", file=sys.stderr)
        return 3
    print(
        f"tail_decision ok date={record['target_date']} positions={len(record['positions'])} "
        f"alerts={len(record['alerts'])} orders={record['conditional_orders_status']}",
        flush=True,
    )
    push_content(record["markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
