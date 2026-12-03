#!/usr/bin/env python3
"""从 git commits 自动生成 CHANGELOG 片段。

基于 Conventional Commits 规范解析 commit messages，
输出 markdown 格式的 CHANGELOG 条目。

用法：
  python3 scripts/dev/gen_changelog.py              # 从上个 tag 到 HEAD
  python3 scripts/dev/gen_changelog.py --all         # 全部 commits
  python3 scripts/dev/gen_changelog.py --since 2026-06-01  # 指定起始日期
  python3 scripts/dev/gen_changelog.py --append      # 追加到 CHANGELOG.md
  python3 scripts/dev/gen_changelog.py --check       # 门禁：CHANGELOG 只能有一个 [Unreleased] 段

输出格式：
  ## [Unreleased]
  ### Added
  - feat(xxx): 描述
  ### Fixed
  - fix(xxx): 描述
"""

import argparse
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent

# Conventional Commits 类型 → CHANGELOG 分类
TYPE_MAP = {
    "feat": "Added",
    "fix": "Fixed",
    "docs": "Documentation",
    "refactor": "Changed",
    "perf": "Changed",
    "test": "Testing",
    "ci": "CI/CD",
    "chore": "Maintenance",
    "style": "Maintenance",
    "build": "Maintenance",
}

# 忽略的类型
IGNORE_TYPES = {"merge", "revert"}

# 只把「用户可感知」的变更写进 CHANGELOG（2026-12-03 收紧）。
# 背景：TYPE_MAP 覆盖全部 10 种类型，于是 ``chore: 忽略 .tmp_*`` 这类仓库内部
# 维护也生成了一条 Maintenance 条目 —— bot 每次推送都产出一条 commit，且条目
# 对 CHANGELOG 读者没有价值。
USER_FACING_TYPES = frozenset({"feat", "fix", "refactor", "perf"})
SKIP_TYPES = frozenset(TYPE_MAP) - USER_FACING_TYPES
# 真正被丢弃的类型（既不出条目，也不落入 Other）
DROP_TYPES = SKIP_TYPES | IGNORE_TYPES

# 噪声 commit 模式（subject 命中任一即跳过）
# 1. auto-update 自引用——CHANGELOG 自己产生的 commit 不应再次进入
# 2. data: 持仓操作流水——散户交易不应混入 CHANGELOG
# 3. Merge 系（含 GitHub 的 "Merge pull request #N from ..."）——它们不满足
#    Conventional Commit 格式，会走 parse_commit 的 None 分支落入 Other
NOISE_PATTERNS = [
    re.compile(r"auto-update\s+CHANGELOG\.md", re.IGNORECASE),
    re.compile(r"^data\s*:", re.IGNORECASE),  # e.g. "data: 记录 2026-06-29 持仓交易操作
    re.compile(r"^Merge\s", re.IGNORECASE),  # e.g. "Merge branch 'main' of ..." / "Merge pull request #12""
]

# ---------- [Unreleased] 段定位与合并 ----------

# review 2026-11-27 §4.10：旧正则要求 header 后直接换行，而 CHANGELOG.md 的真实
# header 是「## [Unreleased] - 2026-11-22（投资 / 用户 / 产品三专家视角…）」这类
# 「日期 + 中文标题」，于是 --append 命中不了当前段、落到文件尾的历史旧段，并在那里
# 整块重复追加。这里放宽为「## [Unreleased] 之后该行任意文字都算当前段」，并兼容
# 文件末尾没有换行符的情况。
UNRELEASED_HEADER_RE = re.compile(r"^## \[Unreleased\][^\n]*(?:\n|$)", re.MULTILINE)
# 下一个「## [...]」段（版本段或第二个 [Unreleased]）的起点
_NEXT_SECTION_RE = re.compile(r"^## \[", re.MULTILINE)
# 段内分类标题（### Added / ### Fixed / ### Docs …）
_CATEGORY_RE = re.compile(r"^###\s+(.+?)\s*$")

# 分类标题别名：生成器写 Documentation / CI/CD / Maintenance，历史正文常写
# Docs / CI / Chore——合并时归一为同一分类，否则同一 `[Unreleased]` 段里会同时
# 出现「### Docs」和「### Documentation」两个平行标题。
_CATEGORY_ALIASES = {
    "docs": "documentation",
    "doc": "documentation",
    "ci": "ci/cd",
    "chore": "maintenance",
    "test": "testing",
}


def get_commits(since: str | None = None, all_commits: bool = False) -> list[dict]:
    """获取 git commits。"""
    cmd = ["git", "log", "--oneline", "--format=%H|%s|%an|%ad", "--date=short"]
    if not all_commits:
        # 获取上个 tag
        tag_result = subprocess.run(
            ["git", "describe", "--tags", "--abbrev=0"],
            capture_output=True,
            text=True,
            cwd=PKG_ROOT,
        )
        if tag_result.returncode == 0:
            last_tag = tag_result.stdout.strip()
            cmd.append(f"{last_tag}..HEAD")
        elif since:
            cmd.append(f"--since={since}")
    elif since:
        cmd.append(f"--since={since}")

    result = subprocess.run(cmd, capture_output=True, text=True, cwd=PKG_ROOT)
    if result.returncode != 0:
        return []

    commits = []
    for line in result.stdout.strip().splitlines():
        parts = line.split("|", 3)
        if len(parts) >= 4:
            commits.append(
                {
                    "hash": parts[0],
                    "subject": parts[1],
                    "author": parts[2],
                    "date": parts[3],
                }
            )
    return commits


