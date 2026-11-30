#!/usr/bin/env python3
"""校验 docs/INDEX.md 中全部相对 Markdown 链接的目标是否存在。

背景（review 2026-11-30 §13.5-4 / reports/role-maint.md A-5）：docs/INDEX.md 是
文档导航的唯一入口，曾手工声称「133 条相对链接全部可达」，但仓库内没有任何脚本
或 CI 门禁能复现该结论——文件重命名/归档移动后断链没有任何运行时症状。
现状（2026-11-30）：实际 136 条相对链接，已由本脚本在 pre-commit + CI 双入口校验。

统计口径（与 docs/INDEX.md 顶部「文档数（…实测）」保持一致）：
- 只解析标准 Markdown 内联链接 `[text](target)`，**不**解析图片 `![alt](src)`；
- 跳过外链（http/https/mailto/tel 等带 scheme 的 URL）与纯锚点（`#section`）；
- 带锚点的站内链接按锚点前的路径部分校验（`a.md#sec` → 校验 `a.md`）；
- 目录链接（`archive/reviews/`）校验目录存在，.md/.py 等文件链接校验文件存在；
- 相对路径基于 INDEX.md 所在目录解析，`../` 越出 docs/ 也允许（如 `../CHANGELOG.md`）。

用法::

    python3 scripts/dev/check_docs_links.py            # 只打印报告，exit 0
    python3 scripts/dev/check_docs_links.py --check    # 断链时 exit 1（pre-commit / CI 门禁）
    python3 scripts/dev/check_docs_links.py --index docs/INDEX.md --check
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_INDEX = REPO_ROOT / "docs" / "INDEX.md"

# 内联链接：`[text](target)`；前置 `!` 的图片链接由负向断言排除
_INLINE_LINK_RE = re.compile(r"(?<!!)\[([^\]]*)\]\(([^)]+)\)")

# 带 scheme 的外链 / 协议相对 URL
_EXTERNAL_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|//)")

_FENCE_RE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class DocLink:
    """INDEX.md 中的一条相对链接。line 为 1-based 行号。"""

    line: int
    text: str
    target: str
    resolved: Path

    @property
    def exists(self) -> bool:
        return self.resolved.exists()


def _strip_fenced_code(text: str) -> list[str]:
    """移除围栏代码块内容但保留行号（用空行占位）。"""
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            lines.append("")
            continue
        lines.append("" if in_fence else line)
    return lines


def _normalize_target(raw: str) -> str | None:
    """清洗链接目标；返回 None 表示应跳过（外链 / 纯锚点）。

    - `<path>` 或 `path "title"` 形式去掉包裹与标题；
    - 去掉 `?query` 与 `#fragment`；
    - URL 解码（中文文件名可能被百分号编码）。
    """
    target = raw.strip()
    if target.startswith("<") and ">" in target:
        target = target[1 : target.index(">")]
    elif '"' in target:
        target = target.split('"', 1)[0].rstrip()
    if not target:
        return None
    if _EXTERNAL_RE.match(target):
        return None
    if target.startswith("#"):
        return None
    target = target.split("#", 1)[0].split("?", 1)[0].strip()
    if not target:
        return None
    return unquote(target)


def parse_links(index_path: Path = DEFAULT_INDEX) -> list[DocLink]:
    """解析索引文件中的全部相对链接（保序、保留行号、不去重）。"""
    index_path = Path(index_path)
    lines = _strip_fenced_code(index_path.read_text(encoding="utf-8"))
    base = index_path.parent
    links: list[DocLink] = []
    for lineno, line in enumerate(lines, start=1):
        for match in _INLINE_LINK_RE.finditer(line):
            target = _normalize_target(match.group(2))
            if target is None:
                continue
            candidate = Path(target)
            resolved = candidate if candidate.is_absolute() else (base / candidate)
            links.append(
                DocLink(
                    line=lineno,
                    text=match.group(1).strip(),
                    target=target,
                    resolved=resolved.resolve(),
                )
            )
    return links


def find_broken_links(index_path: Path = DEFAULT_INDEX) -> list[DocLink]:
    """返回全部目标不存在的相对链接。"""
    return [link for link in parse_links(index_path) if not link.exists]


def _format_relative(path: Path) -> str:
    try:
        return path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def report(index_path: Path = DEFAULT_INDEX) -> int:
    """打印链接检查报告；存在断链时返回 1。"""
    links = parse_links(index_path)
    broken = [link for link in links if not link.exists]
    print(f"🔗 索引: {_format_relative(index_path)}")
    print(f"   相对链接: {len(links)} 条（唯一目标 {len({link.target for link in links})} 个）")
    print(f"   可达: {len(links) - len(broken)} 条 / 断链: {len(broken)} 条")
    for link in broken:
        print(f"   ❌ L{link.line} [{link.text}]({link.target}) → " f"目标不存在: {_format_relative(link.resolved)}")
    if broken:
        print("\n修复方法: 修正链接目标，或删除/归档已不存在的文档引用")
        return 1
    print("✅ 全部相对链接目标存在")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--index",
        type=Path,
        default=DEFAULT_INDEX,
        help=f"待校验的索引文件（默认 {DEFAULT_INDEX.relative_to(REPO_ROOT)}）",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="门禁模式：存在断链时 exit 1（默认只报告，exit 0）",
    )
    args = parser.parse_args(argv)

    rc = report(args.index)
    if args.check:
        return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
