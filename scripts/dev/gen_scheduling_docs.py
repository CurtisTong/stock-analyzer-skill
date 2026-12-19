#!/usr/bin/env python3
"""从 scripts/config/scheduling.yaml 生成/校验 docs/scheduling.md 的槽位表。

受管区域 marker：
  <!-- BEGIN GENERATED: slots --> ... <!-- END GENERATED: slots -->
  <!-- BEGIN GENERATED: owners --> ... <!-- END GENERATED: owners -->

用法：
  python3 scripts/dev/gen_scheduling_docs.py            # 刷新文档受管区域
  python3 scripts/dev/gen_scheduling_docs.py --check    # CI 校验是否最新
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
DOC_PATH = PKG_ROOT / "docs" / "scheduling.md"
_BEGIN_SLOTS = "<!-- BEGIN GENERATED: slots -->"
_END_SLOTS = "<!-- END GENERATED: slots -->"
_BEGIN_OWNERS = "<!-- BEGIN GENERATED: owners -->"
_END_OWNERS = "<!-- END GENERATED: owners -->"

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from dev.scheduled_task import load_slots


def _idem_key(slot: dict) -> str:
    return f"{{date}}__{slot['name']}__{str(slot['at']).replace(':', '')}"


def build_slots_region(slots: tuple[dict, ...] | None = None) -> str:
    entries = slots if slots is not None else load_slots()
    lines = [
        "| 时点 | 任务 | 谁 | 槽位 | 备注 |",
        "|---|---|---|---|---|",
    ]
    for s in entries:
        notes = str(s.get("notes", "") or "").replace("|", "\\|")
        lines.append(f"| {s['at']} | {s['title']} | {s['who']} | {s['slot_minutes']}min | {notes} |")
    return "\n".join(lines)


def build_owners_region(slots: tuple[dict, ...] | None = None) -> str:
    entries = slots if slots is not None else load_slots()
    lines = [
        "| 时点 | 任务 | 内容 owner | runner 侧 | 幂等键 |",
        "|---|---|---|---|---|",
    ]
    for s in entries:
        lines.append(f"| {s['at']} | {s['title']} | {s['content_owner']} | {s['runner_note']} | `{_idem_key(s)}` |")
    return "\n".join(lines)


def _replace_region(text: str, begin: str, end: str, content: str) -> str:
    i = text.find(begin)
    j = text.find(end)
    if i == -1 or j == -1 or j < i:
        raise ValueError(f"文档缺少受管 marker: {begin} / {end}")
    return text[:i] + begin + "\n" + content + "\n" + text[j:]


def render_doc(existing: str, slots: tuple[dict, ...] | None = None) -> str:
    entries = slots if slots is not None else load_slots()
    text = _replace_region(existing, _BEGIN_SLOTS, _END_SLOTS, build_slots_region(entries))
    return _replace_region(text, _BEGIN_OWNERS, _END_OWNERS, build_owners_region(entries))


def check_doc(path: Path = DOC_PATH, slots: tuple[dict, ...] | None = None) -> list[str]:
    existing = path.read_text(encoding="utf-8")
    try:
        expected = render_doc(existing, slots)
    except ValueError as exc:
        return [str(exc)]
    if expected != existing:
        return [
            "docs/scheduling.md 槽位表未与 scripts/config/scheduling.yaml 同步（运行 python3 scripts/dev/gen_scheduling_docs.py）"
        ]
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成/校验 docs/scheduling.md 槽位表")
    parser.add_argument("--check", action="store_true", help="只校验不写回")
    args = parser.parse_args(argv)
    if args.check:
        errors = check_doc()
        if errors:
            for e in errors:
                print(f"❌ {e}", file=sys.stderr)
            return 1
        print("✅ docs/scheduling.md 槽位表与 scheduling.yaml 一致")
        return 0
    existing = DOC_PATH.read_text(encoding="utf-8")
    updated = render_doc(existing)
    DOC_PATH.write_text(updated, encoding="utf-8")
    print("✅ 已刷新 docs/scheduling.md 槽位表")
    return 0


if __name__ == "__main__":
    sys.exit(main())
