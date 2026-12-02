"""降级统计的跨进程 wire 协议（v1.35.0）。

背景：``screener --analyze`` 为每只候选起一个 ``stock.py`` 子进程，子进程的降级
统计天然与父进程隔离——父进程汇总看不见它们。协议做法：父进程通过
``STOCK_FALLBACK_STATS_WIRE=1`` 让子进程在 atexit 打一行
``[fallback-stats] {json}``，父进程解析相加后统一打印。

本用例锁死：
1. 合并是逐项相加，缺项按 0；
2. 解析会剥离 wire 行，且**不吞**解析失败的兄弟行；
3. 未设置环境变量时绝不输出 wire（生产默认零噪音）；
4. 真子进程在 atexit 确实会打出可解析的一行。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from common.exceptions import silent_fallback as sf

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _reset():
    sf.reset_dedupe()
    yield
    sf.reset_dedupe()


class TestMerge:
    def test_sums_every_key(self):
        merged = sf.merge_fallback_stats(
            {"optional_dep_kinds": 1, "real_failure_sites": 2, "warnings_emitted": 3, "suppressed": 4},
            {"optional_dep_kinds": 10, "real_failure_sites": 20, "warnings_emitted": 30, "suppressed": 40},
        )
        assert merged == {
            "optional_dep_kinds": 11,
            "real_failure_sites": 22,
            "warnings_emitted": 33,
            "suppressed": 44,
        }

    def test_tolerates_none_and_missing_keys(self):
        merged = sf.merge_fallback_stats(None, {"warnings_emitted": 2}, None)
        assert merged["warnings_emitted"] == 2
        assert merged["suppressed"] == 0


class TestParse:
    def _wire(self, **stats) -> str:
        return "[fallback-stats] " + json.dumps(stats, sort_keys=True)

    def test_extracts_and_strips_wire_line(self):
        text = f"some child log\n{self._wire(suppressed=7, warnings_emitted=1)}\nmore log"
        stats, cleaned = sf.parse_fallback_stats_wire(text)
        assert stats is not None
        assert stats["suppressed"] == 7
        assert stats["warnings_emitted"] == 1
        assert "[fallback-stats]" not in cleaned
        assert "some child log" in cleaned and "more log" in cleaned

    def test_multiple_wire_lines_are_summed(self):
        text = f"{self._wire(suppressed=1)}\n{self._wire(suppressed=2)}"
        stats, cleaned = sf.parse_fallback_stats_wire(text)
        assert stats is not None and stats["suppressed"] == 3
        assert cleaned.strip() == ""

    def test_malformed_wire_line_is_kept(self):
        text = "[fallback-stats] {not json}"
        stats, cleaned = sf.parse_fallback_stats_wire(text)
        assert stats is None
        assert "[fallback-stats] {not json}" in cleaned

    def test_empty_input(self):
        assert sf.parse_fallback_stats_wire("") == (None, "")


class TestEmit:
    def test_silent_without_env(self, monkeypatch, capsys):
        monkeypatch.delenv(sf.FALLBACK_WIRE_ENV, raising=False)
        sf.log_silent_fallback("demo.x", ConnectionError("boom"))
        assert sf.emit_fallback_stats_wire() is False
        assert capsys.readouterr().err == ""

    def test_silent_when_no_degradation(self, monkeypatch, capsys):
        monkeypatch.setenv(sf.FALLBACK_WIRE_ENV, "1")
        assert sf.emit_fallback_stats_wire() is False
        assert capsys.readouterr().err == ""

    def test_emits_parseable_line(self, monkeypatch, capsys):
        monkeypatch.setenv(sf.FALLBACK_WIRE_ENV, "1")
        sf.log_silent_fallback("demo.x", ConnectionError("boom"))
        sf.log_silent_fallback("demo.x", ConnectionError("boom"))
        assert sf.emit_fallback_stats_wire() is True
        err = capsys.readouterr().err
        stats, cleaned = sf.parse_fallback_stats_wire(err)
        assert stats is not None
        assert stats["warnings_emitted"] == 1
        assert stats["suppressed"] == 1
        assert cleaned.strip() == ""


class TestSubprocessWire:
    def _run_child(self, env_extra: dict[str, str]) -> subprocess.CompletedProcess:
        code = (
            "import sys;"
            f"sys.path.insert(0, {str(REPO_ROOT / 'scripts')!r});"
            "from common.exceptions.silent_fallback import log_silent_fallback;"
            "log_silent_fallback('demo.child', ConnectionError('boom'))"
        )
        env = {**os.environ, **env_extra}
        return subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            cwd=REPO_ROOT,
            env=env,
            timeout=60,
        )

    def test_child_emits_wire_on_exit(self):
        proc = self._run_child({sf.FALLBACK_WIRE_ENV: "1"})
        stats, _ = sf.parse_fallback_stats_wire(proc.stderr)
        assert stats is not None, proc.stderr
        assert stats["warnings_emitted"] == 1

    def test_child_stays_silent_without_env(self):
        proc = self._run_child({})
        stats, _ = sf.parse_fallback_stats_wire(proc.stderr)
        assert stats is None


class TestSummaryHeader:
    def test_child_processes_marked_in_header(self):
        message = sf.format_silent_fallback_summary(
            {"optional_dep_kinds": 0, "real_failure_sites": 1, "warnings_emitted": 3, "suppressed": 0},
            child_processes=2,
        )
        assert message is not None
        assert "本进程 + 2 个子进程" in message

    def test_default_header_unchanged(self):
        message = sf.format_silent_fallback_summary(
            {"optional_dep_kinds": 0, "real_failure_sites": 1, "warnings_emitted": 1, "suppressed": 0}
        )
        assert message is not None
        assert "（本进程）" in message


class TestScreenerSummary:
    def test_merges_child_stats_and_marks_subprocesses(self, capsys):
        import screener

        sf.log_silent_fallback("demo.parent", ConnectionError("boom"))  # 父进程 1 条告警
        screener._print_silent_fallback_summary(
            False,
            child_stats={
                "optional_dep_kinds": 0,
                "real_failure_sites": 1,
                "warnings_emitted": 2,
                "suppressed": 5,
            },
            child_processes=1,
        )
        out = capsys.readouterr().out
        assert "本进程 + 1 个子进程" in out
        assert "已告警 3 条" in out
        assert "涉及 2 处真实故障" in out
        assert "抑制重复 5 次" in out

    def test_no_output_when_nothing_degraded(self, capsys):
        import screener

        screener._print_silent_fallback_summary(False)
        assert capsys.readouterr().out == ""
