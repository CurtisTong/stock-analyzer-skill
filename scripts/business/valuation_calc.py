# mypy: disable-error-code=union-attr
"""确定性估值计算与校验算子（DCF / 三情景 / 敏感性 / 杜邦）。

本模块把 research financial 模式中的关键估值数字收口到可复算的 Python
算子，LLM 只引用脚本输出，不手算 WACC、安全边际或敏感性网格：

- 基础 DCF（复用 strategies.factors.dcf.dcf_valuation）
- 三情景 DCF（悲观 / 中性 / 乐观，按周期位置加权）
- WACC × 永续增长率敏感性矩阵
- 杜邦三因子分解（复用 strategies.factors.dupont.dupont_analysis）
- 结果一致性校验：安全边际公式、情景加权/排序、敏感性中心值与单调性、
  杜邦 ROE 对账、输入 data_quality 门禁

所有输出为纯函数结果，不发起网络请求；未显式给定折现率时使用
dcf_valuation 的行业字典口径，保证离线可复现。所有比率字段统一以百分数
（如 10.0 表示 10%）输出，敏感性单元格使用 `_pct` 后缀标明口径。
"""

from __future__ import annotations

import math
from typing import Any

from common import to_float
from strategies.factors.dcf import dcf_valuation
from strategies.factors.dupont import RECONCILIATION_THRESHOLD_PP, dupont_analysis

# 周期位置 -> 三情景权重（与 strategies.factors.dcf 的三情景口径一致）
SCENARIO_WEIGHTS = {
    "high": {"bear": 0.80, "base": 0.15, "bull": 0.05},
    "mid": {"bear": 0.25, "base": 0.50, "bull": 0.25},
    "low": {"bear": 0.05, "base": 0.15, "bull": 0.80},
    "unknown": {"bear": 0.25, "base": 0.50, "bull": 0.25},
}

DISCOUNT_RATE_OFFSETS = (-0.02, -0.01, 0.0, 0.01, 0.02)
TERMINAL_GROWTH_OFFSETS = (-0.01, 0.0, 0.01)
SCENARIO_NAMES = ("bear", "base", "bull")

# 分配舍入容差（内在价值元 / 百分点）
_TOLERANCE = 0.05
_TOLERANCE_PP = 0.15

DUPONT_FIELDS = (
    "net_margin",
    "total_revenue",
    "total_assets",
    "net_assets",
    "total_liability",
    "debt_ratio",
    "roe",
)


