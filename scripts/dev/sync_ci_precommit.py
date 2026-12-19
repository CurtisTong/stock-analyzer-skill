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
  3. release.yml ``validate`` 是否覆盖上述全部漂移门禁（防止旧 tag 绕过）；
  4. CI-only 门禁白名单（``CI_ONLY_GATES``，review 2026-11-30 §19.6-1，第八轮）：
     依赖同 job 内产物、无法在 pre-commit/release 复刻的门禁（当前仅覆盖率趋势）
     登记在此。校验语义见该常量注释：CI step 必须存在且带门禁参数、不得误入
     pre-commit/release、与 ``GATE_STEP_TO_HOOK`` 互斥；
  5. 门禁登记完整性：ci.yml checks 中任何带门禁参数（``--check``/``--strict``/
     ``--ci``/``--check-json``）的 ``scripts/dev`` 命令，必须登记在
     ``GATE_STEP_TO_HOOK`` 或 ``CI_ONLY_GATES``，否则报错（防止再出现"新门禁只加
     CI、同步工具静默放过"——第七轮覆盖率趋势门禁的漂移就是这么漏的）。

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
    "Skill 调度契约自审计": "check-skill-orchestration",
    "触发评估数据集校验": "check-trigger-eval-dataset",
    "定时调度槽位文档校验": "check-scheduling-docs",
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

# "阻断型门禁"参数集合：用于发现 ci.yml checks 中未登记的新门禁 step。
_GATE_FLAGS = frozenset({"--check", "--strict", "--ci", "--check-json", "--check-dataset"})

# === CI-only 门禁白名单（review 2026-11-30 §19.6-1，第八轮修复）===
# 少数门禁只在 CI checks job 内成立：依赖同一 job 前序 step 生成的产物，
# pre-commit（开发者本机）与 release validate（不跑覆盖率）无法复刻。
# 登记到本白名单后：
#   - 仍要求 ci.yml checks 存在对应 step，且命令带门禁参数（防止 step 被删/改名）；
#   - 不再要求 pre-commit hook 镜像与 release validate 覆盖；
#   - 命令**不得**出现在 pre-commit / release（无产物时 coverage_check 会 skip 成
#     假门禁；确需镜像请移出白名单并登记 GATE_STEP_TO_HOOK，恢复三入口一致性）；
#   - 与 GATE_STEP_TO_HOOK 互斥（同一门禁不能既三入口又 CI-only）。
# 新增条目必须在 reason 里写清"为什么不能三入口"，并同步 docs/developer-guide.md
# 「覆盖率趋势门禁与基线刷新」的登记说明。
#
# 当前唯一成员 coverage_trend（step 名与 ci.yml 保持一字不差）：
#   覆盖率趋势门禁依赖同一 job 前两步生成的 coverage-full.xml / coverage-core.xml。
#   pre-commit 本地没有 XML 产物；release validate 不跑覆盖率、也没有 XML。
#   本机解释器（如 Python 3.15）与 CI（3.11~3.13）的 line-rate 相差可达数 pp，
#   超过 coverage_check.py 的 1.0pp 容差 —— 本地镜像只会产生误报，故仅 CI 入口。
CI_ONLY_GATES: dict[str, dict[str, str]] = {
    "coverage_trend": {
        "step": "覆盖率趋势基线对比（data/coverage_baseline.json，下降 >1pp 阻断）",
        "reason": "依赖同 job 的 coverage XML 产物，pre-commit/release 不适用",
    },
}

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


def _load_ci_checks_runs(ci_file: Path = CI_FILE) -> dict[str, str]:
    """解析 ci.yml ``checks`` job，返回 step name → run 片段（无 run 的 step 忽略）。"""
    data = _load_yaml(ci_file)
    checks = (data.get("jobs") or {}).get("checks") or {}
    runs: dict[str, str] = {}
    for step in checks.get("steps", []) or []:
        name = step.get("name")
        run = step.get("run")
        if name and run:
            runs[name] = run
    return runs


def load_ci_gate_steps(ci_file: Path = CI_FILE) -> dict[str, list[tuple[str, tuple[str, ...]]]]:
    """解析 ci.yml checks job 中已登记的漂移门禁 step → 命令签名列表。"""
    runs = _load_ci_checks_runs(ci_file)
    result: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for step_name in GATE_STEP_TO_HOOK:
        if step_name in runs:
            result[step_name] = _extract_gate_signatures(runs[step_name])
    return result


def load_ci_only_gate_steps(ci_file: Path = CI_FILE) -> dict[str, list[tuple[str, tuple[str, ...]]]]:
    """解析 ci.yml checks job 中 CI-only 白名单门禁 → 命令签名列表（缺失的条目跳过）。"""
    runs = _load_ci_checks_runs(ci_file)
    result: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for gate_key, spec in CI_ONLY_GATES.items():
        run = runs.get(spec["step"])
        if run is not None:
            result[gate_key] = _extract_gate_signatures(run)
    return result


def _load_release_runs(release_file: Path = RELEASE_FILE) -> list[tuple[str, str]]:
    """汇总 release.yml 全部 step 的 (step name, run 片段)，供 release 覆盖度与误入检查复用。"""
    data = _load_yaml(release_file)
    runs: list[tuple[str, str]] = []
    for job in (data.get("jobs") or {}).values():
        for step in job.get("steps", []) or []:
            run = step.get("run")
            if run:
                runs.append((step.get("name") or "<unnamed>", run))
    return runs


def load_release_gate_signatures(release_file: Path = RELEASE_FILE) -> list[tuple[str, tuple[str, ...]]]:
    """汇总 release.yml 全部 ``run`` 片段中的 scripts/dev 命令签名。"""
    signatures: list[tuple[str, tuple[str, ...]]] = []
    for _step_name, run in _load_release_runs(release_file):
        signatures.extend(_extract_gate_signatures(run))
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


