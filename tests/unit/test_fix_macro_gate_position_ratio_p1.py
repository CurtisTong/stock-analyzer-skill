"""docs/code-review-2026-11-27.md §4.4 宏观门限仓位倒挂（P2/P1 收口）回归测试。

修复前 `MacroState.position_ratio` = GREEN 1.0 / YELLOW 0.5 / ORANGE 0.6 / RED 0.0
——风险更高的 ORANGE 反而允许比 YELLOW 更多仓位。这条比值被
`business/screening_pipeline.py`（宏观控仓截断输出条数）与
`portfolio/rebalance.py`（减仓建议）同时消费，倒挂会放大尾部风险。

断言重点：比值必须随严重度**单调不增**（旧值 0.5 → 0.6 会直接失败）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from strategies.macro.gate import MacroSafetyGate, MacroState  # noqa: E402

# 严重度递增顺序（GREEN 最轻 → RED 最重）
SEVERITY_ORDER = ["GREEN", "YELLOW", "ORANGE", "RED"]


class TestPositionRatioMonotonic:
    def test_ratio_non_increasing_with_severity(self):
        """核心回归：高危状态不得给出比低危状态更高的仓位上限。"""
        ratios = [MacroState(state).position_ratio for state in SEVERITY_ORDER]
        assert ratios == sorted(ratios, reverse=True), f"仓位上限随严重度不单调：{ratios}"

    def test_orange_not_above_yellow(self):
        """review 原文复现：ORANGE(0.6) > YELLOW(0.5) 是倒挂，必须纠正。"""
        assert MacroState.ORANGE.position_ratio < MacroState.YELLOW.position_ratio

    def test_orange_below_yellow_below_green(self):
        assert MacroState.ORANGE.position_ratio < MacroState.YELLOW.position_ratio < MacroState.GREEN.position_ratio

    def test_extremes(self):
        """GREEN 满仓、RED 清仓（止跌边界不变）。"""
        assert MacroState.GREEN.position_ratio == 1.0
        assert MacroState.RED.position_ratio == 0.0

    def test_unknown_conservative(self):
        """UNKNOWN（数据缺失）保持保守：空仓 < UNKNOWN ≤ YELLOW。"""
        unknown = MacroState.UNKNOWN.position_ratio
        assert 0.0 < unknown <= MacroState.YELLOW.position_ratio

    def test_all_ratios_in_unit_range(self):
        for state in MacroState:
            assert 0.0 <= state.position_ratio <= 1.0


class TestCheckMessageMatchesRatio:
    """check() 的文案百分比必须由 position_ratio 派生，避免"改比值忘记改文案"。"""

    @pytest.fixture()
    def gate(self):
        g = MacroSafetyGate()
        # 数据源固定注入，避免联网 / yfinance 依赖
        g._fetch_tlt = lambda: 90.0
        g._fetch_ashare_vol = lambda: 10.0
        return g

    def test_yellow_message_pct_matches_ratio(self, gate):
        gate._fetch_vix = lambda: 28.0  # > vix_yellow(25) 且 < vix_orange(30)
        state, msg = gate.check()
        assert state is MacroState.YELLOW
        assert f"{MacroState.YELLOW.position_ratio:.0%}" in msg

    def test_orange_message_pct_matches_ratio(self, gate):
        gate._fetch_vix = lambda: 32.0  # > vix_orange(30) 且 < vix_red(35)
        state, msg = gate.check()
        assert state is MacroState.ORANGE
        assert f"{MacroState.ORANGE.position_ratio:.0%}" in msg
        # 旧文案写死 60%，与倒挂比值同时出错；这里同时保证不再是 60%
        assert "仓位上限建议 60%" not in msg
