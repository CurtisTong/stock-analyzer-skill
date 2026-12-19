#!/usr/bin/env python3
"""15:05 收盘合并快照槽位（runner 内容 owner）。

一次调用 `market_anchor.analyze(fetch_portfolio=False)` 同时落盘指数/宽度/板块 ETF
快照，供宏观复盘与选股链路消费；写 `scripts/data/close_snapshot.json`（原子替换）。
本脚本只写本地运行时快照，不改持仓、预测或校准库。

用法：
    python3 scripts/dev/close_snapshot.py [--output PATH]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SCRIPTS_DIR.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from webhook import push_content  # noqa: E402

DEFAULT_OUTPUT = _SCRIPTS_DIR / "data" / "close_snapshot.json"
logger = logging.getLogger(__name__)


def capture_snapshot(
    output: Path = DEFAULT_OUTPUT,
    *,
    analyze_fn: Callable[..., dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """执行合并快照并原子写盘，返回写入的记录。"""
    fn: Callable[..., dict[str, Any]]
    if analyze_fn is None:
        from market_anchor import analyze

        fn = analyze
    else:
        fn = analyze_fn
    captured = now or datetime.now()
    target_date = os.environ.get("TARGET_DATE", "")
    if target_date and target_date != captured.date().isoformat():
        raise ValueError(
            f"close_snapshot 不支持历史日回补：TARGET_DATE={target_date} 与当前日 {captured.date().isoformat()} 不一致"
        )
    payload = fn(fetch_portfolio=False)
    record = {
        "slot": "close_snapshot",
        "slot_at": "15:05",
        "target_date": target_date,
        "captured_at": captured.isoformat(timespec="seconds"),
        "source": "market_anchor.analyze(fetch_portfolio=False)",
        "payload": payload,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix(output.suffix + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output)
    return record


def render_card(record: dict[str, Any]) -> str:
    """生成收盘快照正文（供日志/内容 webhook 消费）。"""
    payload = record.get("payload") or {}
    dq = payload.get("data_quality") or {}
    lines = [
        f"# 收盘快照 {record.get('target_date') or record.get('captured_at', '')[:10]}（{record.get('slot_at')}）",
        f"> 生成时间：{record.get('captured_at')} | 来源：{record.get('source')}",
        "",
        f"- 市场状态：{payload.get('regime_label_zh', '未知')} ({payload.get('regime', 'unknown')})，"
        f"置信度 {payload.get('regime_confidence', 'unknown')}",
        f"- 指数：{payload.get('index_code', '-')} {payload.get('index_change_pct', '-')}%",
        f"- 降级字段：{dq.get('degraded_fields') or []}",
        "> AI 辅助生成，仅供参考，不构成投资建议。",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="15:05 收盘合并快照（指数/宽度/板块 ETF）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="快照输出路径")
    args = parser.parse_args(argv)
    try:
        record = capture_snapshot(Path(args.output))
    except Exception as exc:  # noqa: BLE001 - CLI 顶层必须给非零退出与原因
        logger.exception("close_snapshot 失败: %s", exc)
        print(f"close_snapshot 失败: {exc}", file=sys.stderr)
        return 3
    payload = record["payload"]
    dq = payload.get("data_quality", {}) if isinstance(payload, dict) else {}
    degraded = dq.get("degraded_fields", []) if isinstance(dq, dict) else []
    print(
        f"close_snapshot ok date={record['target_date'] or record['captured_at'][:10]} "
        f"regime={payload.get('regime')} degraded={degraded} output={args.output}",
        flush=True,
    )
    push_content(render_card(record))
    return 0


if __name__ == "__main__":
    sys.exit(main())
