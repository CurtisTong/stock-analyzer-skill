"""只读组合日报，复用同一次报价和各证券的最长日线窗口。"""

from common import data_quality as dq
from portfolio.attribution import BENCHMARK_CODE, portfolio_attribution
from portfolio.health_report import _fetch_technical_features
from portfolio.quotes import QuoteSnapshot, watchlist_quote_note
from portfolio.review_data import DailyHistory
from portfolio.risk_budget import risk_budget, validate_days
from portfolio.stress import MIN_RETURN_DAYS, stress_test


def daily_review(
    manager,
    quotes: dict,
    *,
    days: int = 20,
    risk_days: int = 120,
    benchmark: str = BENCHMARK_CODE,
    use_cache: bool = True,
    with_risk_budget: bool = False,
) -> dict:
    if days < 2 or risk_days < MIN_RETURN_DAYS:
        raise ValueError(f"归因至少 2 根日线，压力测试至少 {MIN_RETURN_DAYS} 个收益日")
    if with_risk_budget:
        validate_days(risk_days)
    positions = manager.get_positions()
    account = "示例持仓" if manager.is_example else ("模拟盘" if manager.is_virtual else "实盘")
    if not isinstance(quotes, QuoteSnapshot):
        codes = [p["code"] for p in positions + manager.get_watchlist() if p.get("code")]
        quotes = QuoteSnapshot(quotes, codes)
    history = DailyHistory(max(60, days, risk_days + 1 + int(with_risk_budget)), use_cache=use_cache)
    technical = _fetch_technical_features(positions, quotes, history=history)
    health = manager.health_report(quotes=quotes, technical_features=technical, auto_technical=False)
    attribution = portfolio_attribution(positions, quotes, benchmark, days, history=history)
    stress = stress_test(positions, quotes, benchmark=benchmark, days=risk_days, history=history)

    checks = []
    budget = None
    if with_risk_budget:
        budget = risk_budget(positions, quotes, days=risk_days, account=account, history=history)
        if not budget["conclusions_allowed"]:
            checks.append("风险预算待核实，" + "，".join(budget["issues"]))
    if not positions:
        checks.append("当前账户没有持仓，无法进行组合复盘")
    if manager.is_example:
        checks.append("当前使用示例数据，请先核对账户")
    for item in attribution["missing"]:
        checks.append(f"{item['code']} {item['name']} {item['reason']}")
    if attribution["note"]:
        checks.append(attribution["note"])
    unchecked = [p["code"] for p in health["positions"] if not p["technical_checked"]]
    if unchecked:
        checks.append(f"支撑位未核实，请核对日线长度、时效和量价数据（{'、'.join(unchecked)}）")
    if not stress["conclusions_allowed"] and stress["covered_value"]:
        checks.append("压力测试存在替代假设或缺口，请核对共同收益日、基准与行业标签")
    if health["unknown_cost"]:
        checks.append("持仓成本不完整，账户盈亏待核实")
    protection = health["protections"]
    if protection.get("drawdown_warning") or protection.get("error"):
        checks.append(protection.get("drawdown_warning") or protection["summary"])

    quality = health["data_quality"]
    missing = list(quality["missing_domains"])
    degraded = list(quality["degraded_domains"])
    if not any(not row["reason"] for row in history.evidence.values()):
        missing.append("kline")
    elif (
        unchecked or not attribution["conclusions_allowed"] or any(item["reason"] for item in history.evidence.values())
    ):
        degraded.append("kline")
    if checks:
        degraded.append("portfolio")
    sources = {str(source) for source in quality["winners_by_code"].values() if source}
    providers = {source for row in history.evidence.values() for source in row["sources"]}
    count = len(quality["requested_codes"])
    missing_codes = set(health["missing_quote_codes"] + health["degraded_quote_codes"])
    domains = ("quote", "kline", "portfolio")
    result = dq.envelope(
        {
            "account": account,
            "health": health,
            "attribution": attribution,
            "stress": stress,
            "checks": checks,
            "history": history.evidence,
            "quote_times": {k: v.get("fetch_time") for k, v in quotes.items() if isinstance(v, dict)},
            "risk_days": risk_days,
        },
        required=domains,
        field_map={key: () for key in domains},
        events={key: () for key in domains},
        reported_sources={"quote": " / ".join(sorted(sources)), "kline": " / ".join(sorted(providers))},
        failed=missing,
        degraded=degraded,
        row_stats={"quote": (len(missing_codes), count)},
    )
    if budget is not None:
        result["risk_budget"] = budget
    result["data_quality"].update(quotes.coverage(positions))
    result["conclusions_allowed"] = result["data_quality"]["conclusions_allowed"]
    return result


