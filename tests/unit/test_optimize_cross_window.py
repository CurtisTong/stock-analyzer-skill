"""optimize_weights 跨窗口验证测试（2026-08-26 复盘 P2）。

60 日权重优化会过拟合历史（优化后 120/240 日全部失效）。
optimize_weights 现对 best_weights 做 60/120/240 三窗口验证，
三窗口均为正收益才标记 robust=True。
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backtest.cli import optimize_weights  # noqa: E402

STRATEGY = "balanced"  # registry 已注册的真实策略


@pytest.fixture(autouse=True)
def _offline_validation(monkeypatch):
    monkeypatch.setattr("business.screening_service.after_close_require_date", lambda scale: None)
    monkeypatch.setattr(
        "backtest.cli.get_validation", lambda name: {"validation_status": "unknown", "validation_note": ""}
    )


def _report(total_return, sharpe, win_rate=55.0):
    return {
        "total_return_pct": total_return,
        "sharpe_ratio": sharpe,
        "win_rate_pct": win_rate,
    }


class TestCrossWindowValidation:
    def test_all_windows_positive_is_robust(self, monkeypatch):
        """全部窗口均为正收益 → robust=True。"""
        calls = []

        def fake_run_backtest(name, codes, top_n, days, rounds, weights=None):
            calls.append(days)
            # 网格搜索阶段（days=60, weights=None 的 baseline）返回负
            if weights is None and days == 60:
                return _report(-5.0, -0.5)
            # 网格搜索候选（weights 非 None）返回正
            if weights is not None:
                return _report(2.0, 0.3)
            # 跨窗口验证：60/120/240 全正
            return _report(1.0, 0.2)

        monkeypatch.setattr("backtest.cli.run_backtest", fake_run_backtest)
        result = optimize_weights(["sh600519"], STRATEGY, top_n=5, days=60)
        assert result["robust"] is True
        assert "cross_window_validation" in result
        assert set(result["cross_window_validation"].keys()) == {"60", "120", "240"}
        assert 120 in calls and 240 in calls

    def test_negative_window_not_robust(self, monkeypatch):
        """任一窗口负收益 → robust=False。"""

        def fake_run_backtest(name, codes, top_n, days, rounds, weights=None):
            if days == 240:
                return _report(-3.0, -0.2)  # 240 日窗口亏损（验证阶段）
            if weights is not None:
                return _report(2.0, 0.3)  # 网格候选
            return _report(1.0, 0.2)

        monkeypatch.setattr("backtest.cli.run_backtest", fake_run_backtest)
        result = optimize_weights(["sh600519"], STRATEGY, top_n=5, days=60)
        assert result["robust"] is False

    def test_validate_disabled_skips_cross_window(self, monkeypatch):
        """validate=False 时不跑跨窗口验证。"""
        calls = []

        def fake_run_backtest(name, codes, top_n, days, rounds, weights=None):
            calls.append(days)
            return _report(1.0, 0.2)

        monkeypatch.setattr("backtest.cli.run_backtest", fake_run_backtest)
        result = optimize_weights(["sh600519"], STRATEGY, top_n=5, days=60, validate=False)
        assert "cross_window_validation" not in result
        assert "robust" not in result
        assert 120 not in calls and 240 not in calls


class TestOptimizeFullFactorSet:
    """optimize_weights 全因子网格（原只取 4 键，34% 权重被置零）。"""

    def test_weights_include_all_factors(self, monkeypatch):
        """传给 run_backtest 的候选权重应含全部 7 因子（含 volatility/chip/dividend）。"""
        seen = []

        def fake_run_backtest(name, codes, top_n, days, rounds, weights=None):
            if weights is not None:
                seen.append(weights)
            return _report(1.0, 0.2)

        monkeypatch.setattr("backtest.cli.run_backtest", fake_run_backtest)
        optimize_weights(["sh600519"], STRATEGY, top_n=5, days=60, validate=False)
        assert seen, "应产生候选权重"
        all_keys = set().union(*(w.keys() for w in seen))
        for k in (
            "quality",
            "valuation",
            "momentum",
            "liquidity",
            "volatility",
            "chip",
            "dividend",
        ):
            assert k in all_keys, f"候选权重缺少因子 {k}"
        # 每个候选权重归一化（和 ≈ 1）
        for w in seen:
            assert abs(sum(w.values()) - 1.0) < 0.01


def test_empty_universe_stops_before_weight_search(monkeypatch):
    calls = []

    def no_bars(*args, **kwargs):
        calls.append(kwargs)
        return {"error": "日线不足", "effective_universe_size": 0, "data_warnings": ["无可用行情"]}

    monkeypatch.setattr("backtest.cli.run_backtest", no_bars)
    result = optimize_weights(["sh999999"], STRATEGY)
    assert len(calls) == 1
    assert result["trial_count"] == 0 and result["all_results"] == []
    assert result["error"] == "日线不足" and result["data_warnings"] == ["无可用行情"]
    assert "best_sharpe" not in result


def test_distinct_trials_use_unrounded_weights_and_observed_days(monkeypatch):
    from backtest import cli

    calls = []
    observed = []
    monkeypatch.setattr(cli, "get_strategy", lambda name: {"quality": 0.049999, "valuation": 0.950001})

    def simulate(name, codes, top_n, days, rounds, weights=None):
        calls.append(weights)
        return {**_report(1, weights["quality"] if weights else -1), "evaluated_days": 41}

    monkeypatch.setattr(cli, "run_backtest", simulate)
    monkeypatch.setattr(cli, "deflated_sharpe_ratio", lambda trials, best, n: observed.append((trials, n)))
    result = optimize_weights(["sh600001"], STRATEGY, validate=False)
    assert len(calls) == 6  # 默认策略单独运行，显式候选 5 组
    assert result["trial_count"] == len(set(observed[0][0])) == 5
    assert observed[0][1] == 41
    assert result["all_results"][0]["weights"] == result["all_results"][4]["weights"]
    assert result["all_results"][0]["sharpe"] != result["all_results"][4]["sharpe"]
    assert result["baseline_sharpe"] == -1


def test_failed_trials_are_retried_and_do_not_enter_dsr(monkeypatch):
    from backtest import cli

    seen = []

    def simulate(name, codes, top_n, days, rounds, weights=None):
        if weights is None:
            return {"error": "基准失败"}
        if weights["quality"] == 0.28:
            seen.append(weights)
            if len(seen) == 1:
                return {"error": "暂时不可用"}
        return _report(0, 0)

    monkeypatch.setattr(cli, "run_backtest", simulate)
    result = optimize_weights(["sh600001"], STRATEGY, validate=False)
    assert len(seen) == 2
    assert result["trial_count"] == 14
    assert result["baseline_sharpe"] is result["improvement"] is None
    assert result["best_sharpe"] == 0
    assert len(result["all_results"]) == 23


@pytest.mark.parametrize("failed", [{"error": "历史不足"}, {}, _report(float("nan"), 0), _report(None, 0)])
def test_unavailable_window_is_distinct_from_zero(monkeypatch, failed):
    from backtest import cli

    def simulate(name, codes, top_n, days, rounds, weights=None):
        return failed if days == 240 else _report(0, 0, 0)

    monkeypatch.setattr(cli, "run_backtest", simulate)
    result = cli._with_data_quality(optimize_weights(["sh600001"], STRATEGY))
    windows = result["cross_window_validation"]
    assert windows["60"] == {**_report(0, 0, 0), "available": True}
    assert not windows["240"]["available"] and windows["240"]["error"]
    assert windows["240"]["total_return_pct"] is None
    assert result["robust"] is None
    assert result["data_quality"]["status"] == "degraded"
    assert result["data_quality"]["conclusions_allowed"] is False
    json.dumps(result, allow_nan=False)


def test_validation_failure_cli_text_and_json(monkeypatch, capsys):
    from backtest import cli

    def simulate(name, codes, top_n, days, rounds, **kwargs):
        return {"error": "样本不足"} if days == 120 else _report(1, 1)

    monkeypatch.setattr(cli, "run_backtest", simulate)
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(cli, "_JSON_MODE", False)
    args = ["backtest", "--codes", "sh600001", "--optimize"]
    monkeypatch.setattr(sys, "argv", args)
    cli.main()
    text = capsys.readouterr().out
    assert "120日不可用" in text and "无法判断" in text and "存在非正收益" not in text
    monkeypatch.setattr(sys, "argv", [*args, "-j"])
    cli.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload["data_quality"]["conclusions_allowed"] is False
    assert payload["cross_window_validation"]["120"]["sharpe_ratio"] is None
