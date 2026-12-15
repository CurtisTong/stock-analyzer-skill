"""只读复核卖出流水，按成交顺序采样权益。"""

import math
from collections import defaultdict
from datetime import date

from common import data_quality as dq
from common.utils import normalize_quote_code
from common.validators import STOCK_CODE_PATTERN
from dev.clock import market_now
from portfolio._validation import validate_price, validate_quantity
from portfolio.guardrails import FULL_EXIT_REASONS, account_initial_capital, check_max_drawdown
from portfolio.quotes import QuoteSnapshot
from portfolio.trade_log import TradeLog

BASIS = "仅计手工录入卖价的减仓和清仓，未经券商对账。按卖出日、同日流水追加顺序采样，非逐日净值。"
CONTRIBUTION = "盈利贡献按各组盈利成交毛利占全部盈利成交毛利计算，亏损单列。"


def _code(row):
    code = row.get("code") if isinstance(row, dict) else None
    if not isinstance(code, str) or not STOCK_CODE_PATTERN.fullmatch(code.strip()):
        raise ValueError("证券代码无效")
    normalized = normalize_quote_code(code)
    if len(code.strip()) == 8 and code.strip().lower() != normalized:
        raise ValueError("证券代码与市场不符")
    return normalized


def _day(value):
    try:
        if date.fromisoformat(value).isoformat() == value:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("成交日期无效")


def _profit(cost, price, quantity):
    validate_price(cost, "成本", allow_zero=False)
    validate_price(price, "价格", allow_zero=False)
    validate_quantity(quantity)
    amount = round((price - cost) * quantity, 2)
    if not math.isfinite(amount) or math.ulp(amount) > 0.01:
        raise ValueError("盈亏金额超出可精确到分的范围")
    return amount


def _trade(row, index, as_of):
    code = _code(row)
    day = _day(row.get("sell_date"))
    if day > as_of or (row.get("buy_date") and _day(row["buy_date"]) > day):
        raise ValueError("成交日期在未来或早于买入日")
    reason = row.get("reason", "manual")
    if not isinstance(reason, str) or reason not in FULL_EXIT_REASONS | {"partial_reduce"}:
        raise ValueError("无法确认卖出类型")
    source = row.get("sell_price_source")
    if source != "provided":
        raise ValueError(f"非录入成交价（{source or 'unknown'}）")
    trade_id = row.get("trade_id", "")
    if not isinstance(trade_id, str) or (trade_id and not trade_id.strip()):
        raise ValueError("成交编号无效")
    cost, price, quantity = row.get("cost"), row.get("sell_price"), row.get("quantity")
    profit = _profit(cost, price, quantity)
    for key, expected in (("profit", profit), ("profit_pct", round((price / cost - 1) * 100, 2))):
        if key in row and (type(row[key]) not in (float, int) or row[key] != expected):
            raise ValueError(f"{key} 与成本、卖价和数量不符")
    return {
        "record_no": index,
        "trade_id": trade_id.strip(),
        "sell_date": day,
        "code": code,
        "reason": reason,
        "cost": cost,
        "sell_price": price,
        "sell_price_source": source,
        "quantity": quantity,
        "realized_pnl": profit,
    }


def _audit(records, as_of):
    trades: list[dict] = []
    excluded: list[dict] = []
    groups = defaultdict(list)
    conflicting_ids = set()
    identified = set()
    for index, row in enumerate(records, 1):
        try:
            trade = _trade(row, index, as_of)
        except (ValueError, OverflowError) as exc:
            excluded.append({"record_no": index, "reason": str(exc)})
            if isinstance(row, dict) and isinstance(row.get("trade_id"), str):
                conflicting_ids.add(row["trade_id"].strip())
            continue
        # 无编号旧流水按同日同证券同量价核重，优先保留有编号的成交。
        key = tuple(trade[k] for k in ("sell_date", "code", "quantity", "cost", "sell_price"))
        if trade["trade_id"]:
            identified.add(key)
        groups[trade["trade_id"] or key].append(trade)
    for key, group in groups.items():
        first = group[0]
        if key in identified:
            reason = "无编号流水与已编号成交同日同量价，疑似重复"
        elif key in conflicting_ids or any(dict(t, record_no=first["record_no"]) != first for t in group[1:]):
            reason = "同一成交编号或无编号量价记录冲突，整组待核"
        else:
            trades.append(first)
            group = group[1:]
            reason = f"疑似重复成交，已计第 {first['record_no']} 笔"
        excluded.extend({"record_no": row["record_no"], "reason": reason} for row in group)
    trades.sort(key=lambda t: (t["sell_date"], t["record_no"]))
    excluded.sort(key=lambda t: t["record_no"])
    return trades, excluded


