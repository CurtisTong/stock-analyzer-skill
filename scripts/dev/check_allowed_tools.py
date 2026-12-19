#!/usr/bin/env python3
"""
自审计脚本：校验 SKILL.md 声明的命令 vs .claude/settings.json allowed-tools。

用途：
  - CI 接入后自动阻断 PR 引入 allowed-tools 不一致
  - 本地开发时快速检查路径/命令是否对齐

校验项：
  1. SKILL.md 中 `python3 scripts/xxx.py` 命令是否在 settings.json allow 列表
  2. SKILL.md 中 Read(...) 引用的路径是否实际存在
  3. settings.json allow 列表中无重复条目

用法：
  python3 scripts/dev/check_allowed_tools.py          # 打印报告
  python3 scripts/dev/check_allowed_tools.py --ci      # CI 模式：有遗漏时 exit 1
"""

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
SKILLS_DIR = PKG_ROOT / "skills"
SETTINGS_FILE = PKG_ROOT / ".claude" / "settings.json"

# 匹配 `python3 scripts/xxx.py [args...]` 内联命令（v1.31 修复：旧正则
# `[^\s`]+` 不允许反引号内出现空格，所有带参命令全部漏检——假阳性"全部通过"）
_CMD_INLINE_RE = re.compile(r"`(python3\s+scripts/[^`\n]+)`")
# 内联 python3 -c 命令（portfolio CRUD 的文档化执行路径）
_CMD_PYC_INLINE_RE = re.compile(r"`(python3\s+-c\s+[^`\n]+)`")
# 匹配代码块内的 python3 scripts/ 命令（去掉行首 $ 或 # 提示符）
_CMD_BLOCK_RE = re.compile(r"^\s*[$#]?\s*(python3\s+scripts/\S+)", re.MULTILINE)
# 代码块内的 python3 -c 命令（单行）
_CMD_PYC_BLOCK_RE = re.compile(r"^\s*[$#]?\s*(python3\s+-c\s+\S[^\n]*)$", re.MULTILINE)
# 匹配 Read(...) 路径
_READ_RE = re.compile(r"Read\(([^)]+)\)")
# 匹配 fenced code blocks
_CODE_BLOCK_RE = re.compile(r"```(?:bash|shell|text)?\n(.*?)```", re.DOTALL)
# frontmatter 块与 allowed-tools 行
_FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---", re.DOTALL)
_ALLOWED_TOOLS_RE = re.compile(r"^allowed-tools:\s*(.+)$", re.MULTILINE)


def load_settings():
    """加载 .claude/settings.json，返回 allow 列表。"""
    if not SETTINGS_FILE.exists():
        print(f"⚠️  settings.json 不存在: {SETTINGS_FILE}")
        return []
    data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    return data.get("permissions", {}).get("allow", [])


def _skill_sources(skill_md_path):
    """SKILL.md 及其按需加载的 references/*.md（渐进披露拆分后仍受审计）。"""
    sources = [skill_md_path]
    refs_dir = skill_md_path.parent / "references"
    if refs_dir.is_dir():
        sources.extend(sorted(refs_dir.glob("*.md")))
    return sources


def parse_skill_commands(skill_md_path):
    """从 SKILL.md 与同目录 references/*.md 提取脚本命令和 Read(...) 路径。"""
    text = "\n".join(source.read_text(encoding="utf-8") for source in _skill_sources(skill_md_path))

    # 1. 内联反引号命令（含参数）
    cmds = set(_CMD_INLINE_RE.findall(text))
    cmds.update(_CMD_PYC_INLINE_RE.findall(text))

    # 2. 代码块内的命令（fenced code blocks）
    for block_match in _CODE_BLOCK_RE.finditer(text):
        block = block_match.group(1)
        for cmd_match in _CMD_BLOCK_RE.finditer(block):
            cmds.add(cmd_match.group(1).strip())
        for cmd_match in _CMD_PYC_BLOCK_RE.finditer(block):
            cmds.add(cmd_match.group(1).strip())

    # 提取 Read(...) 路径（去重）
    reads = sorted(set(_READ_RE.findall(text)))

    return sorted(cmds), reads


def parse_frontmatter_patterns(skill_md_path):
    """提取 SKILL.md frontmatter allowed-tools 中的 Bash(...) 预授权模式列表。

    Claude Code 中 allowed-tools 是技能激活期间的“免确认预授权”，不是硬拦截；
    DSH 等运行时会忽略该字段。这里校验文档化命令与 frontmatter / settings 的
    声明一致，避免文档承诺的命令没有出现在预授权里（真实安全边界由宿主权限、
    hooks 或 disallowed-tools 负责）。
    """
    text = skill_md_path.read_text(encoding="utf-8")
    fm = _FRONTMATTER_RE.search(text)
    if not fm:
        return []
    at = _ALLOWED_TOOLS_RE.search(fm.group(1))
    if not at:
        return []
    # 返回与 load_settings 相同契约（Bash(...) 包裹），match_command_to_allow 依赖它
    return [f"Bash({p})" for p in re.findall(r"Bash\(([^)]*)\)", at.group(1))]


