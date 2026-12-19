#!/usr/bin/env python3
"""07:20 隔夜外盘槽位：抓取美股/VIX 参考，落盘 json+md，按需内容推送。"""

from __future__ import annotations

import argparse
import json
import logging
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

from premarket_card import OVERNIGHT_CODES, _default_quotes, _normalize_quotes  # noqa: E402
from webhook import push_content  # noqa: E402

DEFAULT_JSON = _SCRIPTS_DIR / "data" / "overnight_external.json"
DEFAULT_MD = _SCRIPTS_DIR / "data" / "overnight_external.md"
logger = logging.getLogger(__name__)


def render(record: dict[str, Any]) -> str:
    rows = record.get("quotes") or []
    lines = [f"# 隔夜外盘参考（{record.get('generated_at')}）", ""]
    if rows:
        for row in rows:
            lines.append(
                f"- {row.get('name') or row.get('code')} ({row.get('code')}): "
                f"{row.get('price') if row.get('price') is not None else '-'} / "
                f"{row.get('change_pct') if row.get('change_pct') is not None else '-'}%"
            )
    else:
        lines.append("- 隔夜外盘数据不可用（数据源缺失或限流），不得臆造数值。")
    lines.append("> AI 辅助生成，仅供参考，不构成投资建议。")
    return "\n".join(lines)


def capture(
    output_json: Path = DEFAULT_JSON,
    output_md: Path = DEFAULT_MD,
    *,
    quotes_fn: Callable[[tuple[str, ...]], object] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    generated = now or datetime.now()
    rows = _normalize_quotes((quotes_fn or _default_quotes)(OVERNIGHT_CODES))
    record = {
        "slot": "overnight_external",
        "slot_at": "07:20",
        "generated_at": generated.isoformat(timespec="seconds"),
        "source": "quote.py (us:^gspc,us:^ixic,us:^dji,us:^vix,us:spy)",
        "quotes": rows,
    }
    markdown = render(record)
    record["markdown"] = markdown
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_md.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_json.with_suffix(output_json.suffix + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output_json)
    tmp_md = output_md.with_suffix(output_md.suffix + ".tmp")
    tmp_md.write_text(markdown + "\n", encoding="utf-8")
    tmp_md.replace(output_md)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="07:20 隔夜外盘")
    parser.add_argument("--output-json", default=str(DEFAULT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_MD))
    args = parser.parse_args(argv)
    try:
        record = capture(Path(args.output_json), Path(args.output_md))
    except Exception as exc:  # noqa: BLE001 - CLI 顶层必须非零退出
        logger.exception("overnight_external 失败: %s", exc)
        print(f"overnight_external 失败: {exc}", file=sys.stderr)
        return 3
    print(f"overnight_external ok quotes={len(record.get('quotes') or [])}", flush=True)
    push_content(record["markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
