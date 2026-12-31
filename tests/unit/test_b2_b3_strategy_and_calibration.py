"""B2/B3 回归测试：专家校准三分类概率不倒挂、turning_point 漏斗诊断、RSI 降频。"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from experts import calibration as cal
from strategies.filters.turning_point import diagnose_turning_point_funnel, turning_point_filter


def test_direction_probabilities_never_invert_at_low_confidence():
    """B3 回归：低信心（0.7 / 5.1）看空时，down 概率不得低于 up/flat。"""
    for conf in (0.0, 0.7, 5.1, 30.0, 75.0, 100.0):
        probs_bear = cal._direction_probabilities("强烈看空", conf)
        assert probs_bear is not None
        assert sum(probs_bear.values()) == pytest.approx(1.0, abs=1e-6)
        assert probs_bear["down"] >= probs_bear["up"]
        assert probs_bear["down"] >= probs_bear["flat"]

        probs_bull = cal._direction_probabilities("看多", conf)
        assert probs_bull is not None
        assert probs_bull["up"] >= probs_bull["down"]

        probs_flat = cal._direction_probabilities("中性", conf)
        assert probs_flat is not None
        assert probs_flat["flat"] >= probs_flat["up"]

    # 严格单调递增
    low = cal._direction_probabilities("看空", 5.0)
    high = cal._direction_probabilities("看空", 80.0)
    assert low is not None and high is not None
    assert high["down"] > low["down"] >= 1.0 / 3.0 - 1e-5


def test_turning_point_funnel_diagnostics_identifies_bottleneck():
    samples = [
        {
            "quote": {"code": "sh600001"},
            "fin": {"roe": 12, "eps": 1.0},
            "features": {"ret20": -12.0, "volume_ratio": 1.05, "vol_price_signal": 1},
            "flow_data": [],
        },
        {
            "quote": {"code": "sh600002"},
            "fin": {"roe": 15, "eps": 2.0},
            "features": {"ret20": -15.0, "volume_ratio": 1.10, "vol_price_signal": -1},
            "flow_data": [],
        },
        {
            "quote": {"code": "sh600003"},
            "fin": {"roe": 5, "eps": 0.5},
            "features": {"ret20": -14.0, "volume_ratio": 1.30, "vol_price_signal": 1},
            "flow_data": [],
        },
    ]
    strict = diagnose_turning_point_funnel(samples, fallback_vol_ratio=1.2)
    assert strict["pass_oversold"] == 3
    assert strict["pass_volume"] == 3
    assert strict["pass_fundamental"] == 2
    assert strict["pass_flow"] == 0
    assert strict["bottleneck"] == "fund_flow"

    relaxed = diagnose_turning_point_funnel(samples, fallback_vol_ratio=1.0)
    assert relaxed["pass_flow"] == 1

    ok, _ = turning_point_filter(
        samples[0]["quote"], samples[0]["fin"], samples[0]["features"], flow_data=[], fallback_vol_ratio=1.0
    )
    assert ok is True


def test_rsi_refresh_workflow_is_weekly():
    wf = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "rsi-refresh.yml"
    data = yaml.safe_load(wf.read_text(encoding="utf-8"))
    # PyYAML 将 `on:` 键解析为布尔 True
    triggers = data.get("on") or data.get(True)
    crons = [item["cron"] for item in triggers["schedule"]]
    assert crons == ["30 10 * * 5"]
    assert "workflow_dispatch" in triggers
