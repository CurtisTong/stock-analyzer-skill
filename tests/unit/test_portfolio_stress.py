"""组合压力测试（portfolio.stress）单元测试。

全部行情由 monkeypatch 注入，不联网、不读取真实持仓。
覆盖：正常三情景、缺行情、beta 不足、相关性样本不足、自定义情景、
权重/损失合计、无持仓与文本报告。
"""

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest

from portfolio.stress import format_stress_report, stress_test

START = date(2026, 1, 1)


def _make_bars(returns, start=START):
    """由日收益序列生成 [{day, close}]。"""
    closes = [100.0]
    for daily in returns:
        closes.append(closes[-1] * (1 + daily))
    return [
        {"adjust": "qfq", "day": (start + timedelta(days=index)).isoformat(), "close": round(close, 6)}
        for index, close in enumerate(closes)
    ]


def _benchmark_returns(count=100):
    """确定性震荡序列，保证 beta 回归可识别。"""
    return [0.008 if index % 2 == 0 else -0.006 for index in range(count)]


def _linear_returns(beta, count=100, alpha=0.0003):
    """与基准严格线性相关，OLS beta 应等于 beta。"""
    return [beta * value + alpha for value in _benchmark_returns(count)]


def _patch_klines(monkeypatch, bars_by_code):
    """替换 portfolio.stress 中绑定的 get_kline。"""

    def fake_get_kline(code, *args, **kwargs):
        return bars_by_code.get(code, [])

    monkeypatch.setattr("portfolio.stress.get_kline", fake_get_kline)


def _positions():
    return [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "cost": 8.0, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "cost": 10.0, "tags": ["银行"]},
        {"code": "sh601318", "name": "中国平安", "quantity": 100, "cost": 40.0, "tags": ["保险"]},
    ]


def _quotes():
    return {"sh600000": 10.0, "sz000001": 10.0, "sh601318": 10.0}


def _scenarios(result):
    return {scenario["key"]: scenario for scenario in result["scenarios"]}


# ────────────────────────────────────────────────────────────────
# 正常路径：三情景 + 权重合计
# ────────────────────────────────────────────────────────────────


def test_stress_test_normal_three_scenarios(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.2)),
            "sz000001": _make_bars(_linear_returns(0.8)),
            "sh601318": _make_bars(_linear_returns(1.0)),
        },
    )

    result = stress_test(_positions(), _quotes(), days=100)
    scenarios = _scenarios(result)

    assert result["coverage_pct"] == 100.0
    assert result["base_value"] == 3000.0
    assert result["covered_value"] == 3000.0
    assert result["missing"] == []
    assert result["conclusions_allowed"] is True
    assert set(scenarios) == {"index_down", "sector_down", "correlation_shock"}

    # 等权，beta 加权平均 = 1.0，指数 -10% → 损失 10%
    assert scenarios["index_down"]["status"] == "ok"
    assert scenarios["index_down"]["loss_pct"] == pytest.approx(10.0, abs=0.05)
    assert scenarios["index_down"]["loss_amount"] == pytest.approx(300.0, abs=0.5)
    assert scenarios["index_down"]["assumptions"]

    # 银行权重 2/3 最大，行业 -15% → 组合损失 10%
    assert scenarios["sector_down"]["impact_sector"] == "银行"
    assert scenarios["sector_down"]["impact_sector_weight_pct"] == pytest.approx(66.67, abs=0.01)
    assert scenarios["sector_down"]["loss_pct"] == pytest.approx(10.0, abs=0.01)

    # 相关性情景样本充足；线性相关时分散化差额为 0
    correlation = scenarios["correlation_shock"]
    assert correlation["status"] == "ok"
    assert correlation["sample_days"] == 100
    assert correlation["loss_pct"] > 0
    assert correlation["diversification_benefit_amount"] == pytest.approx(0.0, abs=0.01)

    # 各情景 drivers 的损失合计应等于情景总损失（权重合计为 1）
    for scenario in scenarios.values():
        driver_total = sum(driver["loss_amount"] for driver in scenario["drivers"])
        assert driver_total == pytest.approx(scenario["loss_amount"], abs=0.05)


