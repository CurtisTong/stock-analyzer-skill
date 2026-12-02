"""许可证一致性门禁（v1.34.0）。

真实漂移：`package.json`（2026-06-08）与 `README`（2026-06-11）自 6 月起声明 MIT，
而 `docs/data-source-license.md`（2026-08-05）写成「本项目采用 Apache 2.0」，
两者并存近 4 个月无人发现——许可证是**机器可读元数据**（npm、插件市场、GitHub
识别都读它），漂移不能靠人眼。

本门禁用根目录 `LICENSE` 作为单一真源，锁死 5 处表述；将来真要换协议，
把 `EXPECTED_LICENSE` 和 LICENSE 文件一起改，其余测试会告诉你哪里漏了。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_LICENSE = "MIT"

# 允许在合规文档里讨论第三方数据源的 Apache-2.0（yfinance / a-stock-data 等），
# 但不得把「本项目」说成 Apache 授权。
PROJECT_APACHE_CLAIMS = (
    "本项目 Apache",
    "本项目采用 **Apache",
    "本项目采用**Apache",
)


def _read(rel: str) -> str:
    return (PROJECT_ROOT / rel).read_text(encoding="utf-8")


class TestLicenseFile:
    def test_license_file_exists(self):
        assert (PROJECT_ROOT / "LICENSE").is_file()

    def test_license_file_is_mit(self):
        text = _read("LICENSE")
        assert text.startswith("MIT License")
        assert "Permission is hereby granted, free of charge" in text
        assert "THE SOFTWARE IS PROVIDED" in text
        assert "2026 curtis" in text


class TestMachineReadableMetadata:
    def test_package_json(self):
        assert json.loads(_read("package.json"))["license"] == EXPECTED_LICENSE

    def test_plugin_manifest(self):
        assert json.loads(_read(".claude-plugin/plugin.json"))["license"] == EXPECTED_LICENSE


class TestPublicSurface:
    def test_readme_badge_matches(self):
        assert f"license-{EXPECTED_LICENSE}" in _read("README.md")

    def test_readme_links_license_file(self):
        readme = _read("README.md")
        assert "(LICENSE)" in readme
        assert "MIT License" in readme


class TestComplianceDocs:
    def test_project_license_stated_as_mit(self):
        assert "本项目采用 **MIT**" in _read("docs/data-source-license.md")

    def test_data_source_doc_has_no_project_apache_claim(self):
        text = _read("docs/data-source-license.md")
        for claim in PROJECT_APACHE_CLAIMS:
            assert claim not in text, f"残留项目 Apache 表述: {claim}"

    def test_research_doc_has_no_project_apache_claim(self):
        text = _read("docs/free-data-tools-research.md")
        for claim in PROJECT_APACHE_CLAIMS:
            assert claim not in text, f"残留项目 Apache 表述: {claim}"

    @pytest.mark.parametrize("doc", ["docs/data-source-license.md", "README.md"])
    def test_third_party_boundary_is_explicit(self, doc):
        """第三方数据源协议独立——这是合规矩阵的前提，对外两处入口都要能读到。

        LICENSE 文件本身保持 MIT 正文纯净（SPDX 识别/法务复核要求），
        第三方声明放在 README 与合规文档里。
        """
        assert "第三方" in _read(doc)

    def test_license_file_stays_canonical(self):
        """LICENSE 只放 MIT 正文：不得混入项目自定义声明。"""
        text = _read("LICENSE")
        assert "第三方" not in text
        assert "---" not in text
