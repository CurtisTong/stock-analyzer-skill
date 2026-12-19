#!/usr/bin/env python3
"""
多步研究可重放运行记录（init / run / finish / show / list / verify / replay）。

用法:
  python3 scripts/run_record.py init --skill research --topic "宁德时代估值" --code sz300750 -j
  python3 scripts/run_record.py run --run-id <id> --name finance -- python3 scripts/finance.py sz300750 --periods 8 -j
  python3 scripts/run_record.py finish --run-id <id> -j
  python3 scripts/run_record.py verify --run-id <id> -j
  python3 scripts/run_record.py replay --run-id <id> -j            # 仅输出命令计划
  python3 scripts/run_record.py replay --run-id <id> --execute -j  # 新 run 重跑并比对
  python3 scripts/run_record.py list -j
  python3 scripts/run_record.py show --run-id <id> -j

记录目录默认 .local-research/runs/（可用 STOCK_RESEARCH_RUNS_DIR 覆盖）。
run 子命令原样透传子脚本的 stdout/stderr 与退出码，只允许执行 scripts/ 下的 Python 脚本。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.exceptions import BusinessError


def _dump(payload) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


def _cmd_init(args) -> int:
    from business.research_run import create_run, get_runs_dir

    manifest = create_run(
        skill=args.skill,
        topic=args.topic,
        codes=args.code or [],
        note=args.note or "",
    )
    if args.json_output:
        _dump({"run_id": manifest["run_id"], "run_dir": str(get_runs_dir() / manifest["run_id"]), "manifest": manifest})
    else:
        print(f"run_id: {manifest['run_id']}")
        print(f"run_dir: {get_runs_dir() / manifest['run_id']}")
        print(f"topic: {manifest['topic'] or '-'} | skill: {manifest['skill']}")
    return 0


def _cmd_run(args) -> int:
    from business.research_run import execute_step

    result = execute_step(
        args.run_id,
        args.command,
        name=args.name,
        timeout=args.timeout,
    )
    # 透传子脚本原始输出（字节级），避免破坏下游 JSON 消费 / 中文日志
    if result["stdout_bytes"]:
        sys.stdout.buffer.write(result["stdout_bytes"])
        sys.stdout.buffer.flush()
    if result["stderr_bytes"]:
        sys.stderr.buffer.write(result["stderr_bytes"])
        sys.stderr.buffer.flush()
    return int(result["step"]["exit_code"])


def _cmd_finish(args) -> int:
    from business.research_run import finish_run

    manifest = finish_run(args.run_id, args.status)
    if args.json_output:
        _dump(manifest)
    else:
        print(
            f"run_id: {manifest['run_id']} | status: {manifest['status']} | "
            f"steps: {len(manifest.get('steps') or [])} | finished_at: {manifest['finished_at']}"
        )
    return 0


def _cmd_show(args) -> int:
    from business.research_run import load_manifest

    manifest = load_manifest(args.run_id)
    if args.json_output:
        _dump(manifest)
        return 0
    print(f"run_id: {manifest.get('run_id')}")
    print(
        f"skill: {manifest.get('skill')} | status: {manifest.get('status')} | created_at: {manifest.get('created_at')}"
    )
    print(f"topic: {manifest.get('topic') or '-'} | codes: {', '.join(manifest.get('codes') or []) or '-'}")
    if manifest.get("replayed_from"):
        print(f"replayed_from: {manifest.get('replayed_from')}")
    steps = manifest.get("steps")
    if not isinstance(steps, list):
        print("steps: 字段损坏（不是数组）")
        return 0
    for step in steps:
        if not isinstance(step, dict):
            print("  [损坏] 步骤不是对象")
            continue
        summary = step.get("output_summary") or {}
        extra = ""
        if isinstance(summary, dict) and summary:
            dq = summary.get("data_quality")
            if isinstance(dq, dict):
                extra = f" | data_quality={dq.get('status')}/{dq.get('conclusions_allowed')}"
            elif "validation_ok" in summary:
                extra = f" | validation_ok={summary.get('validation_ok')}"
            elif summary.get("error_code"):
                extra = f" | error_code={summary.get('error_code')}"
        print(
            f"  [{step.get('index')}] {step.get('name')} | exit={step.get('exit_code')} | "
            f"{step.get('duration_ms')}ms{extra}"
        )
        argv = step.get("argv")
        print(f"      {' '.join(argv) if isinstance(argv, list) else '(argv 损坏)'}")
    return 0


def _cmd_list(args) -> int:
    from business.research_run import list_runs

    rows = list_runs(limit=args.limit)
    if args.json_output:
        _dump(rows)
        return 0
    if not rows:
        print("（无运行记录）")
        return 0
    for row in rows:
        if row.get("error"):
            print(f"{row.get('run_id')} | ERROR: {row['error']}")
            continue
        print(
            f"{row.get('run_id')} | {row.get('skill')} | {row.get('status')} | "
            f"steps={row.get('step_count')} | {row.get('created_at')} | {row.get('topic') or '-'}"
        )
    return 0


def _cmd_verify(args) -> int:
    from business.research_run import verify_run

    result = verify_run(args.run_id)
    if args.json_output:
        _dump(result)
    else:
        print(f"run_id: {result.get('run_id')} | 校验: {'✅ 通过' if result.get('ok') else '❌ 未通过'}")
        for check in result.get("checks") or []:
            mark = "✅" if check.get("ok") else "❌"
            print(f"  {mark} {check.get('name')}: {check.get('detail')}")
        for warning in result.get("warnings") or []:
            print(f"  ⚠ {warning}")
    return 0 if result.get("ok") else 1


def _cmd_replay(args) -> int:
    from business.research_run import replay_run

    result = replay_run(args.run_id, execute=args.execute, timeout=args.timeout)
    if args.json_output:
        _dump(result)
    elif not args.execute:
        print(f"run_id: {result.get('run_id')} | 回放计划（未执行）")
        for step in result.get("steps") or []:
            print(f"  [{step.get('index')}] {' '.join(step.get('argv') or [])}")
    else:
        print(
            f"回放完成: {result.get('new_run_id')}（来源 {result.get('replayed_from')}）| "
            f"steps={result.get('step_count')} | all_exit_zero={result.get('all_exit_zero')} | "
            f"matches_original={result.get('matches_original')}"
        )
        for step in result.get("steps") or []:
            print(
                f"  [{step.get('index')}] {step.get('name')} exit={step.get('exit_code')} "
                f"matches_original={step.get('matches_original')}"
            )
    if args.execute and not result.get("matches_original"):
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="多步研究可重放运行记录（manifest / 校验 / 回放）")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="创建新的研究运行记录")
    init.add_argument("--skill", default="research", help="技能名称（默认 research）")
    init.add_argument("--topic", default="", help="研究主题")
    init.add_argument("--code", action="append", default=[], help="研究标的代码（可重复）")
    init.add_argument("--note", default="", help="备注")
    init.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 输出")
    init.set_defaults(func=_cmd_init)

    run = sub.add_parser("run", help="执行并记录一个脚本步骤（透传 stdout/stderr/退出码）")
    run.add_argument("--run-id", required=True)
    run.add_argument("--name", default=None, help="步骤名称（默认取脚本名）")
    run.add_argument("--timeout", type=float, default=300.0, help="超时秒数（默认 300）")
    run.add_argument("command", nargs=argparse.REMAINDER, help="-- python3 scripts/<脚本>.py ...")
    run.set_defaults(func=_cmd_run)

    finish = sub.add_parser("finish", help="结束运行记录")
    finish.add_argument("--run-id", required=True)
    finish.add_argument("--status", choices=["completed", "aborted"], default="completed")
    finish.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 输出")
    finish.set_defaults(func=_cmd_finish)

    show = sub.add_parser("show", help="查看运行记录")
    show.add_argument("--run-id", required=True)
    show.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 输出")
    show.set_defaults(func=_cmd_show)

    listing = sub.add_parser("list", help="列出运行记录")
    listing.add_argument("--limit", type=int, default=20)
    listing.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 输出")
    listing.set_defaults(func=_cmd_list)

    verify = sub.add_parser("verify", help="校验运行记录与输出快照完整性")
    verify.add_argument("--run-id", required=True)
    verify.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 输出")
    verify.set_defaults(func=_cmd_verify)

    replay = sub.add_parser("replay", help="查看或执行回放（生成新运行记录）")
    replay.add_argument("--run-id", required=True)
    replay.add_argument("--execute", action="store_true", help="实际重跑（默认只输出命令计划）")
    replay.add_argument("--timeout", type=float, default=300.0, help="单步超时秒数（默认 300）")
    replay.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 输出")
    replay.set_defaults(func=_cmd_replay)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as exc:
        print(f"[error] {exc.message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