def parse_commit(subject: str) -> dict | None:
    """解析 Conventional Commit 格式。

    格式: type(scope): description
    返回: {"type": "feat", "scope": "stock", "description": "描述"} 或 None
    """
    # 匹配 type(scope): description 或 type: description
    match = re.match(r"^(\w+)(?:\(([^)]+)\))?!?:\s*(.+)$", subject)
    if not match:
        return None

    commit_type = match.group(1).lower()
    scope = match.group(2) or ""
    description = match.group(3)

    # 纯解析：不做策略过滤。丢弃哪些类型由 generate_changelog 用 DROP_TYPES 决定
    # —— 早期版本在这里 return None，导致 merge/revert 落入 "Other" 分类而非被
    # 丢弃（CHANGELOG 历史上三个 ### Other 段就是这些条目）。
    return {
        "type": commit_type,
        "scope": scope,
        "description": description,
    }


def generate_changelog(commits: list[dict]) -> str:
    """生成 CHANGELOG markdown。"""
    categories: dict[str, list[str]] = {}

    for commit in commits:
        # 过滤噪声 commit（auto-update 自引用 / data: 持仓流水）
        if any(p.search(commit["subject"]) for p in NOISE_PATTERNS):
            continue
        parsed = parse_commit(commit["subject"])
        if parsed and parsed["type"] in DROP_TYPES:
            # 内部维护类型（docs/chore/ci/test/style/build）+ merge/revert 直接丢弃：
            # 既不出条目，也不落入 Other。
            continue
        if not parsed:
            # 非 Conventional Commit，归入 "Other"
            category = "Other"
            entry = f"- {commit['subject']}"
        else:
            category = TYPE_MAP.get(parsed["type"], "Other")
            scope = f"**{parsed['scope']}**: " if parsed["scope"] else ""
            entry = f"- {scope}{parsed['description']}"

        if category not in categories:
            categories[category] = []
        categories[category].append(entry)

    if not categories:
        return ""

    # 按固定顺序输出
    order = [
        "Added",
        "Fixed",
        "Changed",
        "Documentation",
        "Testing",
        "CI/CD",
        "Maintenance",
        "Other",
    ]
    lines = []
    for cat in order:
        if cat in categories:
            lines.append(f"### {cat}")
            lines.extend(categories[cat])
            lines.append("")

    return "\n".join(lines)


def count_unreleased_headers(text: str) -> int:
    """统计文中 `## [Unreleased]` 段头数量（契约：至多 1 个）。"""
    return len(UNRELEASED_HEADER_RE.findall(text))


def check_changelog(changelog_path: Path | None = None) -> list[str]:
    """校验 CHANGELOG 的 [Unreleased] 段契约，返回问题列表（空表示通过）。

    为什么需要：`--append` 只会合并到「第一个」[Unreleased] 段；一旦文件里残留
    第二个旧段（review 2026-11-27 实测 2 个：:56 当前段 + :892 的 2026-08-20
    残留），后续手写/工具写入会再次分裂，重复条目无法自愈。把「至多一个」做成
    门禁才能防止回归。

    为什么允许 0 个：发版时可能把 [Unreleased] 改名为 `## [x.y.z]`，此时没有
    [Unreleased] 是合法状态（`--append` 会按需新建），门禁只拦「> 1 个」。
    """
    path = changelog_path or (PKG_ROOT / "CHANGELOG.md")
    if not path.exists():
        return [f"CHANGELOG.md 不存在: {path}"]
    count = count_unreleased_headers(path.read_text(encoding="utf-8"))
    if count > 1:
        return [
            f"发现 {count} 个 [Unreleased] 段，最多只允许 1 个"
            "（重复段会让 --append 落到旧段并堆叠条目，见 review 2026-11-27 §4.10）"
        ]
    return []


def _norm_heading(heading: str) -> str:
    key = heading.strip().lower()
    return _CATEGORY_ALIASES.get(key, key)


