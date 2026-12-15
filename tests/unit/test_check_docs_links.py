"""check_docs_links.py 的单元测试（review 2026-11-30 §13.5-4）。

覆盖：相对链接解析口径（外链/锚点/图片/围栏代码块跳过）、断链检测、
目录链接与锚点链接、--check 退出码，以及真实 docs/INDEX.md 全量可达。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_docs_links", _REPO / "scripts" / "dev" / "check_docs_links.py")
chk = importlib.util.module_from_spec(_SPEC)
# Python 3.11–3.13 的 dataclasses 在处理 @dataclass 时会查 sys.modules[cls.__module__]，
# 未注册的模块会让模块级 dataclass 直接抛 AttributeError（CI 三版本全红；3.14+ 不复现）。
sys.modules["check_docs_links"] = chk
_SPEC.loader.exec_module(chk)

_INDEX = _REPO / "docs" / "INDEX.md"


def _write_index(tmp_path: Path, body: str) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    index = docs / "INDEX.md"
    index.write_text(body, encoding="utf-8")
    return index


class TestParseLinks:
    def test_relative_markdown_link_is_collected(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
        index = _write_index(tmp_path, "[a](a.md)\n")
        links = chk.parse_links(index)
        assert [(link.target, link.line) for link in links] == [("a.md", 1)]
        assert links[0].exists

    def test_external_anchor_image_and_code_fence_are_skipped(self, tmp_path):
        body = (
            "[ext](https://example.com/x.md) [mail](mailto:a@b.c)\n"
            "[anchor](#section) ![img](pic.png)\n"
            "```\n[fenced](fenced.md)\n```\n"
            "[ok](a.md)\n"
        )
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
        index = _write_index(tmp_path, body)
        links = chk.parse_links(index)
        assert [link.target for link in links] == ["a.md"]

    def test_anchor_suffix_is_stripped_to_file(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
        index = _write_index(tmp_path, "[a §1](a.md#section)\n")
        links = chk.parse_links(index)
        assert links[0].target == "a.md"
        assert links[0].exists

    def test_directory_link_is_supported(self, tmp_path):
        (tmp_path / "docs" / "archive" / "reviews").mkdir(parents=True)
        index = _write_index(tmp_path, "[历史](archive/reviews/)\n")
        links = chk.parse_links(index)
        assert links[0].target == "archive/reviews/"
        assert links[0].exists

    def test_parent_relative_link_is_supported(self, tmp_path):
        (tmp_path / "CHANGELOG.md").write_text("# log\n", encoding="utf-8")
        index = _write_index(tmp_path, "[CHANGELOG](../CHANGELOG.md)\n")
        assert chk.parse_links(index)[0].exists


class TestFindBrokenLinks:
    def test_missing_target_is_reported_with_line_number(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "ok.md").write_text("# ok\n", encoding="utf-8")
        index = _write_index(tmp_path, "intro\n[ok](ok.md)\n[bad](missing.md)\n")
        broken = chk.find_broken_links(index)
        assert len(broken) == 1
        assert broken[0].target == "missing.md"
        assert broken[0].line == 3

    def test_all_links_valid_returns_empty(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "ok.md").write_text("# ok\n", encoding="utf-8")
        index = _write_index(tmp_path, "[ok](ok.md)\n")
        assert chk.find_broken_links(index) == []


class TestCliExitCode:
    def test_check_mode_exits_one_on_broken_link(self, tmp_path, capsys):
        (tmp_path / "docs").mkdir()
        index = _write_index(tmp_path, "[bad](missing.md)\n")
        rc = chk.main(["--index", str(index), "--check"])
        assert rc == 1
        assert "missing.md" in capsys.readouterr().out

    def test_default_mode_reports_but_exits_zero(self, tmp_path):
        (tmp_path / "docs").mkdir()
        index = _write_index(tmp_path, "[bad](missing.md)\n")
        assert chk.main(["--index", str(index)]) == 0

    def test_check_mode_exits_zero_when_valid(self, tmp_path):
        (tmp_path / "docs").mkdir()
        (tmp_path / "docs" / "a.md").write_text("# a\n", encoding="utf-8")
        index = _write_index(tmp_path, "[a](a.md)\n")
        assert chk.main(["--index", str(index), "--check"]) == 0


class TestRealDocsIndex:
    def test_all_relative_links_reachable(self):
        """仓库自带 docs/INDEX.md 必须零断链（文档重命名未改索引时即红）。"""
        assert _INDEX.is_file()
        broken = chk.find_broken_links(_INDEX)
        assert broken == [], "\n".join(f"L{link.line} {link.target}" for link in broken)

    def test_declared_link_count_matches_parser(self):
        """INDEX 顶部自报的「N 条相对链接」必须与解析器口径一致（单源）。"""
        text = _INDEX.read_text(encoding="utf-8")
        import re

        match = re.search(r"本索引\s*\**\s*(\d+)\s*条相对链接", text)
        assert match is not None, "docs/INDEX.md 应自报相对链接条数"
        assert int(match.group(1)) == len(chk.parse_links(_INDEX))
