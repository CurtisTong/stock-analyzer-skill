"""sync_ci_precommit.py 的单元测试（review 2026-11-30 §13.5-4 / A-11）。

覆盖：真实仓库三入口门禁一致（ci.yml checks ↔ pre-commit ↔ release validate）、
新补齐的 hook 已登记、以及「漏 hook / 命令漂移 / release 漏门禁」能被检出。

第八轮（§19.6-1）追加：CI-only 白名单（``CI_ONLY_GATES``）语义——
合法 CI-only 通过、CI 缺失/误入 pre-commit/release 失败、白名单与三入口表互斥、
白名单外的门禁仍强制三入口一致且未登记的新门禁会被完整性校验拦截。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("sync_ci_precommit", _REPO / "scripts" / "dev" / "sync_ci_precommit.py")
sync = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sync)

_GATE_FIXTURE = {
    "ci": """jobs:
  checks:
    steps:
      - name: 版本一致性检查
        run: python3 scripts/dev/sync_version.py --check
""",
    "precommit": """repos:
  - repo: local
    hooks:
      - id: sync-version
        entry: python3 scripts/dev/sync_version.py --check
""",
    "release": """jobs:
  validate:
    steps:
      - name: 发版前门禁：版本一致性
        run: python3 scripts/dev/sync_version.py --check
""",
}

# CI-only 白名单门禁（当前唯一成员 coverage_trend）在测试夹具中的最小三件套。
_CI_ONLY_KEY = "coverage_trend"
_CI_ONLY_STEP = sync.CI_ONLY_GATES[_CI_ONLY_KEY]["step"]
_CI_ONLY_COMMAND = "python3 scripts/dev/coverage_check.py --check"
_CI_ONLY_FIXTURE = {
    "ci": f"""jobs:
  checks:
    steps:
      - name: "{_CI_ONLY_STEP}"
        run: {_CI_ONLY_COMMAND}
""",
    "precommit": "repos: []\n",
    "release": "jobs: {}\n",
}


def _write_fixture(tmp_path: Path, *, ci: str, precommit: str, release: str) -> tuple[Path, Path, Path]:
    ci_file = tmp_path / "ci.yml"
    pre_file = tmp_path / ".pre-commit-config.yaml"
    release_file = tmp_path / "release.yml"
    ci_file.write_text(ci, encoding="utf-8")
    pre_file.write_text(precommit, encoding="utf-8")
    release_file.write_text(release, encoding="utf-8")
    return ci_file, pre_file, release_file


class TestRealRepoParity:
    def test_repo_ci_precommit_release_in_sync(self):
        """HEAD 上三入口门禁必须一致（新门禁只加 CI 不加 pre-commit/release 即红）。"""
        assert sync.check() == 0

    def test_new_gate_hooks_are_registered(self):
        hooks = sync.load_precommit_hooks()
        for hook_id in (
            "check-changelog",
            "lint-silent-excepts",
            "check-docs-links",
            "check-doc-numbers",
        ):
            assert hook_id in hooks, f"pre-commit 缺 hook {hook_id}"

    def test_release_covers_all_ci_gates(self):
        assert sync.check_release_coverage() == []

    def test_repo_ci_only_gates_in_sync(self):
        """真实仓库的 CI-only 白名单：CI 存在、未误入 pre-commit/release、理由非空。"""
        assert sync.check_ci_only_gates() == []
        for gate_key, spec in sync.CI_ONLY_GATES.items():
            assert spec["step"], f"{gate_key} 缺 step"
            assert spec["reason"].strip(), f"{gate_key} 缺 reason（必须写明不能三入口的理由）"

    def test_repo_all_gate_steps_registered(self):
        """checks job 的阻断门禁命令必须全部登记（三入口或 CI-only 白名单）。"""
        assert sync.check_gate_registration() == []


class TestGateDriftDetection:
    def test_missing_precommit_hook_is_detected(self, tmp_path):
        precommit = """repos:
  - repo: local
    hooks: []
