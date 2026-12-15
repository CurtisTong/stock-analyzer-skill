"""``scripts/dev/release.py`` 一键发版脚本的单元测试。

只测纯函数 / 小范围文件写入，不跑真实 git 流程（发版动作本身由 release workflow
的 validate 门禁兜底）。重点是两件事：

1. 版本 / CHANGELOG / 日期等纯逻辑不回归；
2. ``release_gates()`` 与 ``.github/workflows/release.yml`` 的 validate 命令保持同源——
   两边一旦漂移，「本地全绿、CI 红」就会重演。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from dev import release as rel

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.36.0", (1, 36, 0)),
        ("v1.36.0", (1, 36, 0)),
        (" 2.0.13 ", (2, 0, 13)),
    ],
)
def test_parse_version_accepts_semver(text, expected):
    assert rel.parse_version(text) == expected


@pytest.mark.parametrize("text", ["1.36", "1.36.0.1", "v1.x.0", "release-1.36.0", ""])
def test_parse_version_rejects_invalid(text):
    with pytest.raises(ValueError):
        rel.parse_version(text)


def test_is_newer_uses_semver_order():
    assert rel.is_newer("1.36.0", "1.35.0")
    assert rel.is_newer("2.0.0", "1.99.99")
    assert not rel.is_newer("1.35.0", "1.35.0")
    assert not rel.is_newer("1.34.9", "1.35.0")


def test_latest_changelog_version_skips_unreleased():
    text = "# Changelog\n\n## [Unreleased] - 待发版\n\n- x\n\n## [1.36.0] - 2026-12-10\n\n- y\n"
    assert rel.latest_changelog_version(text) == "1.36.0"


def test_latest_changelog_version_returns_none_without_version_section():
    assert rel.latest_changelog_version("# Changelog\n\n## [Unreleased]\n") is None


def test_replace_package_version_keeps_formatting_and_only_first_field():
    text = '{\n  "name": "demo",\n  "version": "1.35.0",\n  "nested": {"version": "9.9.9"}\n}\n'

    replaced = rel.replace_package_version(text, "1.36.0")

    data = json.loads(replaced)
    assert data["version"] == "1.36.0"
    assert data["nested"]["version"] == "9.9.9", "只应替换顶层 version 字段"
    assert replaced.startswith('{\n  "name": "demo",\n  "version": "1.36.0",')


def test_replace_package_version_raises_when_field_missing():
    with pytest.raises(rel.ReleaseError):
        rel.replace_package_version('{"name": "demo"}', "1.36.0")


def test_sync_release_dates_updates_all_registered_targets(tmp_path, monkeypatch):
    monkeypatch.setattr(rel, "DATE_TARGETS", rel.DATE_TARGETS)  # 保持真实规则表
    (tmp_path / "docs").mkdir()
    files = {
        "README.md": "**v1.35.0** · 2026-12-03 · 最后更新见 CHANGELOG\n",
        "CLAUDE.md": "> 版本：v1.35.0 | 更新日期：2026-12-03\n",
        "docs/product-architecture.md": "> 版本：v1.35.0 | 更新日期：2026-12-03\n",
        "docs/INDEX.md": "> 上次核对：2026-12-03（说明）\n",
    }
    for name, content in files.items():
        (tmp_path / name).write_text(content, encoding="utf-8")

    changed = rel.sync_release_dates(tmp_path, "2026-12-10")

    assert sorted(changed) == sorted(files)
    assert "2026-12-10" in (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "2026-12-10" in (tmp_path / "CLAUDE.md").read_text(encoding="utf-8")
    assert "2026-12-10" in (tmp_path / "docs" / "product-architecture.md").read_text(encoding="utf-8")
    assert "2026-12-10" in (tmp_path / "docs" / "INDEX.md").read_text(encoding="utf-8")
    # 幂等：同一天重跑不再产生改动
    assert rel.sync_release_dates(tmp_path, "2026-12-10") == []


def test_sync_release_dates_skips_missing_files(tmp_path):
    assert rel.sync_release_dates(tmp_path, "2026-12-10") == []


def test_date_targets_point_to_existing_repo_files():
    """规则表里的路径一旦改名，日期同步会静默跳过 → 发版日期漂移。"""
    for rel_path, _pattern in rel.DATE_TARGETS:
        assert (REPO_ROOT / rel_path).exists(), f"DATE_TARGETS 指向不存在的文件：{rel_path}"


def test_date_targets_regex_matches_real_files_exactly_once():
    """正则必须仍能命中真实文件：匹配不到时 sync_release_dates 静默跳过（日期漂移无人发现）。"""
    for rel_path, pattern in rel.DATE_TARGETS:
        text = (REPO_ROOT / rel_path).read_text(encoding="utf-8")
        matches = pattern.findall(text)
        assert len(matches) == 1, f"{rel_path} 的发版日期正则命中 {len(matches)} 次（应恰好 1 次），规则需同步文件格式"


def test_render_plan_mentions_commit_tag_and_push():
    plan = rel.render_plan("1.36.0", "1.35.0", "2026-12-10", skip_gates=False, no_push=False)
    joined = "\n".join(plan)

    assert "1.35.0 → 1.36.0" in joined
    assert "sync_version.py --version 1.36.0" in joined
    assert "chore(release): 发布 v1.36.0" in joined
    assert "git tag -a v1.36.0" in joined
    assert "git push origin" in joined


def test_render_plan_marks_skip_gates_and_no_push():
    plan = rel.render_plan("1.36.0", "1.35.0", "2026-12-10", skip_gates=True, no_push=True)
    joined = "\n".join(plan)

    assert "跳过发版门禁" in joined
    assert "跳过 git push" in joined


def _workflow_gate_signatures() -> set[str]:
    """从 release.yml validate 的 run 片段里抽取 scripts/dev 命令签名（脚本 + 参数）。"""
    workflow = yaml.safe_load((REPO_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    runs = "\n".join(str(step.get("run", "")) for step in workflow["jobs"]["validate"]["steps"] if step.get("run"))
    signatures: set[str] = set()
    for line in runs.splitlines():
        line = line.strip()
        if line.startswith("python3 scripts/dev/"):
            signatures.add(line[len("python3 ") :])
    return signatures


def test_release_gates_match_workflow_validate_commands():
    """release.py 门禁清单与 release.yml validate 必须**双向完全一致**。

    只断言「release.py ⊆ workflow」时，workflow 新增一条本地没有的门禁会漏检
    （本地全绿、发版红）；反向遗漏同样要拦。
    """
    gates = rel.release_gates()
    assert len(gates) == 12
    local = {" ".join(argv[1:]) for _name, argv in gates}  # 去掉解释器，只比对脚本 + 参数
    workflow = _workflow_gate_signatures()

    assert local - workflow == set(), f"release.py 有、release.yml validate 没有的门禁：{sorted(local - workflow)}"
    assert workflow - local == set(), f"release.yml validate 有、release.py 没有的门禁：{sorted(workflow - local)}"


def test_release_gates_cover_tokenless_and_gate_sync():
    """防漏：发版门禁至少要覆盖版本同步、CHANGELOG 与 CI/pre-commit 对齐三条。"""
    signatures = {" ".join(argv[1:]) for _name, argv in rel.release_gates()}

    assert "scripts/dev/sync_version.py --check" in signatures
    assert "scripts/dev/gen_changelog.py --check" in signatures
    assert "scripts/dev/sync_ci_precommit.py --check" in signatures


def test_ensure_gate_fixtures_creates_missing_but_never_overwrites(tmp_path):
    fixture_dir = tmp_path / "tests" / "fixtures"
    fixture_dir.mkdir(parents=True)
    sample = '{"positions": [], "watchlist": []}'
    (fixture_dir / "portfolio_sample.json").write_text(sample, encoding="utf-8")

    created = rel.ensure_gate_fixtures(tmp_path)

    assert sorted(created) == ["scripts/data/portfolio.json", "scripts/data/portfolio_virtual.json"]
    assert (tmp_path / "scripts/data/portfolio.json").read_text(encoding="utf-8") == sample

    # 已有真实持仓时必须原样保留，绝不能被示例数据覆盖
    real = tmp_path / "scripts/data/portfolio.json"
    real.write_text('{"positions": [{"code": "sh600519"}]}', encoding="utf-8")
    assert rel.ensure_gate_fixtures(tmp_path) == []
    assert "sh600519" in real.read_text(encoding="utf-8")


def test_ensure_gate_fixtures_noop_without_fixture(tmp_path):
    assert rel.ensure_gate_fixtures(tmp_path) == []


def test_npm_latest_blocks_release():
    assert rel.npm_latest_blocks_release("1.35.0", "1.35.0") is True
    assert rel.npm_latest_blocks_release("1.34.0", "1.35.0") is True
    assert rel.npm_latest_blocks_release("1.36.0", "1.35.0") is False
    assert rel.npm_latest_blocks_release("1.36.0", None) is False


def test_npm_latest_blocks_release_ignores_invalid_latest():
    """npm 输出 `undefined` 等非 semver 时降级为「查不到」，不得让预检抛裸 ValueError。"""
    assert rel.npm_latest_blocks_release("1.36.0", "undefined") is False
    assert rel.npm_latest_blocks_release("1.36.0", "latest") is False


def test_npm_latest_version_returns_none_when_npm_missing(monkeypatch):
    monkeypatch.setattr(rel.shutil, "which", lambda _name: None)
    assert rel.npm_latest_version("stock-analyzer-skill") is None


def test_npm_latest_version_reads_stdout(monkeypatch):
    monkeypatch.setattr(rel.shutil, "which", lambda _name: "/usr/bin/npm")
    monkeypatch.setattr(
        rel,
        "run",
        lambda *a, **k: __import__("types").SimpleNamespace(returncode=0, stdout="1.36.0\n", stderr=""),
    )
    assert rel.npm_latest_version("stock-analyzer-skill") == "1.36.0"


def test_npm_latest_version_returns_none_on_failure(monkeypatch):
    monkeypatch.setattr(rel.shutil, "which", lambda _name: "/usr/bin/npm")
    monkeypatch.setattr(
        rel,
        "run",
        lambda *a, **k: __import__("types").SimpleNamespace(returncode=1, stdout="", stderr="network error"),
    )
    assert rel.npm_latest_version("stock-analyzer-skill") is None


def test_npm_latest_version_filters_non_semver(monkeypatch):
    """npm 对缺失 dist-tag 可能输出 `undefined`；非 semver 一律按「查不到」处理。"""
    monkeypatch.setattr(rel.shutil, "which", lambda _name: "/usr/bin/npm")
    for raw in ("undefined", "", "latest"):
        monkeypatch.setattr(
            rel,
            "run",
            lambda *a, _raw=raw, **k: __import__("types").SimpleNamespace(returncode=0, stdout=_raw, stderr=""),
        )
        assert rel.npm_latest_version("stock-analyzer-skill") is None
