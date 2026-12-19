#!/usr/bin/env python3
"""定时槽位业务脚本包装器：执行 scripts/ 下脚本并把 stdout/stderr 落盘。

用法：scheduled_job.py --name screener -- scripts/screener.py --strategy balanced --top 10 -j
- stdout 写入 scripts/data/scheduled/<name>.json（若为合法 JSON）或 .out；
- stderr 写入 scripts/data/scheduled/<name>.log；
- 退出码原样透传，供 scheduled_task 判定成功/失败/数据未就绪。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SCRIPTS_DIR.parent
DEFAULT_OUTPUT_DIR = _SCRIPTS_DIR / "data" / "scheduled"


def run_job(name: str, target: str, args: list[str], output_dir: Path = DEFAULT_OUTPUT_DIR) -> int:
    script = (_REPO_ROOT / target).resolve() if not Path(target).is_absolute() else Path(target).resolve()
    scripts_root = (_REPO_ROOT / "scripts").resolve()
    try:
        script.relative_to(scripts_root)
    except ValueError as exc:
        raise ValueError(f"目标脚本必须位于 scripts/ 内: {target}") from exc
    if script.suffix != ".py" or not script.is_file():
        raise ValueError(f"找不到可执行脚本: {target}")
    env = os.environ.copy()
    env.setdefault("TARGET_DATE", datetime.now().date().isoformat())
    proc = subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(_REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    stdout = proc.stdout or ""
    parsed_json = False
    try:
        json.loads(stdout)
        parsed_json = True
    except (json.JSONDecodeError, TypeError):
        parsed_json = False
    out_path = output_dir / (f"{name}.json" if parsed_json else f"{name}.out")
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    tmp.write_text(stdout, encoding="utf-8")
    tmp.replace(out_path)
    (output_dir / f"{name}.log").write_text(proc.stderr or "", encoding="utf-8")
    print(f"scheduled_job ok={proc.returncode == 0} name={name} exit={proc.returncode} output={out_path}", flush=True)
    return proc.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="定时槽位业务脚本包装器")
    parser.add_argument("--name", required=True)
    parser.add_argument("target")
    parser.add_argument("args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        return run_job(args.name, args.target, args.args)
    except (OSError, ValueError) as exc:
        print(f"scheduled_job 失败: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
