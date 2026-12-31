"""B1 因子 IC 截面常数化根因修复回归测试。"""

from __future__ import annotations

import pytest


def test_constant_days_do_not_dilute_valid_factor_ic():
    """部分交易日全截面为常数时，不得把假 0.0 纳入均值稀释真实分化日 IC。"""
    from strategies.factor.ic import compute_factor_ic, compute_factor_ic_stats

    selections = []
    # 3 天全截面常数 50（模拟财报缺失回退中性分）
    for d in (1, 2, 3):
        for i in range(6):
            selections.append(
                {
                    "date": f"2026-12-0{d}",
                    "parts": {"valuation": 50.0},
                    "forward_return_pct": float(i),
                    "regime": "range_choppy",
                }
            )
    # 2 天真实完美正相关（IC = +1.0）
    for d in (4, 5):
        for i in range(6):
            selections.append(
                {
                    "date": f"2026-12-0{d}",
                    "parts": {"valuation": float(i * 10)},
                    "forward_return_pct": float(i),
                    "regime": "range_choppy",
                }
            )

    ic = compute_factor_ic(selections, "valuation")
    stats = compute_factor_ic_stats(selections, "valuation")
    # 修复前：(0+0+0+1+1)/5 = 0.4；修复后仅在 2 个有效分化日求平均 = 1.0
    assert ic == pytest.approx(1.0, abs=1e-4)
    assert stats["ic"] == pytest.approx(1.0, abs=1e-4)
    assert stats["days"] == 5
    assert stats["constant_days"] == 3
    assert stats["valid_days"] == 2


def test_filter_informative_ic_drops_all_constant_factors():
    """持久化 IC 时剔除全截面常数因子（如无筹码数据的 chip），保留有效分化因子。"""
    from strategies.factor.ic import compute_ic_by_regime, filter_informative_ic

    selections = [
        {
            "date": f"2026-12-0{d}",
            "parts": {"chip": 50.0, "volatility": float(i * 10)},
            "forward_return_pct": float(i),
            "regime": "range_choppy",
        }
        for d in (1, 2)
        for i in range(6)
    ]
    raw = compute_ic_by_regime(selections)
    assert "chip" in raw["range_choppy"]
    filtered = filter_informative_ic(raw, selections)
    assert "chip" not in filtered["range_choppy"]
    assert filtered["range_choppy"]["volatility"] == pytest.approx(1.0, abs=1e-4)


def test_chip_score_static_optional_returns_none_when_missing(monkeypatch):
    """缺筹码历史时 chip_score_static_optional 返回 None，chip_score_static 保持 50 兼容。"""
    from strategies.factors import chip as chip_mod

    monkeypatch.setattr(chip_mod, "_get_cached_holders", lambda code, periods=4: [])
    assert chip_mod.chip_score_static_optional("sh600519", trade_day="2026-12-30") is None
    assert chip_mod.chip_score_static("sh600519", trade_day="2026-12-30") == 50.0