def _totals(trades):
    amounts = [row["realized_pnl"] for row in trades]
    return {
        "included_records": len(trades),
        "realized_pnl": round(math.fsum(amounts), 2) if trades else None,
        "gross_profit": round(math.fsum(p for p in amounts if p > 0), 2) if trades else None,
        "gross_loss": round(math.fsum(p for p in amounts if p < 0), 2) if trades else None,
    }


def _grouped(trades, key, gross_profit):
    groups = defaultdict(list)
    for trade in trades:
        groups[trade[key]].append(trade)
    rows = []
    for value, group in groups.items():
        row = {key: value, **_totals(group)}
        row["profit_contribution_pct"] = round(row["gross_profit"] / gross_profit * 100, 2) if gross_profit else None
        rows.append(row)
    return rows


def _mark(positions, quote_loader, gaps):
    if not isinstance(positions, list) or not positions:
        gaps.append("缺少有效持仓，未追加估值点。")
        return None, None
    quality = None
    try:
        codes = [_code(row) for row in positions]
        if len(set(codes)) != len(codes):
            raise ValueError("同一证券持仓重复")
        for row in positions:
            validate_price(row.get("cost"), "持仓成本", allow_zero=False)
            validate_quantity(row.get("quantity"))
        quotes = quote_loader(codes)
        if not isinstance(quotes, QuoteSnapshot):
            quotes = QuoteSnapshot(quotes, codes)
        quality = quotes.coverage(positions)
        quality["checked_at"] = quotes.quality.get("checked_at")
        invalid = quality["missing_codes"] + quality["degraded_codes"] + quality["unknown_chain_codes"]
        if invalid:
            raise ValueError("报价缺失、降级或来源链未知（" + "、".join(invalid) + "）")
        amounts = []
        for code, row in zip(codes, positions):
            quote = quotes[code]
            amount = _profit(row["cost"], float(quote["price"]), row["quantity"])
            amounts.append(
                {
                    "code": code,
                    "price": quote["price"],
                    "cost": row["cost"],
                    "quote_time": quote.get("fetch_time")
                    or quote.get("data_time")
                    or quote.get("as_of")
                    or quotes.as_of,
                    "quantity": row["quantity"],
                    "unrealized_pnl": amount,
                }
            )
        quality["positions"] = amounts
        return round(math.fsum(item["unrealized_pnl"] for item in amounts), 2), quality
    except (ValueError, OverflowError, OSError) as exc:
        gaps.append(f"未追加当前浮盈亏点，{exc}。")
        return None, quality


def _equity(capital, source, trades, floating, as_of):
    points = []
    peak = None
    if capital is not None:
        balance = peak = capital
        points.append({"kind": "initial", "date": None, "equity": capital, "peak_equity": peak, "drawdown_pct": 0.0})
        for trade in trades:
            points.append(
                {
                    "kind": "sell",
                    "date": trade["sell_date"],
                    "record_no": trade["record_no"],
                    "code": trade["code"],
                    "change": trade["realized_pnl"],
                }
            )
        if floating is not None:
            points.append({"kind": "current", "date": as_of, "change": floating})
        for point in points[1:]:
            balance = round(balance + point["change"], 2)
            peak = max(peak, balance)
            point.update(equity=balance, peak_equity=peak, drawdown_pct=round((peak - balance) / peak * 100, 2))
    maximum = check_max_drawdown([point["equity"] for point in points])
    return {
        "initial_capital": capital,
        "capital_source": source,
        "points": points,
        "peak_equity": peak,
        "unrealized_pnl": floating,
        "current_drawdown_pct": points[-1]["drawdown_pct"] if maximum else None,
        "max_drawdown_pct": maximum["drawdown_pct"] if maximum else None,
    }


