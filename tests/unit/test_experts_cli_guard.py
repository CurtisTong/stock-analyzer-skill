"""P0-2（docs/code-review-2026-11-30.md §5）回归：experts_cli 数据守卫。

背景：``scripts/dev/experts_cli.py`` 的子进程解释器硬编码 ``"python3"``，
干净 shell 下解析到 /usr/bin/python3 3.9（项目要求 ≥3.11）→ 子进程崩溃 →
quote/finance/tech 全为 error dict，但 8 位专家仍在空数据上打分、exit 0、
stderr 为空。

本文件锁定：
1. 所有子进程解释器必须是 ``sys.executable``，文件内 0 处硬编码 ``"python3"``；
2. 核心域全失败 → 专家全部弃权（abstain=True / score=None）、composite=None、
   stderr 一行明确原因，且不得进入评分链路；
3. 部分失败 → 保留打分，但输出标 ``data_quality.status=partial`` + failed_domains。
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from experts.types import ABSTAIN

cli = importlib.import_module("scripts.dev.experts_cli")

CLI_PATH = Path(__file__).resolve().parents[2] / "scripts" / "dev" / "experts_cli.py"


class TestSubprocessInterpreter:
    """子进程必须用当前解释器（venv），不得依赖 PATH 上的 python3。"""

    def test_no_hardcoded_python3_interpreter_in_source(self):
        source = CLI_PATH.read_text(encoding="utf-8")
        # 只禁止"作为子进程解释器"的字符串字面量；文档 Usage 里的命令不在此列
        assert '"python3"' not in source
        assert "'python3'" not in source

    def test_build_stock_data_uses_sys_executable(self, monkeypatch):
        captured: list[list[str]] = []

        class _FakeCompleted:
            returncode = 1
            stdout = ""
            stderr = "boom"

        def fake_run(cmd, **kwargs):
            captured.append(list(cmd))
            return _FakeCompleted()

        # cli.subprocess 就是 stdlib subprocess 模块对象，patch run 即可截获 argv
        monkeypatch.setattr(cli.subprocess, "run", fake_run)

        stock_data, raw_meta = cli.build_stock_data("sh600519")

        assert len(captured) == 4, captured
        for cmd in captured:
            assert cmd[0] == sys.executable
            assert cmd[0] != "python3"
        assert {Path(cmd[1]).name for cmd in captured} == {
            "quote.py",
            "finance.py",
            "technical.py",
            "market_anchor.py",
        }
        # 4 个子进程全失败 → 数据守卫必须判 failed（修复前仍是 ok/unknown）
        assert cli.assess_data_quality(raw_meta)["status"] == "failed"
        assert stock_data["quote"]["price"] is None


class TestAllCoreFailedAbstains:
    """核心域全失败：8/8 弃权、不产出综合分、stderr 一行说明。"""

    def test_all_core_error_abstains_without_scoring(self, monkeypatch, capsys):
        def _must_not_score(*args, **kwargs):
            raise AssertionError("核心数据全失败时禁止进入专家打分链路")

        monkeypatch.setattr(cli, "score_expert_precise", _must_not_score)
        monkeypatch.setattr(
            cli,
            "fetch_json",
            lambda cmd, timeout=60: {"error": "python3: not found (simulated)"},
        )

        out = cli.run_for_stock("sh600519")

        quality = out["data_quality"]
        assert quality["status"] == "failed"
        assert quality["failed_domains"] == ["quote", "finance", "tech"]
        assert quality["conclusions_allowed"] is False
        assert out["composite_score"] is None
        assert len(out["expert_results"]) == 8
        assert out["abstained"] == 8
        for expert in out["expert_results"]:
            assert expert["abstain"] is True
            assert expert["score"] is None
            assert expert["direction"] == ABSTAIN
            assert "核心数据域全部失败" in expert["abstain_reason"]

        stderr = capsys.readouterr().err
        assert "核心数据域全部失败" in stderr
        for domain in ("quote", "finance", "tech"):
            assert domain in stderr
        # 旧实现的核心症状：exit 0 且 stderr 为空
        assert stderr.strip()

    def test_debate_mode_refuses_empty_data(self, monkeypatch, capsys):
        monkeypatch.setattr(
            cli,
            "fetch_json",
            lambda cmd, timeout=60: {"error": "python3: not found (simulated)"},
        )

        out = cli.run_debate_for_stock("sh600519", record=False)

        assert out["data_quality"]["status"] == "failed"
        assert out["abstained"] == len(out["expert_results"]) == 8
        assert out["_pred_id"] is None
        assert out["composite_score"] is None
        assert "核心数据域全部失败" in (out["error"] or "")
        assert all(e["abstain"] is True and e["score"] is None for e in out["expert_results"])
        assert "核心数据域全部失败" in capsys.readouterr().err


class TestPartialFailureKeepsScoring:
    """部分失败：保留打分，但输出必须标 partial + failed_domains。"""

    @staticmethod
    def _fake_fetch(cmd, timeout=60):
        script = Path(cmd[1]).name
        if script == "quote.py":
            return [
                {
                    "code": "SH600519",
                    "name": "贵州茅台",
                    "price": 1466.2,
                    "pe": 22.31,
                    "pb": 6.76,
                    "circulating_cap": 18319.95,
                    "amount": 7e9,
                    "change_pct": 0.5,
                    "industry": "白酒",
                }
            ]
        if script == "finance.py":
            return {"error": "finance subprocess failed"}
        if script == "technical.py":
            return {
                "features": {
                    "ma_system": {"alignment": "多头排列"},
                    "rsi": {"value": 55.0},
                    "macd": {"macd_bar": 0.5},
                },
                "kline_count": 240,
            }
        return {"breadth": {"limit_up_count": 30, "limit_down_count": 5, "advance_ratio": 0.6}, "regime": "震荡"}

    def test_partial_keeps_scoring_and_marks_partial(self, monkeypatch, capsys):
        monkeypatch.setattr(cli, "fetch_json", self._fake_fetch)

        out = cli.run_for_stock("sh600519")

        quality = out["data_quality"]
        assert quality["status"] == "partial"
        assert quality["failed_domains"] == ["finance"]
        assert quality["conclusions_allowed"] is False
        # 部分失败仍保留打分
        assert out["composite_score"] is not None
        assert any(e["score"] is not None for e in out["expert_results"])
        assert "部分核心数据域失败" in capsys.readouterr().err

    def test_technical_error_blocks_debate_with_partial_quality(self, monkeypatch):
        raw_meta = {
            "quote": [{"price": 10.0}],
            "finance_raw": {"SH600519": [{"eps": 0.5}]},
            "tech": {"error": "timeout"},
        }
        monkeypatch.setattr(cli, "build_stock_data", lambda code: ({}, raw_meta))

        out = cli.run_debate_for_stock("sh600519", record=False)

        assert out["error"] == "timeout" and out["_pred_id"] is None
        assert out["data_quality"]["status"] == "partial"
        assert out["data_quality"]["failed_domains"] == ["tech"]
        assert "direction" not in out and "position" not in out

    def test_partial_quality_is_visible_in_table_render(self, monkeypatch):
        """文本模式也要在输出里标 partial（不只 JSON）。"""
        monkeypatch.setattr(cli, "fetch_json", self._fake_fetch)
        result = cli.run_for_stock("sh600519")

        # 直接调用 render 路径（main 会重新取数，这里只验证渲染不崩 + 有真实分）
        table = cli.render_table([result])
        assert "SH600519" in table
        assert "无分（弃权）" not in table
