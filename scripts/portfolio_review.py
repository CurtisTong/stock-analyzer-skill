#!/usr/bin/env python3
"""组合日报、净值回放、风险预算、收益归因与压力测试。

用法:
  python3 scripts/portfolio_review.py daily --days 20 --risk-days 120
  python3 scripts/portfolio_review.py attribution --days 20
  python3 scripts/portfolio_review.py ledger --virtual --include-current -j
  python3 scripts/portfolio_review.py nav --input tests/fixtures/portfolio_nav.json --virtual -j
  python3 scripts/portfolio_review.py risk-budget --days 120 --stock-limit 35 --sector-limit 60 --vol-limit 25
  python3 scripts/portfolio_review.py stress --days 120 --market-shock -10
  python3 scripts/portfolio_review.py profile

默认读取实盘账户；加 --virtual 读取模拟盘。只读，不修改持仓或预测记录。
"""

import argparse
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1])]

from common.cli_base import create_parser, handle_errors
from portfolio.quotes import QuoteSnapshot
from portfolio.review_data import DailyHistory


def _load_account(virtual: bool):
    """按用户指定账户读取持仓，返回 (持仓列表, 账户类型)。"""
    from portfolio.manager import PortfolioManager

    manager = PortfolioManager(virtual=virtual)
    kind = "示例持仓" if manager.is_example else ("模拟盘" if manager.is_virtual else "实盘")
    return manager.get_positions(), kind


def _quotes(codes: list, *, use_cache: bool = True) -> dict:
    return QuoteSnapshot.fetch(codes, use_cache=use_cache)


def _review_quotes(entries, no_cache):
    codes = [p["code"] for p in entries if isinstance(p, dict) and p.get("code")]
    if not codes:
        return QuoteSnapshot({}, [])
    quotes = _quotes(codes, use_cache=False) if no_cache else _quotes(codes)
    return quotes if isinstance(quotes, QuoteSnapshot) else QuoteSnapshot(quotes, codes)


def cmd_daily(args):
    from portfolio.daily import daily_review, format_daily_review
    from portfolio.manager import PortfolioManager
    from portfolio.stress import MIN_RETURN_DAYS

    if args.days < 2 or args.risk_days < MIN_RETURN_DAYS:
        raise ValueError(f"归因至少 2 根日线，压力测试至少 {MIN_RETURN_DAYS} 个收益日")
    if args.with_risk_budget:
        from portfolio.risk_budget import validate_days

        validate_days(args.risk_days)
    manager = PortfolioManager(virtual=args.virtual)
    no_cache = getattr(args, "no_cache", False)
    result = daily_review(
        manager,
        _review_quotes(manager.get_positions() + manager.get_watchlist(), no_cache),
        days=args.days,
        risk_days=args.risk_days,
        with_risk_budget=args.with_risk_budget,
        benchmark=args.benchmark,
        use_cache=not no_cache,
    )
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(format_daily_review(result))


def cmd_attribution(args):
    from portfolio.attribution import format_attribution_report, portfolio_attribution

    if args.days < 2:
        raise ValueError("归因窗口至少为 2 根日线")
    positions, account = _load_account(args.virtual)
    no_cache = getattr(args, "no_cache", False)
    quotes = _review_quotes(positions, no_cache)
    result = portfolio_attribution(
        positions,
        quotes,
        benchmark=args.benchmark,
        period_days=args.days,
        history=DailyHistory(args.days, use_cache=False) if no_cache else None,
    )
    result["account"] = account
    result["quote_quality"] = quotes.coverage(positions)
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    print(f"账户：{account}")
    print(format_attribution_report(result))


def cmd_ledger(args):
    from portfolio.ledger import format_ledger, ledger_review
    from portfolio.manager import PortfolioManager

    manager = PortfolioManager(virtual=args.virtual)

    def current_quotes(codes):
        return _quotes(codes, use_cache=False)

    result = ledger_review(manager, quote_loader=current_quotes if args.include_current else None)
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(format_ledger(result))


def cmd_stress(args):
    from portfolio.stress import MIN_RETURN_DAYS, format_stress_report, stress_test

    if args.days < MIN_RETURN_DAYS:
        raise ValueError(f"压力测试回看至少 {MIN_RETURN_DAYS} 个交易日，当前 {args.days}")
    positions, account = _load_account(args.virtual)
    no_cache = getattr(args, "no_cache", False)
    customs = []
    if args.market_shock is not None or args.sector_shock is not None:
        customs.append(
            {
                "key": "custom",
                "label": args.label or "自定义情景",
                "market_shock": (args.market_shock or 0) / 100,
                "sector": args.sector,
                "sector_shock": (args.sector_shock or 0) / 100,
            }
        )
    quotes = _review_quotes(positions, no_cache)
    result = stress_test(
        positions,
        quotes,
        benchmark=args.benchmark,
        days=args.days,
        customs=customs,
        history=DailyHistory(args.days + 1, use_cache=False) if no_cache else None,
    )
    result["account"] = account
    result["quote_quality"] = quotes.coverage(positions)
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    print(f"账户：{account}")
    print(format_stress_report(result, top=args.top))


