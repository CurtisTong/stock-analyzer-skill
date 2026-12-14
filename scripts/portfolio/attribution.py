"""持仓绩效归因：真实日线区间收益、市值权重贡献与基准对照。

约束：
- 行情只来自 ``data.get_kline(code, 240, N, use_cache=True)``，不使用占位数据；
- 权重按当前市值（实时价优先，缺失时退回成本价）；
- 缺行情或无效价格的持仓不计入组合收益，列入 ``missing`` 并拉低覆盖率；
- 基准不可得时 ``benchmark.return_pct`` 与 ``excess_return_pct`` 均为 None，
  ``conclusions_allowed`` 为 False，原因写入 ``note``。

输出为固定结构 dict，供 ``scripts/portfolio_review.py attribution`` 使用。
历史区间测算，不构成投资建议。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from common.exceptions.silent_fallback import log_silent_fallback
from common.utils import normalize_quote_code

BENCHMARK_CODE = "sh000300"
# 覆盖率低于该阈值时不输出方向性结论（缺口可能改变贡献排序与超额方向）。
MIN_CONCLUSION_COVERAGE_PCT = 80.0

_STATUS_LABELS = {
    "ok": "正常",
    "missing": "缺失",
    "missing_kline": "缺K线",
    "invalid_price": "价格无效",
    "insufficient_data": "窗口不足",
}


def portfolio_attribution(
    positions: Sequence[Mapping[str, Any]],
    quotes: Mapping[str, Any] | None = None,
    benchmark: str = BENCHMARK_CODE,
    period_days: int = 20,
) -> dict:
    """计算持仓区间收益、市值权重贡献与基准超额。

    Args:
        positions: 持仓列表，每项至少包含 ``code`` / ``quantity``，
            可选 ``name`` / ``cost``。不清洗或写入持仓文件。
        quotes: ``{code: price}`` 或 ``{code: {"price": ...}}``；有效报价优先，
            缺失或无效时退回持仓成本价。
        benchmark: 基准指数代码，默认沪深300。
        period_days: 最近 N 个交易日，必须 >= 2。

    Returns:
        dict:
          {
            "period_days": int,
            "start": str|None,
            "end": str|None,
            "benchmark": {"code": str, "return_pct": float|None, "status": str},
            "portfolio": {
                "return_pct": float|None,
                "value": float,
                "covered_value": float,
                "coverage_pct": float,
            },
            "holdings": [
                {"code", "name", "weight", "return_pct", "contribution_pct", "status"}
            ],
            "excess_return_pct": float|None,
            "missing": [{"code", "name", "reason"}],
            "conclusions_allowed": bool,
            "note": str,
          }

        权重、收益率、贡献与覆盖率均为百分数（如 12.34 表示 12.34%）。
        贡献 = 权重 × 区间收益；组合收益 = Σ贡献 / 已覆盖权重。
        权重分母为全部可估值持仓市值，因此缺失行情的持仓会拉低覆盖率。

    Raises:
        ValueError: ``period_days`` 不是整数或小于 2。
    """
    days = _validate_period_days(period_days)
    quote_prices = _quote_price_map(quotes)
    benchmark_code = str(benchmark or "").strip()

    bench_start: str | None = None
    bench_end: str | None = None
    bench_return: float | None = None
    if benchmark_code:
        bench_bars, fetch_reason = _fetch_kline(benchmark_code, days)
        if bench_bars is None:
            bench_status, bench_detail = "missing", fetch_reason
        else:
            bench_start, bench_end, bench_return, bench_status, bench_detail = _window_return(bench_bars)
    else:
        bench_status, bench_detail = "missing", "基准代码为空"

    rows: list[dict] = []
    missing: list[dict] = []

    for position in positions or []:
        if not isinstance(position, Mapping):
            continue
        code = str(position.get("code") or "").strip()
        name = str(position.get("name") or code).strip()
        if not code:
            missing.append({"code": "", "name": name, "reason": "持仓缺少证券代码"})
            continue

        quantity = _positive_number(position.get("quantity"))
        price = _lookup_quote_price(quote_prices, code)
        if price is None:
            price = _positive_number(position.get("cost"))
        value = price * quantity if price is not None and quantity is not None else None

        if value is None:
            reason = "持仓数量无效" if quantity is None else "缺有效报价且成本价无效"
            rows.append(
                {
                    "code": code,
                    "name": name,
                    "value": None,
                    "return_frac": None,
                    "status": "invalid_price",
                }
            )
            missing.append({"code": code, "name": name, "reason": reason})
            continue

        bars, fetch_reason = _fetch_kline(code, days)
        if bars is None:
            start = end = None
            return_frac = None
            status = "missing_kline"
            reason = fetch_reason
        else:
            start, end, return_frac, status, reason = _window_return(bars)

        rows.append(
            {
                "code": code,
                "name": name,
                "value": value,
                "return_frac": return_frac,
                "start": start,
                "end": end,
                "status": status,
            }
        )
        if status != "ok":
            missing.append({"code": code, "name": name, "reason": reason})

    total_value = sum(row["value"] for row in rows if row["value"] is not None)
    covered = [row for row in rows if row["value"] is not None and row["status"] == "ok"]
    covered_value = sum(row["value"] for row in covered)
    covered_weight = covered_value / total_value if total_value > 0 else 0.0
    coverage_pct = _round_pct(covered_weight * 100)

    if covered_value > 0:
        portfolio_return = sum(row["value"] * row["return_frac"] for row in covered) / covered_value
    else:
        portfolio_return = None

    # 区间边界以基准为准；基准不可得时回退到有完整窗口的持仓，最后才用基准残缺日期。
    if bench_status == "ok":
        start, end = bench_start, bench_end
    else:
        valid_windows = [
            (row["start"], row["end"]) for row in rows if row["status"] == "ok" and row.get("start") and row.get("end")
        ]
        if valid_windows:
            start = min(item[0] for item in valid_windows)
            end = max(item[1] for item in valid_windows)
        else:
            start, end = bench_start, bench_end

    holdings = []
    for row in rows:
        weight_frac = row["value"] / total_value if total_value > 0 and row["value"] is not None else None
        covered_return = row["return_frac"] if row["status"] == "ok" else None
        contribution_frac = (
            weight_frac * covered_return if weight_frac is not None and covered_return is not None else None
        )
        holdings.append(
            {
                "code": row["code"],
                "name": row["name"],
                "weight": _round_pct(weight_frac * 100) if weight_frac is not None else None,
                "return_pct": _round_pct(covered_return * 100) if covered_return is not None else None,
                "contribution_pct": (_round_pct(contribution_frac * 100) if contribution_frac is not None else None),
                "status": row["status"],
            }
        )

    excess_return = None
    if portfolio_return is not None and bench_status == "ok" and bench_return is not None:
        excess_return = _round_pct((portfolio_return - bench_return) * 100)

    limitations = []
    if bench_status != "ok":
        limitations.append(f"基准 {benchmark_code or 'N/A'} 区间收益不可得（{bench_detail}）")
    if portfolio_return is None:
        limitations.append("没有可计算区间收益的持仓")
    elif coverage_pct < MIN_CONCLUSION_COVERAGE_PCT:
        limitations.append(f"覆盖率 {coverage_pct:.2f}% 低于 {MIN_CONCLUSION_COVERAGE_PCT:.2f}%")
    conclusions_allowed = not limitations

    return {
        "period_days": days,
        "start": start,
        "end": end,
        "benchmark": {
            "code": benchmark_code,
            "return_pct": _round_pct(bench_return * 100) if bench_status == "ok" and bench_return is not None else None,
            "status": bench_status,
        },
        "portfolio": {
            "return_pct": _round_pct(portfolio_return * 100) if portfolio_return is not None else None,
            "value": round(total_value, 2),
            "covered_value": round(covered_value, 2),
            "coverage_pct": coverage_pct,
        },
        "holdings": holdings,
        "excess_return_pct": excess_return,
        "missing": missing,
        "conclusions_allowed": conclusions_allowed,
        "note": "；".join(limitations),
    }


def format_attribution_report(result: Mapping[str, Any]) -> str:
    """把归因结果渲染为中文 Markdown；先披露覆盖率与缺口，再列贡献。"""
    portfolio = result.get("portfolio") or {}
    benchmark = result.get("benchmark") or {}
    holdings = list(result.get("holdings") or [])
    missing = list(result.get("missing") or [])

    lines = [
        f"绩效归因（最近 {result.get('period_days')} 个交易日："
        f"{result.get('start') or 'N/A'} → {result.get('end') or 'N/A'}）",
        "",
        (
            f"覆盖率 {_fmt_pct(portfolio.get('coverage_pct'), signed=False)}"
            f"（覆盖市值 {_fmt_money(portfolio.get('covered_value'))}"
            f" / 组合市值 {_fmt_money(portfolio.get('value'))}）"
        ),
    ]

    if missing:
        lines.append("缺口：")
        for item in missing:
            label = f"{item.get('code') or ''} {item.get('name') or ''}".strip() or "未知持仓"
            lines.append(f"- {label}：{item.get('reason') or '数据缺失'}")
    else:
        lines.append("缺口：无")
    lines.append("")

    lines.append("| 代码 | 名称 | 权重 | 区间收益 | 贡献 | 状态 |")
    lines.append("|---|---|---|---|---|---|")
    for item in holdings:
        lines.append(
            f"| {item.get('code') or '-'} | {item.get('name') or '-'} "
            f"| {_fmt_pct(item.get('weight'), signed=False)} "
            f"| {_fmt_pct(item.get('return_pct'))} "
            f"| {_fmt_pct(item.get('contribution_pct'))} "
            f"| {_status_label(item.get('status'))} |"
        )
    if not holdings:
        lines.append("| - | 无持仓 | N/A | N/A | N/A | - |")
    lines.append("")

    lines.append(
        f"组合收益 {_fmt_pct(portfolio.get('return_pct'))} | "
        f"基准 {benchmark.get('code') or 'N/A'} {_fmt_pct(benchmark.get('return_pct'))}"
        f"（{_status_label(benchmark.get('status'))}） | "
        f"超额 {_fmt_pct(result.get('excess_return_pct'))}"
    )
    lines.append("")

    if result.get("conclusions_allowed"):
        contributions = [item for item in holdings if item.get("contribution_pct") is not None]
        if contributions:
            top = max(contributions, key=lambda item: item["contribution_pct"])
            bottom = min(contributions, key=lambda item: item["contribution_pct"])
            lines.append(
                f"贡献最大：{_holding_label(top)} {_fmt_pct(top['contribution_pct'])}；"
                f"拖累最大：{_holding_label(bottom)} {_fmt_pct(bottom['contribution_pct'])}。"
            )
    else:
        lines.append(f"结论受限：{result.get('note') or '数据覆盖不足'}。")
        lines.append("- 事实：以上仅展示已覆盖持仓的区间收益、贡献与基准对照。")
        lines.append("- 待核：补齐缺口持仓的日线与报价后复核覆盖率，再判断归因与超额来源。")

    lines.append("")
    lines.append("历史区间测算，不构成投资建议")
    return "\n".join(lines)


def _validate_period_days(period_days: int) -> int:
    if isinstance(period_days, bool) or not isinstance(period_days, int):
        raise ValueError("period_days 必须为整数")
    if period_days < 2:
        raise ValueError("period_days 至少为 2（首末收盘价才能构成收益区间）")
    return period_days


def _fetch_kline(code: str, period_days: int) -> tuple[list | None, str]:
    """调用真实日线数据源；失败按缺口返回，不构造占位行情。"""
    import data

    try:
        bars = data.get_kline(code, 240, period_days, use_cache=True)
    except Exception as exc:  # 单只失败不阻断组合归因
        log_silent_fallback(
            "portfolio.attribution.get_kline",
            exc,
            extra_context={"code": code},
        )
        return None, "K线获取失败"
    if not bars:
        return None, "缺少K线数据"
    return list(bars), ""


def _window_return(bars: list) -> tuple[str | None, str | None, float | None, str, str]:
    """返回 (start, end, 收益率小数, 状态, 原因)。"""
    start = _bar_day(bars[0]) if bars else None
    end = _bar_day(bars[-1]) if bars else None
    if len(bars) < 2:
        return start, end, None, "insufficient_data", "K线不足 2 根"

    first_close = _positive_number(_bar_value(bars[0], "close"))
    last_close = _positive_number(_bar_value(bars[-1], "close"))
    if first_close is None or last_close is None:
        return start, end, None, "invalid_price", "K线首末收盘价无效"

    return start, end, last_close / first_close - 1, "ok", ""


def _bar_value(bar: Any, key: str) -> Any:
    if isinstance(bar, Mapping):
        return bar.get(key)
    getter = getattr(bar, "get", None)
    if callable(getter):
        try:
            return getter(key)
        except Exception as exc:
            log_silent_fallback("portfolio.attribution.bar_field_get", exc)
    return getattr(bar, key, None)


def _bar_day(bar: Any) -> str | None:
    day = _bar_value(bar, "day")
    if day is None:
        day = _bar_value(bar, "date")
    text = str(day).strip() if day is not None else ""
    return text or None


def _positive_number(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _quote_price_map(quotes: Mapping[str, Any] | None) -> dict[str, float]:
    if not isinstance(quotes, Mapping):
        return {}
    prices: dict[str, float] = {}
    for key, raw in quotes.items():
        key_text = str(key).strip()
        if not key_text or key_text.startswith("__"):
            continue
        price = _extract_quote_price(raw)
        if price is None:
            continue
        prices[key_text.lower()] = price
        normalized = _normalize_code(key_text)
        if normalized:
            prices.setdefault(normalized, price)
    return prices


def _extract_quote_price(raw: Any) -> float | None:
    if isinstance(raw, Mapping):
        raw = raw.get("price") if raw.get("price") is not None else raw.get("current_price")
    else:
        price = _positive_number(raw)
        if price is not None:
            return price
        raw = getattr(raw, "price", None)
    return _positive_number(raw)


def _lookup_quote_price(quote_prices: Mapping[str, float], code: str) -> float | None:
    price = quote_prices.get(code.strip().lower())
    if price is not None:
        return price
    return quote_prices.get(_normalize_code(code))


def _normalize_code(code: str) -> str:
    try:
        return normalize_quote_code(str(code)).strip().lower()
    except Exception as exc:
        log_silent_fallback("portfolio.attribution.normalize_code", exc)
        return str(code).strip().lower()


def _round_pct(value: float) -> float:
    rounded = round(value, 2)
    return 0.0 if rounded == 0 else rounded


def _fmt_pct(value: Any, signed: bool = True) -> str:
    if value is None:
        return "N/A"
    number = float(value)
    return f"{number:+.2f}%" if signed else f"{number:.2f}%"


def _fmt_money(value: Any) -> str:
    if value is None:
        return "N/A"
    return f"{float(value):,.2f}"


def _status_label(status: Any) -> str:
    return _STATUS_LABELS.get(str(status or ""), str(status or "-"))


def _holding_label(item: Mapping[str, Any]) -> str:
    name = item.get("name") or ""
    code = item.get("code") or ""
    return f"{name}({code})" if name and code else (name or code or "未知持仓")
