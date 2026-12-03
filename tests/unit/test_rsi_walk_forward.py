"""RSI walk-forward 验证回归（2026-12-03 独立任务）。

锁定：
1. 窗口切分：训练段在前、验证段紧随其后、按 step 前移、验证段不重叠（step==test）；
2. 选择规则：只看训练段；开启必须「收益更高且回撤不更差」；训练不足回退关闭；
3. 无前视：构造「训练段关更好、验证段开更好」的轮次，选择必须仍是关，且验证段执行关；
4. 判定：walk-forward 未跑赢最佳静态基线 → fail；窗口/轮次不足 → insufficient；
5. fixture 端到端可跑，产物含 sha256/窗口/汇总/verdict。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

import rsi_walk_forward as wf
from rsi_evidence import EvidenceError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "synthetic_bars.json.gz"


def _days(n: int, start: date = date(2024, 1, 1), gap: int = 10) -> list[str]:
    return [(start + timedelta(days=i * gap)).isoformat() for i in range(n)]


class TestWindows:
    def test_rolling_windows_do_not_overlap_tests(self):
        days = _days(10)
        windows = wf._window_ranges(days, 3, 2, 2)
        assert len(windows) == 3
        assert windows[0]["train_days"] == set(days[0:3])
        assert windows[0]["test_days"] == set(days[3:5])
        assert windows[1]["train_days"] == set(days[2:5])
        assert windows[1]["test_days"] == set(days[5:7])
        assert windows[2]["test_days"] == set(days[7:9])
        # 验证段互不重叠
        seen: set[str] = set()
        for window in windows:
            assert not (window["test_days"] & seen)
            seen |= window["test_days"]
        # 每个验证段都在对应训练段之后
        for window in windows:
            assert max(window["train_days"]) < min(window["test_days"])

    def test_insufficient_data_returns_no_windows(self):
        assert wf._window_ranges(_days(5), 3, 3, 1) == []

    def test_invalid_params_raise(self):
        with pytest.raises(EvidenceError):
            wf._window_ranges(_days(10), 0, 2, 2)
        with pytest.raises(EvidenceError):
            wf._window_ranges(_days(10), 3, -1, 2)
        with pytest.raises(EvidenceError):
            wf._window_ranges(_days(10), 3, 2, 0)


class TestChooseArm:
    def test_on_selected_only_when_both_return_and_drawdown_better(self):
        off = {"rounds": 20, "total_return": 5.0, "max_drawdown": -10.0}
        assert wf._choose_arm(off, {"rounds": 20, "total_return": 8.0, "max_drawdown": -8.0}) == (
            "on",
            "train_on_better",
        )
        # 收益更高但回撤更差 → 不选（默认怀疑）
        assert wf._choose_arm(off, {"rounds": 20, "total_return": 8.0, "max_drawdown": -12.0}) == (
            "off",
            "train_off_not_worse",
        )
        # 收益更低 → 不选
        assert wf._choose_arm(off, {"rounds": 20, "total_return": 3.0, "max_drawdown": -8.0}) == (
            "off",
            "train_off_not_worse",
        )

    def test_empty_train_falls_back_to_off(self):
        assert wf._choose_arm({}, {"rounds": 20, "total_return": 1.0, "max_drawdown": -1.0}) == (
            "off",
            "insufficient_train",
        )


class TestVerdict:
    def test_insufficient_when_few_windows(self):
        summary = {
            "n_windows": 2,
            "walk_forward": {"rounds": 50, "total_return": 10.0, "max_drawdown": -5.0},
            "always_off": {"total_return": 1.0, "max_drawdown": -2.0},
            "always_on": {"total_return": 2.0, "max_drawdown": -3.0},
        }
        assert wf._verdict(summary)[0] == "insufficient"

    def test_pass_requires_beating_best_static(self):
        base = {
            "n_windows": 5,
            "walk_forward": {"rounds": 50, "total_return": 12.0, "max_drawdown": -6.0},
            "always_off": {"total_return": 8.0, "max_drawdown": -9.0},
            "always_on": {"total_return": 9.0, "max_drawdown": -10.0},
        }
        assert wf._verdict(base)[0] == "pass"
        worse = {
            **base,
            "walk_forward": {"rounds": 50, "total_return": 7.0, "max_drawdown": -6.0},
        }
        assert wf._verdict(worse)[0] == "fail"
        # 收益更高但回撤更差 → fail（必须同时不劣化）
        risky = {
            **base,
            "walk_forward": {"rounds": 50, "total_return": 20.0, "max_drawdown": -20.0},
        }
        assert wf._verdict(risky)[0] == "fail"


class TestNoLookahead:
    def test_selection_uses_train_only(self, monkeypatch):
        """训练段关更好、验证段开更好：选择必须仍是关，验证执行关。"""
        days = _days(8)  # 8 轮：train 0-4 / test 5-7，恰好一个窗口
        off = [{"day": day, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.01} for day in days]
        on = [
            {"day": day, "picks": [{"code": "sh600000", "score": 1.0}], "ret": (-0.01 if i < 5 else 0.10)}
            for i, day in enumerate(days)
        ]
        monkeypatch.setattr(
            wf, "_round_returns", lambda bars, env, hold, top, enabled=False: off if not enabled else on
        )
        result = wf.evaluate_pool({}, {}, train_rounds=5, test_rounds=3, step_rounds=3)
        assert result["summary"]["n_windows"] == 1
        assert result["windows"][0]["selected"] == "off"
        assert result["summary"]["selected_on"] == 0
        # 验证段执行关：3 轮 × (+1%) ≈ +3.03%，而不是开臂的 +33.1%
        assert result["summary"]["walk_forward"]["total_return"] == pytest.approx(3.0301, abs=0.01)
        assert result["summary"]["always_on"]["total_return"] == pytest.approx(33.1, abs=0.1)


class TestFixtureEndToEnd:
    def test_run_walk_forward_on_fixture(self):
        result = wf.run_walk_forward([FIXTURE], train_rounds=20, test_rounds=10, step_rounds=10)
        assert result["schema_version"] == wf.SCHEMA_VERSION
        pool = result["pools"][0]
        assert pool["meta"]["sha256"] == wf.sha256_file(FIXTURE)
        assert pool["meta"]["universe_fingerprint"]
        assert pool["summary"]["n_windows"] == 5
        assert pool["summary"]["test_rounds"] == 50
        assert pool["verdict"] in {"pass", "fail", "insufficient"}
        assert result["verdict"] in {"pass", "fail", "insufficient"}
        assert all(window["selected"] in {"off", "on"} for window in pool["windows"])

    def test_cli_writes_artifacts(self, tmp_path):
        out_json = tmp_path / "wf.json"
        out_md = tmp_path / "wf.md"
        rc = wf.main(["--fixture", "--out-md", str(out_md), "--out-json", str(out_json)])
        assert rc == 0
        assert out_json.is_file() and out_md.is_file()
        text = out_md.read_text(encoding="utf-8")
        assert "RSI 评分门槛 Walk-Forward 验证" in text
        assert "walk-forward" in text
