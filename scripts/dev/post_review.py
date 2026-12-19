#!/usr/bin/env python3
"""18:30 盘后复盘槽位：读取同日 15:05 close_snapshot，生成复盘卡并按需推内容。"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SCRIPTS_DIR.parent
EXIT_DATA_NOT_READY = 2
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from webhook import push_content  # noqa: E402

DEFAULT_JSON = _SCRIPTS_DIR / "data" / "post_review_card.json"
DEFAULT_MD = _SCRIPTS_DIR / "data" / "post_review_card.md"
logger = logging.getLogger(__name__)


def render(record: dict[str, Any]) -> str:
    payload = record.get("payload") or {}
    dq = payload.get("data_quality") or {}
    breadth = payload.get("breadth") or {}
    sector = payload.get("sector_strength") or {}
    top = sector.get("top") if isinstance(sector, dict) else None
    lines = [
        f"# 盘后复盘卡（{record.get('target_date')}）",
        f"> 生成时间：{record.get('generated_at')} | 快照：{record.get('snapshot_captured_at')}",
        "",
        "## 收盘快照摘要",
        f"- 市场状态：{payload.get('regime_label_zh', '未知')} ({payload.get('regime', 'unknown')})，"
        f"置信度 {payload.get('regime_confidence', 'unknown')}",
        f"- 指数：{payload.get('index_code', '-')} {payload.get('index_change_pct', '-')}%",
        f"- 宽度涨跌比：{breadth.get('advance_ratio', '-') if isinstance(breadth, dict) else '-'}",
        f"- 强势板块 Top：{top if top else '-'}",
        f"- 数据降级字段：{dq.get('degraded_fields') or []}",
        "",
        "> 数据来自 15:05 收盘快照，未重复取数；AI 辅助生成，仅供参考，不构成投资建议。",
    ]
    return "\n".join(lines)


def build_review(
    output_json: Path = DEFAULT_JSON,
    output_md: Path = DEFAULT_MD,
    *,
    snapshot_path: Path | str | None = None,
    now: datetime | None = None,
) -> tuple[dict[str, Any] | None, str]:
    from data.close_snapshot import load_close_snapshot
    from dev.clock import market_now

    generated = now or market_now().replace(tzinfo=None)
    snap = load_close_snapshot(snapshot_path, now=generated, expected_date=generated.date())
    if not snap["ok"]:
        return None, f"close_snapshot 不可用: {snap['reason']}"
    payload = snap["payload"]
    record: dict[str, Any] = {
        "slot": "post_review",
        "slot_at": "18:30",
        "target_date": generated.date().isoformat(),
        "generated_at": generated.isoformat(timespec="seconds"),
        "snapshot_captured_at": snap["captured_at"],
        "source": "close_snapshot.json",
        "payload": payload,
    }
    markdown = render(record)
    record["markdown"] = markdown
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_md.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    output_md.write_text(markdown + "\n", encoding="utf-8")
    return record, ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="18:30 盘后复盘（复用收盘快照）")
    parser.add_argument("--output-json", default=str(DEFAULT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_MD))
    parser.add_argument("--snapshot", default=None)
    args = parser.parse_args(argv)
    try:
        record, error = build_review(Path(args.output_json), Path(args.output_md), snapshot_path=args.snapshot)
    except Exception as exc:  # noqa: BLE001
        logger.exception("post_review 失败: %s", exc)
        print(f"post_review 失败: {exc}", file=sys.stderr)
        return 3
    if record is None:
        print(f"DATA-NOT-READY post_review: {error}", flush=True)
        return EXIT_DATA_NOT_READY
    print(f"post_review ok date={record['target_date']} snapshot={record['snapshot_captured_at']}", flush=True)
    push_content(record["markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
