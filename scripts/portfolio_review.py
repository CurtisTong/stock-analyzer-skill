#!/usr/bin/env python3
"""持仓绩效归因与情景压力测试。

用法:
  python3 scripts/portfolio_review.py attribution --days 20
  python3 scripts/portfolio_review.py stress --days 120 --market-shock -10
  python3 scripts/portfolio_review.py profile

默认读取实盘账户；加 --virtual 读取模拟盘。只读，不修改持仓或预测记录。
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common.cli_base import create_parser, handle_errors


def _load_account(virtual: bool):
    """按用户指定账户读取持仓，返回 (持仓列表, 账户类型)。"""
    from portfolio.manager import PortfolioManager

    manager = PortfolioManager(virtual=virtual)
    kind = "示例持仓" if manager.is_example else ("模拟盘" if manager.is_virtual else "实盘")
    return manager.get_positions(), kind


def _quotes(codes: list) -> dict:
    """批量取最新行情；失败时为对应持仓缺失，交由下游披露覆盖率。"""
    from data import get_quotes

    return {q.code: q.to_dict() for q in get_quotes(codes)}


def _prices(quotes: dict) -> dict:
    return {code: row.get("price") for code, row in quotes.items() if isinstance(row, dict)}


def _positions_for_review(positions: list) -> list:
    """只保留有代码和正数量的持仓。"""
    return [p for p in positions if p.get("code") and (p.get("quantity") or 0) > 0]


def cmd_attribution(args):
    from portfolio.attribution import format_attribution_report, portfolio_attribution

    positions, account = _load_account(args.virtual)
    positions = _positions_for_review(positions)
    if not positions:
        print("当前账户没有可归因的持仓。")
        return
    result = portfolio_attribution(
        positions,
        _prices(_quotes([p["code"] for p in positions])),
        benchmark=args.benchmark,
        period_days=args.days,
    )
    result["account"] = account
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    print(f"账户：{account}")
    print(format_attribution_report(result))


def cmd_stress(args):
    from portfolio.stress import MIN_RETURN_DAYS, format_stress_report, stress_test

    if args.days < MIN_RETURN_DAYS:
        raise ValueError(f"压力测试回看至少 {MIN_RETURN_DAYS} 个交易日，当前 {args.days}")
    positions, account = _load_account(args.virtual)
    positions = _positions_for_review(positions)
    if not positions:
        print("当前账户没有可测算的持仓。")
        return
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
    result = stress_test(
        positions,
        _prices(_quotes([p["code"] for p in positions])),
        benchmark=args.benchmark,
        days=args.days,
        customs=customs,
    )
    result["account"] = account
    if args.json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return
    print(f"账户：{account}")
    print(format_stress_report(result, top=args.top))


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

    cleanup_tmp_files()
    parser = create_parser(description="持仓绩效归因、情景压力测试与专家能力画像")
    sub = parser.add_subparsers(dest="command")

    attribution = sub.add_parser("attribution", help="真实区间收益贡献与基准对照")
    attribution.add_argument("--days", type=int, default=20, help="最近 N 个交易日（默认 20）")
    attribution.add_argument("--benchmark", default="sh000300", help="基准指数代码（默认沪深300）")
    attribution.add_argument("--virtual", action="store_true", help="使用模拟盘账户（默认实盘）")
    attribution.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    attribution.set_defaults(func=cmd_attribution)

    stress = sub.add_parser("stress", help="指数、行业与相关性冲击测算")
    stress.add_argument("--days", type=int, default=120, help="计算 beta 与波动的历史交易日数（默认 120）")
    stress.add_argument("--benchmark", default="sh000300", help="基准指数代码（默认沪深300）")
    stress.add_argument("--market-shock", type=float, help="自定义指数冲击百分比，如 -10")
    stress.add_argument("--sector", help="自定义行业名称，缺省取权重最大行业")
    stress.add_argument("--sector-shock", type=float, help="自定义行业冲击百分比")
    stress.add_argument("--label", help="自定义情景名称")
    stress.add_argument("--top", type=int, default=3, help="每情景展示主要贡献个数（默认 3）")
    stress.add_argument("--virtual", action="store_true", help="使用模拟盘账户（默认实盘）")
    stress.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    stress.set_defaults(func=cmd_stress)

    profile = sub.add_parser("profile", help="专家分期限命中画像")
    profile.add_argument("--min-samples", type=int, default=10, help="展示命中率所需最少样本（默认 10）")
    profile.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    profile.set_defaults(func=cmd_profile)

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(1)
    try:
        args.func(args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    with handle_errors():
        main()
