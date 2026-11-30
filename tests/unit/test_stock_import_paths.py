"""P0-1（docs/code-review-2026-11-30.md §5）回归：入口 sys.path / experts 降级。

背景：文档命令 ``python3 scripts/stock.py sh600519 -j`` 不设 PYTHONPATH 时，
``sys.path[0]`` 只有 ``scripts/``，项目根的 ``experts/`` 不可导入 →
``technical.scoring.detect_market_environment`` 抛 ModuleNotFoundError →
业务层 ``log_silent_fallback`` 吞掉 → 市场环境恒回退"震荡"、评分静默偏移，
而 ``data_quality.status`` 仍是 ok。

本文件锁定三件事：
1. 子进程（无 PYTHONPATH）下 ``technical.scoring`` 能导入 experts 并给出真实状态；
2. ``import common`` 会把项目根注入 ``sys.path``（集中修一次覆盖所有入口）；
3. experts 导入失败时 ``detect_market_environment`` 显性降级（返回 degraded，
   不抛异常），业务层把降级写进 ``data_warnings`` / ``score_result``。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
VALID_STATES = ("强势", "弱势", "震荡", "冰点", "亢奋")


def _clean_env() -> dict[str, str]:
    """去掉 PYTHONPATH 的干净环境（复现文档命令的入口条件）。"""
    return {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}


def _run_python(code: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=_clean_env(),
        capture_output=True,
        text=True,
        timeout=120,
    )


class TestEntrySysPath:
    """入口/公共层必须让项目根可见（否则 experts 不可导入）。"""

    def test_documented_command_imports_experts_without_pythonpath(self):
        """子进程（无 PYTHONPATH）下 detect_market_environment 不得抛 ImportError。"""
        code = (
            "import sys; sys.path.insert(0, 'scripts'); "
            "from technical.scoring import detect_market_environment; "
            "env = detect_market_environment({'price': 3000, 'change_pct': 1.0}); "
            "assert 'degraded' not in env, env; "
            "print(env['state'])"
        )
        proc = _run_python(code)

        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() in VALID_STATES
        # 修复前：ModuleNotFoundError: No module named 'experts'
        assert "ModuleNotFoundError" not in proc.stderr

    def test_common_injects_project_root_into_sys_path(self):
        """import common 必须把项目根（含 experts/ 的目录）注入 sys.path。"""
        code = (
            "import sys; sys.path.insert(0, 'scripts'); "
            "before = list(sys.path); import common; "
            "added = [p for p in sys.path if p not in before]; print(added)"
        )
        proc = _run_python(code)

        assert proc.returncode == 0, proc.stderr
        assert str(ROOT) in proc.stdout


class TestScoringDegradedOnImportFailure:
    """experts 不可导入时必须显性降级，而不是抛异常/静默。"""

    def test_returns_degraded_marker_instead_of_raising(self, monkeypatch):
        import technical.scoring as scoring

        # sys.modules 中置 None → `from experts.market_detector import ...` 抛 ImportError
        monkeypatch.setitem(sys.modules, "experts.market_detector", None)

        env = scoring.detect_market_environment({"price": 3000, "change_pct": 1.0})

        assert env["state"] == "震荡"
        assert env["confidence"] == "低"
        assert env["degraded"] == ["market_detector_import"]
        assert any("市场环境判定降级（experts 不可用）" in s for s in env["signals"])
        assert isinstance(env["weight_adjustments"], dict)

    def test_normal_path_has_no_degraded_key(self):
        """正常导入路径不得新增 degraded 键（输出契约不变）。"""
        from technical.scoring import detect_market_environment

        env = detect_market_environment({"price": 3000, "change_pct": 0.2})

        assert "degraded" not in env
        assert env["state"] in VALID_STATES


def _minimal_result() -> dict:
    """构造能走通 _calculate_composite_score 的最小业务结果。"""
    return {
        "technical": {
            "ma": "多头排列",
            "macd_signal": 1,
            "kdj": "金叉",
            "boll_position": 0.5,
            "rsi": 55,
            "volume_signal": 1,
            "patterns": [],
        },
        "profile": {"type": "普通股"},
        "finance": {},
        "data_warnings": [],
    }


def _index_quote() -> SimpleNamespace:
    return SimpleNamespace(to_dict=lambda: {"price": 3000, "change_pct": 1.0})


class TestBusinessLayerSurfacesDegradation:
    """业务层必须把市场环境降级写进最终结果可见处（P0-1 §建议）。"""

    def test_import_degradation_reaches_data_warnings_and_score(self, monkeypatch):
        import business.stock_analysis as sa

        monkeypatch.setitem(sys.modules, "experts.market_detector", None)
        result = _minimal_result()

        score = sa._calculate_composite_score(result, None, index_quote=_index_quote())

        assert any("市场环境判定降级" in w for w in result["data_warnings"])
        assert score["degraded"] == ["market_detector_import"]
        assert score["market_state"] == "震荡"
        assert score["degradation_scope"] == "market_environment"

    def test_exception_fallback_is_also_explicit(self, monkeypatch):
        """原 except 兜底保留，但同样要留下可见标记（不得静默）。"""
        import technical.scoring as scoring

        def _boom(*args, **kwargs):
            raise RuntimeError("market detector boom")

        monkeypatch.setattr(scoring, "detect_market_environment", _boom)
        import business.stock_analysis as sa

        result = _minimal_result()
        score = sa._calculate_composite_score(result, None, index_quote=_index_quote())

        assert any("市场环境判定失败" in w for w in result["data_warnings"])
        assert score["degraded"] == ["market_state_unavailable"]

    def test_normal_path_keeps_score_contract(self):
        """正常路径：不加警告、score 不新增 degraded 键。"""
        import business.stock_analysis as sa

        result = _minimal_result()
        score = sa._calculate_composite_score(result, None, index_quote=_index_quote())

        assert result["data_warnings"] == []
        assert "degraded" not in score
        assert isinstance(score["score"], float)
