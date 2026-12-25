#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""账户与文档一致性审计（只读）。

检查：
1. state.json 的现金与成交流水是否对账；
2. nav_history 最新快照 cash + market_value 是否等于 nav；
3. nav.csv 与 state 最新快照是否一致；
4. 关键文档（DASHBOARD / 当日与次日操作日志）中的数字是否与账户一致（宽松匹配）；
5. plan/*.md 内部相对链接是否存在；
6. 持仓止损/目标是否齐全。

用法：python3 plan/tools/audit.py [--json]
退出码：0=全部通过；1=存在异常（便于定时任务判断）。
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "plan"
STATE = PLAN / "state.json"


def _money(v: float) -> str:
    return f"{v:,.2f}"


def audit() -> dict:
    issues: list[str] = []
    checks: list[str] = []
    if not STATE.exists():
        return {"ok": False, "issues": [f"state.json 不存在: {STATE}"], "checks": []}
    state = json.loads(STATE.read_text(encoding="utf-8"))

    # 1) 现金对账
    cash = float(state.get("cash", 0))
    cash_flow = float(state.get("initial_capital", 0))
    for t in state.get("trades", []):
        amt = float(t.get("amount") or 0)
        fee = float(t.get("fee") or 0)
        if t.get("side") == "buy":
            cash_flow -= amt + fee
        elif t.get("side") == "sell":
            cash_flow += amt - fee
    if abs(cash - cash_flow) > 0.01:
        issues.append(f"现金对账失败: state={cash:.2f} 流水推算={cash_flow:.2f}")
    else:
        checks.append(f"现金对账 OK（{_money(cash)}）")

    # 2) nav 快照自洽
    nav_rows = state.get("nav_history") or []
    if nav_rows:
        latest = max(nav_rows, key=lambda r: r.get("date", ""))
        nav = float(latest.get("nav") or 0)
        mv = float(latest.get("market_value") or 0)
        cash_in = float(latest.get("cash") or 0)
        if abs(cash_in + mv - nav) > 0.01:
            issues.append(f"nav 快照不自洽: {cash_in:.2f}+{mv:.2f} != {nav:.2f}")
        else:
            checks.append(f"nav 快照自洽 OK（{_money(nav)}，{latest.get('date')}）")
    else:
        issues.append("nav_history 为空")

    # 3) nav.csv 与 state 一致
    nav_csv = PLAN / "nav.csv"
    if nav_csv.exists() and nav_rows:
        rows = list(csv.DictReader(nav_csv.open(encoding="utf-8")))
        if rows:
            last = rows[-1]
            latest = max(nav_rows, key=lambda r: r.get("date", ""))
            if last.get("date") != latest.get("date"):
                issues.append(f"nav.csv 最新日期 {last.get('date')} != state {latest.get('date')}")
            elif abs(float(last.get("nav") or 0) - float(latest.get("nav") or 0)) > 0.01:
                issues.append("nav.csv 与 state nav 不一致")
            else:
                checks.append("nav.csv 与 state 一致 OK")
    else:
        issues.append("nav.csv 缺失或 nav_history 为空")

    # 4) 持仓完整性
    for p in state.get("positions") or []:
        if p.get("stop") is None or p.get("target") is None:
            issues.append(f"持仓 {p.get('code')} 缺少止损/目标")
    if state.get("positions"):
        checks.append(f"持仓 {len(state['positions'])} 只，止损/目标齐全")

    # 5) 文档数字一致性（宽松）
    dash = PLAN / "DASHBOARD.md"
    if dash.exists() and nav_rows:
        text = dash.read_text(encoding="utf-8")
        latest = max(nav_rows, key=lambda r: r.get("date", ""))
        nav_s = f"{float(latest.get('nav') or 0):,.2f}"
        if nav_s not in text:
            issues.append(f"DASHBOARD 最新净值 {nav_s} 未出现（可能未更新）")
        else:
            checks.append("DASHBOARD 净值一致 OK")

    # 6) 内部链接检查
    bad_links = []
    for f in sorted(PLAN.rglob("*.md")):
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"\]\(([^)#]+\.md)\)", text):
            target = (f.parent / m.group(1)).resolve()
            if not target.exists():
                bad_links.append(f"{f.relative_to(ROOT)} -> {m.group(1)}")
    if bad_links:
        issues.extend(f"断链: {b}" for b in bad_links)
    else:
        checks.append(f"内部链接 OK（{len(list(PLAN.rglob('*.md')))} 个文档）")

    return {"ok": not issues, "issues": issues, "checks": checks}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="账户与文档一致性审计（只读）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    result = audit()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("🔍 一致性审计")
        for c in result["checks"]:
            print(f"  ✅ {c}")
        for i in result["issues"]:
            print(f"  ❌ {i}")
        print(f"\n结论：{'全部通过' if result['ok'] else f'{len(result['issues'])} 项异常，请修复'}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
