#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""账户绩效报告（只读）：净值、回撤、交易统计、周期进度。

数据来源：plan/state.json（nav_history / trades / positions）与 plan/nav.csv。
不拉行情、不写文件（只读分析），用于盘后复盘、周报和阶段检查点。

用法（项目根目录执行）：
    python3 plan/tools/report.py
    python3 plan/tools/report.py --json
    python3 plan/tools/report.py --state /tmp/xxx.json

口径说明：
- 已实现盈亏按「移动加权成本 + 买卖双向费用」计算，单跳卖出记一笔已平仓交易；
- 最大回撤基于 nav_history 的每日净值序列；
- 周期进度按目标 +15%、交易日估算（周末剔除，节假日表缺 2027 年数据时按 0 天处理）。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE = ROOT / "plan" / "state.json"
TARGET_RETURN = 0.15

# 2027 年休市日「假设值」：data/a_share_holidays.json 只覆盖到 2026 年。
# 元旦 2027-01-01；春节按除夕 2027-02-05 起休市估算（官方安排公布后请更新本表）。
ASSUMED_2027_HOLIDAYS = {"2027-01-01", "2027-02-05", "2027-02-08", "2027-02-09"}


def _load(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"❌ 状态文件不存在: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def _trade_stats(trades: list[dict]) -> dict:
    """按移动加权成本重算每笔卖出的已实现盈亏。"""
    book: dict[str, dict] = {}
    closed: list[dict] = []
    total_fee = 0.0
    for t in trades:
        code = t.get("code", "")
        side = t.get("side")
        shares = float(t.get("shares") or 0)
        price = float(t.get("price") or 0)
        fee = float(t.get("fee") or 0)
        total_fee += fee
        b = book.setdefault(code, {"name": t.get("name", ""), "shares": 0.0, "cost": 0.0, "fees": 0.0})
        if side == "buy":
            b["shares"] += shares
            b["cost"] += price * shares + fee
            b["fees"] += fee
        elif side == "sell":
            if b["shares"] <= 0:
                continue
            sell_shares = min(shares, b["shares"])
            basis = b["cost"] * (sell_shares / b["shares"])
            pnl = price * sell_shares - fee - basis
            closed.append({
                "date": t.get("date", ""),
                "code": code,
                "name": b["name"] or t.get("name", ""),
                "shares": sell_shares,
                "sell_price": price,
                "pnl": round(pnl, 2),
                "pnl_pct": round(pnl / basis * 100, 2) if basis else None,
            })
            b["cost"] -= basis
            b["shares"] -= sell_shares
            if b["shares"] <= 1e-9:
                b["shares"], b["cost"] = 0.0, 0.0
    wins = [c for c in closed if c["pnl"] > 0]
    losses = [c for c in closed if c["pnl"] <= 0]
    return {
        "closed": closed,
        "n_closed": len(closed),
        "n_win": len(wins),
        "n_loss": len(losses),
        "win_rate_pct": round(len(wins) / len(closed) * 100, 2) if closed else None,
        "avg_win": round(sum(c["pnl"] for c in wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(c["pnl"] for c in losses) / len(losses), 2) if losses else None,
        "profit_loss_ratio": (round((sum(c["pnl"] for c in wins) / len(wins)) / abs(sum(c["pnl"] for c in losses) / len(losses)), 2)
                              if wins and losses and sum(c["pnl"] for c in losses) != 0 else None),
        "realized_pnl": round(sum(c["pnl"] for c in closed), 2),
        "total_fee": round(total_fee, 2),
    }


def _max_drawdown(nav_rows: list[dict]) -> tuple[float, str, str]:
    peak_val, peak_day = None, ""
    worst, peak_at_worst, trough_day = 0.0, "", ""
    for row in sorted(nav_rows, key=lambda r: r.get("date", "")):
        nav = row.get("nav")
        if not isinstance(nav, (int, float)) or nav <= 0:
            continue
        if peak_val is None or nav > peak_val:
            peak_val, peak_day = nav, row.get("date", "")
        dd = nav / peak_val - 1
        if dd < worst:
            worst, peak_at_worst, trough_day = dd, peak_day, row.get("date", "")
    return worst, peak_at_worst, trough_day


def _trading_days_between(start: date, end: date, holidays: set[str]) -> int:
    days, cur = 0, start
    while cur <= end:
        if cur.weekday() < 5 and cur.isoformat() not in holidays:
            days += 1
        cur = date.fromordinal(cur.toordinal() + 1)
    return days


def _load_holidays() -> set[str]:
    try:
        data = json.loads((ROOT / "data" / "a_share_holidays.json").read_text(encoding="utf-8"))
        return set(data.get("holidays", []))
    except Exception:
        return set()


def build_report(state: dict) -> dict:
    nav_rows = state.get("nav_history") or []
    trades = state.get("trades") or []
    initial = float(state.get("initial_capital") or 0)
    latest = max(nav_rows, key=lambda r: r.get("date", "")) if nav_rows else {}
    nav_date = latest.get("date", "")
    last_trade_date = max([t.get("date", "") for t in trades], default="")
    nav_stale = bool(last_trade_date and last_trade_date > (nav_date or ""))
    nav_now = float(latest.get("nav") or initial)
    cum_ret = nav_now / initial - 1 if initial else 0.0
    dd, dd_peak, dd_trough = _max_drawdown(nav_rows)

    ts = _trade_stats(trades)
    today = date.today()
    end = datetime.strptime(state.get("end_date", "2027-02-09"), "%Y-%m-%d").date()
    holidays = _load_holidays() | ASSUMED_2027_HOLIDAYS
    remain_days = _trading_days_between(today, end, holidays)
    target_nav = initial * (1 + TARGET_RETURN)
    need_ret = target_nav / nav_now - 1 if nav_now else 0.0
    need_daily = ((1 + need_ret) ** (1 / remain_days) - 1) if remain_days > 0 and need_ret > -1 else None

    positions = state.get("positions") or []
    return {
        "as_of": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "nav_date": nav_date,
        "nav_stale": nav_stale,
        "period": f"{state.get('start_date', '')} ~ {state.get('end_date', '')}",
        "initial_capital": initial,
        "nav": round(nav_now, 2),
        "cash": round(float(latest.get("cash") or state.get("cash") or 0), 2),
        "market_value": round(float(latest.get("market_value") or 0), 2),
        "cum_return_pct": round(cum_ret * 100, 4),
        "target_return_pct": TARGET_RETURN * 100,
        "target_nav": round(target_nav, 2),
        "max_drawdown_pct": round(dd * 100, 2),
        "max_dd_peak_date": dd_peak,
        "max_dd_trough_date": dd_trough,
        "current_drawdown_pct": round((nav_now / max([r.get("nav", 0) for r in nav_rows] or [nav_now]) - 1) * 100, 2) if nav_rows else 0.0,
        "trades": {
            "n_total": len(trades),
            "n_buy": sum(1 for t in trades if t.get("side") == "buy"),
            "n_sell": sum(1 for t in trades if t.get("side") == "sell"),
            "total_fee": ts["total_fee"],
            "n_closed": ts["n_closed"],
            "win_rate_pct": ts["win_rate_pct"],
            "profit_loss_ratio": ts["profit_loss_ratio"],
            "avg_win": ts["avg_win"],
            "avg_loss": ts["avg_loss"],
            "realized_pnl": ts["realized_pnl"],
            "closed": ts["closed"],
        },
        "n_positions": len(positions),
        "positions": [
            {"code": p.get("code"), "name": p.get("name"), "shares": p.get("shares"),
             "cost": p.get("cost"), "stop": p.get("stop"), "target": p.get("target")}
            for p in positions
        ],
        "remaining_trading_days": remain_days,
        "required_return_to_target_pct": round(need_ret * 100, 2),
        "required_daily_return_pct": round(need_daily * 100, 4) if need_daily is not None else None,
        "checkpoints": {
            "P1_end": "2026-12-23",
            "P2_end": "2027-01-22",
            "final": state.get("end_date", "2027-02-09"),
        },
    }


def render(r: dict) -> str:
    lines = [
        f"📊 账户绩效报告  {r['as_of']}",
        f"   计划期间：{r['period']} ｜ 初始资金 {r['initial_capital']:,.2f} 元",
        "",
        "── 净值与收益 ─────────────────────────────",
        f"  最新净值：{r['nav']:,.2f} 元（快照日 {r.get('nav_date') or '-'}；现金 {r['cash']:,.2f} / 持仓 {r['market_value']:,.2f}）",
        ("  ⚠️ 净值快照早于最后一笔成交，请先运行 `python3 plan/tools/tracker.py nav` 刷新" if r.get('nav_stale') else ""),
        f"  累计收益：{r['cum_return_pct']:+.2f}%   （目标 +{r['target_return_pct']:.0f}% → {r['target_nav']:,.0f} 元）",
        f"  最大回撤：{r['max_drawdown_pct']:.2f}%（{r['max_dd_peak_date']} → {r['max_dd_trough_date']}）",
        f"  当前回撤：{r['current_drawdown_pct']:.2f}%",
        "",
        "── 交易统计 ───────────────────────────────",
        f"  交易笔数：{r['trades']['n_total']}（买 {r['trades']['n_buy']} / 卖 {r['trades']['n_sell']}）  累计费用 {r['trades']['total_fee']:.2f} 元",
        f"  已平仓：{r['trades']['n_closed']} 笔  胜率 {_pct(r['trades']['win_rate_pct'])}  盈亏比 {r['trades']['profit_loss_ratio'] if r['trades']['profit_loss_ratio'] is not None else '-'}",
        f"  已实现盈亏：{r['trades']['realized_pnl']:+,.2f} 元（平均盈利 {_amt(r['trades']['avg_win'])} / 平均亏损 {_amt(r['trades']['avg_loss'])}）",
    ]
    if r["trades"]["closed"]:
        lines.append("  平仓明细：")
        for c in r["trades"]["closed"][-10:]:
            lines.append(f"    {c['date']}  {c['code']} {c['name']}  {c['shares']:.0f}股 @{c['sell_price']:.2f}  {c['pnl']:+,.2f} 元 ({_pct(c['pnl_pct'])})")
    lines += [
        "",
        "── 周期进度 ───────────────────────────────",
        f"  剩余交易日（至 {r['checkpoints']['final']}）：约 {r['remaining_trading_days']} 个",
        f"  距目标还需：{r['required_return_to_target_pct']:+.2f}%",
    ]
    if r["required_daily_return_pct"] is not None:
        lines.append(f"  折算每日需要：{r['required_daily_return_pct']:+.3f}%/日")
    lines.append(f"  检查点：P1 结束 {r['checkpoints']['P1_end']} ｜ P2 结束 {r['checkpoints']['P2_end']}")
    lines += ["", "── 当前持仓 ───────────────────────────────"]
    if not r["positions"]:
        lines.append("  当前无持仓")
    for p in r["positions"]:
        lines.append(f"  {p['code']} {p['name']}  {p['shares']:.0f} 股  成本 {p['cost']:.2f}  止损 {p['stop']}  目标 {p['target']}")
    lines += ["", "口径：已实现盈亏含买卖双向费用；最大回撤基于每日净值序列。", "本工具为量化研判参考，不构成投资建议，据此操作风险自负。"]
    return "\n".join(lines)


def _pct(v):
    return f"{v:+.2f}%" if isinstance(v, (int, float)) else "-"


def _amt(v):
    return f"{v:+,.2f}" if isinstance(v, (int, float)) else "-"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="账户绩效报告（只读）")
    ap.add_argument("--state", default=str(DEFAULT_STATE), help="状态文件路径")
    ap.add_argument("--json", action="store_true", help="JSON 输出")
    args = ap.parse_args(argv)

    state = _load(Path(args.state))
    report = build_report(state)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
