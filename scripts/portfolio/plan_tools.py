"""日常交易计划只读绩效报告、一致性审计与个人台账解耦工具（A3）。

将 ``plan/tools/report.py`` 与 ``plan/tools/audit.py`` 中沉淀出的高频能力通用化，
独立于具体个人目录：
1. ``build_plan_performance_report``：基于 state JSON 计算移动加权已实现盈亏、
   胜率、盈亏比、最大回撤与剩余交易日进度（直接复用 ``data.config.is_trading_day``，
   不再硬编码假设节假日）；
2. ``audit_plan_workspace``：只读核对现金-成交流水、净值快照自洽性、``nav.csv``
   同步、持仓止损/目标完整性、看板净值与内部 Markdown 相对链接；
3. ``migrate_plan_directory``：将个人交易计划目录安全复制到 gitignored 私有路径
   （如 ``.local-research/plan``），默认 ``dry_run=True``，校验 SHA256，不删除源目录。
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

DISCLAIMER = "本工具为量化研判参考，不构成投资建议，据此操作风险自负。"


def _compute_trade_stats(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """按移动加权成本重算每笔卖出的已实现盈亏（含买卖双向费用）。"""
    book: dict[str, dict[str, Any]] = {}
    closed: list[dict[str, Any]] = []
    total_fee = 0.0

    for trade in trades:
        code = str(trade.get("code") or "")
        side = str(trade.get("side") or "")
        shares = float(trade.get("shares") or 0.0)
        price = float(trade.get("price") or 0.0)
        fee = float(trade.get("fee") or 0.0)
        total_fee += fee
        pos = book.setdefault(code, {"name": str(trade.get("name") or ""), "shares": 0.0, "cost": 0.0})
        if side == "buy" and shares > 0:
            pos["shares"] += shares
            pos["cost"] += price * shares + fee
            if trade.get("name"):
                pos["name"] = str(trade["name"])
        elif side == "sell" and shares > 0:
            if pos["shares"] <= 0:
                continue
            sell_shares = min(shares, pos["shares"])
            basis = pos["cost"] * (sell_shares / pos["shares"])
            pnl = price * sell_shares - fee - basis
            closed.append(
                {
                    "date": str(trade.get("date") or ""),
                    "code": code,
                    "name": pos["name"] or str(trade.get("name") or ""),
                    "shares": sell_shares,
                    "sell_price": price,
                    "pnl": round(pnl, 2),
                    "pnl_pct": round(pnl / basis * 100.0, 2) if basis > 0 else None,
                }
            )
            pos["cost"] -= basis
            pos["shares"] -= sell_shares
            if pos["shares"] <= 1e-9:
                pos["shares"] = 0.0
                pos["cost"] = 0.0

    wins = [c for c in closed if c["pnl"] > 0]
    losses = [c for c in closed if c["pnl"] <= 0]
    avg_win = round(sum(c["pnl"] for c in wins) / len(wins), 2) if wins else None
    avg_loss = round(sum(c["pnl"] for c in losses) / len(losses), 2) if losses else None
    pl_ratio = (
        round(avg_win / abs(avg_loss), 2) if (avg_win is not None and avg_loss is not None and avg_loss != 0) else None
    )
    return {
        "closed": closed,
        "n_closed": len(closed),
        "n_win": len(wins),
        "n_loss": len(losses),
        "win_rate_pct": round(len(wins) / len(closed) * 100.0, 2) if closed else None,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "profit_loss_ratio": pl_ratio,
        "realized_pnl": round(sum(c["pnl"] for c in closed), 2),
        "total_fee": round(total_fee, 2),
    }


def _compute_max_drawdown(nav_rows: list[dict[str, Any]]) -> tuple[float, str, str]:
    peak_val: float | None = None
    peak_day = ""
    worst = 0.0
    peak_at_worst = ""
    trough_day = ""
    for row in sorted(nav_rows, key=lambda r: str(r.get("date") or "")):
        nav = row.get("nav")
        if not isinstance(nav, (int, float)) or nav <= 0:
            continue
        nav_f = float(nav)
        day = str(row.get("date") or "")
        if peak_val is None or nav_f > peak_val:
            peak_val = nav_f
            peak_day = day
        dd = nav_f / peak_val - 1.0
        if dd < worst:
            worst = dd
            peak_at_worst = peak_day
            trough_day = day
    return worst, peak_at_worst, trough_day


def count_trading_days(start: date, end: date) -> int:
    """统计 [start, end] 区间内 A 股交易日数（统一复用 data.config.is_trading_day）。"""
    if end < start:
        return 0
    from data.config import is_trading_day

    days = 0
    cur = start
    while cur <= end:
        if is_trading_day(cur):
            days += 1
        cur += timedelta(days=1)
    return days


def build_plan_performance_report(
    state: dict[str, Any],
    *,
    target_return: float | None = None,
    as_of: date | None = None,
) -> dict[str, Any]:
    """根据账户状态 JSON 生成只读绩效报告。"""
    nav_rows = list(state.get("nav_history") or [])
    trades = list(state.get("trades") or [])
    positions = list(state.get("positions") or [])
    initial = float(state.get("initial_capital") or 0.0)
    tgt_ret = float(target_return if target_return is not None else (state.get("target_return") or 0.15))

    latest = max(nav_rows, key=lambda r: str(r.get("date") or "")) if nav_rows else {}
    nav_date = str(latest.get("date") or "")
    last_trade_date = max((str(t.get("date") or "") for t in trades), default="")
    nav_stale = bool(last_trade_date and last_trade_date > nav_date)

    nav_now = float(latest.get("nav") or initial)
    cum_ret = (nav_now / initial - 1.0) if initial > 0 else 0.0
    max_dd, dd_peak, dd_trough = _compute_max_drawdown(nav_rows)
    peak_nav = max((float(r.get("nav") or 0.0) for r in nav_rows), default=nav_now)
    current_dd = (nav_now / peak_nav - 1.0) if peak_nav > 0 else 0.0

    trade_stats = _compute_trade_stats(trades)
    if as_of is None:
        try:
            from dev.clock import market_now

            as_of = market_now().date()
        except ImportError:
            as_of = date.today()

    end_raw = str(state.get("end_date") or "").strip()
    remain_days: int | None = None
    if end_raw:
        try:
            end_dt = date.fromisoformat(end_raw[:10])
            remain_days = count_trading_days(as_of, end_dt)
        except ValueError:
            remain_days = None

    target_nav = initial * (1.0 + tgt_ret)
    need_ret = (target_nav / nav_now - 1.0) if nav_now > 0 else 0.0
    need_daily = (
        ((1.0 + need_ret) ** (1.0 / remain_days) - 1.0)
        if (remain_days is not None and remain_days > 0 and need_ret > -1.0)
        else None
    )

    cash_raw = latest.get("cash") if latest.get("cash") is not None else state.get("cash")
    return {
        "as_of": as_of.isoformat(),
        "nav_date": nav_date,
        "nav_stale": nav_stale,
        "period": f"{state.get('start_date', '')} ~ {end_raw}",
        "initial_capital": round(initial, 2),
        "nav": round(nav_now, 2),
        "cash": round(float(cash_raw or 0.0), 2),
        "market_value": round(float(latest.get("market_value") or 0.0), 2),
        "cum_return_pct": round(cum_ret * 100.0, 4),
        "target_return_pct": round(tgt_ret * 100.0, 2),
        "target_nav": round(target_nav, 2),
        "max_drawdown_pct": round(max_dd * 100.0, 2),
        "max_dd_peak_date": dd_peak,
        "max_dd_trough_date": dd_trough,
        "current_drawdown_pct": round(current_dd * 100.0, 2),
        "trades": {
            "n_total": len(trades),
            "n_buy": sum(1 for t in trades if t.get("side") == "buy"),
            "n_sell": sum(1 for t in trades if t.get("side") == "sell"),
            **trade_stats,
        },
        "n_positions": len(positions),
        "positions": [
            {
                "code": p.get("code"),
                "name": p.get("name"),
                "shares": p.get("shares"),
                "cost": p.get("cost"),
                "stop": p.get("stop"),
                "target": p.get("target"),
            }
            for p in positions
        ],
        "remaining_trading_days": remain_days,
        "required_return_to_target_pct": round(need_ret * 100.0, 2),
        "required_daily_return_pct": round(need_daily * 100.0, 4) if need_daily is not None else None,
        "disclaimer": DISCLAIMER,
    }


def render_plan_performance_report(report: dict[str, Any]) -> str:
    """将绩效报告渲染为紧凑文本。"""

    def _pct(val: Any) -> str:
        return f"{val:+.2f}%" if isinstance(val, (int, float)) else "-"

    def _amt(val: Any) -> str:
        return f"{val:+,.2f}" if isinstance(val, (int, float)) else "-"

    t = report["trades"]
    lines = [
        f"📊 账户绩效报告 ({report['as_of']})",
        f"   计划期间：{report['period']} ｜ 初始资金 {report['initial_capital']:,.2f} 元",
        f"   最新净值：{report['nav']:,.2f} 元（快照日 {report['nav_date'] or '-'}；现金 {report['cash']:,.2f} / 持仓 {report['market_value']:,.2f}）",
    ]
    if report.get("nav_stale"):
        lines.append("   ⚠️ 净值快照早于最后一笔成交，请先刷新净值")
    lines.extend(
        [
            f"   累计收益：{report['cum_return_pct']:+.2f}%（目标 +{report['target_return_pct']:.1f}% → {report['target_nav']:,.2f} 元）",
            f"   最大回撤：{report['max_drawdown_pct']:.2f}%（{report['max_dd_peak_date']} → {report['max_dd_trough_date']}）｜当前回撤：{report['current_drawdown_pct']:.2f}%",
            f"   交易统计：共 {t['n_total']} 笔（买 {t['n_buy']} / 卖 {t['n_sell']}），费用 {t['total_fee']:.2f} 元",
            f"   已平仓：{t['n_closed']} 笔 ｜ 胜率 {_pct(t['win_rate_pct'])} ｜ 盈亏比 {t['profit_loss_ratio'] if t['profit_loss_ratio'] is not None else '-'} ｜ 已实现 {_amt(t['realized_pnl'])} 元",
        ]
    )
    if report.get("remaining_trading_days") is not None:
        daily = (
            f"（折算日均 {report['required_daily_return_pct']:+.3f}%）"
            if report.get("required_daily_return_pct") is not None
            else ""
        )
        lines.append(
            f"   周期进度：剩余 {report['remaining_trading_days']} 个交易日，距目标还需 {report['required_return_to_target_pct']:+.2f}%{daily}"
        )
    lines.append(report.get("disclaimer", DISCLAIMER))
    return "\n".join(lines)


def audit_plan_workspace(
    plan_dir: Path,
    *,
    state_file: Path | None = None,
    nav_csv: Path | None = None,
    dashboard_file: Path | None = None,
) -> dict[str, Any]:
    """对任意交易计划目录执行 6 维只读一致性审计。"""
    plan_root = Path(plan_dir).resolve()
    state_path = Path(state_file).resolve() if state_file else plan_root / "state.json"
    nav_csv_path = Path(nav_csv).resolve() if nav_csv else plan_root / "nav.csv"
    dash_path = Path(dashboard_file).resolve() if dashboard_file else plan_root / "DASHBOARD.md"

    issues: list[str] = []
    checks: list[str] = []

    if not state_path.exists():
        return {"ok": False, "issues": [f"state.json 不存在: {state_path}"], "checks": [], "disclaimer": DISCLAIMER}

    state = json.loads(state_path.read_text(encoding="utf-8"))

    # 1. 现金与成交流水对账
    cash = float(state.get("cash") or 0.0)
    cash_flow = float(state.get("initial_capital") or 0.0)
    for t in state.get("trades") or []:
        amt = float(t.get("amount") or 0.0)
        fee = float(t.get("fee") or 0.0)
        if t.get("side") == "buy":
            cash_flow -= amt + fee
        elif t.get("side") == "sell":
            cash_flow += amt - fee
    if abs(cash - cash_flow) > 0.01:
        issues.append(f"现金对账失败: state={cash:.2f} 流水推算={cash_flow:.2f}")
    else:
        checks.append(f"现金对账 OK（{cash:,.2f}）")

    # 2. 最新净值快照自洽
    nav_rows = list(state.get("nav_history") or [])
    latest: dict[str, Any] = {}
    if nav_rows:
        latest = max(nav_rows, key=lambda r: str(r.get("date") or ""))
        nav = float(latest.get("nav") or 0.0)
        mv = float(latest.get("market_value") or 0.0)
        cash_in = float(latest.get("cash") or 0.0)
        if abs(cash_in + mv - nav) > 0.01:
            issues.append(f"nav 快照不自洽: {cash_in:.2f}+{mv:.2f} != {nav:.2f}")
        else:
            checks.append(f"nav 快照自洽 OK（{nav:,.2f}，{latest.get('date')}）")
    else:
        issues.append("nav_history 为空")

    # 3. nav.csv 与 state 最新快照一致
    if nav_csv_path.exists() and nav_rows:
        with nav_csv_path.open(encoding="utf-8") as fh:
            csv_rows = list(csv.DictReader(fh))
        if csv_rows:
            last = csv_rows[-1]
            if last.get("date") != latest.get("date"):
                issues.append(f"nav.csv 最新日期 {last.get('date')} != state {latest.get('date')}")
            elif abs(float(last.get("nav") or 0.0) - float(latest.get("nav") or 0.0)) > 0.01:
                issues.append("nav.csv 与 state nav 不一致")
            else:
                checks.append("nav.csv 与 state 一致 OK")
        else:
            issues.append("nav.csv 为空")
    else:
        issues.append("nav.csv 缺失或 nav_history 为空")

    # 4. 持仓止损与目标齐全
    positions = list(state.get("positions") or [])
    missing_risk = [str(p.get("code")) for p in positions if p.get("stop") is None or p.get("target") is None]
    for code in missing_risk:
        issues.append(f"持仓 {code} 缺少止损/目标")
    if positions and not missing_risk:
        checks.append(f"持仓 {len(positions)} 只，止损/目标齐全")

    # 5. 看板净值数字一致（存在时校验）
    if dash_path.exists() and nav_rows:
        dash_text = dash_path.read_text(encoding="utf-8")
        nav_str = f"{float(latest.get('nav') or 0.0):,.2f}"
        if nav_str not in dash_text:
            issues.append(f"DASHBOARD 最新净值 {nav_str} 未出现（可能未更新）")
        else:
            checks.append("DASHBOARD 净值一致 OK")

    # 6. 目录内 Markdown 相对链接可达性
    md_files = sorted(plan_root.rglob("*.md")) if plan_root.exists() else []
    bad_links: list[str] = []
    for md in md_files:
        text = md.read_text(encoding="utf-8")
        for match in re.finditer(r"\]\(([^)#]+\.md)\)", text):
            link = match.group(1)
            if link.startswith(("http://", "https://")):
                continue
            target = (md.parent / link).resolve()
            if not target.exists():
                bad_links.append(f"{md.relative_to(plan_root)} -> {link}")
    if bad_links:
        issues.extend(f"断链: {item}" for item in bad_links)
    elif md_files:
        checks.append(f"内部链接 OK（{len(md_files)} 个文档）")

    return {"ok": not issues, "issues": issues, "checks": checks, "disclaimer": DISCLAIMER}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def migrate_plan_directory(
    source_dir: Path,
    target_dir: Path,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    """安全复制个人交易计划目录到私有路径（如 .local-research/plan），不删除源目录。

    用于将个人实盘/模拟盘记录从开源仓库平滑解耦：
    - 默认 ``dry_run=True``，仅列举文件清单与总字节数；
    - 实际执行时逐文件复制并做 SHA256 校验，拒绝源/目标重叠或覆盖已有非空目录。
    """
    src = Path(source_dir).resolve()
    dst = Path(target_dir).resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"源目录不存在: {src}")
    if src == dst or dst.is_relative_to(src) or src.is_relative_to(dst):
        raise ValueError("源目录与目标目录不能相同或互相包含")

    files = sorted(p for p in src.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
    manifest: list[dict[str, Any]] = []
    total_bytes = 0
    for f in files:
        rel = f.relative_to(src)
        size = f.stat().st_size
        total_bytes += size
        manifest.append({"path": rel.as_posix(), "bytes": size})

    if dry_run:
        return {
            "dry_run": True,
            "source": str(src),
            "target": str(dst),
            "file_count": len(manifest),
            "total_bytes": total_bytes,
            "files": manifest,
            "verified": False,
            "next_steps": [
                "确认清单后去掉 --dry-run 执行安全复制（源目录不会被删除）",
                "更新 DSH 定时值守任务与本地脚本路径指向新目录",
                "确认新目录运行正常后，再按需在 Git 中移除原追踪目录",
            ],
        }

    if dst.exists() and any(dst.iterdir()):
        raise FileExistsError(f"目标目录已存在且非空，拒绝覆盖: {dst}")

    dst.mkdir(parents=True, exist_ok=True)
    mismatched: list[str] = []
    for f in files:
        rel = f.relative_to(src)
        out_path = dst / rel
        out_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, out_path)
        if _sha256_file(f) != _sha256_file(out_path):
            mismatched.append(rel.as_posix())

    return {
        "dry_run": False,
        "source": str(src),
        "target": str(dst),
        "file_count": len(manifest),
        "total_bytes": total_bytes,
        "verified": len(mismatched) == 0,
        "mismatched": mismatched,
    }
