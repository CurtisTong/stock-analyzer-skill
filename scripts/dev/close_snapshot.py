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
from datetime import date, datetime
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


def _resolve_backfill_target(target_date: str, captured: datetime) -> date | None:
    """TARGET_DATE 为空或等于当日返回 None；历史日返回交易日 date。"""
    if not target_date:
        return None
    try:
        target = date.fromisoformat(target_date)
    except ValueError as exc:
        raise ValueError(f"TARGET_DATE 非法: {target_date!r}") from exc
    if target == captured.date():
        return None
    if target > captured.date():
        raise ValueError(f"TARGET_DATE={target_date} 晚于当前日 {captured.date().isoformat()}")
    from data.config import is_trading_day

    if not is_trading_day(target):
        raise ValueError(f"TARGET_DATE={target_date} 不是交易日，无法回补")
    return target


def capture_snapshot(
    output: Path = DEFAULT_OUTPUT,
    *,
    analyze_fn: Callable[..., dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """执行合并快照并原子写盘，返回写入的记录。

    TARGET_DATE=历史交易日时以历史日口径重建（只用截至 T 日收盘的数据，
    无历史源字段显式降级），记录 backfill=true 并在标题/正文标明回补口径。
    """
    fn: Callable[..., dict[str, Any]]
    if analyze_fn is None:
        from market_anchor import analyze

        fn = analyze
    else:
        fn = analyze_fn
    captured = now or datetime.now()
    target_date = os.environ.get("TARGET_DATE", "")
    target = _resolve_backfill_target(target_date, captured)
    if target is not None:
        payload = fn(fetch_portfolio=False, target_date=target.isoformat())
    else:
        payload = fn(fetch_portfolio=False)
    record = {
        "slot": "close_snapshot",
        "slot_at": "15:05",
        "target_date": target.isoformat() if target is not None else target_date,
        "backfill": target is not None,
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
    backfill = bool(record.get("backfill"))
    title_date = record.get("target_date") or record.get("captured_at", "")[:10]
    lines = [
        f"# 收盘快照 {title_date}（{record.get('slot_at')}）" + ("【T 日收盘口径回补】" if backfill else ""),
        f"> 生成时间：{record.get('captured_at')} | 来源：{record.get('source')}",
    ]
    if backfill:
        lines.append(f"> 口径说明：本记录为 {title_date} T 日收盘口径回补，仅使用截至 T 日收盘的数据，非当日实时快照。")
    lines += [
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
