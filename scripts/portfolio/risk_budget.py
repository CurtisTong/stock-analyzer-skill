"""以当前持仓市值为权重，按 Euler 分解历史年化波动率。"""

import math
import statistics
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

from common import data_quality as dq
from common.cli_base import attach_disclaimer
from common.utils import normalize_quote_code
from common.validators import STOCK_CODE_PATTERN
from data.config import is_trading_day
from dev.clock import market_now
from portfolio.quotes import QuoteSnapshot
from portfolio.review_data import MIN_RETURN_DAYS, DailyHistory, daily_returns, position_sector, quote_prices


@dataclass(frozen=True)
class BudgetLimits:
    stock_pct: float | None = None
    sector_pct: float | None = None
    annual_vol_pct: float | None = None

    def __post_init__(self):
        for limit in (self.stock_pct, self.sector_pct, self.annual_vol_pct):
            if limit is not None and (type(limit) not in (float, int) or not dq.usable_price(limit)):
                raise ValueError("风险限额必须是有限正数，单位为百分数")
        if any(limit is not None and limit > 100 for limit in (self.stock_pct, self.sector_pct)):
            raise ValueError("个股和行业风险贡献上限不能超过 100%")


def _completed_intervals(days: int, now: datetime) -> set[tuple[str, str]]:
    """只纳入连续的已收盘交易日，剔除盘中半根日线和跨停牌日收益。"""
    end = now.date() if now.hour >= 15 else now.date() - timedelta(days=1)
    sessions: list[str] = []
    while len(sessions) <= days:
        if is_trading_day(end):
            sessions.append(end.isoformat())
        end -= timedelta(days=1)
    return set(zip(sessions[1:], sessions))


def _decompose(holdings: list[dict], returns: dict, intervals: list) -> tuple[float, list, list]:
    """w_i × Cov(r_i, r_p) / Var(r_p) 为有符号贡献占比，无需构造完整协方差矩阵。"""
    total = math.fsum(row["market_value"] for row in holdings)
    weights = [row["market_value"] / total for row in holdings]
    series = [[returns[row["code"]][pair] for pair in intervals] for row in holdings]
    portfolio = [math.fsum(w * r for w, r in zip(weights, day)) for day in zip(*series)]
    variance = statistics.variance(portfolio)
    if not math.isfinite(variance) or variance <= 1e-24:
        raise ValueError("组合波动为零或过小，无法计算风险贡献比例")
    annual = math.sqrt(variance) * math.sqrt(252) * 100
    stocks = []
    sectors: dict[str, dict] = {}
    for holding, weight, values in zip(holdings, weights, series):
        share = weight * statistics.covariance(values, portfolio) / variance
        if not math.isfinite(share):
            raise ValueError("风险贡献超出有效数值范围")
        row = {
            **holding,
            "weight_pct": weight * 100,
            "risk_share_pct": share * 100,
            "vol_contribution_pp": share * annual,
        }
        stocks.append(row)
        sector = holding["sector"]
        group = sectors.setdefault(
            sector, dict(sector=sector, weight_pct=0.0, risk_share_pct=0.0, vol_contribution_pp=0.0)
        )
        for key in ("weight_pct", "risk_share_pct", "vol_contribution_pp"):
            group[key] += row[key]
    if not math.isclose(math.fsum(row["risk_share_pct"] for row in stocks), 100.0, abs_tol=1e-6):
        raise ValueError("风险贡献合计无法与组合方差对账")
    return annual, stocks, list(sectors.values())


def validate_days(days: int) -> None:
    if type(days) is not int or not MIN_RETURN_DAYS <= days <= 2520:
        raise ValueError(f"风险预算需要 {MIN_RETURN_DAYS} 至 2520 个收益日")