"""
        ci_file, pre_file, _release = _write_fixture(
            tmp_path,
            ci=_GATE_FIXTURE["ci"],
            precommit=precommit,
            release=_GATE_FIXTURE["release"],
        )
        errors = sync.check_gate_parity(ci_file, pre_file)
        assert any("pre-commit 缺少 hook「sync-version」" in error for error in errors)

    def test_flag_drift_is_detected(self, tmp_path):
        precommit = """repos:
  - repo: local
    hooks:
      - id: sync-version
        entry: python3 scripts/dev/sync_version.py --strict
"""
        ci_file, pre_file, _release = _write_fixture(
            tmp_path,
            ci=_GATE_FIXTURE["ci"],
            precommit=precommit,
            release=_GATE_FIXTURE["release"],
        )
        errors = sync.check_gate_parity(ci_file, pre_file)
        assert any("命令不一致" in error for error in errors)

    def test_release_missing_gate_is_detected(self, tmp_path):
        release = """jobs:
  validate:
    steps:
      - name: 发版前门禁：无版本检查
        run: echo skip
"""
        ci_file, _pre_file, release_file = _write_fixture(
            tmp_path,
            ci=_GATE_FIXTURE["ci"],
            precommit=_GATE_FIXTURE["precommit"],
            release=release,
        )
        errors = sync.check_release_coverage(ci_file, release_file)
        assert any("validate 未覆盖 CI 门禁「版本一致性检查」" in error for error in errors)

    def test_matching_fixture_has_no_gate_errors(self, tmp_path):
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=_GATE_FIXTURE["ci"],
            precommit=_GATE_FIXTURE["precommit"],
            release=_GATE_FIXTURE["release"],
        )
        assert sync.check_release_coverage(ci_file, release_file) == []
        gate_errors = sync.check_gate_parity(ci_file, pre_file)
        # 测试夹具只声明了 1 条门禁，其余 10 条按设计报「CI checks 缺少 step」；
        # 这里断言已声明的这条不报错即可。
        assert not any("sync-version" in error for error in gate_errors)


class TestSignatureExtraction:
    def test_signature_extraction_ignores_comments(self):
        text = "python3 scripts/dev/lint_silent_excepts.py --strict\n# python3 scripts/dev/example.py --check\n"
        signatures = sync._extract_gate_signatures(text)
        assert signatures == [("scripts/dev/lint_silent_excepts.py", ("--strict",))]

    def test_signature_extraction_keeps_multiple_flags_sorted(self):
        signatures = sync._extract_gate_signatures("python3 scripts/dev/gen_script_catalog.py --check --verbose")
        assert signatures == [("scripts/dev/gen_script_catalog.py", ("--check", "--verbose"))]


class TestCiOnlyGateWhitelist:
    """CI-only 白名单（§19.6-1）：合法通过、CI 缺失/误入其他入口/表冲突时失败。"""

    def test_valid_ci_only_fixture_passes(self, tmp_path):
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=_CI_ONLY_FIXTURE["ci"],
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=_CI_ONLY_FIXTURE["release"],
        )
        assert sync.check_ci_only_gates(ci_file, pre_file, release_file) == []

    def test_missing_ci_only_step_is_detected(self, tmp_path):
        ci = """jobs:
  checks:
    steps:
      - name: 其他门禁
        run: python3 scripts/dev/sync_version.py --check
"""
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=ci,
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=_CI_ONLY_FIXTURE["release"],
        )
        errors = sync.check_ci_only_gates(ci_file, pre_file, release_file)
        assert any("找不到 step" in error and _CI_ONLY_KEY in error for error in errors)

    def test_ci_only_step_without_gate_flag_is_detected(self, tmp_path):
        ci = f"""jobs:
  checks:
    steps:
      - name: "{_CI_ONLY_STEP}"
        run: python3 scripts/dev/coverage_check.py
"""
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=ci,
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=_CI_ONLY_FIXTURE["release"],
        )
        errors = sync.check_ci_only_gates(ci_file, pre_file, release_file)
        assert any("缺少阻断参数" in error for error in errors)

    def test_ci_only_command_in_release_is_detected(self, tmp_path):
        release = f"""jobs:
  validate:
    steps:
      - name: 发版前门禁：覆盖率趋势（误入）
        run: {_CI_ONLY_COMMAND}
