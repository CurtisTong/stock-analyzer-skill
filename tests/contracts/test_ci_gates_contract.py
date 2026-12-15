"""工程化门禁反回归契约（review 2026-11-27 §4.10）。

锁定的四件事，任何一条被改回去都会让「CI/本地门禁看起来绿、实际没生效」复发：
1. `.github/actions/setup-test` 不得再跑写模式 sync（否则 --check 门禁恒绿）；
2. `release.yml` 的 github-release 必须允许「npm 已有同版本 → publish skipped」时
   发 Release，且 validate job 必须先跑版本/契约门禁；
3. pre-commit 的 check-allowed-tools 必须自行补齐 gitignore 的 portfolio fixture
   （干净 checkout 不能必然失败），但不得降级校验语义；
4. CHANGELOG 只能有一个 [Unreleased] 段。
"""

from __future__ import annotations

from pathlib import Path

import yaml

PKG_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_yaml(rel_path: str) -> dict:
    return yaml.safe_load((PKG_ROOT / rel_path).read_text(encoding="utf-8"))


def test_setup_test_action_does_not_write_sync_sources():
    """回归：setup-test 在 --check 之前写回版本/数量，门禁就永远绿（P1）。"""
    data = _load_yaml(".github/actions/setup-test/action.yml")
    run_commands = [str(step.get("run", "")) for step in data["runs"]["steps"] if step.get("run")]
    joined = "\n".join(run_commands)

    assert (
        "sync_skill_test_versions.py" not in joined
    ), "setup-test 不得调用 sync_skill_test_versions.py（写模式会掩盖版本漂移）"
    assert (
        "sync_skill_count.py" not in joined
    ), "setup-test 不得调用 sync_skill_count.py（写模式会掩盖 README/CLAUDE 数量漂移）"
    # 只装依赖 + 准备运行时 fixture 是允许的
    assert any("pip install" in cmd for cmd in run_commands)
    assert any("portfolio_sample.json" in cmd for cmd in run_commands), "仍需为测试准备 gitignore 的持仓 fixture"


def test_release_validate_runs_version_and_contract_gates():
    """回归：validate job 不跑版本/契约门禁 → CI 红时打 tag 仍可发布。"""
    data = _load_yaml(".github/workflows/release.yml")
    run_commands = [str(step.get("run", "")) for step in data["jobs"]["validate"]["steps"] if step.get("run")]
    joined = "\n".join(run_commands)
    assert "sync_version.py --check" in joined
    assert "validate_contracts.py" in joined


def test_release_github_release_allows_skipped_publish_when_not_expected():
    """回归：publish skipped（npm 已有同版本）时 Release 永不创建且无失败信号。"""
    data = _load_yaml(".github/workflows/release.yml")
    condition = " ".join(str(data["jobs"]["github-release"]["if"]).split())

    assert "needs.test.result == 'success'" in condition
    assert "needs.publish.result == 'success'" in condition
    assert "needs.publish.result == 'skipped'" in condition
    assert "needs.validate.outputs.should_publish == 'false'" in condition


def test_pre_commit_allowed_tools_hook_prepares_fixture_without_weakening_check():
    """回归：干净 checkout 里 scripts/data/portfolio.json 不存在 → hook 必然失败。"""
    data = _load_yaml(".pre-commit-config.yaml")
    hooks = [hook for repo in data["repos"] for hook in repo.get("hooks", [])]
    hook = next(h for h in hooks if h["id"] == "check-allowed-tools")
    entry = str(hook["entry"])

    assert "portfolio_sample.json" in entry, "hook 必须自行从 fixture 补齐 gitignore 的 portfolio.json"
    assert "check_allowed_tools.py --ci" in entry, "不得削弱校验（仍需 --ci 阻断）"


def test_changelog_has_exactly_one_unreleased_section(monkeypatch):
    """CHANGELOG 只能有一个 [Unreleased] 段（否则 --append 会堆叠到旧段）。"""
    from dev import gen_changelog as gc

    monkeypatch.setattr(gc, "PKG_ROOT", PKG_ROOT)
    assert gc.check_changelog() == []
