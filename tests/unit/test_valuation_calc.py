"""确定性估值计算与校验的单元测试。"""

from __future__ import annotations

import pytest

from business.valuation_calc import (
    SCENARIO_WEIGHTS,
    build_valuation_report,
    verify_valuation,
)

_FIN = {
    "ocf_per_share": 2.0,
    "eps": 1.5,
    "net_profit_yoy": 10.0,
    "net_margin": 23.63,
    "total_revenue": 100.0,
    "total_assets": 187.6,
    "net_assets": 100.7,
    "roe": 23.45,
}


class TestValuationReport:
    def test_good_inputs_pass_all_validation_checks(self):
        report = build_valuation_report(
            _FIN,
            20.0,
            industry="消费",
            growth_rate_pct=10.0,
            discount_rate_pct=10.0,
            terminal_growth_pct=3.0,
        )
        validation = report["validation"]
        assert validation["ok"] is True, validation["issues"]
        checks = {item["name"]: item for item in validation["checks"]}
        assert checks["sensitivity_center_matches_base"]["ok"] is True
        assert checks["sensitivity_monotonic_discount"]["ok"] is True
        assert checks["sensitivity_monotonic_growth"]["ok"] is True
        assert checks["dupont_formula"]["ok"] is True
        assert checks["dupont_roe_reconciliation"]["ok"] is True
        assert report["base"]["intrinsic_value"] > 0
        assert report["base"]["margin_of_safety"] == pytest.approx(54.6, abs=0.1)

    def test_center_sensitivity_cell_equals_base_value(self):
        report = build_valuation_report(
            _FIN,
            20.0,
            industry="消费",
            growth_rate_pct=10.0,
            discount_rate_pct=10.0,
            terminal_growth_pct=3.0,
        )
        matrix = report["sensitivity"]["matrix"]
        center = matrix[len(matrix) // 2][len(matrix[0]) // 2]
        assert center == report["base"]["intrinsic_value"]
        assert report["scenarios"]["intrinsic_value"] == pytest.approx(
            sum(
                report["scenarios"]["scenarios"][name]["intrinsic_value"]
                * report["scenarios"]["scenario_weights"][name]
                for name in ("bear", "base", "bull")
            ),
            abs=0.05,
        )

    def test_scenario_weights_match_cycle_position_and_sum_to_one(self):
        report = build_valuation_report(_FIN, 20.0, cycle_position="high", discount_rate_pct=10.0)
        assert report["scenarios"]["scenario_weights"] == SCENARIO_WEIGHTS["high"]
        assert sum(report["scenarios"]["scenario_weights"].values()) == pytest.approx(1.0)

    def test_missing_cash_flow_fails_validation_without_raising(self):
        report = build_valuation_report({}, 20.0, discount_rate_pct=10.0)
        assert report["base"]["error"] == "无可用现金流数据"
        assert report["validation"]["ok"] is False
        assert any("无可用现金流数据" in issue for issue in report["validation"]["issues"])
        assert report["dupont"] is None

    def test_terminal_growth_not_below_discount_is_flagged_even_if_clamped(self):
        report = build_valuation_report(
            _FIN, 20.0, industry="消费", growth_rate_pct=10.0, discount_rate_pct=5.0, terminal_growth_pct=5.0
        )
        assert report["base"]["intrinsic_value"] > 0  # dcf 内部钳制，不崩溃
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["terminal_growth_below_discount_rate"]["ok"] is False
        assert "钳制" in checks["terminal_growth_below_discount_rate"]["detail"]
        assert report["validation"]["ok"] is False

    def test_dupont_mismatch_fails_reconciliation(self):
        fin = {
            "ocf_per_share": 2.0,
            "eps": 1.5,
            "net_profit_yoy": 10.0,
            "net_margin": 10.0,
            "total_revenue": 50.0,
            "total_assets": 100.0,
            "net_assets": 50.0,
            "roe": 40.0,
        }
        report = build_valuation_report(fin, 20.0, discount_rate_pct=10.0, growth_rate_pct=5.0)
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["dupont_roe_reconciliation"]["ok"] is False
        assert report["validation"]["ok"] is False

    def test_verify_detects_tampered_intrinsic_value(self):
        report = build_valuation_report(_FIN, 20.0, discount_rate_pct=10.0, growth_rate_pct=10.0)
        report["base"]["intrinsic_value"] += 15.0
        result = verify_valuation(report)
        assert result["ok"] is False
        failed = {item["name"] for item in result["checks"] if not item["ok"]}
        assert "margin_formula" in failed
        assert "sensitivity_center_matches_base" in failed

    def test_non_positive_price_is_flagged(self):
        report = build_valuation_report(_FIN, 0, discount_rate_pct=10.0, growth_rate_pct=10.0)
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["price_positive"]["ok"] is False
        assert report["validation"]["ok"] is False

    def test_industry_fallback_discount_rate_used_when_not_given(self):
        report = build_valuation_report(_FIN, 20.0, industry="消费", growth_rate_pct=10.0)
        assert report["base"]["wacc_source"].startswith("行业字典")
        assert report["base"]["discount_rate"] == pytest.approx(9.0)
        assert report["validation"]["ok"] is True


class TestReviewRegressions:
    def test_invalid_discount_rates_return_unavailable_report_without_crashing(self):
        for bad_rate in (-100.0, -50.0, 0.0, 100.0, float("nan"), float("inf")):
            report = build_valuation_report(
                _FIN, 20.0, growth_rate_pct=10.0, discount_rate_pct=bad_rate
            )
            assert report["validation"]["ok"] is False
            assert "折现率" in report["base"]["error"]
            assert any("折现率" in issue for issue in report["validation"]["issues"])
            assert report["scenarios"]["intrinsic_value"] is None

    def test_explicit_growth_is_normalized_consistently_for_scenarios(self):
        high = build_valuation_report(
            _FIN, 20.0, growth_rate_pct=50.0, discount_rate_pct=10.0, terminal_growth_pct=3.0
        )
        assert high["inputs"]["effective_growth_rate_pct"] == 30.0
        assert high["base"]["growth_rate"] == 30.0
        scenarios = high["scenarios"]["scenarios"]
        assert [scenarios[name]["growth_rate"] for name in ("bear", "base", "bull")] == [6.0, 15.0, 30.0]
        assert high["validation"]["ok"] is True, high["validation"]["issues"]

        low = build_valuation_report(
            _FIN, 20.0, growth_rate_pct=0.0, discount_rate_pct=10.0, terminal_growth_pct=3.0
        )
        assert low["inputs"]["effective_growth_rate_pct"] == 1.0
        low_scenarios = low["scenarios"]["scenarios"]
        assert [low_scenarios[name]["growth_rate"] for name in ("bear", "base", "bull")] == [1.0, 1.0, 1.0]
        assert low["validation"]["ok"] is True, low["validation"]["issues"]

    def test_non_integer_terminal_growth_is_not_misreported_as_clamped(self):
        report = build_valuation_report(
            _FIN,
            20.0,
            industry="消费",
            growth_rate_pct=10.0,
            discount_rate_pct=10.0,
            terminal_growth_pct=2.55,
        )
        assert report["inputs"]["effective_terminal_growth_pct"] == 2.55
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["terminal_growth_below_discount_rate"]["ok"] is True
        assert "钳制" not in checks["terminal_growth_below_discount_rate"]["detail"]
        assert report["validation"]["ok"] is True, report["validation"]["issues"]

    def test_tampering_dupont_reconciliation_flag_is_detected(self):
        fin = dict(_FIN)
        fin["roe"] = 40.0  # 重建 ROE 约 23.47%，偏差 > 2pp
        report = build_valuation_report(fin, 20.0, discount_rate_pct=10.0, growth_rate_pct=10.0)
        assert report["validation"]["ok"] is False
        report["dupont"]["reconciliation_ok"] = True
        report["dupont"]["warning"] = ""
        result = verify_valuation(report)
        assert result["ok"] is False
        assert "dupont_roe_reconciliation" in {item["name"] for item in result["checks"] if not item["ok"]}

    def test_zero_dupont_inputs_warning_fails_reconciliation(self):
        fin = {
            "ocf_per_share": 2.0,
            "eps": 1.5,
            "net_profit_yoy": 10.0,
            "net_margin": 0.0,
            "total_revenue": 0.0,
            "total_assets": 0.0,
            "net_assets": 0.0,
            "roe": 0.0,
        }
        report = build_valuation_report(fin, 20.0, discount_rate_pct=10.0, growth_rate_pct=10.0)
        assert report["dupont"]["reconciliation_ok"] is True  # 原算子 0<=2pp
        assert report["dupont"]["warning"]
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["dupont_roe_reconciliation"]["ok"] is False
        assert report["validation"]["ok"] is False

    def test_missing_dupont_fields_is_explicit_not_applicable(self):
        report = build_valuation_report(_FIN_ONLY_CASH, 20.0, discount_rate_pct=10.0, growth_rate_pct=10.0)
        assert report["dupont"] is None
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["dupont_roe_reconciliation"]["applicable"] is False
        assert checks["dupont_roe_reconciliation"]["ok"] is True
        assert report["validation"]["ok"] is True, report["validation"]["issues"]

    def test_malformed_report_fails_closed_without_raising(self):
        base_report = build_valuation_report(
            _FIN, 20.0, discount_rate_pct=10.0, growth_rate_pct=10.0
        )
        for mutate in (
            lambda r: r["base"].__setitem__("margin_of_safety", "bad"),
            lambda r: r["base"].__setitem__("discount_rate", "x"),
            lambda r: r["sensitivity"]["cells"][0].pop("discount_rate_pct", None),
            lambda r: r["scenarios"]["scenarios"].pop("bear", None),
        ):
            tampered = __import__("copy").deepcopy(base_report)
            mutate(tampered)
            result = verify_valuation(tampered)
            assert result["ok"] is False
        assert verify_valuation(["not", "a", "dict"])["ok"] is False

    def test_sensitivity_units_are_percent_and_parameters_match_base(self):
        report = build_valuation_report(
            _FIN, 20.0, industry="消费", discount_rate_pct=10.0, growth_rate_pct=10.0, terminal_growth_pct=3.0
        )
        sensitivity = report["sensitivity"]
        assert sensitivity["base_discount_rate_pct"] == 10.0
        assert sensitivity["base_terminal_growth_pct"] == 3.0
        assert sensitivity["discount_rate_offsets_pct"] == [-2.0, -1.0, 0.0, 1.0, 2.0]
        assert sensitivity["terminal_growth_offsets_pct"] == [-1.0, 0.0, 1.0]
        first = sensitivity["cells"][0]
        assert first["discount_rate_pct"] == 8.0
        assert first["terminal_growth_pct"] == 2.0
        checks = {item["name"]: item for item in report["validation"]["checks"]}
        assert checks["sensitivity_parameters_match_base"]["ok"] is True

    def test_input_data_quality_conclusions_false_fails_validation(self):
        report = build_valuation_report(
            _FIN, 20.0, discount_rate_pct=10.0, growth_rate_pct=10.0
        )
        report["data_quality"] = {"status": "degraded", "conclusions_allowed": False}
        result = verify_valuation(report)
        assert result["ok"] is False
        checks = {item["name"]: item for item in result["checks"]}
        assert checks["input_data_quality_usable"]["ok"] is False


_FIN_ONLY_CASH = {"ocf_per_share": 2.0, "eps": 1.5, "net_profit_yoy": 10.0}