def test_correlation_shock_reports_diversification_gap(monkeypatch):
    """加入非完全相关的个股后，σ_worst 应大于 σ_emp，差额为正。"""
    benchmark = _benchmark_returns()
    noisy = [0.8 * value + 0.003 * math.sin(index * 1.7) for index, value in enumerate(benchmark)]
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(benchmark),
            "sh600000": _make_bars(_linear_returns(1.2)),
            "sz000001": _make_bars(noisy),
        },
    )
    positions = [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "tags": ["银行"]},
    ]

    result = stress_test(positions, {"sh600000": 10.0, "sz000001": 10.0}, days=100)
    correlation = _scenarios(result)["correlation_shock"]

    assert correlation["status"] == "ok"
    assert correlation["daily_vol_correlated_pct"] > correlation["daily_vol_empirical_pct"]
    assert correlation["diversification_benefit_amount"] > 0
    assert correlation["diversification_benefit_pct"] > 0
    assert correlation["loss_amount"] == pytest.approx(
        correlation["loss_95_empirical_amount"] + correlation["diversification_benefit_amount"], abs=0.02
    )


# ────────────────────────────────────────────────────────────────
# 缺失与降级
# ────────────────────────────────────────────────────────────────


def test_missing_quote_excluded_and_coverage_below_one(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.2)),
            "sz000001": _make_bars(_linear_returns(0.8)),
        },
    )
    positions = [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "cost": 8.0, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "cost": 8.0, "tags": ["银行"]},
    ]

    result = stress_test(positions, {"sh600000": 10.0}, days=100)

    assert result["base_value"] == 1800.0  # 缺行情持仓按成本 8×100 计入基数
    assert result["covered_value"] == 1000.0
    assert result["coverage_pct"] == pytest.approx(55.56, abs=0.01)
    assert result["conclusions_allowed"] is False
    assert result["missing"][0]["code"] == "sz000001"
    assert "成本价" in result["missing"][0]["reason"]

    # 已覆盖部分仍按 beta 计算：12% × 1000 = 120 元
    index_scenario = _scenarios(result)["index_down"]
    assert index_scenario["loss_amount"] == pytest.approx(120.0, abs=0.5)
    assert index_scenario["loss_pct"] == pytest.approx(12.0, abs=0.05)


def test_missing_without_cost_blocks_conclusions(monkeypatch):
    """缺行情且无成本价时无法计入基数，但命中 missing 仍应禁止结论。"""
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.2)),
        },
    )
    positions = [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "tags": ["银行"]},
    ]

    result = stress_test(positions, {"sh600000": 10.0}, days=100)

    assert result["coverage_pct"] == 100.0  # 未知市值无法进入基数
    assert result["missing"][0]["code"] == "sz000001"
    assert result["conclusions_allowed"] is False


def test_beta_insufficient_falls_back_to_one_and_discloses(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.2)),
            "sz000001": _make_bars(_linear_returns(0.8, count=30)),
        },
    )
    positions = [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "tags": ["银行"]},
    ]

    result = stress_test(positions, {"sh600000": 10.0, "sz000001": 10.0}, days=100)
    index_scenario = _scenarios(result)["index_down"]
    assumptions = "\n".join(index_scenario["assumptions"])

    assert "beta=None" in assumptions
    assert "beta=1.0" in assumptions
    assert "平安银行" in assumptions
    # (1.2 × 1000 + 1.0 × 1000) × 10% / 2000 = 11%
    assert index_scenario["loss_pct"] == pytest.approx(11.0, abs=0.05)


def test_correlation_insufficient_when_common_days_below_threshold(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns(count=30)),
            "sh600000": _make_bars(_linear_returns(1.2, count=30)),
        },
    )
    result = stress_test(
        [{"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]}],
        {"sh600000": 10.0},
        days=30,
    )
    correlation = _scenarios(result)["correlation_shock"]

    assert correlation["status"] == "insufficient"
    assert correlation["loss_pct"] is None
    assert correlation["loss_amount"] is None
    assert correlation["sample_days"] == 30
    assert "低于 40 日门槛" in "\n".join(correlation["assumptions"])
    # 其余情景仍可测算（beta 同样不足 → 按 1.0）
    assert _scenarios(result)["index_down"]["status"] == "ok"


def test_position_without_any_kline(monkeypatch):
    """持仓有报价但无日线：指数情景按 beta=1.0，相关性情景样本不足。"""
    _patch_klines(monkeypatch, {"sh000300": _make_bars(_benchmark_returns())})
    result = stress_test(
        [{"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]}],
        {"sh600000": 10.0},
        days=100,
    )
    scenarios = _scenarios(result)

    assert scenarios["index_down"]["loss_pct"] == pytest.approx(10.0, abs=0.01)
    assert "beta=None" in "\n".join(scenarios["index_down"]["assumptions"])
    assert scenarios["correlation_shock"]["status"] == "insufficient"
    assert scenarios["correlation_shock"]["missing"][0]["code"] == "sh600000"


# ────────────────────────────────────────────────────────────────
# 行业与自定义情景
# ────────────────────────────────────────────────────────────────


def test_sector_of_callback_overrides_tags(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.0)),
            "sz000001": _make_bars(_linear_returns(1.0)),
        },
    )
    positions = [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "tags": ["银行"]},
    ]

    result = stress_test(
        positions,
        {"sh600000": 10.0, "sz000001": 10.0},
        days=100,
        sector_of=lambda code: "科技" if code.startswith("sh") else "金融",
    )
    sector_scenario = _scenarios(result)["sector_down"]

    assert sector_scenario["impact_sector"] == "科技"
    assert sector_scenario["impact_sector_weight_pct"] == 50.0
    assert sector_scenario["loss_pct"] == pytest.approx(7.5, abs=0.01)  # 50% × 15%