def ledger_review(manager, *, quote_loader=None, as_of=None):
    """核对指定账户的全量流水。只有显式传入行情读取器才尝试追加估值。"""
    as_of = _day(as_of or market_now().date().isoformat())
    gaps = ["仅有卖出流水，缺少完整买入、出入金、手续费和历史持仓估值，无法还原账户净收益或逐日回撤。"]
    records = None
    if manager.is_example:
        gaps.append("账户缺失，示例持仓及关联流水均不参与复盘。")
        capital, source = None, "missing"
    else:
        capital, source = account_initial_capital(manager._data)
        if capital is not None and (capital < 0.01 or math.ulp(capital) > 0.01):
            capital, source = None, "missing"
        try:
            records = TradeLog.read_raw(manager.trade_log_path)["records"]
        except FileNotFoundError:
            gaps.append("未找到账户交易日志。")
        except (KeyError, ValueError, OSError):
            gaps.append("交易日志损坏或不可读，无法核对成交。")
    trades, excluded = _audit(records or [], as_of)
    if not trades:
        gaps.append("无可核对的卖出成交，已实现盈亏未知。")
    if excluded:
        gaps.append(f"排除 {len(excluded)} 笔，汇总及权益仅覆盖纳入的成交，缺口可能改变峰值和回撤。")
    if capital is None:
        gaps.append("缺少有效期初权益，无法计算权益和回撤。")
    elif source == "total_assets":
        gaps.append("旧账户以 total_assets 代替期初权益，基数待核。")
    floating = quality = None
    if quote_loader is None:
        gaps.append("未请求当前报价，权益采样不含持仓浮盈亏。")
    elif capital is not None and trades:
        floating, quality = _mark(manager.get_positions(), quote_loader, gaps)
    else:
        gaps.append("缺少期初权益或可核对的成交，未请求报价或追加估值点。")
    totals = _totals(trades)
    payload = {
        "account": "模拟盘" if manager.is_virtual else "实盘",
        "as_of": as_of,
        "basis": BASIS,
        "profit_contribution_basis": CONTRIBUTION,
        "summary": {
            "total_records": len(records) if records is not None else None,
            "excluded_records": len(excluded),
            **totals,
        },
        "by_date": _grouped(trades, "sell_date", totals["gross_profit"]),
        "by_stock": _grouped(trades, "code", totals["gross_profit"]),
        "trades": trades,
        "excluded": excluded,
        "equity": _equity(capital, source, trades, floating, as_of),
        "quote_quality": quality,
        "limitations": gaps,
        "conclusions_allowed": False,
    }
    required = ["trade_log", "initial_capital", "cash_flows", "fees"]
    missing = ["cash_flows", "fees"]
    degraded = []
    if not trades:
        missing.append("trade_log")
    elif excluded:
        degraded.append("trade_log")
    if capital is None:
        missing.append("initial_capital")
    elif source == "total_assets":
        degraded.append("initial_capital")
    if quote_loader is not None:
        required.append("current_valuation")
        if floating is None:
            missing.append("current_valuation")
    return dq.envelope(
        payload,
        required=required,
        failed=missing,
        degraded=degraded,
        reported_sources={"trade_log": "trade_log.json", "initial_capital": source},
    )


def format_ledger(report):
    summary, equity = report["summary"], report["equity"]
    total = summary["total_records"] if summary["total_records"] is not None else "未知"
    lines = [
        dq.render_header(report["data_quality"]),
        f"{report['account']} · 成交复盘 · {report['as_of']}（元）",
        report["basis"],
        f"纳入 {summary['included_records']}/{total} 笔，排除 {summary['excluded_records']} 笔。",
    ]
    if report["trades"]:
        lines.extend([f"已实现盈亏合计 {summary['realized_pnl']:+,.2f} 元。", report["profit_contribution_basis"]])
        for key, group, label in (("sell_date", "by_date", "卖出日期"), ("code", "by_stock", "证券代码")):
            lines.append(f"\n{label}   笔数     已实现盈亏          盈利          亏损    盈利贡献")
            for row in report[group]:
                share = row["profit_contribution_pct"]
                shown = f"{share:.2f}%" if share is not None else "—"
                lines.append(
                    f"{row[key]:10} {row['included_records']:4} {row['realized_pnl']:13,.2f} "
                    f"{row['gross_profit']:13,.2f} {row['gross_loss']:13,.2f} {shown:>10}"
                )
    points = equity["points"]
    if len(points) > 1:
        values = [p["equity"] for p in points[-60:]]
        low, high = min(values), max(values)
        chart = "".join("▁▂▃▄▅▆▇█"[round((v - low) / (high - low or 1) * 7)] for v in values)
        lines.extend(
            [
                f"\n权益采样（最近 {len(values)} 点） {chart}",
                f"期初 {equity['initial_capital']:,.2f}   末点 {values[-1]:,.2f}   峰值 {equity['peak_equity']:,.2f}",
                f"末点回撤 {equity['current_drawdown_pct']:.2f}%   最大回撤 {equity['max_drawdown_pct']:.2f}%",
            ]
        )
        if equity["unrealized_pnl"] is not None:
            lines.append(f"末点含当前浮盈亏 {equity['unrealized_pnl']:+,.2f} 元。")
    lines.extend(f"第 {row['record_no']} 笔已排除，{row['reason']}" for row in report["excluded"])
    lines.extend(report["limitations"])
    lines.append("仅供核账，不构成投资建议。")
    return "\n".join(lines)
