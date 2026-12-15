"""组合压力测试与情景分析。

三个内置情景 + 任意自定义情景，全部基于 ``data.get_kline`` 的真实日线：

- ``index_down``：全市场指数冲击，损失 = Σ(市值权重 × beta × 冲击幅度)。
- ``sector_down``：对覆盖市值权重最大的行业施加冲击，其余行业为 0。
- ``correlation_shock``：个股相关系数骤升至 1，比较经验组合波动与
  ``σ_worst = Σwσᵢ``，报告单日 95% 损失和分散化收益消失的差额。
- ``customs``：CLI 传入的情景，市场冲击乘 beta，行业冲击按行业直接叠加。

beta 使用持仓与基准指数（默认 sh000300）的共同收益日做 OLS 估计。共同收益日
不足 40 个时 beta=None，基准有收益数据时按 1.0 估算并披露，基准缺失则跳过指数冲击。
相关性情景共同样本不足 40 个交易日时 status="insufficient"，不给出损失数字。

输出口径：
- ``loss_pct`` 为占已覆盖市值的百分比，正数表示损失。
- 缺少有效行情价的持仓按成本价计入组合基数、排除在覆盖市值之外，并列入
  ``missing``；``coverage_pct < 100`` 时 ``conclusions_allowed=False``。

本模块只做情景近似，不构成投资建议或损失预测。
"""

from __future__ import annotations

import inspect
import logging
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from common import normalize_quote_code
from common.exceptions.silent_fallback import log_silent_fallback
from data import get_kline
from portfolio.review_data import DailyHistory, field as _field, quote_prices

logger = logging.getLogger(__name__)

__all__ = ["stress_test", "format_stress_report"]

MIN_RETURN_DAYS = 40  # beta / 相关性情景的最小共同收益日
DEFAULT_INDEX_SHOCK = -0.10
DEFAULT_SECTOR_SHOCK = -0.15
Z_SCORE_95 = 1.65
UNCLASSIFIED = "未分类"


# ═══════════════════════════════════════════════════════════════
# 输入归一化
# ═══════════════════════════════════════════════════════════════


def _to_float(value: Any, default: float | None = None) -> float | None:
    """安全转 float；None/布尔/NaN/Inf/无法转换时返回 default。"""
    if value is None or isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if math.isnan(result) or math.isinf(result):
        return default
    return result


def _normalize_code(code: Any) -> str:
    text = str(code or "").strip()
    if not text:
        return ""
    return normalize_quote_code(text)


def _fetch_returns(history: DailyHistory, code: str, days: int):
    """按相邻日期对齐，避免把停牌期间累计收益与基准单日收益配对。"""
    bars, error = history.window(code, days + 1)
    returns = {}
    for left, right in zip(bars, bars[1:]):
        previous = _to_float(_field(left, "close"))
        current = _to_float(_field(right, "close"))
        if previous and previous > 0 and current and current > 0:
            returns[(history.day(left), history.day(right))] = current / previous - 1
    return returns, history.day(bars[-1]) if bars else None, error


def _compute_beta(
    stock_returns: Mapping[tuple[str, str], float], benchmark_returns: Mapping[tuple[str, str], float]
) -> tuple[float | None, int, str | None]:
    """共同收益日 OLS beta；样本不足或基准无波动时返回 None。"""
    common = sorted(set(stock_returns) & set(benchmark_returns))
    sample_size = len(common)
    if sample_size < MIN_RETURN_DAYS:
        return None, sample_size, None

    xs = [benchmark_returns[day] for day in common]
    ys = [stock_returns[day] for day in common]
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance <= 0:
        return None, sample_size, "基准收益方差为 0"
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return round(covariance / variance, 4), sample_size, None


# ═══════════════════════════════════════════════════════════════
# 行业归属
# ═══════════════════════════════════════════════════════════════