def _number(value: Any) -> float | None:
    """严格数值提取：仅接受有限 int/float（排除 bool/字符串/NaN/inf）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _clean_finance(fin: dict | None) -> dict:
    return dict(fin) if isinstance(fin, dict) else {}


def _has_dupont_inputs(fin: dict) -> bool:
    return any(fin.get(key) is not None for key in DUPONT_FIELDS)


def _normalize_growth(fin: dict, growth_decimal: float | None) -> float:
    """按 dcf_valuation 的口径确定有效高增长期增速（小数，1%-30%）。"""
    if growth_decimal is None:
        profit_yoy = to_float(fin.get("net_profit_yoy", fin.get("PARENTNETPROFITTZ", 0)))
        growth = min(profit_yoy / 100, 0.30) if profit_yoy > 0 else 0.05
    else:
        growth = growth_decimal
    return max(0.01, min(growth, 0.30))


def _weighted_margin(intrinsic_value: float, price: float) -> float | None:
    if price <= 0:
        return None
    return round((intrinsic_value - price) / price * 100, 1)


def _scenario_valuation(
    price: float,
    fin: dict,
    *,
    base_growth: float,
    discount_rate: float,
    terminal_growth: float,
    industry: str,
    cycle_position: str,
    years_high: int,
    years_transition: int,
) -> dict:
    """用统一有效参数计算三情景，确保与基础 DCF / 敏感性口径一致。"""
    weights = SCENARIO_WEIGHTS.get(cycle_position, SCENARIO_WEIGHTS["unknown"])
    # 保持 bull >= base >= bear，低增速时三者可相等（避免 base 被抬到 bull 之上）
    bull = base_growth
    base_scenario = min(max(0.01, base_growth * 0.5), bull)
    bear = min(max(0.01, base_growth * 0.2), base_scenario)
    growth_inputs = {"bear": bear, "base": base_scenario, "bull": bull}

    scenarios: dict[str, dict] = {}
    for name in SCENARIO_NAMES:
        result = dcf_valuation(
            price,
            fin,
            growth_rate=growth_inputs[name],
            discount_rate=discount_rate,
            terminal_growth=terminal_growth,
            years_high=years_high,
            years_transition=years_transition,
            industry=industry,
        )
        item: dict[str, Any] = {"growth_rate": round(growth_inputs[name] * 100, 1)}
        if result.get("error"):
            item["error"] = result["error"]
            item["intrinsic_value"] = None
            item["margin_of_safety"] = None
        else:
            item["intrinsic_value"] = result["intrinsic_value"]
            item["margin_of_safety"] = result["margin_of_safety"]
        scenarios[name] = item

    if any(item.get("intrinsic_value") is None for item in scenarios.values()):
        return {
            "intrinsic_value": None,
            "margin_of_safety": None,
            "scenarios": scenarios,
            "scenario_weights": weights,
            "cycle_position": cycle_position,
            "method": "dcf_scenario",
        }

    weighted_value = round(sum(scenarios[name]["intrinsic_value"] * weights[name] for name in SCENARIO_NAMES), 2)
    return {
        "intrinsic_value": weighted_value,
        "margin_of_safety": _weighted_margin(weighted_value, price),
        "scenarios": scenarios,
        "scenario_weights": weights,
        "cycle_position": cycle_position,
        "method": "dcf_scenario",
    }


def _sensitivity(
    price: float,
    fin: dict,
    *,
    base_growth: float,
    base_discount_rate: float,
    base_terminal_growth: float,
    industry: str,
    years_high: int,
    years_transition: int,
) -> dict:
    """WACC × 永续增长率敏感性矩阵（行=折现率，列=永续增长率，单位均为 %）。"""
    cells: list[dict] = []
    matrix: list[list[float | None]] = []
    for d_offset in DISCOUNT_RATE_OFFSETS:
        discount_rate = round(base_discount_rate + d_offset, 4)
        row: list[float | None] = []
        if not 0 < discount_rate < 1:
            for g_offset in TERMINAL_GROWTH_OFFSETS:
                cells.append(
                    {
                        "discount_rate_pct": round(discount_rate * 100, 4),
                        "terminal_growth_pct": round((base_terminal_growth + g_offset) * 100, 4),
                        "intrinsic_value": None,
                        "clamped": True,
                        "error": "折现率超出 (0, 1) 区间",
                    }
                )
                row.append(None)
            matrix.append(row)
            continue
        for g_offset in TERMINAL_GROWTH_OFFSETS:
            terminal_growth = round(base_terminal_growth + g_offset, 4)
            clamped = terminal_growth >= discount_rate
            result = dcf_valuation(
                price,
                fin,
                growth_rate=base_growth,
                discount_rate=discount_rate,
                terminal_growth=terminal_growth,
                years_high=years_high,
                years_transition=years_transition,
                industry=industry,
            )
            cell: dict[str, Any] = {
                "discount_rate_pct": round(discount_rate * 100, 4),
                "terminal_growth_pct": round(terminal_growth * 100, 4),
            }
            if result.get("error"):
                cell.update(intrinsic_value=None, clamped=clamped, error=result["error"])
                row.append(None)
            else:
                cell.update(intrinsic_value=result["intrinsic_value"], clamped=clamped)
                row.append(result["intrinsic_value"])
            cells.append(cell)
        matrix.append(row)
    return {
        "base_discount_rate_pct": round(base_discount_rate * 100, 4),
        "base_terminal_growth_pct": round(base_terminal_growth * 100, 4),
        "discount_rate_offsets_pct": [round(offset * 100, 2) for offset in DISCOUNT_RATE_OFFSETS],
        "terminal_growth_offsets_pct": [round(offset * 100, 2) for offset in TERMINAL_GROWTH_OFFSETS],
        "cells": cells,
        "matrix": matrix,
    }


def _check(name: str, ok: bool, detail: str, *, applicable: bool = True) -> dict:
    return {"name": name, "ok": bool(ok), "detail": detail, "applicable": bool(applicable)}


def _unavailable_report(inputs: dict, price: float, error: str, cycle_position: str) -> dict:
    return {
        "method": "deterministic_valuation",
        "inputs": inputs,
        "base": {"error": error, "price": price, "method": "dcf"},
        "scenarios": {
            "intrinsic_value": None,
            "margin_of_safety": None,
            "scenarios": {
                name: {"intrinsic_value": None, "margin_of_safety": None, "error": error} for name in SCENARIO_NAMES
            },
            "scenario_weights": SCENARIO_WEIGHTS.get(cycle_position, SCENARIO_WEIGHTS["unknown"]),
            "cycle_position": cycle_position,
            "method": "dcf_scenario",
            "error": error,
        },
        "sensitivity": {
            "base_discount_rate_pct": None,
            "base_terminal_growth_pct": None,
            "discount_rate_offsets_pct": [round(offset * 100, 2) for offset in DISCOUNT_RATE_OFFSETS],
            "terminal_growth_offsets_pct": [round(offset * 100, 2) for offset in TERMINAL_GROWTH_OFFSETS],
            "cells": [],
            "matrix": [],
            "error": error,
        },
        "dupont": None,
        "error": error,
    }


def verify_valuation(report: dict) -> dict:
    """对估值报告做独立一致性校验，返回 {ok, checks, issues}。

    不信任上游报告中的布尔结论：重新按输出数值套公式、核对情景完整性与排序、
    对照敏感性中心格/参数一致性与单调性、独立重算杜邦对账阈值，并检查
    ``data_quality`` 门禁。畸形报告返回 ``ok=False`` 而不是抛异常。
    """
    try:
        return _verify_valuation(report)
    except Exception as exc:  # noqa: BLE001 - 校验器必须 fail-closed 而非崩溃
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("business.valuation_calc.verify_valuation", exc)
        detail = f"报告结构异常: {type(exc).__name__}: {exc}"
        return {"ok": False, "checks": [_check("report_structure", False, detail)], "issues": [detail]}


def _verify_valuation(report: dict) -> dict:
    if not isinstance(report, dict):
        detail = "报告不是 JSON 对象"
        return {"ok": False, "checks": [_check("report_structure", False, detail)], "issues": [detail]}

    checks: list[dict] = []
    base = report.get("base") if isinstance(report.get("base"), dict) else {}
    inputs = report.get("inputs") if isinstance(report.get("inputs"), dict) else {}
    price = _number(inputs.get("price"))
    if price is None:
        price = _number(base.get("price"))

    intrinsic = _number(base.get("intrinsic_value"))
    base_error = base.get("error")
    available = not base_error and intrinsic is not None
    price_ok = price is not None and price > 0
    checks.append(_check("price_positive", price_ok, f"price={price}"))
    checks.append(
        _check(
            "valuation_available",
            bool(not base_error and intrinsic is not None and intrinsic > 0),
            str(base_error) if base_error else f"intrinsic_value={intrinsic}",
        )
    )

    discount_pct = _number(base.get("discount_rate"))
    terminal_pct = _number(base.get("terminal_growth"))
    if available and price_ok:
        assert intrinsic is not None and price is not None
        expected_margin = round((intrinsic - price) / price * 100, 1)
        actual_margin = _number(base.get("margin_of_safety"))
        checks.append(
            _check(
                "margin_formula",
                actual_margin is not None and abs(actual_margin - expected_margin) <= _TOLERANCE,
                f"报告={base.get('margin_of_safety')}, 复算={expected_margin}",
            )
        )
        checks.append(
            _check(
                "wacc_reasonable",
                discount_pct is not None and 0 < discount_pct < 100,
                f"discount_rate={discount_pct}%",
            )
        )
        requested_terminal_pct = _number(inputs.get("terminal_growth_pct"))
        effective_terminal_pct = _number(inputs.get("effective_terminal_growth_pct"))
        effective_discount_pct = _number(inputs.get("effective_discount_rate_pct"))
        compare_discount = effective_discount_pct if effective_discount_pct is not None else discount_pct
        effective_ok = (
            compare_discount is not None
            and requested_terminal_pct is not None
            and requested_terminal_pct < compare_discount
        )
        detail = f"terminal_growth={requested_terminal_pct}% vs discount_rate={compare_discount}%"
        if not effective_ok and compare_discount is not None and requested_terminal_pct is not None:
            clamped = effective_terminal_pct
            if clamped is None:
                clamped = terminal_pct
            detail = (
                f"输入 terminal_growth={requested_terminal_pct}% >= "
                f"discount_rate={compare_discount}%（已按 r-1pp 钳制为 {clamped}%）"
            )
        checks.append(_check("terminal_growth_below_discount_rate", effective_ok, detail))
    else:
        checks.append(_check("margin_formula", False, "估值不可用，无法复算安全边际"))
        checks.append(_check("wacc_reasonable", False, "估值不可用，无法核对折现率"))
        checks.append(_check("terminal_growth_below_discount_rate", False, "估值不可用"))

    # ---- 三情景完整性、权重、公式与排序 ----
    scenarios_block = report.get("scenarios") if isinstance(report.get("scenarios"), dict) else {}
    scenarios = scenarios_block.get("scenarios") if isinstance(scenarios_block.get("scenarios"), dict) else {}
    weights = (
        scenarios_block.get("scenario_weights") if isinstance(scenarios_block.get("scenario_weights"), dict) else {}
    )
    weight_values = [_number(weights.get(name)) for name in SCENARIO_NAMES]
    weight_sum = sum(v for v in weight_values if v is not None)
    weights_ok = all(v is not None for v in weight_values) and abs(weight_sum - 1.0) <= 1e-6
    checks.append(_check("scenario_weights_sum_to_one", weights_ok, f"sum={weight_sum}, weights={weights}"))

    complete = True
    scenario_numbers: dict[str, tuple[float, float, float]] = {}
    for name in SCENARIO_NAMES:
        item = scenarios.get(name)
        if not isinstance(item, dict):
            complete = False
            break
        value = _number(item.get("intrinsic_value"))
        margin = _number(item.get("margin_of_safety"))
        growth = _number(item.get("growth_rate"))
        if value is None or margin is None or growth is None:
            complete = False
            break
        scenario_numbers[name] = (value, margin, growth)
    checks.append(
        _check(
            "scenario_complete",
            complete,
            "bear/base/bull 均含数值型 intrinsic_value/margin_of_safety/growth_rate",
        )
    )

    if complete and price_ok and intrinsic is not None:
        assert price is not None
        margin_ok = all(
            abs(margin - round((value - price) / price * 100, 1)) <= _TOLERANCE
            for value, margin, _ in scenario_numbers.values()
        )
        checks.append(
            _check(
                "scenario_margin_formula",
                margin_ok,
                "; ".join(
                    f"{name}: 报告={item['margin_of_safety']}, 复算="
                    f"{round((item['intrinsic_value'] - price) / price * 100, 1)}"
                    for name, item in scenarios.items()
                    if isinstance(item, dict)
                ),
            )
        )
        weighted_value_sum = 0.0
        weighted_margin_sum = 0.0
        for name in SCENARIO_NAMES:
            name_weight = float(weights.get(name) or 0.0)
            weighted_value_sum += scenario_numbers[name][0] * name_weight
            weighted_margin_sum += scenario_numbers[name][1] * name_weight
        weighted_value = round(weighted_value_sum, 2)
        actual_value = _number(scenarios_block.get("intrinsic_value"))
        weighted_margin = round(weighted_margin_sum, 1)
        actual_margin = _number(scenarios_block.get("margin_of_safety"))
        checks.append(
            _check(
                "scenario_weighted_value",
                actual_value is not None
                and abs(actual_value - weighted_value) <= _TOLERANCE
                and actual_margin is not None
                and abs(actual_margin - weighted_margin) <= _TOLERANCE_PP,
                f"报告价值={actual_value}/复算={weighted_value}; " f"报告边际={actual_margin}/复算={weighted_margin}",
            )
        )
        ordered = (
            scenario_numbers["bull"][2] >= scenario_numbers["base"][2] >= scenario_numbers["bear"][2]
            and scenario_numbers["bull"][0] >= scenario_numbers["base"][0] - _TOLERANCE
            and scenario_numbers["base"][0] >= scenario_numbers["bear"][0] - _TOLERANCE
        )
        checks.append(
            _check(
                "scenario_order",
                ordered,
                "增速/内在价值需满足 bull >= base >= bear："
                + ", ".join(
                    f"{name}=({scenario_numbers[name][2]}%, {scenario_numbers[name][0]})" for name in SCENARIO_NAMES
                ),
            )
        )
    else:
        for name in ("scenario_margin_formula", "scenario_weighted_value", "scenario_order"):
            checks.append(_check(name, False, "情景估值缺失或不完整"))

    # ---- 敏感性中心值、参数一致性与单调性 ----
    sensitivity = report.get("sensitivity") if isinstance(report.get("sensitivity"), dict) else {}
    matrix = sensitivity.get("matrix") if isinstance(sensitivity.get("matrix"), list) else []
    if available and matrix and len(matrix) == len(DISCOUNT_RATE_OFFSETS):
        assert intrinsic is not None
        rows_ok = all(isinstance(row, list) and len(row) == len(TERMINAL_GROWTH_OFFSETS) for row in matrix)
        center = None
        if rows_ok:
            raw_center = _number(matrix[len(DISCOUNT_RATE_OFFSETS) // 2][len(TERMINAL_GROWTH_OFFSETS) // 2])
            center = raw_center
        checks.append(
            _check(
                "sensitivity_center_matches_base",
                center is not None and abs(center - intrinsic) <= _TOLERANCE,
                f"中心格={center}, 基础估值={intrinsic}",
            )
        )
        sens_discount = _number(sensitivity.get("base_discount_rate_pct"))
        sens_terminal = _number(sensitivity.get("base_terminal_growth_pct"))
        params_ok = (
            discount_pct is not None
            and terminal_pct is not None
            and sens_discount is not None
            and sens_terminal is not None
            and abs(sens_discount - discount_pct) <= 0.11
            and abs(sens_terminal - terminal_pct) <= 0.11
        )
        checks.append(
            _check(
                "sensitivity_parameters_match_base",
                params_ok,
                f"base=({discount_pct}%, {terminal_pct}%), sensitivity=({sens_discount}%, {sens_terminal}%)",
            )
        )

        # 单调性检查：只在未触发 r<=g 钳制的单元格之间比较
        cells = sensitivity.get("cells") if isinstance(sensitivity.get("cells"), list) else []
        grid: dict[tuple[float, float], dict] = {}
        cells_parse_ok = True
        for cell in cells:
            if not isinstance(cell, dict):
                cells_parse_ok = False
                continue
            r = _number(cell.get("discount_rate_pct"))
            g = _number(cell.get("terminal_growth_pct"))
            if r is None or g is None:
                cells_parse_ok = False
                continue
            grid[(r, g)] = cell
        discount_rates = sorted({key[0] for key in grid})
        terminal_growths = sorted({key[1] for key in grid})
        monotonic_discount = cells_parse_ok and len(grid) >= len(DISCOUNT_RATE_OFFSETS) * len(TERMINAL_GROWTH_OFFSETS)
        monotonic_growth = monotonic_discount
        detail_discount = "ok" if monotonic_discount else "敏感性单元格缺失或不可解析"
        detail_growth = detail_discount
        if monotonic_discount:
            for g in terminal_growths:
                sequence = []
                for r in discount_rates:
                    cell = grid.get((r, g)) or {}
                    value = _number(cell.get("intrinsic_value"))
                    if not cell.get("clamped") and value is not None:
                        sequence.append(value)
                for left, right in zip(sequence, sequence[1:]):
                    if right > left + _TOLERANCE:
                        monotonic_discount = False
                        detail_discount = f"折现率上升但估值上升: {left} -> {right}"
                        break
                if not monotonic_discount:
                    break
            for r in discount_rates:
                sequence = []
                for g in terminal_growths:
                    cell = grid.get((r, g)) or {}
                    value = _number(cell.get("intrinsic_value"))
                    if not cell.get("clamped") and value is not None:
                        sequence.append(value)
                for left, right in zip(sequence, sequence[1:]):
                    if right < left - _TOLERANCE:
                        monotonic_growth = False
                        detail_growth = f"永续增长率上升但估值下降: {left} -> {right}"
                        break
                if not monotonic_growth:
                    break
        checks.append(_check("sensitivity_monotonic_discount", monotonic_discount, detail_discount))
        checks.append(_check("sensitivity_monotonic_growth", monotonic_growth, detail_growth))
    else:
        for name in (
            "sensitivity_center_matches_base",
            "sensitivity_parameters_match_base",
            "sensitivity_monotonic_discount",
            "sensitivity_monotonic_growth",
        ):
            checks.append(_check(name, False, "估值不可用或缺敏感性矩阵"))

    # ---- 杜邦公式与独立重算对账 ----
    dupont = report.get("dupont")
    if dupont is None:
        checks.append(_check("dupont_roe_reconciliation", True, "not_applicable: 输入无杜邦字段", applicable=False))
    elif not isinstance(dupont, dict):
        checks.append(_check("dupont_formula", False, "dupont 字段不是 JSON 对象"))
        checks.append(_check("dupont_roe_reconciliation", False, "dupont 字段不是 JSON 对象"))
    else:
        margin_pct = _number(dupont.get("net_margin"))
        turnover = _number(dupont.get("asset_turnover"))
        multiplier = _number(dupont.get("equity_multiplier"))
        actual_roe = _number(dupont.get("roe_reconstructed"))
        formula_ok = (
            margin_pct is not None
            and turnover is not None
            and multiplier is not None
            and actual_roe is not None
            and abs(actual_roe - round(margin_pct * turnover * multiplier, 2)) <= _TOLERANCE
        )
        recomputed_roe: float | None = None
        if margin_pct is not None and turnover is not None and multiplier is not None:
            recomputed_roe = round(margin_pct * turnover * multiplier, 2)
        checks.append(
            _check(
                "dupont_formula",
                formula_ok,
                f"报告={dupont.get('roe_reconstructed')}, 复算={recomputed_roe}",
            )
        )
        original = _number(dupont.get("roe_original"))
        reported_error = _number(dupont.get("reconciliation_error"))
        warning = dupont.get("warning")
        if (
            original is not None
            and actual_roe is not None
            and reported_error is not None
            and isinstance(dupont.get("reconciliation_ok"), bool)
        ):
            recomputed_error = round(abs(actual_roe - original), 2)
            reconcile_ok = (
                recomputed_error <= RECONCILIATION_THRESHOLD_PP
                and dupont["reconciliation_ok"] is True
                and abs(reported_error - recomputed_error) <= _TOLERANCE
                and (warning == "" or warning is None)
            )
            detail = (
                f"重算偏差={recomputed_error}pp (阈值 {RECONCILIATION_THRESHOLD_PP}pp), "
                f"报告 ok={dupont['reconciliation_ok']}, warning={warning or ''}"
            )
        else:
            reconcile_ok = False
            detail = "杜邦字段缺失或类型异常"
        checks.append(_check("dupont_roe_reconciliation", reconcile_ok, detail))

    # ---- 输入 data_quality 门禁（如 --input 传入 finance.py --json-envelope）----
    input_dq = report.get("data_quality")
    if input_dq is not None:
        usable = (
            isinstance(input_dq, dict)
            and input_dq.get("conclusions_allowed") is not False
            and input_dq.get("status") != "failed"
        )
        detail = (
            f"status={input_dq.get('status')}, conclusions_allowed={input_dq.get('conclusions_allowed')}"
            if isinstance(input_dq, dict)
            else f"data_quality 类型异常: {type(input_dq).__name__}"
        )
        checks.append(_check("input_data_quality_usable", usable, detail))

    failed = [item for item in checks if not item["ok"]]
    return {
        "ok": not failed,
        "checks": checks,
        "issues": [f"{item['name']}: {item['detail']}" for item in failed],
    }


def build_valuation_report(
    fin: dict | None,
    price: float | None,
    *,
    industry: str = "默认",
    growth_rate_pct: float | None = None,
    discount_rate_pct: float | None = None,
    terminal_growth_pct: float = 3.0,
    cycle_position: str = "unknown",
    years_high: int = 5,
    years_transition: int = 5,
) -> dict:
    """生成确定性估值报告（基础 DCF + 三情景 + 敏感性 + 杜邦 + 校验）。"""
    clean_fin = _clean_finance(fin)
    price_value = _number(price)
    if price_value is None:
        price_value = 0.0
    if cycle_position not in SCENARIO_WEIGHTS:
        cycle_position = "unknown"
    if not isinstance(years_high, int) or isinstance(years_high, bool) or years_high < 1:
        years_high = 1
    if not isinstance(years_transition, int) or isinstance(years_transition, bool) or years_transition < 0:
        years_transition = 0

    input_error: str | None = None
    growth_decimal: float | None = None
    discount_decimal: float | None = None
    terminal_number: float | None = 3.0

    if growth_rate_pct is not None:
        growth_number = _number(growth_rate_pct)
        if growth_number is None:
            input_error = "高增长期增速必须为有限数值"
        else:
            growth_decimal = growth_number / 100
    if terminal_growth_pct is not None:
        terminal_number = _number(terminal_growth_pct)
        if terminal_number is None:
            input_error = input_error or "永续增长率必须为有限数值"
    if terminal_number is None:
        terminal_number = 3.0

    if discount_rate_pct is not None:
        discount_number = _number(discount_rate_pct)
        if discount_number is None or not (0 < discount_number < 100):
            input_error = input_error or "折现率必须为有限数值且位于 (0, 100)% 区间"
        else:
            discount_decimal = discount_number / 100

    def _safe_pct(value: Any) -> float | None:
        number = _number(value)
        return None if number is None else round(number, 4)

    inputs: dict[str, Any] = {
        "price": price_value,
        "industry": industry,
        "cycle_position": cycle_position,
        "growth_rate_pct": _safe_pct(growth_rate_pct),
        "discount_rate_pct": _safe_pct(discount_rate_pct),
        "terminal_growth_pct": round(terminal_number, 4),
        "years_high": years_high,
        "years_transition": years_transition,
    }

    if input_error:
        report = _unavailable_report(inputs, price_value, input_error, cycle_position)
        report["dupont"] = dupont_analysis(clean_fin) if _has_dupont_inputs(clean_fin) else None
        report["validation"] = verify_valuation(report)
        return report

    effective_growth = _normalize_growth(clean_fin, growth_decimal)
    terminal_decimal = terminal_number / 100

    # 行业字典/capm 推断：只有在未显式提供折现率时才走一次 dcf 取来源与折现率
    inferred_discount: float | None = None
    inferred_source: str | None = None
    if discount_decimal is None:
        probe = dcf_valuation(
            price_value,
            clean_fin,
            growth_rate=effective_growth,
            terminal_growth=terminal_decimal,
            years_high=years_high,
            years_transition=years_transition,
            industry=industry,
        )
        if not probe.get("error"):
            inferred_discount = probe["discount_rate"] / 100
            inferred_source = probe.get("wacc_source")

    effective_discount = discount_decimal if discount_decimal is not None else (inferred_discount or 0.10)
    wacc_source = "用户传入" if discount_decimal is not None else (inferred_source or "默认")

    # 永续增长率 >= 折现率时按 dcf 口径显式钳制为 r-1pp
    terminal_clamped = terminal_decimal >= effective_discount
    effective_terminal = effective_discount - 0.01 if terminal_clamped else terminal_decimal

    inputs["effective_growth_rate_pct"] = round(effective_growth * 100, 4)
    inputs["effective_discount_rate_pct"] = round(effective_discount * 100, 4)
    inputs["effective_terminal_growth_pct"] = round(effective_terminal * 100, 4)

    base = dcf_valuation(
        price_value,
        clean_fin,
        growth_rate=effective_growth,
        discount_rate=effective_discount,
        terminal_growth=effective_terminal,
        years_high=years_high,
        years_transition=years_transition,
        industry=industry,
    )
    if not base.get("error"):
        base["wacc_source"] = wacc_source

    scenarios = _scenario_valuation(
        price_value,
        clean_fin,
        base_growth=effective_growth,
        discount_rate=effective_discount,
        terminal_growth=effective_terminal,
        industry=industry,
        cycle_position=cycle_position,
        years_high=years_high,
        years_transition=years_transition,
    )

    sensitivity = _sensitivity(
        price_value,
        clean_fin,
        base_growth=effective_growth,
        base_discount_rate=effective_discount,
        base_terminal_growth=effective_terminal,
        industry=industry,
        years_high=years_high,
        years_transition=years_transition,
    )

    dupont = dupont_analysis(clean_fin) if _has_dupont_inputs(clean_fin) else None

    report = {
        "method": "deterministic_valuation",
        "inputs": inputs,
        "base": base,
        "scenarios": scenarios,
        "sensitivity": sensitivity,
        "dupont": dupont,
    }
    report["validation"] = verify_valuation(report)
    return report