def _holdings(positions) -> tuple[list[dict], list[str]]:
    issues = []
    holdings: list[dict] = []
    seen: set[str] = set()
    for pos in positions:
        raw = str(pos.get("code") or "").strip() if isinstance(pos, dict) else ""
        if not STOCK_CODE_PATTERN.fullmatch(raw):
            issues.append("持仓证券代码缺失或无效")
            continue
        code = normalize_quote_code(raw)
        if len(raw) == 8 and raw.lower() != code:
            issues.append(f"{raw} 与证券市场不匹配")
            continue
        if code in seen:
            issues.append(f"{code} 持仓重复，请先核账")
            continue
        seen.add(code)
        quantity = pos.get("quantity")
        if type(quantity) is not int or quantity <= 0:
            issues.append(f"{code} 持仓数量无效")
            continue
        holdings.append(
            dict(code=code, name=pos.get("name") or code, quantity=quantity, sector=position_sector(pos, group=True))
        )
    if not positions:
        issues.append("账户无持仓")
    return holdings, issues


def _sample(holdings, history, days, data, failed, degraded):
    issues = data["issues"]
    now = market_now()
    intervals = _completed_intervals(days, now)
    returns = {}
    for row in holdings:
        code = row["code"]
        values, last_day, error = daily_returns(history, code, days + 1)
        if error or not values or (last_day and date.fromisoformat(last_day) > now.date()):
            issues.append(f"{code} {error or '日线缺失或日期异常'}")
        returns[code] = values
        intervals.intersection_update(values)
    data["history"] = {
        row["code"]: history.evidence[row["code"]] for row in holdings if row["code"] in history.evidence
    }
    common = sorted(intervals) if len(returns) == len(holdings) and holdings else []
    data["sample_days"] = len(common)
    if common:
        data.update(start=common[0][0], end=common[-1][1])
    if len(common) < MIN_RETURN_DAYS or issues:
        failed.append("kline")
        if not issues:
            issues.append(f"共同收益只有 {len(common)} 日，至少需要 {MIN_RETURN_DAYS} 日")
    else:
        try:
            annual, stocks, sectors = _decompose(holdings, returns, common)
        except (ValueError, OverflowError) as exc:
            issues.append(str(exc))
            failed.append("portfolio")
        else:
            data.update(annual_vol_pct=annual, stocks=stocks, sectors=sectors)
            if len(common) < days:
                issues.append(f"共同收益日覆盖 {len(common)}/{days}，仅展示实际样本")
                degraded.append("kline")
            if any(row["sector"] == "未分类" for row in stocks):
                issues.append("存在未分类持仓，行业分组待核实")
                degraded.append("portfolio")


def _apply_limits(report: dict, limits: BudgetLimits) -> None:
    allowed = report["data_quality"]["conclusions_allowed"]
    report["conclusions_allowed"] = allowed
    for group, key, limit in (("stocks", "code", limits.stock_pct), ("sectors", "sector", limits.sector_pct)):
        report[group].sort(key=lambda item: -item["risk_share_pct"])
        for item in report[group]:
            if allowed and limit is not None and item["risk_share_pct"] > limit + 1e-9:
                report["breaches"].append(
                    dict(scope=group, name=item[key], actual_pct=round(item["risk_share_pct"], 4), limit_pct=limit)
                )
            for metric in ("weight_pct", "risk_share_pct", "vol_contribution_pp"):
                item[metric] = round(item[metric], 6)
    if report["annual_vol_pct"] is not None:
        if allowed and limits.annual_vol_pct is not None and report["annual_vol_pct"] > limits.annual_vol_pct:
            report["breaches"].append(
                dict(
                    scope="portfolio",
                    name="组合年化波动率",
                    actual_pct=round(report["annual_vol_pct"], 4),
                    limit_pct=limits.annual_vol_pct,
                )
            )
        report["annual_vol_pct"] = round(report["annual_vol_pct"], 6)


