"""`scripts/dev/gen_changelog.py` 的 [Unreleased] 段契约与条目级合并回归测试。

背景（review 2026-11-27 §4.10）：
- header 正则只认「## [Unreleased]」或「## [Unreleased] - YYYY-MM-DD」后直接换行，
  真实文件里的「（中文标题）」header 不匹配 → --append 落到文件尾旧段；
- 去重按 "\\n\\n" 切段，而生成块内部没有空行 → 每次追加都整块重加；
- 文件里残留 2 个 [Unreleased] 段时没有门禁拦截。
本文件锁定：当前段优先、条目级去重、幂等 append、--check 唯一性契约。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from dev import gen_changelog as gc

_HEADER_WITH_TITLE = "## [Unreleased] - 2026-11-22（投资 / 用户 / 产品三专家视角文档深度优化）"

_DOC = f"""# Changelog

{_HEADER_WITH_TITLE}

### Fixed
- **stock**: 已存在条目

## [1.33.1] - 2026-11-09

### Added
- 已发布版本内容，不得改动
"""

_SPAWN = "### Fixed\n- **stock**: 新条目\n\n### Documentation\n- **docs**: 新文档\n"


def _write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "CHANGELOG.md"
    path.write_text(content, encoding="utf-8")
    return path


def test_header_with_chinese_title_is_recognized():
    """回归：带中文标题的 header 必须被识别（旧正则不匹配，会落到旧段）。"""
    assert gc.count_unreleased_headers(_DOC) == 1
    match = gc.UNRELEASED_HEADER_RE.search(_DOC)
    assert match is not None
    assert match.group(0).rstrip("\n") == _HEADER_WITH_TITLE


def test_header_at_eof_without_newline_is_recognized():
    assert gc.count_unreleased_headers("## [Unreleased]\n\n### Fixed\n- x\n") == 1
    assert gc.count_unreleased_headers("## [Unreleased]") == 1


def test_merge_dedupes_at_entry_level(monkeypatch, tmp_path: Path):
    """回归：生成块内部无空行，必须按 `- ` 条目去重而不是按整块。"""
    path = _write(tmp_path, _DOC)
    monkeypatch.setattr(gc, "PKG_ROOT", tmp_path)

    gc.append_to_changelog(_SPAWN)
    text = path.read_text(encoding="utf-8")

    # 旧条目只出现一次；新条目进入第一个（当前）段
    assert text.count("- **stock**: 已存在条目") == 1
    assert text.count("- **stock**: 新条目") == 1
    assert text.count("- **docs**: 新文档") == 1
    first_section = text.split("## [1.33.1]")[0]
    assert "- **stock**: 新条目" in first_section
    assert "- **docs**: 新文档" in first_section


def test_append_twice_is_idempotent(monkeypatch, tmp_path: Path):
    """回归：同一批 commit 反复 append 不得整块重复。"""
    path = _write(tmp_path, _DOC)
    monkeypatch.setattr(gc, "PKG_ROOT", tmp_path)

    gc.append_to_changelog(_SPAWN)
    once = path.read_text(encoding="utf-8")
    gc.append_to_changelog(_SPAWN)
    twice = path.read_text(encoding="utf-8")

    assert once == twice
    assert twice.count("- **stock**: 新条目") == 1


def test_append_merges_into_first_unreleased_not_tail(monkeypatch, tmp_path: Path):
    """回归：两个 [Unreleased] 段时只能合并到最上面那个（当前段）。"""
    content = f"{_DOC}\n## [1.33.0] - 2026-11-08\n\n### Fixed\n- 旧版本\n" "\n## [Unreleased] - 2026-08-20\n\n\n\n"
    path = _write(tmp_path, content)
    monkeypatch.setattr(gc, "PKG_ROOT", tmp_path)

    gc.append_to_changelog(_SPAWN)
    text = path.read_text(encoding="utf-8")

    first, tail = text.split("## [Unreleased] - 2026-08-20", 1)
    assert "新条目" in first, "必须合并到最上面的当前段"
    assert "新条目" not in tail, "不得落到文件尾的历史旧段"
    # 已发布版本段保持原样
    assert "- 旧版本" in text


def test_append_inserts_section_when_missing(monkeypatch, tmp_path: Path):
    path = _write(tmp_path, "# Changelog\n\n## [1.33.1] - 2026-11-09\n\n### Added\n- x\n")
    monkeypatch.setattr(gc, "PKG_ROOT", tmp_path)

    gc.append_to_changelog(_SPAWN)
    text = path.read_text(encoding="utf-8")

    assert gc.count_unreleased_headers(text) == 1
    assert text.index("[Unreleased]") < text.index("[1.33.1]")


def test_check_passes_with_single_unreleased(tmp_path: Path):
    path = _write(tmp_path, _DOC)
    assert gc.check_changelog(path) == []


def test_check_flags_duplicate_unreleased(tmp_path: Path):
    content = _DOC + "\n## [Unreleased] - 2026-08-20\n\n\n"
    path = _write(tmp_path, content)
    problems = gc.check_changelog(path)
    assert len(problems) == 1
    assert "只允许 1 个" in problems[0]


def test_check_allows_no_unreleased_after_release(tmp_path: Path):
    """发版时 [Unreleased] 可能被改名为 [x.y.z]：0 个是合法状态，门禁只拦 > 1。"""
    path = _write(tmp_path, "# Changelog\n\n## [1.33.1] - 2026-11-09\n\n### Added\n- x\n")
    assert gc.check_changelog(path) == []


def test_main_check_exits_nonzero_on_duplicate(monkeypatch, tmp_path: Path):
    content = _DOC + "\n## [Unreleased] - 2026-08-20\n"
    _write(tmp_path, content)
    monkeypatch.setattr(gc, "PKG_ROOT", tmp_path)

    with pytest.raises(SystemExit) as exc:
        gc.main(["--check"])
    assert exc.value.code == 1


def test_main_check_does_not_touch_git(monkeypatch, tmp_path: Path, capsys):
    """--check 必须在读 git 之前返回：浅克隆/非 git 环境也要能当门禁。"""
    _write(tmp_path, _DOC)
    monkeypatch.setattr(gc, "PKG_ROOT", tmp_path)
    monkeypatch.setattr(gc, "get_commits", lambda *a, **k: pytest.fail("--check 不应调用 git"))

    gc.main(["--check"])
    assert "契约通过" in capsys.readouterr().out