def match_command_to_allow(cmd, allow_patterns):
    """检查命令是否匹配 allow 列表中的任何模式。

    allow 模式格式: 'Bash(python3 scripts/quote.py *)'
    命令格式:       'python3 scripts/quote.py sh600989'
    """
    for pattern in allow_patterns:
        # 提取 Bash(...) 内容
        bash_match = re.match(r"^Bash\((.+)\)$", pattern)
        if not bash_match:
            continue
        inner = bash_match.group(1)
        # 使用 fnmatch 做 glob 匹配（处理 * 和 ? 通配符）
        if fnmatch.fnmatch(cmd, inner):
            return True
        # 兼容：去掉尾部 * 和空格做前缀匹配
        if inner.endswith("*"):
            prefix = inner.rstrip(" *")
            if cmd.startswith(prefix):
                return True
    return False


def _is_gitignored(path: Path) -> bool:
    """路径是否被 .gitignore 管理（如用户运行时的 scripts/data/portfolio.json）。"""
    try:
        rel = path.resolve().relative_to(PKG_ROOT.resolve())
    except ValueError:
        return False
    try:
        proc = subprocess.run(
            ["git", "-C", str(PKG_ROOT), "check-ignore", "-q", "--", str(rel)],
            capture_output=True,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def check_path_exists(path_str, skill_dir):
    """检查 Read(...) 路径是否实际存在。

    路径格式可能是：
      //<user>/...  (绝对路径)
      ../_shared/...     (相对路径)

    例外：被 .gitignore 管理且父目录存在的运行时文件（如用户私有
    ``scripts/data/portfolio.json``）在干净 checkout 中本就不存在，视为有效路径，
    避免把“运行时生成”误报成 allowed-tools 缺失；普通缺失路径仍报错。
    """
    if path_str.startswith("//"):
        # 双斜杠开头的绝对路径，去掉一个 /
        p = Path(path_str[1:])
    elif path_str.startswith("/"):
        p = Path(path_str)
    else:
        # ./ 开头的路径是项目根目录相对路径，不是 skill 目录相对路径
        p = PKG_ROOT / path_str

    # 通配符路径（如 skills/**）不做检查
    if "*" in str(p) or "**" in str(p):
        return True
    if p.exists():
        return True
    return p.parent.exists() and _is_gitignored(p)


def main():
    parser = argparse.ArgumentParser(description="SKILL.md vs settings.json 自审计")
    parser.add_argument("--ci", action="store_true", help="CI 模式：有遗漏时 exit 1")
    parser.add_argument(
        "--strict-frontmatter",
        action="store_true",
        help="frontmatter 缺授权也视为错误（默认仅警告）",
    )
    args = parser.parse_args()

    allow_patterns = load_settings()
    if not allow_patterns:
        print("❌ 无法加载 settings.json 或 allow 列表为空")
        if args.ci:
            sys.exit(1)
        return

    errors = []
    warnings = []
    ok_count = 0

    # 遍历所有 SKILL.md
    skill_files = sorted(SKILLS_DIR.glob("*/SKILL.md"))
    if not skill_files:
        print("⚠️  未找到任何 SKILL.md")
        return

    for skill_md in skill_files:
        skill_name = skill_md.parent.name
        cmds, reads = parse_skill_commands(skill_md)
        fm_patterns = parse_frontmatter_patterns(skill_md)

        for cmd in cmds:
            if not match_command_to_allow(cmd, allow_patterns):
                errors.append(f"  ❌ [{skill_name}] {cmd}")
                continue
            # settings 已授权：再查 skill 自身 frontmatter 的预授权是否同步声明
            if fm_patterns and not match_command_to_allow(cmd, fm_patterns):
                msg = f"  ⚠️  [{skill_name}] settings 已授权但 frontmatter 缺失: {cmd}"
                if args.strict_frontmatter:
                    errors.append(msg)
                else:
                    warnings.append(msg)
                continue
            ok_count += 1

        for path_str in reads:
            if not check_path_exists(path_str, skill_md.parent):
                # 只报 Read() 中的非通配符路径
                errors.append(f"  ❌ [{skill_name}] Read({path_str}) 路径不存在")

    # 检查 allow 列表重复
    seen = set()
    for p in allow_patterns:
        if p in seen:
            warnings.append(f"  ⚠️  重复条目: {p}")
        seen.add(p)

    # 输出报告
    print("=" * 60)
    print("SKILL.md vs settings.json 自审计报告")
    print("=" * 60)
    print(f"✅ 匹配通过: {ok_count} 条命令")
    print(f"❌ 发现问题: {len(errors)} 条")
    if warnings:
        print(f"⚠️  警告: {len(warnings)} 条")

    if errors:
        print("\n--- 缺失的 allowed-tools ---")
        for e in errors:
            print(e)

    if warnings:
        print("\n--- 警告 ---")
        for w in warnings:
            print(w)

    if errors:
        print("\n💡 修复方法: 在 .claude/settings.json 的 permissions.allow 中添加以上条目")
        if args.ci:
            sys.exit(1)
    else:
        print("\n✅ 全部通过，无遗漏。")


if __name__ == "__main__":
    main()