def _split_unreleased_body(body: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """把 [Unreleased] 正文拆成（前言行, [(分类标题, 该分类行)]）。

    前言行 = 第一个 `### 分类` 之前的自由文本，原样保留，避免吞掉手写说明。
    """
    preamble: list[str] = []
    sections: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in body.splitlines():
        match = _CATEGORY_RE.match(line)
        if match:
            current = (match.group(1), [])
            sections.append(current)
            continue
        if current is None:
            preamble.append(line)
        else:
            current[1].append(line)
    return preamble, sections


def _render_unreleased_body(preamble: list[str], sections: list[tuple[str, list[str]]]) -> str:
    """渲染回 markdown：每个分类标题 + 其下非空行，段间留一个空行。"""
    lines: list[str] = [line for line in preamble if line.strip()]
    for heading, body_lines in sections:
        entries = [line for line in body_lines if line.strip()]
        if not entries:
            continue  # 空分类不保留，避免生成孤零零的 ### 标题
        lines.append(f"### {heading}")
        lines.extend(entries)
        lines.append("")
    while lines and not lines[-1].strip():
        lines.pop()
    return "\n".join(lines)


def merge_unreleased_body(existing_body: str, new_body: str) -> str:
    """把生成块按**条目级**合并进已有 [Unreleased] 正文。

    为什么按条目而不是按段落：生成块内部只有单个换行、没有空行，旧实现用
    `"\\n\\n"` 切段，切出来永远只有一整块，于是每次 `--append` 都判定「整块
    未出现」并整块重加（review 2026-11-27 §4.10）。这里以 `^- ` 开头的条目
    行为去重单位，整块重复与散条重复都能拦住。
    """
    preamble, sections = _split_unreleased_body(existing_body)
    _, new_sections = _split_unreleased_body(new_body)

    # 已有条目（跨分类全局去重）：同一条目重复出现在不同分类下也算重复
    seen_entries = {line.strip() for _, body_lines in sections for line in body_lines if line.lstrip().startswith("- ")}
    index = {_norm_heading(heading): pos for pos, (heading, _) in enumerate(sections)}

    for heading, body_lines in new_sections:
        deduped: list[str] = []
        for line in body_lines:
            if not line.strip():
                continue
            if line.lstrip().startswith("- "):
                key = line.strip()
                if key in seen_entries:
                    continue
                seen_entries.add(key)
            deduped.append(line)
        if not deduped:
            continue
        norm = _norm_heading(heading)
        if norm in index:
            sections[index[norm]][1].extend(deduped)
        else:
            sections.append((heading, deduped))
            index[norm] = len(sections) - 1

    return _render_unreleased_body(preamble, sections)


def append_to_changelog(content: str) -> None:
    """追加到 CHANGELOG.md；如已有 [Unreleased] 则就地合并（防堆叠）。"""
    changelog_path = PKG_ROOT / "CHANGELOG.md"
    if not changelog_path.exists():
        print("❌ CHANGELOG.md 不存在")
        return

    existing = changelog_path.read_text(encoding="utf-8")
    date_str = datetime.now().strftime("%Y-%m-%d")
    new_body = content.strip()

    # 定位「当前段」：文件里**第一个** [Unreleased] 段（最近的），而不是任意一个。
    # 旧实现用 re.search 的第一个匹配 + 严格 header 正则，实际命中了文件尾的旧段。
    header = UNRELEASED_HEADER_RE.search(existing)
    if header is not None:
        body_start = header.end()
        next_section = _NEXT_SECTION_RE.search(existing, body_start)
        body_end = next_section.start() if next_section else len(existing)
        merged_body = merge_unreleased_body(existing[body_start:body_end], new_body)
        header_text = header.group(0).rstrip("\n")
        new_section = f"{header_text}\n\n{merged_body}\n\n" if merged_body else f"{header_text}\n\n"
        new_content = existing[: header.start()] + new_section + existing[body_end:]
    else:
        # 没有 [Unreleased]：在第一个 ## [xxx] 之前插入新区块
        new_section = f"## [Unreleased] - {date_str}\n\n{new_body}\n\n"
        insert_pos = existing.find("\n## [")
        if insert_pos == -1:
            new_content = existing.rstrip("\n") + "\n\n" + new_section
        else:
            new_content = existing[: insert_pos + 1] + new_section + existing[insert_pos + 1 :]

    changelog_path.write_text(new_content, encoding="utf-8")
    print("✅ 已追加到 CHANGELOG.md（合并模式）")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="从 git commits 生成 CHANGELOG")
    parser.add_argument("--all", action="store_true", help="包含全部 commits")
    parser.add_argument("--since", help="起始日期 (YYYY-MM-DD)")
    parser.add_argument("--append", action="store_true", help="追加到 CHANGELOG.md")
    parser.add_argument(
        "--check",
        action="store_true",
        help="门禁：校验 CHANGELOG 至多 1 个 [Unreleased] 段（不访问 git）",
    )
    args = parser.parse_args(argv)

    # --check 必须在读 git 之前返回：干净 checkout / 浅克隆里也可能要跑门禁
    if args.check:
        problems = check_changelog()
        if problems:
            print("❌ CHANGELOG [Unreleased] 段契约校验失败：")
            for problem in problems:
                print(f"  - {problem}")
            print("💡 修复：删除重复的旧 [Unreleased] 段，再跑 gen_changelog.py --append 合并")
            sys.exit(1)
        print("✅ CHANGELOG [Unreleased] 段契约通过（至多 1 个）")
        return

    commits = get_commits(since=args.since, all_commits=args.all)
    if not commits:
        print("⚠️  无新 commits")
        return

    changelog = generate_changelog(commits)
    if not changelog:
        print("⚠️  无可解析的 Conventional Commits")
        return

    if args.append:
        append_to_changelog(changelog)
    else:
        print(changelog)


if __name__ == "__main__":
    main()
