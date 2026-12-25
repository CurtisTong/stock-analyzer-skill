#!/usr/bin/env python3
"""RSI 证据定时刷新（自动抓取快照 → 重跑 rsi_iteration → 可选自动应用配置）。

用法：
  # 预览计划（不联网、不写文件）
  python3 scripts/dev/rsi_refresh.py --dry-run

  # 本地刷新（需工作区干净；抓取 core/extended/expanded 快照，再用 core+extended 更新记录）
  python3 scripts/dev/rsi_refresh.py --auto-apply-config

  # CI/定时任务：提交并推送刷新结果（自动两段 commit，保证 record.git.dirty=false）
  python3 scripts/dev/rsi_refresh.py --commit --push --auto-apply-config

  # 本地定时槽位：先同步远端（避免与 GitHub Actions 刷新冲突）再执行同一流程
  python3 scripts/dev/rsi_refresh.py --pull --commit --push --auto-apply-config

行为：
- 默认先要求 git 工作区干净（仅看 tracked 改动，未跟踪文件不阻塞；`--allow-dirty`
  可放宽，但 record 会标记 dirty）；
- 抓取指定池快照并写入 `tests/fixtures/rsi/baostock_<pool>.json.gz`，仅内容变化时落盘；
- 用 `--record-pools`（默认 core+extended）调用 `rsi_iteration.py --update-record`；
- 传 `--auto-apply-config`（默认开启）时，`rsi_iteration` 会按确定性 recommendation 修改
  `scripts/config/rsi.yaml` 并按新配置更新记录；非确定性建议（hold_for_oos/not_evaluated）
  不自动改；
- 刷新后执行 `rsi_iteration.py --check --bars-json ... --strict` 验证；
- `--commit` 先提交快照（使记录可在干净树生成），再提交配置/记录变更；`--push` 带 rebase 重试。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import logging
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
for _p in (str(SCRIPTS_DIR), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

POOL_CONFIG = PROJECT_ROOT / "scripts" / "config" / "rsi_pools.json"
SNAPSHOT_DIR = PROJECT_ROOT / "tests" / "fixtures" / "rsi"
RECORD_PATH = PROJECT_ROOT / "docs" / "design" / "rsi-decision.json"
RSI_YAML = PROJECT_ROOT / "scripts" / "config" / "rsi.yaml"
ITERATION_SCRIPT = SCRIPTS_DIR / "rsi_iteration.py"
DEFAULT_FETCH_POOLS = ("core", "extended", "expanded")
DEFAULT_RECORD_POOLS = ("core", "extended")
DEFAULT_START = "2023-08-14"
logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_PRECONDITION = 2


def snapshot_bytes(bars: dict[str, Any]) -> bytes:
    """确定性快照字节（键排序 + gzip mtime=0，同内容同字节）。"""
    raw = json.dumps(bars, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        gz.write(raw)
    return buf.getvalue()


def store_snapshot(path: Path, data: bytes) -> bool:
    """内容变化才写盘（原子替换）；返回是否发生变化。"""
    if path.is_file() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def snapshot_path(pool: str, *, snapshot_dir: Path = SNAPSHOT_DIR) -> Path:
    return snapshot_dir / f"baostock_{pool}.json.gz"


def resolve_pool_window(
    pool: str,
    config: dict[str, Any],
    *,
    start: str | None = None,
    end: str | None = None,
    today: str | None = None,
) -> tuple[str, str]:
    """解析抓取起止日：start 默认取池 window.start（否则 2023-08-14）；end 默认今天。"""
    entry = ((config.get("pools") or {}).get(pool)) or {}
    if not entry:
        raise ValueError(f"未知股票池：{pool}")
    win = entry.get("window") or {}
    start_date = start or str(win.get("start") or DEFAULT_START)
    if end:
        end_date = end
    elif today:
        end_date = today
    else:
        end_date = datetime.now().strftime("%Y-%m-%d")
    return start_date, end_date


def fetch_and_store(
    pool: str,
    *,
    out_path: Path | None = None,
    start: str,
    end: str,
    fetch_fn=None,
) -> dict[str, Any]:
    """抓取单池并写盘，返回摘要。"""
    if fetch_fn is None:
        from dev.fetch_rsi_baostock import fetch as fetch_fn  # 延迟导入，测试可注入

    bars = fetch_fn(pool, start, end, None)
    if not isinstance(bars, dict) or "sh000001" not in bars:
        raise RuntimeError(f"池 {pool} 抓取结果缺少上证指数 sh000001")
    data = snapshot_bytes(bars)
    path = out_path or snapshot_path(pool)
    changed = store_snapshot(path, data)
    return {
        "pool": pool,
        "path": str(path.relative_to(PROJECT_ROOT)) if path.is_relative_to(PROJECT_ROOT) else str(path),
        "start": start,
        "end": end,
        "n_symbols": len(bars),
        "changed": changed,
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _run(
    cmd: list[str],
    *,
    cwd: Path = PROJECT_ROOT,
    capture: bool = True,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        capture_output=capture,
        text=True,
        check=False,
    )


def git_is_clean(cwd: Path = PROJECT_ROOT) -> bool:
    """只把 tracked 文件的未提交改动视为 dirty。

    未跟踪文件（本地 plan/、临时报告等）不会进入 rsi_refresh 的两段提交，也不影响
    record 的 patch_sha256；若把它们算作 dirty，本地定时槽位会被长期阻塞。
    """
    res = _run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=cwd)
    return res.returncode == 0 and not res.stdout.strip()


def _git_commit(cwd: Path, paths: list[str], message: str) -> bool:
    _run(["git", "add", *paths], cwd=cwd)
    staged = _run(["git", "diff", "--cached", "--quiet"], cwd=cwd)
    if staged.returncode == 0:
        return False
    res = _run(["git", "commit", "-m", message], cwd=cwd)
    if res.returncode != 0:
        raise RuntimeError(f"git commit 失败：{res.stderr.strip() or res.stdout.strip()}")
    return True


def _iteration_command(
    record_pools: list[str],
    *,
    record_path: Path = RECORD_PATH,
    auto_apply: bool = True,
    require_clean: bool = False,
    out_md: Path | None = None,
    out_json: Path | None = None,
    check: bool = False,
) -> list[str]:
    cmd = [sys.executable, str(ITERATION_SCRIPT)]
    if check:
        cmd.append("--check")
    for pool in record_pools:
        cmd.extend(["--bars-json", str(snapshot_path(pool))])
    cmd.extend(["--record", str(record_path)])
    if check:
        cmd.append("--strict")
    else:
        cmd.append("--update-record")
        if require_clean:
            cmd.append("--require-clean")
        if auto_apply:
            cmd.append("--auto-apply-config")
    if out_md is not None:
        cmd.extend(["--out-md", str(out_md)])
    if out_json is not None:
        cmd.extend(["--out-json", str(out_json)])
    return cmd


def _push_with_retry(cwd: Path, attempts: int = 3) -> bool:
    for i in range(1, attempts + 1):
        res = _run(["git", "push", "origin", "HEAD"], cwd=cwd)
        if res.returncode == 0:
            return True
        if i < attempts:
            _run(["git", "pull", "--rebase", "origin", "main"], cwd=cwd)
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSI 证据定时刷新（抓取快照 → 更新记录 → 验证）")
    parser.add_argument("--pools", default=",".join(DEFAULT_FETCH_POOLS), help="抓取快照的池（逗号分隔）")
    parser.add_argument(
        "--record-pools",
        default=",".join(DEFAULT_RECORD_POOLS),
        help="写入决策记录的池（默认 core,extended；多池必须独立）",
    )
    parser.add_argument("--start", default=None, help="覆盖抓取起始日")
    parser.add_argument("--end", default=None, help="覆盖抓取结束日（默认今天）")
    parser.add_argument("--skip-fetch", action="store_true", help="跳过快照抓取，只重跑/校验")
    parser.add_argument("--force-update", action="store_true", help="即便快照/记录未漂移也重跑 --update-record")
    parser.add_argument(
        "--auto-apply-config",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="自动应用确定性 recommendations 到 rsi.yaml（默认开启；--no-auto-apply-config 关闭）",
    )
    parser.add_argument("--commit", action="store_true", help="提交快照/配置/记录变更")
    parser.add_argument("--push", action="store_true", help="提交后推送到当前分支远端（需 --commit）")
    parser.add_argument("--pull", action="store_true", help="执行前先 git pull --rebase origin main（本地定时槽位同步远端）")
    parser.add_argument("--allow-dirty", action="store_true", help="允许从脏工作区开始（记录会标记 dirty）")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划，不联网不写文件")
    parser.add_argument("--out-json", default="", help="刷新摘要 JSON 输出路径")
    args = parser.parse_args(argv)

    fetch_pools = [p.strip() for p in str(args.pools).split(",") if p.strip()]
    record_pools = [p.strip() for p in str(args.record_pools).split(",") if p.strip()]
    config = json.loads(POOL_CONFIG.read_text(encoding="utf-8"))
    known = set((config.get("pools") or {}).keys())
    unknown = [p for p in [*fetch_pools, *record_pools] if p not in known]
    if unknown:
        print(f"[error] 未知股票池：{unknown}（可用：{sorted(known)}）", file=sys.stderr)
        return EXIT_PRECONDITION
    if args.push and not args.commit:
        print("[error] --push 需要同时提供 --commit", file=sys.stderr)
        return EXIT_PRECONDITION
    if args.dry_run:
        today = args.end or datetime.now().strftime("%Y-%m-%d")
        plan = []
        for pool in fetch_pools:
            start_date, end_date = resolve_pool_window(pool, config, start=args.start, end=today)
            plan.append(
                {
                    "pool": pool,
                    "snapshot": str(snapshot_path(pool).relative_to(PROJECT_ROOT)),
                    "start": start_date,
                    "end": end_date,
                }
            )
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "fetch": plan,
                    "record_pools": record_pools,
                    "record": str(RECORD_PATH.relative_to(PROJECT_ROOT)),
                    "auto_apply_config": bool(args.auto_apply_config),
                    "commit": bool(args.commit),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return EXIT_OK

    if args.pull:
        pulled = _run(["git", "pull", "--rebase", "origin", "main"])
        if pulled.returncode != 0:
            detail = (pulled.stderr or pulled.stdout or "").strip()
            print(f"[error] git pull --rebase origin main 失败：{detail}", file=sys.stderr)
            return EXIT_PRECONDITION

    if not args.allow_dirty and not git_is_clean():
        print("[error] 工作区有未提交改动；请先提交或在干净 checkout 运行（--allow-dirty 可放宽）", file=sys.stderr)
        return EXIT_PRECONDITION

    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    today = args.end or datetime.now().strftime("%Y-%m-%d")
    blobs_dir = PROJECT_ROOT / "reports"
    iteration_md = blobs_dir / f"rsi-auto-iteration-{today}.md"
    iteration_json = blobs_dir / f"rsi-auto-iteration-{today}.json"
    summary: dict[str, Any] = {
        "started_at": started_at,
        "pools_fetched": fetch_pools,
        "record_pools": record_pools,
        "fetch": [],
        "snapshots_changed": [],
        "record_updated": False,
        "config_changed": False,
        "verified": False,
        "commits": [],
        "pushed": False,
    }

    def finish(code: int, reason: str = "") -> int:
        summary["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        summary["exit_code"] = code
        if reason:
            summary["reason"] = reason
        out_path = Path(args.out_json) if args.out_json else blobs_dir / f"rsi-auto-refresh-{today}.json"
        try:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            print(f"[warn] 无法写入刷新摘要 {out_path}: {exc}", file=sys.stderr)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return code

    # 1) 抓取快照
    if not args.skip_fetch:
        for pool in fetch_pools:
            start_date, end_date = resolve_pool_window(pool, config, start=args.start, end=today)
            try:
                info = fetch_and_store(pool, start=start_date, end=end_date)
            except Exception as exc:
                logger.warning("RSI 快照抓取失败 pool=%s", pool, exc_info=True)
                print(f"[error] 抓取 {pool} 失败：{type(exc).__name__}: {exc}", file=sys.stderr)
                return finish(EXIT_PRECONDITION, f"fetch_failed:{pool}")
            summary["fetch"].append(info)
            if info["changed"]:
                summary["snapshots_changed"].append(info["path"])
            print(f"FETCH {pool}: {info['n_symbols']} 标的 changed={info['changed']} sha={info['sha256'][:12]}")

    # 2) 判断是否需要重跑
    precheck_rc = None
    pending = False
    if RECORD_PATH.is_file():
        pre = _run(_iteration_command(record_pools, check=True), capture=True)
        precheck_rc = pre.returncode
        try:
            pending = bool(json.loads(RECORD_PATH.read_text(encoding="utf-8")).get("pending_actions"))
        except (OSError, json.JSONDecodeError):
            pending = False
    need_update = (
        bool(summary["snapshots_changed"])
        or args.force_update
        or precheck_rc != 0
        or (args.auto_apply_config and pending)
    )
    summary["precheck_rc"] = precheck_rc
    if not need_update:
        summary["reason"] = "up_to_date"
        return finish(EXIT_OK)

    # 3) 若提交模式且快照有变化：先提交快照，使后续记录可在干净树生成
    if args.commit and summary["snapshots_changed"]:
        try:
            committed = _git_commit(
                PROJECT_ROOT,
                list(summary["snapshots_changed"]),
                "chore(rsi): refresh evidence snapshots [skip ci]",
            )
        except RuntimeError as exc:
            print(f"[error] {exc}", file=sys.stderr)
            return finish(EXIT_FAILED, "commit_snapshots_failed")
        if committed:
            summary["commits"].append("chore(rsi): refresh evidence snapshots [skip ci]")

    yaml_before = hashlib.sha256(RSI_YAML.read_bytes()).hexdigest() if RSI_YAML.is_file() else ""
    require_clean = bool(args.commit and not args.allow_dirty)
    # 4) 重跑 rsi_iteration --update-record（可选自动应用配置）
    cmd = _iteration_command(
        record_pools,
        auto_apply=bool(args.auto_apply_config),
        require_clean=require_clean,
        out_md=iteration_md,
        out_json=iteration_json,
    )
    res = _run(cmd, capture=True)
    if res.stdout:
        print(res.stdout, end="" if res.stdout.endswith("\n") else "\n")
    if res.stderr:
        print(res.stderr, end="" if res.stderr.endswith("\n") else "", file=sys.stderr)
    if res.returncode != 0:
        return finish(EXIT_FAILED, f"iteration_failed:{res.returncode}")
    summary["record_updated"] = True
    yaml_after = hashlib.sha256(RSI_YAML.read_bytes()).hexdigest() if RSI_YAML.is_file() else ""
    summary["config_changed"] = yaml_before != yaml_after

    # 5) 严格复核
    chk = _run(_iteration_command(record_pools, check=True), capture=True)
    if chk.returncode != 0:
        if chk.stderr:
            print(chk.stderr, file=sys.stderr)
        return finish(EXIT_FAILED, f"verify_failed:{chk.returncode}")
    summary["verified"] = True

    # 6) 提交配置/记录变更并推送
    if args.commit:
        try:
            committed = _git_commit(
                PROJECT_ROOT,
                [
                    str(RECORD_PATH.relative_to(PROJECT_ROOT)),
                    str(RSI_YAML.relative_to(PROJECT_ROOT)),
                ],
                "chore(rsi): refresh RSI decision record [skip ci]",
            )
        except RuntimeError as exc:
            print(f"[error] {exc}", file=sys.stderr)
            return finish(EXIT_FAILED, "commit_record_failed")
        if committed:
            summary["commits"].append("chore(rsi): refresh RSI decision record [skip ci]")
    if args.push:
        summary["pushed"] = _push_with_retry(PROJECT_ROOT)
        if not summary["pushed"]:
            return finish(EXIT_FAILED, "push_failed")

    return finish(EXIT_OK)


if __name__ == "__main__":
    sys.exit(main())