def check_ci_only_gates(
    ci_file: Path = CI_FILE,
    pre_commit_file: Path = PRE_COMMIT_FILE,
    release_file: Path = RELEASE_FILE,
) -> list[str]:
    """校验 CI-only 白名单门禁：CI 必须存在且带门禁参数，且不得误入 pre-commit/release。"""
    ci_runs = _load_ci_checks_runs(ci_file)
    pre_hooks = load_precommit_hooks(pre_commit_file)
    release_runs = _load_release_runs(release_file)
    errors: list[str] = []

    for gate_key, spec in CI_ONLY_GATES.items():
        step_name = spec.get("step", "")
        reason = spec.get("reason", "").strip()
        if not step_name or not reason:
            errors.append(f"[CI-only] 白名单「{gate_key}」缺少 step 名或 reason（必须写明不能三入口的理由）")
            continue
        if step_name in GATE_STEP_TO_HOOK:
            errors.append(
                f"[CI-only] 门禁「{gate_key}」同时登记在 GATE_STEP_TO_HOOK 与 CI_ONLY_GATES："
                "同一门禁要么三入口镜像、要么 CI-only，请二选一"
            )
        run = ci_runs.get(step_name)
        if run is None:
            errors.append(
                f"[CI-only] 白名单门禁「{gate_key}」在 ci.yml checks 找不到 step「{step_name}」"
                "（step 被删/改名？请同步 CI_ONLY_GATES）"
            )
            continue
        ci_sigs = _extract_gate_signatures(run)
        if not ci_sigs:
            errors.append(f"[CI-only] 白名单门禁「{gate_key}」step「{step_name}」未解析到 scripts/dev 命令签名")
            continue
        gate_sigs = [sig for sig in ci_sigs if _GATE_FLAGS.intersection(sig[1])]
        if not gate_sigs:
            errors.append(
                f"[CI-only] 白名单门禁「{gate_key}」step「{step_name}」命令缺少阻断参数"
                f"（应为 {'/'.join(sorted(_GATE_FLAGS))} 之一）"
            )
            continue

        for hook_id, hook in pre_hooks.items():
            hook_sigs = _extract_gate_signatures(hook.get("entry", "") or "")
            for signature in gate_sigs:
                if signature in hook_sigs:
                    errors.append(
                        f"[CI-only] 白名单门禁命令「{_signature_text(signature)}」误入 pre-commit hook「{hook_id}」："
                        "本地无 coverage XML 产物，执行只会 skip；确需镜像请移出白名单并登记 GATE_STEP_TO_HOOK"
                    )
        for release_step, release_run in release_runs:
            release_sigs = _extract_gate_signatures(release_run)
            for signature in gate_sigs:
                if signature in release_sigs:
                    errors.append(
                        f"[CI-only] 白名单门禁命令「{_signature_text(signature)}」误入 release.yml step"
                        f"「{release_step}」：validate 不生成 XML，执行只会 skip；如确需发版前跑请移出白名单"
                    )
    return errors


def load_ci_unregistered_gate_steps(ci_file: Path = CI_FILE) -> dict[str, list[tuple[str, tuple[str, ...]]]]:
    """找出 ci.yml checks 中带门禁参数、但未登记到任一登记表的 scripts/dev 命令。"""
    runs = _load_ci_checks_runs(ci_file)
    known_steps = set(GATE_STEP_TO_HOOK) | {spec["step"] for spec in CI_ONLY_GATES.values()}
    result: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
    for step_name, run in runs.items():
        if step_name in known_steps:
            continue
        gate_sigs = [sig for sig in _extract_gate_signatures(run) if _GATE_FLAGS.intersection(sig[1])]
        if gate_sigs:
            result[step_name] = gate_sigs
    return result


def check_gate_registration(ci_file: Path = CI_FILE) -> list[str]:
    """校验 ci.yml checks 的每条阻断门禁命令都已登记（三入口或 CI-only 白名单）。"""
    errors: list[str] = []
    for step_name, signatures in load_ci_unregistered_gate_steps(ci_file).items():
        commands = "、".join(_signature_text(sig) for sig in signatures)
        errors.append(
            f"[登记] CI checks step「{step_name}」含门禁命令（{commands}）但未登记："
            "请登记到 GATE_STEP_TO_HOOK（三入口）或 CI_ONLY_GATES（CI-only + 理由）"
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
    errors += check_ci_only_gates(ci_file, pre_commit_file, release_file)
    errors += check_gate_registration(ci_file)
    errors += check_release_coverage(ci_file, release_file)

    if errors:
        for error in errors:
            print(f"  ✗ {error}", file=sys.stderr)
        print(
            "\n修复方法: 同步 ci.yml checks / .pre-commit-config.yaml local hooks / "
            "release.yml validate 三处门禁命令；新增门禁必须登记到 GATE_STEP_TO_HOOK"
            "（三入口）或 CI_ONLY_GATES（CI-only，必须写 reason）",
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
    ci_only = load_ci_only_gate_steps(ci_file)
    for gate_key, spec in CI_ONLY_GATES.items():
        sigs = ci_only.get(gate_key, [])
        print(f"✓ {gate_key}（CI-only）: {len(sigs)} 条命令仅 CI 入口，未镜像 pre-commit/release —— {spec['reason']}")
    print(
        f"✓ release.yml validate: 已覆盖 {len(ci_steps)} 条三入口漂移门禁"
        f"（CI-only 白名单 {len(CI_ONLY_GATES)} 条豁免）"
    )
    print(f"✓ CI checks 门禁登记完整: {len(ci_steps)} 条三入口 + {len(CI_ONLY_GATES)} 条 CI-only")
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