def cmd_risk_budget(args):
    from portfolio.risk_budget import BudgetLimits, format_risk_budget, risk_budget, validate_days

    validate_days(args.days)
    limits = BudgetLimits(args.stock_limit, args.sector_limit, args.vol_limit)
    positions, account = _load_account(args.virtual)
    quotes = _review_quotes(positions, args.no_cache)
    report = risk_budget(
        positions,
        quotes,
        days=args.days,
        limits=limits,
        account=account,
        history=DailyHistory(args.days + 2, use_cache=not args.no_cache),
    )
    if args.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(format_risk_budget(report))


def cmd_profile(args):
    from experts.calibration import get_expert_profile

    result = get_expert_profile(min_samples=args.min_samples)
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    print(f"专家能力画像（样本门槛 {result['min_samples']} 次）")
    if result.get("synthetic"):
        print("⚠️ 当前校准库来自回测初始化，以下结果不是真实预测结算。")
    experts = result.get("experts") or {}
    if not experts:
        print("暂无真实结算的专家记录。")
        return
    for name, item in sorted(experts.items()):
        overall = item["overall"]
        rate = overall["hit_rate_pct"]
        shown = f"{rate:.1f}%" if rate is not None else "样本不足"
        print(f"\n{name}：{overall['correct']}/{overall['events']} 次命中（{shown}）")
        for label, key in (("短线", "short"), ("中线", "mid"), ("长线", "long")):
            bucket = item["by_horizon"].get(key) or {}
            if not bucket.get("events"):
                continue
            value = bucket["hit_rate_pct"]
            text = f"{value:.1f}%" if value is not None else "样本不足"
            print(f"  {label}：{bucket['correct']}/{bucket['events']}（{text}）")
    print("\n仅统计已结算的真实预测；样本不足的比率不展示。历史命中率不构成未来判断保证。")


def main():
    from common.cache import cleanup_tmp_files
    from portfolio.nav import register_nav, run_nav

    parser = create_parser(description="组合日报、历史净值、风险预算、收益归因、情景压力测试与专家画像")
    sub = parser.add_subparsers(dest="command")

    daily = sub.add_parser("daily", help="一次获取体检、归因和压力测试")
    daily.add_argument("--risk-days", type=int, default=120, help="压力测试回看收益日数（默认 120）")
    daily.add_argument("--with-risk-budget", action="store_true", help="用同一持仓和行情快照分解波动风险")
    daily.set_defaults(func=cmd_daily)
    attribution = sub.add_parser("attribution", help="按当前持仓权重回看收益贡献与基准对照")
    attribution.set_defaults(func=cmd_attribution)
    for command in (daily, attribution):
        command.add_argument("--days", type=int, default=20, help="归因窗口的日线根数（默认 20）")

    ledger = sub.add_parser("ledger", aliases=["equity"], help="核对全量卖出成交和权益采样（非逐日净值）")
    ledger.add_argument("--include-current", action="store_true", help="全部持仓报价有效时追加当前浮盈亏点")
    ledger.add_argument("--virtual", action="store_true", help="使用模拟盘账户（默认实盘）")
    ledger.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    ledger.set_defaults(func=cmd_ledger)

    register_nav(sub)
    budget = sub.add_parser("risk-budget", help="按个股和行业分解持仓波动风险，核对指定限额")
    budget.add_argument("--days", type=int, default=120, help="共同收益日回看长度，默认 120")
    budget.add_argument("--stock-limit", type=float, help="单只证券风险贡献占比上限（%%）")
    budget.add_argument("--sector-limit", type=float, help="单个行业风险贡献占比上限（%%）")
    budget.add_argument("--vol-limit", type=float, help="持仓组合年化波动率上限（%%）")
    budget.set_defaults(func=cmd_risk_budget)

    stress = sub.add_parser("stress", help="指数、行业与相关性冲击测算")
    stress.add_argument("--days", type=int, default=120, help="计算 beta 与波动的收益日数（默认 120）")
    stress.add_argument("--market-shock", type=float, help="自定义指数冲击百分比，如 -10")
    stress.add_argument("--sector", help="自定义行业名称，缺省取权重最大行业")
    stress.add_argument("--sector-shock", type=float, help="自定义行业冲击百分比")
    stress.add_argument("--label", help="自定义情景名称")
    stress.add_argument("--top", type=int, default=3, help="每情景展示主要贡献个数（默认 3）")
    for command in (daily, attribution, stress, budget):
        command.add_argument("--no-cache", action="store_true", default=argparse.SUPPRESS, help="禁用行情与日线缓存")
        if command is not budget:
            command.add_argument("--benchmark", default="sh000300", help="基准指数代码（默认沪深300）")
        command.add_argument("--virtual", action="store_true", help="使用模拟盘账户（默认实盘）")
        command.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    stress.set_defaults(func=cmd_stress)

    profile = sub.add_parser("profile", help="专家分期限命中画像")
    profile.add_argument("--min-samples", type=int, default=10, help="展示命中率所需最少样本（默认 10）")
    profile.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    profile.set_defaults(func=cmd_profile)

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(1)
    if args.func not in (cmd_ledger, run_nav):
        cleanup_tmp_files()
    try:
        args.func(args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    with handle_errors():
        main()