def format_daily_review(result: dict) -> str:
    health, attribution, stress = result["health"], result["attribution"], result["stress"]
    totals = health["totals"]
    lines = [dq.render_header(result["data_quality"]), f"## {result['account']}组合日报（{health['as_of']}）"]
    if result["checks"]:
        lines.append("仅列事实与情景假设，待核实以下事项。")
        lines.extend(f"- {item}" for item in result["checks"][:4])
        if len(result["checks"]) > 4:
            lines.append(f"另有 {len(result['checks']) - 4} 项，完整清单见 `daily -j`。")
    if note := watchlist_quote_note(health):
        lines.append(note)
    if totals["pnl"] is not None:
        lines.append(f"持仓市值 {totals['value']:,.0f} 元，浮动盈亏 {totals['pnl']:+,.0f} 元。")
    else:
        lines.append("持仓浮动盈亏待核实。")
    protection = health["protections"]
    drawdown = protection.get("drawdown")
    if drawdown and not protection.get("drawdown_warning"):
        lines.append(
            f"按账户权益采样点计算，当前回撤 {drawdown['drawdown_pct']:.2f}%，最大回撤 {drawdown['max_drawdown_pct']:.2f}%。"
        )
    warnings = [item for item in health["warnings"] if item not in result["checks"]]
    lines.extend(f"- {warning}" for warning in warnings[:3])
    portfolio = attribution["portfolio"]
    if portfolio["return_pct"] is not None:
        lines.append(
            f"{attribution['start']} 至 {attribution['end']} 按当前权重回看，覆盖 {portfolio['coverage_pct']:.2f}%，"
            f"已覆盖部分收益 {portfolio['return_pct']:+.2f}%，未还原历史交易。"
        )
        if attribution["excess_return_pct"] is not None:
            lines.append(
                f"相对 {attribution['benchmark']['code']} 超额 {attribution['excess_return_pct']:+.2f} 个百分点。"
            )
        if result["conclusions_allowed"]:
            contributions = [row for row in attribution["holdings"] if row["contribution_pct"]]
            if contributions:
                largest = max(contributions, key=lambda row: abs(row["contribution_pct"]))
                lines.append(
                    f"影响最大的是 {largest['name']}（{largest['code']}），贡献 {largest['contribution_pct']:+.2f} 个百分点。"
                )
    lines.append(f"压力测试按已覆盖市值计算，报价覆盖率 {stress['coverage_pct']:.2f}%。")
    for scenario in stress["scenarios"]:
        value = scenario["loss_amount"]
        text = f"假设损失 {value:,.2f} 元" if value is not None else "未测算"
        if value is not None and scenario["key"] == "index_down" and any(b["beta"] is None for b in stress["betas"]):
            text += "（含 beta=1 替代假设）"
        lines.append(f"- {scenario['label']}　{text}")
    budget = result.get("risk_budget")
    if budget and budget["annual_vol_pct"] is not None:
        lines.append(f"持仓年化波动率 {budget['annual_vol_pct']:.2f}%，共同样本 {budget['sample_days']} 日。")
        if result["conclusions_allowed"]:
            top = budget["stocks"][0]
            lines.append(
                f"风险贡献最高为 {top['code']}，风险占比 {top['risk_share_pct']:.2f}%，市值占比 {top['weight_pct']:.2f}%。"
            )
    lines.append("历史回看与假设情景不构成投资建议或损失预测。")
    return "\n".join(lines)
