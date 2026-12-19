#!/usr/bin/env python3
"""一键发版：bump 版本 → 同步版本/发版日期 → 跑发版门禁 → commit → tag → push。

用法::

    python3 scripts/dev/release.py 1.36.0            # 交互确认后发版（推荐）
    python3 scripts/dev/release.py 1.36.0 --dry-run  # 只打印计划 + 版本同步预览，不写文件
    python3 scripts/dev/release.py 1.36.0 --yes      # 无人值守（CI / 非交互终端）
    python3 scripts/dev/release.py 1.36.0 --no-push  # 只本地 commit + tag，不推送

发布链路（与 ``.github/workflows/release.yml``、``docs/release-process.md`` 同源）：

  1. 先把 CHANGELOG 的 ``[Unreleased]`` 段整理成 ``## [X.Y.Z] - YYYY-MM-DD`` 并提交
     （``sync_version.py --check`` 要求「最新数字版本段 == package.json 版本」，
     本脚本会在动任何文件之前预检，缺段直接退出）；
  2. 本脚本按顺序执行：package.json bump → ``sync_version.py --version`` →
     ``sync_skill_test_versions.py``（写模式）→ 同步发版日期（README / CLAUDE.md /
     product-architecture / INDEX）→ 全部门禁（与 release.yml validate 同源）→ ``git add -u`` →
     ``chore(release): 发布 vX.Y.Z`` → annotated tag → push main + tag；
  3. push tag 触发 GitHub Actions 发布（npm Trusted Publishing + GitHub Release）。

为什么要它：历史上发版靠 README 里 6 条手工命令，v1.34.0 就因为漏同步一个测试常量
被 release validate 拦下（tag 已推、npm 发布失败）。把顺序和门禁固化成一个入口，
减少「漏一步」的概率；失败会回滚本次写入的版本文件并提示原因。

注意：
  - 只 stage 已跟踪文件的修改（``git add -u``），不会把工作区未跟踪文件带进发版提交；
  - 不负责 npm 登录 / token：npm 发布由 GitHub Actions 的 OIDC Trusted Publishing 完成，
    兜底才用仓库 Secret ``NPM_TOKEN``（见发布手册）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import subprocess
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
CHANGELOG_VERSION_RE = re.compile(r"(?m)^## \[(?P<ver>\d+\.\d+\.\d+)\]")


class ReleaseError(RuntimeError):
    """发版前置条件或步骤失败（面向用户的可读错误）。"""


# ──────────────────────────────────────────────────────────────
# 纯函数（可单测，不碰 git / 文件系统）
# ──────────────────────────────────────────────────────────────


def parse_version(text: str) -> tuple[int, int, int]:
    """把 ``1.36.0`` / ``v1.36.0`` 解析成 (1, 36, 0)；非法格式抛 ValueError。"""
    cleaned = text.strip()
    if cleaned.startswith("v"):
        cleaned = cleaned[1:]
    match = SEMVER_RE.match(cleaned)
    if not match:
        raise ValueError(f"版本号格式非法：{text!r}（应为 X.Y.Z，如 1.36.0）")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_newer(target: str, current: str) -> bool:
    """target 是否严格大于 current（SemVer 三段比较）。"""
    return parse_version(target) > parse_version(current)


def latest_changelog_version(text: str) -> str | None:
    """返回 CHANGELOG 里第一个「数字版本段」的版本号（跳过 [Unreleased]）。"""
    match = CHANGELOG_VERSION_RE.search(text)
    return match.group("ver") if match else None


def replace_package_version(text: str, version: str) -> str:
    """把 package.json 文本里的 ``"version": "..."`` 替换为指定版本（只改第一处）。"""
    new_text, count = re.subn(
        r'(?m)^(?P<prefix>\s*"version"\s*:\s*")[^"]+(?P<suffix>")',
        rf"\g<prefix>{version}\g<suffix>",
        text,
        count=1,
    )
    if count != 1:
        raise ReleaseError('package.json 中未找到 "version" 字段，无法 bump 版本')
    return new_text


def render_plan(version: str, current: str, date: str, *, skip_gates: bool, no_push: bool) -> list[str]:
    """生成 dry-run 时展示的步骤清单（与真实执行顺序保持一致）。"""
    steps = [
        f"package.json 版本：{current} → {version}",
        f"同步版本到全部声明式目标：python3 scripts/dev/sync_version.py --version {version}",
        "同步 SKILL.md 版本与测试常量：python3 scripts/dev/sync_skill_test_versions.py",
        f"同步发版日期（README / CLAUDE.md / product-architecture / INDEX）→ {date}",
    ]
    if skip_gates:
        steps.append("⚠️ 跳过发版门禁（--skip-gates）")
    else:
        steps.append(f"跑 {len(release_gates())} 条发版门禁（与 release.yml validate 同源）")
    steps.append(f'git commit -m "chore(release): 发布 v{version}"')
    steps.append(f'git tag -a v{version} -m "Release v{version}"')
    if no_push:
        steps.append("（--no-push）跳过 git push，仅保留本地 commit + tag")
    else:
        steps.append(f"git push origin <当前分支> && git push origin v{version}（触发 release workflow）")
    return steps


# ──────────────────────────────────────────────────────────────
# 子进程 / git 封装
# ──────────────────────────────────────────────────────────────


def run(
    cmd: list[str], *, check: bool = True, cwd: Path = PKG_ROOT, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    """执行命令并捕获输出；check=True 时非零退出抛 ReleaseError（带输出尾部）。"""
    proc = subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True, check=False, timeout=timeout)
    if check and proc.returncode != 0:
        detail = (proc.stdout + proc.stderr).strip()
        tail = "\n".join(detail.splitlines()[-25:])
        raise ReleaseError(f"命令失败（rc={proc.returncode}）：{' '.join(cmd)}\n{tail}")
    return proc


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return run(["git", *args], check=check)


def current_branch() -> str:
    return git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def tracked_changes() -> list[str]:
    """已跟踪文件的未提交修改（不含未跟踪文件；发版提交只用 git add -u）。"""
    out = git("status", "--porcelain", "--untracked-files=no").stdout
    return [line for line in out.splitlines() if line.strip()]


def tag_exists_locally(tag: str) -> bool:
    return git("rev-parse", "-q", "--verify", f"refs/tags/{tag}", check=False).returncode == 0


def tag_exists_on_remote(tag: str) -> bool | None:
    """查远端是否已有该 tag；网络不可用时返回 None（调用方降级为警告）。"""
    proc = git("ls-remote", "--tags", "origin", f"refs/tags/{tag}", check=False)
    if proc.returncode != 0:
        return None
    return bool(proc.stdout.strip())


def remote_main_behind() -> int | None:
    """本地 main 落后 origin/main 的提交数；fetch/网络失败时返回 None。"""
    if git("fetch", "origin", "main", check=False).returncode != 0:
        return None
    proc = git("rev-list", "--count", "HEAD..origin/main", check=False)
    if proc.returncode != 0:
        return None
    try:
        return int(proc.stdout.strip() or "0")
    except ValueError:
        return None


def repo_slug() -> str:
    """从 origin URL 解析 owner/repo（https 或 ssh 形式）。"""
    proc = git("remote", "get-url", "origin", check=False)
    url = proc.stdout.strip()
    match = re.search(r"github\.com[:/](?P<slug>[\w.-]+/[\w.-]+?)(?:\.git)?$", url)
    if not match:
        raise ReleaseError(f"无法从 origin URL 解析 owner/repo：{url!r}")
    return match.group("slug")


def npm_latest_version(package_name: str) -> str | None:
    """查询 npm 上的 dist-tag latest；npm 不可用/离线/输出非 semver 时返回 None。"""
    if shutil.which("npm") is None:
        return None
    try:
        proc = run(["npm", "view", package_name, "dist-tags.latest"], check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    latest = proc.stdout.strip()
    # npm 对缺失 dist-tag 可能输出空串或 "undefined"，非 semver 一律降级为「查不到」
    if not SEMVER_RE.match(latest):
        return None
    return latest


def npm_latest_blocks_release(target: str, latest: str | None) -> bool:
    """目标版本不高于 npm latest 时禁止发布：补发旧版本不得让 latest dist-tag 回退。

    非法的 latest 值按「查不到」处理（返回 False），不得让预检抛裸 ValueError。
    """
    if not latest:
        return False
    try:
        return not is_newer(target, latest)
    except ValueError:
        return False


# ──────────────────────────────────────────────────────────────
# 版本 / 日期写入
# ──────────────────────────────────────────────────────────────


def read_package_version(root: Path = PKG_ROOT) -> str:
    import json

    return str(json.loads((root / "package.json").read_text(encoding="utf-8"))["version"])


def read_package_name(root: Path = PKG_ROOT) -> str:
    import json

    return str(json.loads((root / "package.json").read_text(encoding="utf-8"))["name"])


def bump_package_version(root: Path, version: str) -> None:
    pkg = root / "package.json"
    pkg.write_text(replace_package_version(pkg.read_text(encoding="utf-8"), version), encoding="utf-8")


# 发版日期目标：(相对路径, 正则) —— 只改日期分组，版本号由 sync_version.py 负责。
# 这些文件不在 sync_version 的 version 目标或只同步版本不同步日期，历史上靠手工改，
# 漏改会让 README footer / 文档头停留在旧日期（v1.34.0 发版时的实际漏项）。
DATE_TARGETS: list[tuple[str, re.Pattern[str]]] = [
    ("README.md", re.compile(r"(\*\*v\d+\.\d+\.\d+\*\* · )(\d{4}-\d{2}-\d{2})")),
    ("CLAUDE.md", re.compile(r"(> 版本：v\d+\.\d+\.\d+ \| 更新日期：)(\d{4}-\d{2}-\d{2})")),
    ("docs/product-architecture.md", re.compile(r"(版本：v\d+\.\d+\.\d+ \| 更新日期：\s*)(\d{4}-\d{2}-\d{2})")),
    ("docs/INDEX.md", re.compile(r"(上次核对：)(\d{4}-\d{2}-\d{2})")),
]


def sync_release_dates(root: Path, date: str) -> list[str]:
    """把各文档的「发版日期」刷成 date，返回实际改动的文件列表（幂等）。"""
    changed: list[str] = []
    for rel_path, pattern in DATE_TARGETS:
        path = root / rel_path
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new_text, count = pattern.subn(rf"\g<1>{date}", text)
        if count and new_text != text:
            path.write_text(new_text, encoding="utf-8")
            changed.append(rel_path)
    return changed


# ──────────────────────────────────────────────────────────────
# 发版门禁（与 release.yml validate 同源；新增门禁请两边一起加）
# ──────────────────────────────────────────────────────────────


def release_gates() -> list[tuple[str, list[str]]]:
    """返回 [(可读名称, argv)]；命令签名与 release.yml 的 validate 逐条对齐。"""
    py = sys.executable
    return [
        ("版本文件一致性", [py, "scripts/dev/sync_version.py", "--check"]),
        ("contracts schema", [py, "scripts/dev/validate_contracts.py"]),
        ("SKILL.md 版本与测试常量", [py, "scripts/dev/sync_skill_test_versions.py", "--check"]),
        ("skill 数量三处一致", [py, "scripts/dev/sync_skill_count.py", "--check"]),
        ("CHANGELOG [Unreleased] 唯一", [py, "scripts/dev/gen_changelog.py", "--check"]),
        ("allowed-tools 自审计", [py, "scripts/dev/check_allowed_tools.py", "--ci"]),
        ("Skill 调度契约自审计", [py, "scripts/dev/check_skill_orchestration.py", "--ci"]),
        ("触发评估数据集校验", [py, "scripts/dev/eval_skill_triggers.py", "--check-dataset"]),
        ("定时调度槽位文档校验", [py, "scripts/dev/gen_scheduling_docs.py", "--check"]),
        ("脚本目录受管区域", [py, "scripts/dev/gen_script_catalog.py", "--check"]),
        ("命令契约 commands.json", [py, "scripts/dev/gen_script_catalog.py", "--check-json"]),
        ("静默吞错 lint", [py, "scripts/dev/lint_silent_excepts.py", "--strict"]),
        ("文档索引相对链接", [py, "scripts/dev/check_docs_links.py", "--check"]),
        ("文档声明数字单源", [py, "scripts/dev/check_doc_numbers.py", "--check"]),
        ("CI ↔ pre-commit ↔ release 门禁同步", [py, "scripts/dev/sync_ci_precommit.py", "--check"]),
    ]


def ensure_gate_fixtures(root: Path = PKG_ROOT) -> list[str]:
    """为门禁准备 gitignore 的本地 fixture（只在缺失时创建，绝不覆盖真实持仓）。

    与 ``.github/actions/setup-test`` / pre-commit 的 check-allowed-tools 写入口径一致：
    ``scripts/data/portfolio.json`` 在 .gitignore 中，干净 checkout / 新 clone 上不存在，
    而 ``check_allowed_tools.py --ci`` 会校验 SKILL.md 声明的 Read 路径存在性。
    """
    fixture = root / "tests" / "fixtures" / "portfolio_sample.json"
    if not fixture.exists():
        return []
    data_dir = root / "scripts" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    created: list[str] = []
    for name in ("portfolio.json", "portfolio_virtual.json"):
        target = data_dir / name
        if target.exists():
            continue
        target.write_bytes(fixture.read_bytes())
        created.append(str(target.relative_to(root)))
    return created


def run_gates() -> list[str]:
    """顺序跑发版门禁；返回失败门禁名列表（空 = 全绿）。"""
    created = ensure_gate_fixtures()
    for rel_path in created:
        print(f"  ℹ️  已从 fixture 创建本地门禁数据：{rel_path}（.gitignore，不会进提交）")
    failures: list[str] = []
    for name, argv in release_gates():
        print(f"  ▶ {name} ...", flush=True)
        proc = run(argv, check=False)
        if proc.returncode == 0:
            print(f"    ✓ {name}")
            continue
        failures.append(name)
        detail = (proc.stdout + proc.stderr).strip()
        tail = "\n".join(detail.splitlines()[-20:])
        print(f"    ✗ {name}（rc={proc.returncode}）")
        if tail:
            print(tail)
    return failures


# ──────────────────────────────────────────────────────────────
# 主流程
# ──────────────────────────────────────────────────────────────


def check_python_version() -> None:
    if sys.version_info < (3, 11):
        raise ReleaseError(
            f"需要 Python 3.11+（当前 {sys.version.split()[0]}）。"
            "macOS 自带 python3 通常是 3.9，请用 Homebrew python3.12 或项目 .venv 的解释器。"
        )


def preflight(target: str, *, allow_branch: bool) -> list[str]:
    """发版前置检查；返回可读错误列表（空 = 通过）。只读，不改任何文件。"""
    errors: list[str] = []
    if tracked_changes():
        errors.append("工作区有未提交的已跟踪文件修改，请先 commit / stash 后再发版（未跟踪文件不影响）")
    branch = current_branch()
    if branch != "main" and not allow_branch:
        errors.append(f"当前分支是 {branch}，发版要求在 main 上（确需从其他分支发版加 --allow-branch）")
    behind = remote_main_behind()
    if behind is None:
        print("  ⚠️  无法确认 origin/main 是否领先（fetch 失败），继续但请自行确认已拉取最新 main")
    elif behind > 0:
        errors.append(f"本地 main 落后 origin/main {behind} 个提交（可能是 CHANGELOG bot 提交），先 git pull --ff-only")
    current = read_package_version()
    if not is_newer(target, current):
        errors.append(f"目标版本 {target} 必须大于当前版本 {current}")
    tag = f"v{target}"
    if tag_exists_locally(tag):
        errors.append(f"本地已存在 tag {tag}（一个版本只能发一次；补发/重跑请用 Actions → Release → Run workflow）")
    remote = tag_exists_on_remote(tag)
    if remote is None:
        print(f"  ⚠️  无法检查远端 tag {tag}（网络不可用），push 前请自行确认")
    elif remote:
        errors.append(f"远端已存在 tag {tag}，不能重复发版")
    package_name = read_package_name()
    latest = npm_latest_version(package_name)
    if latest is None:
        print("  ⚠️  无法查询 npm dist-tag latest（npm 未安装/离线），跳过 latest 回退保护")
    elif npm_latest_blocks_release(target, latest):
        errors.append(
            f"npm 上 {package_name} 的 latest 已是 {latest}，目标 {target} 不高于它。"
            "直接发布会把 latest dist-tag 回退到旧版本；请基于远端最新版本 bump，或确认 npm 上版本状态"
        )
    changelog = PKG_ROOT / "CHANGELOG.md"
    if not changelog.exists():
        errors.append("CHANGELOG.md 缺失")
    else:
        latest = latest_changelog_version(changelog.read_text(encoding="utf-8"))
        if latest != target:
            errors.append(
                f"CHANGELOG 最新数字版本段是 [{latest}]，不是目标版本 [{target}]。"
                f"先把 [Unreleased] 整理成 `## [{target}] - YYYY-MM-DD` 段并提交，再跑本脚本"
            )
    return errors


def apply_version_sync(target: str, date: str, *, skip_gates: bool) -> list[str]:
    """执行版本/日期写入 + 门禁；失败时回滚本次修改并抛 ReleaseError。"""
    current = read_package_version()
    print(f"📦 bump package.json：{current} → {target}")
    bump_package_version(PKG_ROOT, target)

    print("🔄 同步版本到全部声明式目标 ...")
    run([sys.executable, "scripts/dev/sync_version.py", "--version", target])

    print("🔄 同步 SKILL.md 版本与测试常量 ...")
    run([sys.executable, "scripts/dev/sync_skill_test_versions.py"])

    changed_dates = sync_release_dates(PKG_ROOT, date)
    print(f"🗓  同步发版日期 → {date}（{len(changed_dates)} 个文件）")

    if skip_gates:
        print("⚠️  已跳过发版门禁（--skip-gates）：仅建议在复跑/应急时使用")
        return changed_dates

    print("🚦 跑发版门禁 ...")
    failures = run_gates()
    if failures:
        print("\n❌ 发版门禁未通过：" + "、".join(failures))
        print("↩️  回滚本次版本文件修改（git checkout -- .）")
        git("checkout", "--", ".", check=False)
        raise ReleaseError("门禁失败，已回滚；修复后重跑本脚本")
    print("✅ 发版门禁全部通过")
    return changed_dates


def commit_and_tag(target: str) -> str:
    """git add -u → commit → annotated tag；返回 tag 名。"""
    git("add", "-u")
    staged = [line for line in git("diff", "--cached", "--name-only").stdout.splitlines() if line.strip()]
    if not staged:
        raise ReleaseError("没有可提交的版本变更（版本/日期都已是目标值？）")
    print(f"🧾 待提交文件 {len(staged)} 个：")
    for name in staged:
        print(f"    {name}")

    subject = f"chore(release): 发布 v{target}"
    git("commit", "-m", subject)
    tag = f"v{target}"
    git("tag", "-a", tag, "-m", f"Release v{target}")
    print(f"✅ 已提交并打 tag：{subject} / {tag}")
    return tag


def push_release(tag: str) -> None:
    branch = current_branch()
    print(f"🚀 推送 {branch} 与 {tag} 到 origin ...")
    git("push", "origin", branch)
    git("push", "origin", tag)
    print("✅ 已推送，GitHub Actions 将开始发布")


def print_next_steps(target: str) -> None:
    package_name = read_package_name()
    try:
        slug: str | None = repo_slug()
    except ReleaseError:
        slug = None
    print()
    print("🎉 发版提交已推送。接下来：")
    if slug:
        print(f"   1. 看发布状态：https://github.com/{slug}/actions/workflows/release.yml")
        print(f"   2. npm 包页面：https://www.npmjs.com/package/{package_name}/v/{target}")
        print(f"   3. GitHub Release：https://github.com/{slug}/releases/tag/v{target}")
    else:
        print(f"   （无法解析 origin 仓库地址）npm 页面：https://www.npmjs.com/package/{package_name}/v/{target}")
    print()
    print("   · npm 发布失败 / 只缺 GitHub Release：用 Actions → Release → Run workflow 补发")
    print("     （输入同一个 tag，npm 已有版本时会自动跳过 publish 只补 Release）")
    print("   · 首次使用 OIDC Trusted Publishing 需在 npmjs.com 包设置里绑定本仓库，见")
    print("     docs/release-process.md")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="一键发版：bump → 门禁 → commit → tag → push")
    parser.add_argument("version", help="目标版本（X.Y.Z，如 1.36.0）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划 + 版本同步预览，不写文件")
    parser.add_argument("--yes", action="store_true", help="跳过交互确认（非交互终端必须显式指定）")
    parser.add_argument("--no-push", action="store_true", help="只本地 commit + tag，不 push")
    parser.add_argument("--skip-gates", action="store_true", help="跳过发版门禁（应急复跑用）")
    parser.add_argument("--allow-branch", action="store_true", help="允许从非 main 分支发版")
    parser.add_argument("--date", help="发版日期（YYYY-MM-DD，默认今天，便于测试/补记录）")
    args = parser.parse_args(argv)

    try:
        check_python_version()
        target = ".".join(str(part) for part in parse_version(args.version))
    except (ValueError, ReleaseError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2

    date = args.date or dt.date.today().isoformat()
    try:
        dt.date.fromisoformat(date)
    except ValueError:
        print(f"❌ --date 格式非法：{date!r}（应为 YYYY-MM-DD）", file=sys.stderr)
        return 2

    print(f"🐾 stock-analyzer-skill 发版：{target}（日期 {date}）")
    errors = preflight(target, allow_branch=args.allow_branch)
    if errors:
        print("❌ 发版前置检查未通过：", file=sys.stderr)
        for error in errors:
            print(f"   - {error}", file=sys.stderr)
        return 2
    print("✅ 前置检查通过")

    if args.dry_run:
        current = read_package_version()
        print("\n📋 dry-run 计划（不写文件、不 commit、不 push）：")
        for index, step in enumerate(
            render_plan(target, current, date, skip_gates=args.skip_gates, no_push=args.no_push), 1
        ):
            print(f"   {index}. {step}")
        print("\n🔍 版本同步预览：")
        preview = run(
            [sys.executable, "scripts/dev/sync_version.py", "--version", target, "--dry-run"],
            check=False,
        )
        print(preview.stdout.rstrip() or preview.stderr.rstrip())
        print("\n💡 dry-run 不跑门禁（版本尚未真正写入）；正式执行会在写入后逐条跑。")
        return 0

    try:
        apply_version_sync(target, date, skip_gates=args.skip_gates)
    except ReleaseError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    if not args.yes:
        if not sys.stdin.isatty():
            print("❌ 非交互终端：确认发版请加 --yes（或先在终端手动跑）", file=sys.stderr)
            git("checkout", "--", ".", check=False)
            return 2
        gate_note = "（⚠️ 已跳过发版门禁）" if args.skip_gates else ""
        answer = input(f"\n确认提交并打 tag v{target} 并发版？{gate_note} [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("已取消；回滚版本文件修改")
            git("checkout", "--", ".", check=False)
            return 1

    try:
        tag = commit_and_tag(target)
        if args.no_push:
            print(f"ℹ️  --no-push：本地已就绪，手动推送：git push origin {current_branch()} && git push origin {tag}")
        else:
            push_release(tag)
            print_next_steps(target)
    except ReleaseError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