def _call_sector_of(sector_of: Callable[..., Any], code: str, position: Any) -> Any:
    """调用 sector_of：双参数回调传 (code, position)，单参数回调传 code。"""
    try:
        signature = inspect.signature(sector_of)
    except (TypeError, ValueError):
        return sector_of(code)
    positional = [
        param
        for param in signature.parameters.values()
        if param.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    if len(positional) >= 2:
        return sector_of(code, position)
    return sector_of(code)


def _resolve_sector(code: str, name: str, position: Any, sector_of: Callable[..., Any] | None) -> tuple[str, list[str]]:
    """行业归属：sector_of → 首个非状态标签 → 未分类，返回 (行业, 披露说明)。"""
    notes: list[str] = []
    if sector_of is not None:
        try:
            value = _call_sector_of(sector_of, code, position)
        except Exception as exc:  # noqa: BLE001 — 回调异常回退标签，并披露
            log_silent_fallback("portfolio.stress.sector_of", exc, extra_context={"code": code})
            notes.append(f"{name}（{code}）：sector_of 回调异常（{type(exc).__name__}），已回退持仓标签。")
            value = None
        if value:
            return str(value).strip(), notes

    tags = _field(position, "tags") or []
    if isinstance(tags, str):
        tags = [tags]
    from portfolio.manager import PortfolioManager

    cleaned = [
        str(tag).strip()
        for tag in tags
        if tag and str(tag).strip() and str(tag).strip() not in PortfolioManager._STATUS_TAGS
    ]
    if cleaned:
        return cleaned[0], notes
    return UNCLASSIFIED, notes


# ═══════════════════════════════════════════════════════════════
# 情景输出
# ═══════════════════════════════════════════════════════════════


def _dedupe(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _make_drivers(losses: Sequence[tuple[dict, float]], total: float, *, include_beta: bool = False) -> list[dict]:
    rows: list[dict] = []
    for entry, loss in losses:
        row = {
            "code": entry["code"],
            "name": entry["name"],
            "sector": entry["sector"],
            "loss_amount": round(loss, 2),
            "share_pct": round(loss / total * 100, 2) if total > 0 else 0.0,
        }
        if include_beta:
            row["beta"] = entry["beta_used"]
        rows.append(row)
    rows.sort(key=lambda item: item["loss_amount"], reverse=True)
    return rows


def _scenario(
    key: str,
    label: str,
    *,
    losses: Sequence[tuple[dict, float]] | None = None,
    covered_value: float = 0.0,
    status: str = "ok",
    assumptions: Sequence[str] = (),
    missing: Sequence[dict] | None = None,
    drivers: Sequence[dict] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict:
    total_loss = sum(loss for _, loss in (losses or [])) if losses is not None else None
    if status == "insufficient" or total_loss is None:
        loss_amount = None
        loss_pct = None
    else:
        loss_amount = round(total_loss, 2)
        loss_pct = round(total_loss / covered_value * 100, 2) if covered_value > 0 else None

    result = {
        "key": key,
        "label": label,
        "loss_pct": loss_pct,
        "loss_amount": loss_amount,
        "status": status,
        "drivers": list(drivers if drivers is not None else _make_drivers(losses or [], total_loss or 0.0)),
        "assumptions": _dedupe(list(assumptions)),
        "missing": list(missing or []),
    }
    if extra:
        result.update(extra)
    return result


def _missing_entry(code: str, name: str, reason: str) -> dict:
    return {"code": code, "name": name, "reason": reason}


# ═══════════════════════════════════════════════════════════════
# 主入口
# ═══════════════════════════════════════════════════════════════


def stress_test(
    positions: Sequence[Any],
    quotes: Any,
    *,
    benchmark: str = "sh000300",
    days: int = 120,
    sector_of: Callable[..., Any] | None = None,
    customs: Sequence[Mapping[str, Any]] | None = None,
    history: DailyHistory | None = None,
) -> dict:
    """对持仓组合做指数、行业、相关性与自定义情景压力测试。

    Args:
        positions: 持仓列表，元素为含 code/quantity 的 dict（可选 name/cost/tags）。
        quotes: {code: 最新价}、{code: Quote} 或 Quote 列表。
        benchmark: beta 基准指数，默认 sh000300。
        days: 回看收益日数，默认 120，需 121 根日线。
        history: 可选，复用同一次复盘的前复权日线。
        sector_of: 行业回调。双参数时传 (code, position)，单参数时传 code；
            返回空值或抛出异常时回退 首个非状态标签，再缺省为“未分类”。
        customs: 自定义情景列表，元素示例::

            {"key": "medical", "label": "医药调整",
             "market_shock": -0.08, "sector": "医药", "sector_shock": -0.2}

            市场冲击乘个股 beta，行业冲击仅对匹配行业直接叠加。

    Returns:
        dict，含 as_of/base_value/covered_value/coverage_pct/scenarios/
        missing/conclusions_allowed/note。``loss_pct`` 为占已覆盖市值的百分比，
        正数表示损失；``status`` 为 "ok" 或 "insufficient"。
    """
    lookback_days = max(int(days or 0), 2)
    benchmark = _normalize_code(benchmark) or "sh000300"
    position_list = list(positions or [])
    price_by_code = quote_prices(quotes)
    history = history or DailyHistory(lookback_days + 1, fetch=get_kline)

    entries: list[dict] = []
    missing: list[dict] = []
    base_value = 0.0
    covered_value = 0.0

    for position in position_list:
        code = _normalize_code(_field(position, "code"))
        name = str(_field(position, "name") or code or "未知持仓")
        quantity = _to_float(_field(position, "quantity")) or 0.0
        price = price_by_code.get(code) if code else None

        if not code:
            missing.append(_missing_entry("", name, "缺少证券代码，未计入"))
            continue
        if quantity <= 0:
            missing.append(_missing_entry(code, name, "持仓数量为空或非正，未计入"))
            continue
        if price is None or price <= 0:
            cost = _to_float(_field(position, "cost"))
            if cost is not None and cost > 0:
                base_value += quantity * cost
                reason = f"缺少有效行情价，按成本价 {cost:.4g} 计入组合基数"
            else:
                reason = "缺少有效行情价且无成本价，未计入组合基数"
            missing.append(_missing_entry(code, name, reason))
            continue

        market_value = quantity * price
        base_value += market_value
        covered_value += market_value
        entries.append(
            {
                "code": code,
                "name": name,
                "position": position,
                "market_value": market_value,
                "weight": 0.0,  # 覆盖市值确定后回填
                "sector": UNCLASSIFIED,
                "returns": {},
                "beta": None,
                "beta_days": 0,
                "beta_used": 1.0,
            }
        )

    if covered_value > 0:
        for entry in entries:
            entry["weight"] = entry["market_value"] / covered_value

    # 行业归属（一次解析，三个情景共用）
    sector_notes: list[str] = []
    for entry in entries:
        sector, notes = _resolve_sector(entry["code"], entry["name"], entry["position"], sector_of)
        entry["sector"] = sector
        sector_notes.extend(notes)

    # 真实日线：基准 + 每只持仓（去重）
    benchmark_returns, benchmark_last_day, benchmark_error = (
        _fetch_returns(history, benchmark, lookback_days) if entries else ({}, None, "")
    )
    latest_day = benchmark_last_day
    for entry in entries:
        returns, last_day, error = _fetch_returns(history, entry["code"], lookback_days)
        entry["returns"] = returns
        entry["fetch_error"] = error
        if last_day and (latest_day is None or last_day > latest_day):
            latest_day = last_day

    beta_notes: list[str] = []
    if benchmark_error:
        beta_notes.append(f"基准 {benchmark} 不可用（{benchmark_error}）。")
    for entry in entries:
        beta, sample_size, beta_error = _compute_beta(entry["returns"], benchmark_returns)
        entry["beta"] = beta
        entry["beta_days"] = sample_size
        entry["beta_used"] = 1.0 if beta is None else beta
        if beta is None and benchmark_returns:
            if entry["fetch_error"]:
                detail = entry["fetch_error"]
            elif sample_size < MIN_RETURN_DAYS:
                detail = f"共同收益日 {sample_size} 个，低于 {MIN_RETURN_DAYS} 日门槛"
            else:
                detail = beta_error or "beta 不可计算"
            beta_notes.append(
                f"{entry['name']}（{entry['code']}）：与 {benchmark} 的 {detail}，beta=None；"
                "指数冲击与自定义情景按 beta=1.0 计算。"
            )

    scenarios: list[dict] = []

    # ── 情景 1：全市场指数冲击 ────────────────────────────────
    index_assumptions = [
        f"指数冲击假设为 {DEFAULT_INDEX_SHOCK * 100:.2f}%；损失=Σ(市值权重×beta×冲击幅度)，"
        "线性近似，不含个股特质风险。",
    ]
    index_assumptions.extend(beta_notes)
    if not entries or not benchmark_returns:
        reason = "无有效行情覆盖的持仓" if not entries else f"基准 {benchmark} 无有效日收益"
        scenarios.append(
            _scenario(
                "index_down",
                "全市场指数冲击",
                status="insufficient",
                assumptions=[*beta_notes, f"{reason}，未测算。"],
            )
        )
    else:
        index_losses = [
            (entry, entry["market_value"] * (-DEFAULT_INDEX_SHOCK) * entry["beta_used"]) for entry in entries
        ]
        scenarios.append(
            _scenario(
                "index_down",
                f"全市场指数冲击 {DEFAULT_INDEX_SHOCK * 100:.0f}%",
                losses=index_losses,
                covered_value=covered_value,
                assumptions=index_assumptions,
                extra={"shock_pct": round(DEFAULT_INDEX_SHOCK * 100, 2)},
            )
        )

    # ── 情景 2：权重最大行业冲击 ──────────────────────────────
    sector_values: dict[str, float] = {}
    for entry in entries:
        sector = entry["sector"]
        if sector != UNCLASSIFIED:
            sector_values[sector] = sector_values.get(sector, 0.0) + entry["market_value"]
    target_sector = max(sorted(sector_values), key=sector_values.__getitem__, default=None)
    unclassified = [entry["code"] for entry in entries if entry["sector"] == UNCLASSIFIED]
    if unclassified:
        sector_notes.append(f"以下持仓行业未知，无法确认最大行业：{'、'.join(unclassified)}。")
    if not target_sector or unclassified:
        scenarios.append(
            _scenario(
                "sector_down",
                "最大行业冲击",
                status="insufficient",
                assumptions=sector_notes or ["无有效行情覆盖的持仓，未测算。"],
            )
        )
    else:
        target_value = sector_values[target_sector]
        target_weight_pct = target_value / covered_value * 100
        sector_assumptions = [
            "行业归属优先取 sector_of 回调，其次持仓首个非状态标签，均缺失归“未分类”。",
            f"对覆盖市值权重最大的行业“{target_sector}”施加 {DEFAULT_SECTOR_SHOCK * 100:.2f}% 冲击，"
            "其余行业为 0；行业冲击直接作用于市值，不乘个股 beta。",
            f"受影响行业“{target_sector}”占覆盖市值 {target_weight_pct:.2f}%。",
        ]
        sector_assumptions.extend(sector_notes)
        sector_losses = [
            (entry, entry["market_value"] * (-DEFAULT_SECTOR_SHOCK))
            for entry in entries
            if entry["sector"] == target_sector
        ]
        scenarios.append(
            _scenario(
                "sector_down",
                f"最大行业“{target_sector}”冲击 {DEFAULT_SECTOR_SHOCK * 100:.0f}%",
                losses=sector_losses,
                covered_value=covered_value,
                assumptions=sector_assumptions,
                extra={
                    "impact_sector": target_sector,
                    "impact_sector_weight_pct": round(target_weight_pct, 2),
                    "shock_pct": round(DEFAULT_SECTOR_SHOCK * 100, 2),
                },
            )
        )

    # ── 情景 3：相关性骤升 ────────────────────────────────────
    usable = [entry for entry in entries if entry["returns"]]
    excluded = [entry for entry in entries if not entry["returns"]]
    excluded_missing = [
        _missing_entry(entry["code"], entry["name"], "无可用日收益序列，未纳入相关性情景") for entry in excluded
    ]
    common_days: set[tuple[str, str]] = set()
    if usable:
        common_days = set(usable[0]["returns"])
        for entry in usable[1:]:
            common_days &= set(entry["returns"])

    if not usable or len(common_days) < MIN_RETURN_DAYS:
        reason = (
            "无可用日收益序列，未测算。"
            if not usable
            else f"共同收益日 {len(common_days)} 个，低于 {MIN_RETURN_DAYS} 日门槛，未测算。"
        )
        corr_assumptions = [reason]
        if benchmark_error and not usable:
            corr_assumptions.append(f"基准 {benchmark} 日线获取失败：{benchmark_error}。")
        if excluded:
            corr_assumptions.append(
                "未纳入相关性情景：" + "、".join(f"{e['name']}（{e['code']}）" for e in excluded) + "。"
            )
        scenarios.append(
            _scenario(
                "correlation_shock",
                "相关性骤升（分散化失效）",
                status="insufficient",
                assumptions=corr_assumptions,
                missing=excluded_missing,
                extra={"sample_days": len(common_days)},
            )
        )
    else:
        ordered_days = sorted(common_days)
        included_value = sum(entry["market_value"] for entry in usable)
        weights = [entry["market_value"] / included_value for entry in usable]
        series = [[entry["returns"][day] for day in ordered_days] for entry in usable]
        means = [statistics.fmean(values) for values in series]
        sigmas = [
            math.sqrt(sum((value - mean) ** 2 for value in values) / (len(values) - 1) if len(values) > 1 else 0.0)
            for values, mean in zip(series, means)
        ]

        # 组合日收益的样本标准差等于 sqrt(wΣw)，无需构造持仓数平方大小的协方差矩阵。
        portfolio_returns = [sum(w * r for w, r in zip(weights, row)) for row in zip(*series)]
        sigma_empirical = statistics.stdev(portfolio_returns)
        sigma_correlated = sum(weight * sigma for weight, sigma in zip(weights, sigmas))

        loss_empirical = Z_SCORE_95 * sigma_empirical * included_value
        loss_correlated = Z_SCORE_95 * sigma_correlated * included_value
        diversification_gap = loss_correlated - loss_empirical
        included_pct = included_value / covered_value * 100

        corr_assumptions = [
            f"相关性情景使用 {len(ordered_days)} 个持仓共同收益日（≥{MIN_RETURN_DAYS}），"
            f"纳入 {len(usable)} 只持仓，占覆盖市值 {included_pct:.2f}%。",
            f"权重按纳入持仓归一；经验组合日波动 σ_emp=sqrt(wΣw)={sigma_empirical * 100:.4f}%。",
            f"相关系数全为 1 时日波动 σ_worst=Σwσᵢ={sigma_correlated * 100:.4f}%；单日 95% 损失按 1.65×σ 计。",
            (
                f"情景损失采用 σ_worst；分散化收益消失差额 {diversification_gap:,.2f} 元"
                f"（占覆盖市值 {diversification_gap / covered_value * 100:.2f}%）。"
                if covered_value > 0
                else "情景损失采用 σ_worst；分散化收益消失差额无法按覆盖市值折算。"
            ),
            f"经验相关系数下的单日 95% 损失为 {loss_empirical:,.2f} 元，作为对照。",
        ]
        if excluded:
            corr_assumptions.append(
                "未纳入相关性情景："
                + "、".join(f"{entry['name']}（{entry['code']}）" for entry in excluded)
                + "（无可用日收益），其市值未计入该情景风险。"
            )

        risk_losses = [
            (entry, Z_SCORE_95 * weight * sigma * included_value)
            for entry, weight, sigma in zip(usable, weights, sigmas)
        ]
        scenarios.append(
            _scenario(
                "correlation_shock",
                "相关性骤升（分散化失效）",
                losses=risk_losses,
                covered_value=covered_value,
                assumptions=corr_assumptions,
                missing=excluded_missing,
                drivers=_make_drivers(risk_losses, loss_correlated),
                extra={
                    "sample_days": len(ordered_days),
                    "included_coverage_pct": round(included_pct, 2),
                    "daily_vol_empirical_pct": round(sigma_empirical * 100, 4),
                    "daily_vol_correlated_pct": round(sigma_correlated * 100, 4),
                    "loss_95_empirical_amount": round(loss_empirical, 2),
                    "diversification_benefit_amount": round(diversification_gap, 2),
                    "diversification_benefit_pct": (
                        round(diversification_gap / covered_value * 100, 2) if covered_value > 0 else None
                    ),
                },
            )
        )

    # ── 自定义情景 ────────────────────────────────────────────
    for index, custom in enumerate(customs or []):
        if not isinstance(custom, Mapping):
            logger.debug("忽略非映射自定义情景: %r", custom)
            continue
        key = str(custom.get("key") or f"custom_{index + 1}")
        label = str(custom.get("label") or key)
        market_shock = _to_float(custom.get("market_shock", 0.0))
        sector_raw = custom.get("sector")
        custom_sector = str(sector_raw).strip() if sector_raw else None
        sector_shock = _to_float(custom.get("sector_shock", 0.0))
        if market_shock is None or sector_shock is None:
            raise ValueError("冲击幅度必须是有限数字")
        if market_shock and not benchmark_returns:
            scenarios.append(
                _scenario(key, label, status="insufficient", assumptions=[f"基准 {benchmark} 无有效日收益，未测算。"])
            )
            continue
        if sector_shock and not custom_sector:
            if not target_sector or unclassified:
                scenarios.append(
                    _scenario(key, label, status="insufficient", assumptions=["无法确定最大行业，未测算。"])
                )
                continue
            custom_sector = target_sector

        if not entries or covered_value <= 0:
            scenarios.append(
                _scenario(
                    key,
                    label,
                    status="insufficient",
                    assumptions=["无有效行情覆盖的持仓，未测算。"],
                )
            )
            continue

        custom_assumptions = [
            f"自定义情景“{label}”：市场冲击 {market_shock * 100:.2f}% 乘以个股 beta"
            + (
                f"；行业“{custom_sector}”冲击 {sector_shock * 100:.2f}% 仅对该行业持仓直接叠加（不乘 beta）。"
                if custom_sector
                else "；未指定行业，仅市场冲击生效。"
            )
        ]
        matching: list[dict] = []
        if custom_sector:
            matching = [entry for entry in entries if entry["sector"] == custom_sector]
            if matching:
                matching_value = sum(entry["market_value"] for entry in matching)
                custom_assumptions.append(
                    f"行业“{custom_sector}”匹配持仓占覆盖市值 {matching_value / covered_value * 100:.2f}%。"
                )
            else:
                custom_assumptions.append(f"无持仓匹配行业“{custom_sector}”，该行业冲击未生效。")
        if market_shock:
            custom_assumptions.extend(beta_notes)

        custom_losses: list[tuple[dict, float]] = []
        for entry in entries:
            shock = entry["beta_used"] * market_shock
            if custom_sector and entry["sector"] == custom_sector:
                shock += sector_shock
            custom_losses.append((entry, -entry["market_value"] * shock))

        scenarios.append(
            _scenario(
                key,
                label,
                losses=custom_losses,
                covered_value=covered_value,
                assumptions=custom_assumptions,
                extra={
                    "market_shock_pct": round(market_shock * 100, 2),
                    "sector": custom_sector,
                    "sector_shock_pct": round(sector_shock * 100, 2) if custom_sector else None,
                },
            )
        )

    # ── 汇总 ───────────────────────────────────────────────────
    if position_list:
        coverage_ratio = covered_value / base_value if base_value > 0 else 0.0
    else:
        coverage_ratio = 1.0
    coverage_ratio = min(max(coverage_ratio, 0.0), 1.0)

    as_of = latest_day
    return {
        "as_of": as_of,
        "benchmark": benchmark,
        "betas": [
            {"code": entry["code"], "beta": entry["beta"], "sample_days": entry["beta_days"]} for entry in entries
        ],
        "base_value": round(base_value, 2),
        "covered_value": round(covered_value, 2),
        "coverage_pct": round(coverage_ratio * 100, 2),
        "scenarios": scenarios,
        "missing": missing,
        "conclusions_allowed": bool(entries)
        and not missing
        and not beta_notes
        and all(item["status"] == "ok" and not item["missing"] for item in scenarios),
        "note": (
            "损失为正数、按已覆盖市值计；冲击幅度、beta 与相关性为历史数据或情景假设，"
            "非市场预测；缺少行情的持仓已列入 missing。"
        ),
    }


# ═══════════════════════════════════════════════════════════════
# 文本报告
# ═══════════════════════════════════════════════════════════════


def _format_missing(item: Any) -> str:
    if isinstance(item, Mapping):
        code = item.get("code") or ""
        name = item.get("name") or ""
        reason = item.get("reason") or ""
        who = f"{name}（{code}）" if code and name else (name or code or "未知持仓")
        return f"- {who}：{reason}" if reason else f"- {who}"
    return f"- {item}"


def format_stress_report(result: Mapping[str, Any], top: int = 3) -> str:
    """把 stress_test 结果渲染为中文文本报告。

    先披露覆盖率、缺失持仓与全部关键假设，再按情景列损失和主要贡献。
    """
    top_n = max(int(top), 0)
    base_value = _to_float(result.get("base_value"), 0.0) or 0.0
    covered_value = _to_float(result.get("covered_value"), 0.0) or 0.0
    coverage_pct = _to_float(result.get("coverage_pct"), 0.0) or 0.0
    lines = [f"压力测试（数据截至 {result.get('as_of') or '未知'}）"]
    lines.append(f"覆盖率：{coverage_pct:.2f}%（覆盖市值 {covered_value:,.2f} 元 / 组合基数 {base_value:,.2f} 元）")

    missing = result.get("missing") or []
    if missing:
        lines.append("缺失持仓：")
        lines.extend(_format_missing(item) for item in missing)
    else:
        lines.append("缺失持仓：无")

    scenarios = result.get("scenarios") or []
    assumptions: list[str] = []
    for scenario in scenarios:
        assumptions.extend(scenario.get("assumptions") or [])
    assumptions = _dedupe(assumptions)
    if assumptions:
        lines.append("关键假设与口径：")
        lines.extend(f"- {item}" for item in assumptions)

    lines.append("情景结果：")
    for index, scenario in enumerate(scenarios, start=1):
        label = scenario.get("label") or scenario.get("key") or "情景"
        if scenario.get("status") == "insufficient" or scenario.get("loss_pct") is None:
            lines.append(f"{index}. {label}：未测算（样本不足或无有效覆盖）")
            continue
        loss_pct = _to_float(scenario.get("loss_pct"), 0.0) or 0.0
        loss_amount = _to_float(scenario.get("loss_amount"), 0.0) or 0.0
        lines.append(f"{index}. {label}：损失 {loss_pct:.2f}%（{loss_amount:,.2f} 元）")
        drivers = scenario.get("drivers") or []
        if top_n > 0 and drivers:
            parts = [
                f"{driver.get('name') or '未知'}（{driver.get('code') or '-'}）"
                f" {(_to_float(driver.get('loss_amount'), 0.0) or 0.0):,.2f} 元"
                f"（占本情景损失 {(_to_float(driver.get('share_pct'), 0.0) or 0.0):.2f}%）"
                for driver in drivers[:top_n]
            ]
            lines.append("   主要贡献：" + "；".join(parts))

    if not result.get("conclusions_allowed"):
        lines.append("说明：报价、行业或历史样本不足，可能使用了替代假设，以上结果仅作事实披露，不构成结论。")
    lines.append("情景测算基于历史波动与线性近似，不构成投资建议或损失预测")
    return "\n".join(lines)