def test_custom_scenario_combines_beta_and_sector(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.0)),
            "sh601318": _make_bars(_linear_returns(1.0)),
        },
    )
    positions = [
        {"code": "sh600000", "name": "恒瑞医药", "quantity": 100, "tags": ["医药"]},
        {"code": "sh601318", "name": "中国平安", "quantity": 100, "tags": ["保险"]},
    ]
    customs = [
        {
            "key": "medical_selloff",
            "label": "医药大幅调整",
            "market_shock": -0.08,
            "sector": "医药",
            "sector_shock": -0.2,
        }
    ]

    result = stress_test(positions, {"sh600000": 10.0, "sh601318": 10.0}, days=100, customs=customs)
    custom = _scenarios(result)["medical_selloff"]

    assert custom["label"] == "医药大幅调整"
    assert custom["status"] == "ok"
    # 医药：1000 × (8% + 20%) = 280；保险：1000 × 8% = 80；合计 360 / 2000 = 18%
    assert custom["loss_amount"] == pytest.approx(360.0, abs=0.5)
    assert custom["loss_pct"] == pytest.approx(18.0, abs=0.05)
    assert custom["sector"] == "医药"
    assert any("不乘 beta" in item for item in custom["assumptions"])


def test_custom_scenario_without_matching_sector(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.0)),
        },
    )
    result = stress_test(
        [{"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]}],
        {"sh600000": 10.0},
        days=100,
        customs=[{"key": "medical", "market_shock": -0.08, "sector": "医药", "sector_shock": -0.2}],
    )
    custom = _scenarios(result)["medical"]

    assert custom["loss_pct"] == pytest.approx(8.0, abs=0.01)
    assert any("无持仓匹配行业" in item for item in custom["assumptions"])


# ────────────────────────────────────────────────────────────────
# 空组合与文本报告
# ────────────────────────────────────────────────────────────────


def test_empty_portfolio(monkeypatch):
    _patch_klines(monkeypatch, {"sh000300": _make_bars(_benchmark_returns())})

    result = stress_test([], {}, days=100)

    assert result["base_value"] == 0.0
    assert result["covered_value"] == 0.0
    assert result["coverage_pct"] == 100.0
    assert result["missing"] == []
    assert result["conclusions_allowed"] is False
    assert {scenario["status"] for scenario in result["scenarios"]} == {"insufficient"}

    report = format_stress_report(result)
    assert "覆盖率：100.00%" in report
    assert "不构成投资建议或损失预测" in report


def test_format_stress_report_discloses_before_scenarios(monkeypatch):
    _patch_klines(
        monkeypatch,
        {
            "sh000300": _make_bars(_benchmark_returns()),
            "sh600000": _make_bars(_linear_returns(1.2)),
            "sz000001": _make_bars(_linear_returns(0.8, count=30)),
        },
    )
    positions = [
        {"code": "sh600000", "name": "浦发银行", "quantity": 100, "tags": ["银行"]},
        {"code": "sz000001", "name": "平安银行", "quantity": 100, "cost": 12.0, "tags": ["银行"]},
    ]
    result = stress_test(positions, {"sh600000": 10.0}, days=100)
    report = format_stress_report(result, top=1)

    assert report.index("覆盖率：") < report.index("缺失持仓：")
    assert report.index("缺失持仓：") < report.index("关键假设与口径：")
    assert report.index("关键假设与口径：") < report.index("情景结果：")
    assert report.index("情景结果：") < report.index("情景测算基于历史波动与线性近似")
    assert "平安银行" in report and "成本价" in report
    assert "主要贡献：" in report
    assert report.rstrip().endswith("情景测算基于历史波动与线性近似，不构成投资建议或损失预测")
