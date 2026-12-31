#!/usr/bin/env python3
"""定时槽位业务脚本包装器：执行 scripts/ 下脚本并把 stdout/stderr 落盘。

用法：scheduled_job.py --name screener -- scripts/screener.py --strategy balanced --top 10 -j
- stdout 写入 scripts/data/scheduled/<name>.json（若为合法 JSON）或 .out；
- 合法 JSON 且退出码 0 时，按交易日另存一份 scripts/data/scheduled/history/<name>/<date>.json
  （同日重跑覆盖，保留逐日快照供回溯，不改变主输出的覆盖语义）；
- stderr 写入 scripts/data/scheduled/<name>.log；
- 退出码原样透传，供 scheduled_task 判定成功/失败/数据未就绪。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SCRIPTS_DIR.parent
DEFAULT_OUTPUT_DIR = _SCRIPTS_DIR / "data" / "scheduled"
logger = logging.getLogger(__name__)


def run_job(name: str, target: str, args: list[str], output_dir: Path = DEFAULT_OUTPUT_DIR) -> int:
    script = (_REPO_ROOT / target).resolve() if not Path(target).is_absolute() else Path(target).resolve()
    scripts_root = (_REPO_ROOT / "scripts").resolve()
    try:
        script.relative_to(scripts_root)
    except ValueError as exc:
        raise ValueError(f"目标脚本必须位于 scripts/ 内: {target}") from exc
    if script.suffix != ".py" or not script.is_file():
        raise ValueError(f"找不到可执行脚本: {target}")
    import tempfile

    env = os.environ.copy()
    env.setdefault("TARGET_DATE", datetime.now().date().isoformat())
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / f"{name}.log"
    # stderr 实时落盘到 {name}.log，避免任务超时被 SIGKILL 强杀时丢失全部诊断日志
    with log_path.open("w", encoding="utf-8") as log_fh:
        proc = subprocess.run(
            [sys.executable, str(script), *args],
            cwd=str(_REPO_ROOT),
            env=env,
            stdout=subprocess.PIPE,
            stderr=log_fh,
            text=True,
            check=False,
        )
    stdout = proc.stdout or ""
    parsed_json = False
    try:
        json.loads(stdout)
        parsed_json = True
    except (json.JSONDecodeError, TypeError):
        parsed_json = False
    out_path = output_dir / (f"{name}.json" if parsed_json else f"{name}.out")

    def _atomic_write_text(dest: Path, text: str) -> None:
        fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fd = -1
                fh.write(text)
            tmp_path.replace(dest)
        except Exception as exc:
            logger.warning("scheduled_job 原子写入失败 (%s): %s", dest, exc)
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            tmp_path.unlink(missing_ok=True)
            raise

    _atomic_write_text(out_path, stdout)
    if parsed_json and proc.returncode == 0:
        history_dir = output_dir / "history" / name
        history_dir.mkdir(parents=True, exist_ok=True)
        date_tag = str(env.get("TARGET_DATE") or datetime.now().date().isoformat())
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_tag):
            date_tag = datetime.now().date().isoformat()
        history_path = history_dir / f"{date_tag}.json"
        _atomic_write_text(history_path, stdout)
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