def risk_budget(positions, quotes, *, days=120, limits=None, account="实盘", history=None) -> dict:
    """缺失标的不做子集重加权。样本或行业不完整时只披露可核实部分。"""
    validate_days(days)
    limits = limits or BudgetLimits()
    history = history or DailyHistory(days + 2)
    holdings, issues = _holdings(positions)
    codes = [row["code"] for row in holdings]
    if not isinstance(quotes, QuoteSnapshot):
        quotes = QuoteSnapshot(quotes, codes)
    coverage = quotes.coverage(holdings)
    prices = quote_prices(quotes)
    unavailable = [code for code in codes if code not in prices]
    if unavailable:
        issues.append("报价缺失或降级：" + "、".join(unavailable))
    data: dict = {
        "account": account,
        "requested_days": days,
        "limits": asdict(limits),
        "sample_days": 0,
        "start": None,
        "end": None,
        "annual_vol_pct": None,
        "stocks": [],
        "sectors": [],
        "breaches": [],
        "quote_quality": coverage,
        "quote_times": {code: quotes.get(code, {}).get("fetch_time") for code in codes},
        "issues": issues,
        "basis": "当前证券市值权重，不含现金。按共同交易日历史收益分解波动，年化按 252 日。负贡献表示抵消部分波动。",
    }
    failed: list[str] = []
    degraded: list[str] = []
    if not codes or len(unavailable) == len(codes):
        failed.append("quote")
    elif unavailable:
        degraded.append("quote")
    if not issues:
        for row in holdings:
            code = row["code"]
            try:
                value = prices[code] * row["quantity"]
            except OverflowError:
                value = None
            if not dq.usable_price(value):
                issues.append(f"{code} 市值无效")
                break
            row["market_value"] = value
    domains: tuple[str, ...]
    if issues:
        failed.append("portfolio")
        data["history"] = {}
        domains = ("quote", "portfolio")
    else:
        _sample(holdings, history, days, data, failed, degraded)
        domains = ("quote", "kline", "portfolio")
    if account == "示例持仓":
        issues.append("示例持仓不能用于判断实际账户")
        degraded.append("portfolio")
    sources = {
        "quote": " / ".join(sorted({s for s in coverage.get("winners_by_code", {}).values() if s})),
        "kline": " / ".join(sorted({s for row in data["history"].values() for s in row["sources"]})),
    }
    report = dq.envelope(
        data,
        required=domains,
        failed=failed,
        degraded=degraded,
        events={key: () for key in domains},
        reported_sources=sources,
        row_stats={"quote": (len(unavailable), len(codes))},
    )
    _apply_limits(report, limits)
    return attach_disclaimer(report)


def format_risk_budget(report: dict) -> str:
    lines = [dq.render_header(report["data_quality"]), f"{report['account']} · 组合风险预算", report["basis"]]
    lines.extend(f"- {reason}" for reason in report["issues"])
    if report["annual_vol_pct"] is not None:
        lines.append(
            f"{report['start']} 至 {report['end']}，共同收益 {report['sample_days']} 日，年化波动率 {report['annual_vol_pct']:.2f}%"
        )
        for title, group in (("个股", "stocks"), ("行业", "sectors")):
            lines.append(f"\n{title} | 市值占比 | 风险贡献占比 | 年化波动贡献（百分点）")
            for item in report[group]:
                label = f"{item['name']} ({item['code']})" if group == "stocks" else item["sector"]
                lines.append(
                    f"{label} | {item['weight_pct']:.2f}% | {item['risk_share_pct']:+.2f}% | {item['vol_contribution_pp']:+.2f}"
                )
    if not report["conclusions_allowed"]:
        lines.append("数据不完整，暂停限额判断。")
    elif not any(report["limits"].values()):
        lines.append("未指定风险限额，仅展示历史分解。")
    elif not report["breaches"]:
        lines.append("未超过本次指定的限额。")
    for item in report["breaches"]:
        lines.append(f"超限 {item['name']} {item['actual_pct']:.2f}% > {item['limit_pct']:.2f}%")
    lines.append(report["disclaimer"])
    return "\n".join(lines)
