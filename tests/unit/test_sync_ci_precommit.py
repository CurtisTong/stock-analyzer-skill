"""sync_ci_precommit.py 的单元测试（review 2026-11-30 §13.5-4 / A-11）。

覆盖：真实仓库三入口门禁一致（ci.yml checks ↔ pre-commit ↔ release validate）、
新补齐的 hook 已登记、以及「漏 hook / 命令漂移 / release 漏门禁」能被检出。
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
