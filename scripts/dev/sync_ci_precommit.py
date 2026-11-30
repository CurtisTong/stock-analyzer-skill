#!/usr/bin/env python3
"""CI ↔ pre-commit ↔ release 门禁同步校验工具。

背景（review 2026-11-30 §13.5-4 / reports/role-maint.md A-11）：同一批"防漂移"
门禁在三个入口重复维护，手工复刻极易漂移：

  - ``.github/workflows/ci.yml`` 的 ``checks`` job（PR / main push 的唯一门禁）；
  - ``.pre-commit-config.yaml`` 的 local hooks（开发者提交前）；
  - ``.github/workflows/release.yml`` 的 ``validate`` job（打 tag 发版时）。

历史事故：CI 有 ``lint_silent_excepts --strict`` / ``gen_changelog --check``，pre-commit
却没有；release 只跑 ``sync_version --check`` + ``validate_contracts``，从旧 HEAD 打
tag 就能绕过 skill 数量 / catalog / CHANGELOG 段 / 静默吞错等检查。本工具把三份文件
放在一起校验，任一入口的集合缺失或命令漂移都让门禁变红。

校验内容（``--check``；默认同样只做检查，无写回语义）：
  1. 3 条 mypy 白名单命令：ci.yml checks ↔ pre-commit（目标路径列表逐一比对，保持
     2026-11-27 §4.10 的既有契约）；
  2. 漂移门禁命令集合：ci.yml checks 的各 ``--check`` step ↔ pre-commit hook，
     比对「脚本路径 + 参数」签名（``GATE_STEP_TO_HOOK``）；
  3. release.yml ``validate`` 是否覆盖上述全部漂移门禁（防止旧 tag 绕过）。

用法::

    python3 scripts/dev/sync_ci_precommit.py --check
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent

CI_FILE = PKG_ROOT / ".github" / "workflows" / "ci.yml"
PRE_COMMIT_FILE = PKG_ROOT / ".pre-commit-config.yaml"
RELEASE_FILE = PKG_ROOT / ".github" / "workflows" / "release.yml"

# 目标路径形如 scripts/... 或 experts/（裸目录也可，如 experts/）
_RE_PATH = re.compile(r"^(scripts/|experts/)\S*$")

# ci.yml mypy step name → pre-commit hook id 对应表
MYPY_STEP_TO_HOOK = {
    "mypy 类型检查": "mypy-allowlist",
    "mypy CLI 层类型检查": "mypy-cli-layer",
    "mypy experts 层类型检查": "mypy-experts-layer",
}

# ci.yml checks job 的"防漂移门禁" step name → pre-commit hook id。
# 新增一条 CI --check 门禁时必须同时补 pre-commit hook 并登记到本表，否则
# sync_ci_precommit --check 会报「CI 门禁缺少 pre-commit 镜像」。
GATE_STEP_TO_HOOK = {
    "版本一致性检查": "sync-version",
    "SKILL.md 版本与测试常量一致性": "check-skill-test-versions",
    "skill 数量三处一致性校验": "check-skill-count",
    "CHANGELOG [Unreleased] 段唯一性校验": "check-changelog",
    "allowed-tools 自审计": "check-allowed-tools",
    "脚本目录受管区域校验": "check-script-catalog",
    "命令契约 commands.json 校验（LLM 消费产物防腐化）": "check-command-contract",
    "静默吞错 lint（P0-4c：全仓清零后改为阻断）": "lint-silent-excepts",
    "文档索引相对链接校验": "check-docs-links",
    "文档声明数字单源校验": "check-doc-numbers",
    "CI ↔ pre-commit mypy 白名单同步校验": "sync-ci-precommit",
}

# 门禁命令签名 = (脚本路径, 排序后的 --长参数)。用于 ci ↔ pre-commit ↔ release 比对。
_RE_DEV_SCRIPT = re.compile(r"(scripts/dev/[\w./-]+\.py)")
_RE_FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z0-9-]*)")

try:
    import yaml  # PyYAML 为配置加载必需运行时依赖
except ImportError:  # pragma: no cover
    yaml = None


def _extract_paths(text: str) -> list[str]:
    """从命令文本中抽取所有形如 scripts/xxx 或 experts/ 的目标路径（保序）。

    需清洗两类噪声：
      - 注释行（ci.yml run 里以 # 开头的说明，会含 scripts/data/ 字样而误匹配）
      - entry 引号包裹（pre-commit `bash -c '... experts/'` 尾部 `'`）
    """
    paths = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for t in re.split(r"\s+", stripped):
            t = t.strip("'\"")
            t = t.rstrip("，。；：")
            if _RE_PATH.match(t):
                paths.append(t)
    return paths


def _extract_gate_signatures(text: str) -> list[tuple[str, tuple[str, ...]]]:
    """从 shell 片段中抽取 ``scripts/dev/*.py`` 调用签名（脚本 + --长参数）。"""
    signatures: list[tuple[str, tuple[str, ...]]] = []
    for line in text.splitlines():
        code = line.split("#", 1)[0]  # 去掉行尾注释，避免注释里的示例命令误匹配
        scripts = _RE_DEV_SCRIPT.findall(code)
        if not scripts:
            continue
        flags = tuple(sorted(set(_RE_FLAG.findall(code))))
        for script in scripts:
            signatures.append((script, flags))
    return signatures


def _signature_text(signature: tuple[str, tuple[str, ...]]) -> str:
    script, flags = signature
    return " ".join((script, *flags))


def _load_yaml(path: Path) -> dict:
    assert yaml is not None, "需要 PyYAML"
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return data or {}


def load_ci_mypy_steps(ci_file: Path = CI_FILE) -> dict[str, list[str]]:
    """解析 ci.yml 中 3 个 mypy step → 其目标路径列表。"""
    data = _load_yaml(ci_file)
    result: dict[str, list[str]] = {}
    for job in data.get("jobs", {}).values():
        for step in job.get("steps", []):
            name = step.get("name")
            if name in MYPY_STEP_TO_HOOK:
                result[name] = _extract_paths(step.get("run", ""))
    return result


def load_precommit_hooks(pre_commit_file: Path = PRE_COMMIT_FILE) -> dict[str, dict]:
    """解析 .pre-commit-config.yaml，返回 hook id → hook 定义。"""
    data = _load_yaml(pre_commit_file)
    hooks: dict[str, dict] = {}
    for repo in data.get("repos", []):
        for hook in repo.get("hooks", []) or []:
            hook_id = hook.get("id")
            if hook_id:
                hooks[hook_id] = hook
    return hooks


def load_ci_gate_steps(ci_file: Path = CI_FILE) -> dict[str, list[tuple[str, tuple[str, ...]]]]:
    """解析 ci.yml checks job 中已登记的漂移门禁 step → 命令签名列表。"""
    data = _load_yaml(ci_file)
    checks = (data.get("jobs") or {}).get("checks") or {}
    result: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for step in checks.get("steps", []):
        name = step.get("name")
        if name in GATE_STEP_TO_HOOK:
            result[name] = _extract_gate_signatures(step.get("run", ""))
    return result


def load_release_gate_signatures(release_file: Path = RELEASE_FILE) -> list[tuple[str, tuple[str, ...]]]:
    """汇总 release.yml 全部 ``run`` 片段中的 scripts/dev 命令签名。"""
    data = _load_yaml(release_file)
    signatures: list[tuple[str, tuple[str, ...]]] = []
    for job in (data.get("jobs") or {}).values():
        for step in job.get("steps", []) or []:
            signatures.extend(_extract_gate_signatures(step.get("run", "") or ""))
    return signatures


def check_mypy(ci_file: Path = CI_FILE, pre_commit_file: Path = PRE_COMMIT_FILE) -> list[str]:
    """比对 3 条 mypy 命令目标路径一致性，返回错误列表（空 = 一致）。"""
    ci_steps = load_ci_mypy_steps(ci_file)
    pre_hooks = load_precommit_hooks(pre_commit_file)

    if not ci_steps:
        return ["未在 ci.yml 找到 mypy step（名称不匹配？）"]
    if not pre_hooks:
        return ["未在 pre-commit 找到 mypy hook（id 不匹配？）"]

    errors = []
    for step_name in MYPY_STEP_TO_HOOK:
        ci_paths = ci_steps.get(step_name)
        pre_hook = pre_hooks.get(MYPY_STEP_TO_HOOK[step_name])
        pre_paths = _extract_paths(pre_hook.get("entry", "")) if pre_hook else None
        if ci_paths is None or pre_paths is None:
            errors.append(
                f"[mypy] {step_name} 缺失: ci={'有' if ci_paths is not None else '无'} "
                f"pre-commit={'有' if pre_paths is not None else '无'}"
            )
            continue
        if ci_paths != pre_paths:
            only_ci = [p for p in ci_paths if p not in pre_paths]
            only_pre = [p for p in pre_paths if p not in ci_paths]
            diffs = []
            if only_ci:
                diffs.append(f"仅 ci.yml 有: {only_ci}")
            if only_pre:
                diffs.append(f"仅 pre-commit 有: {only_pre}")
            if not diffs:
                diffs.append(f"顺序/重复不同: ci={ci_paths} pre={pre_paths}")
            errors.append(f"[mypy] {step_name} 路径不一致: " + "; ".join(diffs))
    return errors


def check_gate_parity(ci_file: Path = CI_FILE, pre_commit_file: Path = PRE_COMMIT_FILE) -> list[str]:
    """比对 ci.yml checks 漂移门禁 step ↔ pre-commit hook 的命令签名。"""
    ci_steps = load_ci_gate_steps(ci_file)
    pre_hooks = load_precommit_hooks(pre_commit_file)
    errors: list[str] = []
    for step_name, hook_id in GATE_STEP_TO_HOOK.items():
        ci_sigs = ci_steps.get(step_name)
        hook = pre_hooks.get(hook_id)
        if ci_sigs is None:
            errors.append(f"[门禁] CI checks 缺少 step「{step_name}」（ci.yml 被删改？）")
            continue
        if hook is None:
            errors.append(f"[门禁] pre-commit 缺少 hook「{hook_id}」（对应 CI step「{step_name}」）")
            continue
        if not ci_sigs:
            errors.append(f"[门禁] CI step「{step_name}」未解析到 scripts/dev 命令签名")
            continue
        hook_sigs = _extract_gate_signatures(hook.get("entry", "") or "")
        missing_in_hook = [s for s in ci_sigs if s not in hook_sigs]
        extra_in_hook = [s for s in hook_sigs if s not in ci_sigs]
        if missing_in_hook or extra_in_hook:
            detail = []
            if missing_in_hook:
                detail.append("仅 CI 有: " + ", ".join(_signature_text(s) for s in missing_in_hook))
            if extra_in_hook:
                detail.append("仅 pre-commit 有: " + ", ".join(_signature_text(s) for s in extra_in_hook))
            errors.append(f"[门禁] 「{step_name}」↔「{hook_id}」命令不一致: " + "; ".join(detail))
    return errors


def check_release_coverage(ci_file: Path = CI_FILE, release_file: Path = RELEASE_FILE) -> list[str]:
    """校验 release.yml validate 是否覆盖 ci.yml checks 的全部漂移门禁命令。"""
    ci_steps = load_ci_gate_steps(ci_file)
    release_sigs = set(load_release_gate_signatures(release_file))
    errors: list[str] = []
    for step_name in GATE_STEP_TO_HOOK:
        ci_sigs = ci_steps.get(step_name)
        if not ci_sigs:
            continue  # 缺失 step 已由 check_gate_parity 报告
        for signature in ci_sigs:
            if signature not in release_sigs:
                errors.append(
                    f"[release] validate 未覆盖 CI 门禁「{step_name}」命令: "
                    f"{_signature_text(signature)}（旧 tag 可绕过该漂移检查）"
                )
    return errors


def check(
    ci_file: Path = CI_FILE,
    pre_commit_file: Path = PRE_COMMIT_FILE,
    release_file: Path = RELEASE_FILE,
) -> int:
    """执行全部一致性校验。返回 0 一致 / 1 不一致。"""
    errors = check_mypy(ci_file, pre_commit_file)
    errors += check_gate_parity(ci_file, pre_commit_file)
    errors += check_release_coverage(ci_file, release_file)

    if errors:
        for error in errors:
            print(f"  ✗ {error}", file=sys.stderr)
        print(
            "\n修复方法: 同步 ci.yml checks / .pre-commit-config.yaml local hooks / "
            "release.yml validate 三处门禁命令（新增门禁需登记到 GATE_STEP_TO_HOOK）",
            file=sys.stderr,
        )
        return 1

    ci_mypy = load_ci_mypy_steps(ci_file)
    for step_name, hook_id in MYPY_STEP_TO_HOOK.items():
        print(f"✓ {step_name} ↔ {hook_id}: {len(ci_mypy[step_name])} 个路径一致")
    ci_steps = load_ci_gate_steps(ci_file)
    for step_name, hook_id in GATE_STEP_TO_HOOK.items():
        sigs = ci_steps[step_name]
        print(f"✓ {step_name} ↔ {hook_id}: {len(sigs)} 条命令签名一致")
    print(f"✓ release.yml validate: 已覆盖 {len(ci_steps)} 条 CI 漂移门禁")
    return 0


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--check", action="store_true", help="仅检查，不修改（默认行为）")
    parser.parse_args()

    # 该工具无写回语义，统一走 check 逻辑
    return check()


if __name__ == "__main__":
    sys.exit(main())
