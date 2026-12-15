"""持仓绩效归因：真实日线区间收益、市值权重贡献与基准对照。

约束：
- 行情只来自 经核验的前复权日线，不使用占位数据；
- 权重按当前市值（缺报价时仅用成本估计组合基数）；
- 缺行情或无效价格的持仓不计入组合收益，列入 ``missing`` 并拉低覆盖率；
- 基准不可得时 ``benchmark.return_pct`` 与 ``excess_return_pct`` 均为 None，
  ``conclusions_allowed`` 为 False，原因写入 ``note``。

输出为固定结构 dict，供 ``scripts/portfolio_review.py attribution`` 使用。
历史区间测算，不构成投资建议。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from portfolio.guardrails import positive_amount as _positive_number
from portfolio.review_data import DailyHistory, field, quote_prices
from common.utils import normalize_quote_code

BENCHMARK_CODE = "sh000300"
# 覆盖率低于该阈值时不输出方向性结论（缺口可能改变贡献排序与超额方向）。
MIN_CONCLUSION_COVERAGE_PCT = 80.0

_STATUS_LABELS = {
    "ok": "正常",
    "missing": "缺失",
    "missing_kline": "日线不可用",
    "missing_quote": "缺有效报价",
    "misaligned": "日期错位",
    "invalid_price": "价格无效",
    "insufficient_data": "窗口不足",
}


def portfolio_attribution(
    positions: Sequence[Mapping[str, Any]],
    quotes: Mapping[str, Any] | None = None,
    benchmark: str = BENCHMARK_CODE,
    period_days: int = 20,
    *,
    history: DailyHistory | None = None,
) -> dict:
    """计算持仓区间收益、市值权重贡献与基准超额。

    Args:
        positions: 持仓列表，每项至少包含 ``code`` / ``quantity``，
            可选 ``name`` / ``cost``。不清洗或写入持仓文件。
        quotes: ``{code: price}`` 或 ``{code: {"price": ...}}``；有效报价优先，
            缺失或无效时仅将成本计入基数。
        history: 可选，复用同一次复盘的前复权日线。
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
    prices = quote_prices(quotes)
    history = history or DailyHistory(days)
    benchmark_code = str(benchmark or "").strip()

    bench_start: str | None = None
    bench_end: str | None = None
    bench_return: float | None = None
    if not positions:
        bench_status, bench_detail = "missing", "无持仓，未请求基准"
    elif benchmark_code:
        bench_bars, fetch_reason = history.window(benchmark_code, days)
        if not bench_bars:
            bench_status, bench_detail = "missing", fetch_reason
        else:
            bench_start, bench_end, bench_return, bench_status, bench_detail = _window_return(bench_bars, days)
    else:
        bench_status, bench_detail = "missing", "基准代码为空"

    target = (bench_start, bench_end) if bench_status == "ok" else None
    rows: list[dict] = []
    missing: list[dict] = []

    for position in positions or []:
        if not isinstance(position, Mapping):
            missing.append({"code": "", "name": "未知持仓", "reason": "持仓格式无效"})
            continue
        code = str(position.get("code") or "").strip()
        name = str(position.get("name") or code).strip()
        if not code:
            missing.append({"code": "", "name": name, "reason": "持仓缺少证券代码"})
            continue

        quantity = _positive_number(position.get("quantity"))
        live_price = prices.get(normalize_quote_code(code))
        price = live_price or _positive_number(position.get("cost"))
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

        start = end = return_frac = None
        if live_price is None:
            status, reason = "missing_quote", "报价缺失或降级，仅按成本估计组合基数"
        else:
            bars, reason = history.window(code, days)
            if not bars:
                status = "missing_kline"
            else:
                start, end, return_frac, status, reason = _window_return(bars, days)
                if status == "ok" and target is None:
                    target = (start, end)
                if status == "ok" and (start, end) != target:
                    status, reason = "misaligned", f"区间 {start} 至 {end} 与对照窗口不一致"
                    return_frac = None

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

    start, end = target or (None, None)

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
    if len(rows) != len(positions or []) or any(row["value"] is None for row in rows):
        limitations.append("部分持仓无法估值，覆盖率仅反映可估值部分")
    if portfolio_return is None:
        limitations.append("没有可计算区间收益的持仓")
    elif covered_weight * 100 < MIN_CONCLUSION_COVERAGE_PCT:
        limitations.append(f"未舍入覆盖率低于 {MIN_CONCLUSION_COVERAGE_PCT:.2f}%")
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
        "按当前持仓权重回看，未还原历史交易与现金流。缺报价时仅按成本估计基数。",
        (
            f"覆盖率 {_fmt_pct(portfolio.get('coverage_pct'), signed=False)}"
            f"（覆盖市值 {_fmt_money(portfolio.get('covered_value'))}"
            f" / 组合基数 {_fmt_money(portfolio.get('value'))}）"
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
            if top["contribution_pct"] > 0:
                lines.append(f"贡献最大：{_holding_label(top)} {_fmt_pct(top['contribution_pct'])}。")
            if bottom["contribution_pct"] < 0:
                lines.append(f"拖累最大：{_holding_label(bottom)} {_fmt_pct(bottom['contribution_pct'])}。")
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


def _window_return(bars: list, days: int) -> tuple[str, str, float | None, str, str]:
    start, end = DailyHistory.day(bars[0]), DailyHistory.day(bars[-1])
    if len(bars) < days:
        return start, end, None, "insufficient_data", f"K线仅 {len(bars)}/{days} 根"
    first = _positive_number(field(bars[0], "close"))
    last = _positive_number(field(bars[-1], "close"))
    if first is None or last is None:
        return start, end, None, "invalid_price", "K线首末收盘价无效"
    return start, end, last / first - 1, "ok", ""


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
