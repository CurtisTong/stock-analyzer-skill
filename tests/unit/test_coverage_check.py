"""coverage_check.py 的单元测试（review 2026-11-30 第七轮 P1：覆盖率趋势基线门禁）。

覆盖：coverage XML line-rate 解析（含 lines-covered/lines-valid 兜底）、基线对比的
通过/容差内/超容差 exit 1、缺 XML 跳过、基线缺档位失败、XML 损坏失败、``--update``
回写（line_rate/recorded_at/source，保留未更新档位）、``--file NAME=PATH`` 多档覆盖、
``-j`` JSON 输出，以及参数校验（非法 --file / 负 tolerance）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("coverage_check", _REPO / "scripts" / "dev" / "coverage_check.py")
cov = importlib.util.module_from_spec(_SPEC)
# Python 3.11–3.13 的 dataclasses 在处理 @dataclass 时会查 sys.modules[cls.__module__]，
# 未注册的模块会让模块级 dataclass 直接抛 AttributeError（CI 三版本全红；3.14+ 不复现）。
sys.modules["coverage_check"] = cov
_SPEC.loader.exec_module(cov)


# ---------------------------------------------------------------------------
# fixtures
# ---------------------------------------------------------------------------


def _coverage_xml(line_rate: float) -> str:
    """构造最小 coverage.py XML（line_rate 为百分比，如 59.46）。"""
    return (
        '<?xml version="1.0" ?>\n'
        '<coverage version="7.10.0" timestamp="1764000000" '
        f'lines-valid="1000" lines-covered="{int(round(line_rate * 10))}" '
        f'line-rate="{line_rate / 100:.4f}" branches-valid="100" branches-covered="50" '
        'branch-rate="0.5" complexity="0">\n'
        "  <sources><source>.</source></sources>\n"
        "  <packages/>\n"
        "</coverage>\n"
    )


def _write_xml(path: Path, line_rate: float) -> Path:
    path.write_text(_coverage_xml(line_rate), encoding="utf-8")
    return path


def _write_baseline(path: Path, full: float | None = 59.46, core: float | None = 71.29) -> Path:
    data: dict[str, object] = {"_comment": "fixture baseline"}
    if full is not None:
        data["full"] = {"line_rate": full, "recorded_at": "2026-11-30", "source": "ci"}
    if core is not None:
        data["core"] = {"line_rate": core, "recorded_at": "2026-11-30", "source": "ci"}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _run(capsys, argv: list[str]) -> tuple[int, str, str]:
    rc = cov.main(argv)
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


# ---------------------------------------------------------------------------
# 1. XML 解析
# ---------------------------------------------------------------------------


class TestParseLineRate:
    def test_parses_fraction_to_percent(self, tmp_path):
        xml = _write_xml(tmp_path / "coverage.xml", 59.46)
        assert cov.parse_line_rate(xml) == 59.46

    def test_falls_back_to_lines_covered_when_no_line_rate(self, tmp_path):
        xml = tmp_path / "coverage.xml"
        xml.write_text(
            '<?xml version="1.0" ?>\n'
            '<coverage version="7.10.0" lines-valid="200" lines-covered="150">\n'
            "  <packages/>\n"
            "</coverage>\n",
            encoding="utf-8",
        )
        assert cov.parse_line_rate(xml) == 75.0

    def test_rejects_xml_without_coverage_fields(self, tmp_path):
        xml = tmp_path / "coverage.xml"
        xml.write_text('<?xml version="1.0" ?>\n<coverage version="7.10.0"/>\n', encoding="utf-8")
        with pytest.raises(cov.CoverageXmlError):
            cov.parse_line_rate(xml)


# ---------------------------------------------------------------------------
# 2. --check 判定
# ---------------------------------------------------------------------------


class TestCheckGate:
    def _argv(self, tmp_path: Path, *, tolerance: float = 1.0) -> list[str]:
        return [
            "--check",
            "--baseline",
            str(tmp_path / "baseline.json"),
            "--file",
            f"full={tmp_path / 'full.xml'}",
            "--file",
            f"core={tmp_path / 'core.xml'}",
            "--tolerance",
            str(tolerance),
        ]

    def test_pass_when_actual_equals_baseline(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 59.46)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 0
        assert "通过" in out
        assert "Δ +0.00pp" in out

    def test_pass_when_drop_within_tolerance(self, tmp_path, capsys):
        """基线 59.46 → 实际 58.50（-0.96pp）仍在 1.0pp 容差内。"""
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 58.50)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 0
        assert "Δ -0.96pp" in out

    def test_pass_when_drop_exactly_at_tolerance_boundary(self, tmp_path, capsys):
        """严格小于才算回归：-1.00pp 正好等于容差 → 通过。"""
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 58.46)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, _, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 0

    def test_fail_when_drop_exceeds_tolerance(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 58.00)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 1
        assert "❌" in out
        assert "Δ -1.46pp" in out
        assert "下降超过容差: full" in out

    def test_skip_when_xml_missing(self, tmp_path, capsys):
        """两档 XML 都不存在 → 跳过 + 告警，exit 0（本地未跑覆盖率不误红）。"""
        _write_baseline(tmp_path / "baseline.json")
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 0
        assert "跳过" in out
        assert "2 档跳过" in out

    def test_partial_skip_when_only_one_xml_missing(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 59.46)
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 0
        assert "通过（1 档对比，1 档跳过）" in out

    def test_fail_when_baseline_missing_tier(self, tmp_path, capsys):
        """XML 在但基线缺该档位 → 不能假装对比过，必须 exit 1。"""
        _write_baseline(tmp_path / "baseline.json", core=None)
        _write_xml(tmp_path / "full.xml", 59.46)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 1
        assert "基线缺档位: core" in out

    def test_fail_when_xml_is_corrupt(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 59.46)
        (tmp_path / "core.xml").write_text("<coverage", encoding="utf-8")
        rc, out, _ = _run(capsys, self._argv(tmp_path))
        assert rc == 1
        assert "解析失败" in out
        assert "XML 解析失败: core" in out


# ---------------------------------------------------------------------------
# 3. --update 回写
# ---------------------------------------------------------------------------


class TestUpdateBaseline:
    def test_update_writes_actual_and_refreshes_metadata(self, tmp_path, capsys):
        baseline_path = _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 61.50)
        _write_xml(tmp_path / "core.xml", 70.00)
        rc, out, _ = _run(
            capsys,
            [
                "--update",
                "--baseline",
                str(baseline_path),
                "--file",
                f"full={tmp_path / 'full.xml'}",
                "--file",
                f"core={tmp_path / 'core.xml'}",
            ],
        )
        assert rc == 0
        assert "已回写 2 档基线" in out
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
        assert data["full"]["line_rate"] == 61.50
        assert data["core"]["line_rate"] == 70.00
        # recorded_at 刷新为当日；source 依环境标记（本地测试为 local）
        assert data["full"]["recorded_at"] == cov._today_beijing()
        assert data["full"]["source"] in {"ci", "local"}
        # 非档位字段原样保留
        assert data["_comment"] == "fixture baseline"

    def test_update_keeps_tier_when_xml_missing(self, tmp_path, capsys):
        baseline_path = _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 60.00)
        rc, _, _ = _run(
            capsys,
            [
                "--update",
                "--baseline",
                str(baseline_path),
                "--file",
                f"full={tmp_path / 'full.xml'}",
                "--file",
                f"core={tmp_path / 'missing-core.xml'}",
            ],
        )
        assert rc == 0
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
        assert data["full"]["line_rate"] == 60.00
        assert data["core"]["line_rate"] == 71.29  # 缺 XML 的档位保持原基线

    def test_update_without_any_xml_does_not_create_baseline(self, tmp_path, capsys):
        baseline_path = tmp_path / "baseline.json"
        rc, out, _ = _run(
            capsys,
            [
                "--update",
                "--baseline",
                str(baseline_path),
                "--file",
                f"full={tmp_path / 'full.xml'}",
                "--file",
                f"core={tmp_path / 'core.xml'}",
            ],
        )
        assert rc == 0
        assert not baseline_path.exists()
        assert "没有任何档位被更新" in out


# ---------------------------------------------------------------------------
# 4. 档位解析 / 参数校验 / JSON 输出
# ---------------------------------------------------------------------------


class TestTiersAndCli:
    def test_default_tiers_are_full_and_core_xml(self):
        assert [name for name, _ in cov.DEFAULT_TIERS] == ["full", "core"]
        assert [path.name for _, path in cov.DEFAULT_TIERS] == ["coverage-full.xml", "coverage-core.xml"]

    def test_file_override_and_unknown_tier_appended(self, tmp_path):
        overrides = cov.parse_file_overrides([f"full={tmp_path / 'f.xml'}", f"extra={tmp_path / 'e.xml'}"])
        tiers = cov.resolve_tiers(overrides)
        assert [name for name, _ in tiers] == ["full", "core", "extra"]
        assert tiers[0][1] == (tmp_path / "f.xml").resolve()
        assert tiers[1][1].name == "coverage-core.xml"  # 未覆盖档位用默认

    def test_invalid_file_arg_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            cov.main(["--file", "no-equals-sign"])
        assert exc.value.code == 2

    def test_negative_tolerance_exits_2(self):
        with pytest.raises(SystemExit) as exc:
            cov.main(["--check", "--tolerance", "-1"])
        assert exc.value.code == 2

    def test_json_output_is_machine_readable(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 59.46)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, out, err = _run(
            capsys,
            [
                "--check",
                "-j",
                "--baseline",
                str(tmp_path / "baseline.json"),
                "--file",
                f"full={tmp_path / 'full.xml'}",
                "--file",
                f"core={tmp_path / 'core.xml'}",
            ],
        )
        assert rc == 0
        payload = json.loads(out)  # stdout 必须是纯 JSON
        assert payload["mode"] == "check"
        assert payload["failed"] is False
        assert [tier["name"] for tier in payload["tiers"]] == ["full", "core"]
        assert payload["tiers"][0]["actual"] == 59.46
        assert payload["tiers"][0]["delta_pp"] == 0.0
        assert err == ""

    def test_json_output_marks_regression(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 57.00)
        _write_xml(tmp_path / "core.xml", 71.29)
        rc, out, _ = _run(
            capsys,
            [
                "--check",
                "-j",
                "--baseline",
                str(tmp_path / "baseline.json"),
                "--file",
                f"full={tmp_path / 'full.xml'}",
                "--file",
                f"core={tmp_path / 'core.xml'}",
            ],
        )
        assert rc == 1
        payload = json.loads(out)
        assert payload["failed"] is True
        assert payload["regressed"] == ["full"]
        assert payload["tiers"][0]["status"] == cov.STATUS_REGRESSED

    def test_json_update_payload_lists_updated_tiers(self, tmp_path, capsys):
        _write_baseline(tmp_path / "baseline.json")
        _write_xml(tmp_path / "full.xml", 60.00)
        rc, out, _ = _run(
            capsys,
            [
                "--update",
                "-j",
                "--baseline",
                str(tmp_path / "baseline.json"),
                "--file",
                f"full={tmp_path / 'full.xml'}",
                "--file",
                f"core={tmp_path / 'missing.xml'}",
            ],
        )
        assert rc == 0
        payload = json.loads(out)
        assert payload["mode"] == "update"
        assert payload["updated"] == ["full"]
