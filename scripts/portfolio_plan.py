#!/usr/bin/env python3
"""日常交易计划只读绩效报告、一致性审计与个人台账解耦 CLI（A3）。

用法:
  python3 scripts/portfolio_plan.py report --state .local-research/plan/state.json [-j]
  python3 scripts/portfolio_plan.py audit --plan-dir .local-research/plan [-j]
  python3 scripts/portfolio_plan.py migrate --source plan --target .local-research/plan --dry-run [-j]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common.cli_base import emit_error
from portfolio.plan_tools import (
    audit_plan_workspace,
    build_plan_performance_report,
    migrate_plan_directory,
    render_plan_performance_report,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="交易计划绩效报告、一致性审计与目录解耦工具")
    sub = parser.add_subparsers(dest="command", required=True)

    rep = sub.add_parser("report", help="基于 state.json 输出只读账户绩效报告")
    rep.add_argument("--state", required=True, help="state.json 路径")
    rep.add_argument("--target-return", type=float, default=None, help="目标收益率小数（默认 0.15）")
    rep.add_argument("-j", "--json", dest="json_output", action="store_true", help="JSON 输出")

    aud = sub.add_parser("audit", help="对交易计划目录执行 6 维只读一致性审计")
    aud.add_argument("--plan-dir", required=True, help="交易计划目录路径")
    aud.add_argument("-j", "--json", dest="json_output", action="store_true", help="JSON 输出")

    mig = sub.add_parser("migrate", help="将个人交易计划安全复制到私有目录（不删除源目录）")
    mig.add_argument("--source", required=True, help="源目录路径（如 plan）")
    mig.add_argument("--target", required=True, help="目标目录路径（如 .local-research/plan）")
    mig.add_argument("--dry-run", action="store_true", help="仅预览复制清单，不写文件")
    mig.add_argument("-j", "--json", dest="json_output", action="store_true", help="JSON 输出")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    json_out = bool(getattr(args, "json_output", False))

    if args.command == "report":
        state_path = Path(args.state)
        if not state_path.exists():
            emit_error(f"状态文件不存在: {state_path}", json_out, code="not_found")
        state = json.loads(state_path.read_text(encoding="utf-8"))
        report = build_plan_performance_report(state, target_return=args.target_return)
        if json_out:
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            print(render_plan_performance_report(report))
        return 0

    if args.command == "audit":
        result = audit_plan_workspace(Path(args.plan_dir))
        if json_out:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            print("🔍 交易计划一致性审计")
            for c in result["checks"]:
                print(f"  ✅ {c}")
            for i in result["issues"]:
                print(f"  ❌ {i}")
            summary = "全部通过" if result["ok"] else f"{len(result['issues'])} 项异常"
            print(f"\n结论：{summary}")
        return 0 if result["ok"] else 1

    if args.command == "migrate":
        try:
            result = migrate_plan_directory(Path(args.source), Path(args.target), dry_run=bool(args.dry_run))
        except (FileNotFoundError, FileExistsError, ValueError) as exc:
            emit_error(str(exc), json_out, code="invalid_argument")
        if json_out:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            mode = "预览（dry-run）" if result["dry_run"] else "已复制并校验"
            print(
                f"📦 迁移{mode}: {result['source']} -> {result['target']}（{result['file_count']} 个文件，{result['total_bytes']} 字节）"
            )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