"""
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=_CI_ONLY_FIXTURE["ci"],
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=release,
        )
        errors = sync.check_ci_only_gates(ci_file, pre_file, release_file)
        assert any("误入 release.yml" in error for error in errors)

    def test_ci_only_command_in_precommit_is_detected(self, tmp_path):
        precommit = f"""repos:
  - repo: local
    hooks:
      - id: coverage-trend
        entry: {_CI_ONLY_COMMAND}
"""
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=_CI_ONLY_FIXTURE["ci"],
            precommit=precommit,
            release=_CI_ONLY_FIXTURE["release"],
        )
        errors = sync.check_ci_only_gates(ci_file, pre_file, release_file)
        assert any("误入 pre-commit hook「coverage-trend」" in error for error in errors)

    def test_ci_only_and_three_entry_tables_are_mutually_exclusive(self, tmp_path, monkeypatch):
        ci_file, pre_file, release_file = _write_fixture(
            tmp_path,
            ci=_CI_ONLY_FIXTURE["ci"],
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=_CI_ONLY_FIXTURE["release"],
        )
        monkeypatch.setitem(sync.GATE_STEP_TO_HOOK, _CI_ONLY_STEP, "fake-hook")
        errors = sync.check_ci_only_gates(ci_file, pre_file, release_file)
        assert any("同时登记在 GATE_STEP_TO_HOOK 与 CI_ONLY_GATES" in error for error in errors)


class TestGateRegistration:
    """门禁登记完整性：checks job 的阻断命令必须登记，白名单不能成为漏登记的旁路。"""

    def test_unregistered_ci_gate_is_detected(self, tmp_path):
        ci = """jobs:
  checks:
    steps:
      - name: 新增但未登记的门禁
        run: python3 scripts/dev/brand_new_gate.py --check
"""
        ci_file, _pre_file, _release_file = _write_fixture(
            tmp_path,
            ci=ci,
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=_CI_ONLY_FIXTURE["release"],
        )
        errors = sync.check_gate_registration(ci_file)
        assert any("未登记" in error and "brand_new_gate.py" in error for error in errors)

    def test_registered_and_ci_only_gates_are_accepted(self, tmp_path):
        ci = f"""jobs:
  checks:
    steps:
      - name: 版本一致性检查
        run: python3 scripts/dev/sync_version.py --check
      - name: "{_CI_ONLY_STEP}"
        run: {_CI_ONLY_COMMAND}
"""
        ci_file, _pre_file, _release_file = _write_fixture(
            tmp_path,
            ci=ci,
            precommit=_CI_ONLY_FIXTURE["precommit"],
            release=_CI_ONLY_FIXTURE["release"],
        )
        assert sync.check_gate_registration(ci_file) == []

    def test_non_whitelisted_gate_still_requires_three_entries(self, tmp_path, monkeypatch):
        """白名单外的门禁：未登记直接红；登记后仍必须 pre-commit/release 齐全。"""
        step = "新增三入口门禁"
        ci = f"""jobs:
  checks:
    steps:
      - name: {step}
        run: python3 scripts/dev/brand_new_gate.py --check
"""
        precommit = """repos:
  - repo: local
    hooks: []
"""
        release = """jobs:
  validate:
    steps:
      - name: 占位
        run: echo skip
"""
        ci_file, pre_file, release_file = _write_fixture(tmp_path, ci=ci, precommit=precommit, release=release)
        assert any("未登记" in error for error in sync.check_gate_registration(ci_file))

        monkeypatch.setitem(sync.GATE_STEP_TO_HOOK, step, "brand-new-gate")
        assert any(
            "pre-commit 缺少 hook「brand-new-gate」" in error for error in sync.check_gate_parity(ci_file, pre_file)
        )
        assert any(
            "validate 未覆盖 CI 门禁「新增三入口门禁」" in error
            for error in sync.check_release_coverage(ci_file, release_file)
        )
