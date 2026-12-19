"""多步研究可重放运行记录（manifest + 步骤输出快照 + 校验/回放）。

每次多步研究用一个 ``run_id`` 生成独立目录（默认 ``.local-research/runs/``，
已被 .gitignore 忽略），记录每一步的：

- 规范化命令 argv（仅允许 ``python3 scripts/<脚本>.py``，禁止 shell 字符串）
- 脚本相对路径与 SHA-256（用于提示源码漂移）
- 开始/结束时间、耗时、退出码、是否超时
- 原始 stdout/stderr 字节快照的路径、大小与 SHA-256
- 若 stdout 是 JSON：顶层字段摘要、``data_quality`` 摘要、``validation.ok`` 等

模块只负责本地记录与校验，不主动修改持仓/校准/配置，也不发起网络请求。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

from common.exceptions import BusinessError
from common.version import __version__

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
RUN_SCHEMA_VERSION = 1
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
_PYTHON_RE = re.compile(r"^python(?:3(?:\.\d+)?)?$")
_STATUSES = ("open", "completed", "aborted")
_FINAL_STATUSES = ("completed", "aborted")

# 只读研究脚本白名单：与 research SKILL 的 allowed-tools 取证脚本一致。
# run/replay 只允许执行这些脚本，避免通过 wrapper 绕过 settings/skill 权限
# 去执行写入持仓、校准库、股票池或配置的脚本。
ALLOWED_RUN_SCRIPTS = frozenset(
    {
        "scripts/quote.py",
        "scripts/kline.py",
        "scripts/finance.py",
        "scripts/technical.py",
        "scripts/stock.py",
        "scripts/valuation.py",
        "scripts/announcements.py",
        "scripts/events.py",
        "scripts/market_anchor.py",
        "scripts/sector.py",
        "scripts/concept.py",
        "scripts/industry_beta.py",
        "scripts/portfolio_correlation.py",
        "scripts/business/mine_risk.py",
    }
)


def _now_iso() -> str:
    """北京时间墙上钟 ISO 字符串（naive，与项目取数时间口径一致）。"""
    try:
        from dev.clock import market_now

        return market_now().replace(tzinfo=None).isoformat(timespec="seconds")
    except Exception:
        from datetime import datetime

        return datetime.now().isoformat(timespec="seconds")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _slugify(text: str | None, default: str = "step", max_len: int = 40) -> str:
    raw = (text or "").strip().lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw).strip("-_")
    return (slug or default)[:max_len]


def _atomic_write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _atomic_write_json(path: Path, payload: Any) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    _atomic_write_bytes(path, text.encode("utf-8"))


def _mkdir_private(path: Path) -> None:
    """创建目录并把本次新建的各级目录收紧为 0700（不修改既有目录权限）。"""
    if path.exists():
        if not path.is_dir():
            raise BusinessError(f"路径不是目录: {path}")
        return
    missing: list[Path] = []
    probe = path
    while not probe.exists():
        missing.append(probe)
        probe = probe.parent
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise BusinessError(f"无法创建目录 {path}: {exc}") from exc
    for created in missing:
        with contextlib.suppress(OSError):
            os.chmod(created, 0o700)


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX)
        except ImportError:
            pass
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:
            pass
        os.close(fd)


def get_runs_dir(runs_dir: str | Path | None = None) -> Path:
    if runs_dir is not None:
        return Path(runs_dir).expanduser()
    configured = os.environ.get("STOCK_RESEARCH_RUNS_DIR")
    if configured:
        return Path(configured).expanduser()
    return PROJECT_ROOT / ".local-research" / "runs"


def validate_run_id(run_id: str) -> str:
    if not isinstance(run_id, str) or not _RUN_ID_RE.match(run_id) or ".." in run_id:
        raise BusinessError(f"无效的 run_id: {run_id!r}")
    return run_id


def _run_dir(run_id: str, runs_dir: str | Path | None = None) -> Path:
    root = get_runs_dir(runs_dir).resolve()
    path = (root / validate_run_id(run_id)).resolve()
    if not path.is_relative_to(root):
        raise BusinessError(f"run_id 越出记录目录: {run_id!r}")
    return path


def _reject_json_constant(value: str):
    raise ValueError(f"不支持的 JSON 常量: {value}")


def load_manifest(run_id: str, runs_dir: str | Path | None = None) -> dict:
    path = _run_dir(run_id, runs_dir) / "manifest.json"
    if not path.is_file():
        raise BusinessError(f"运行记录不存在: {run_id}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise BusinessError(f"运行记录损坏或不可读: {run_id}（{type(exc).__name__}）") from exc
    if not isinstance(manifest, dict):
        raise BusinessError(f"运行记录格式错误（非 JSON 对象）: {run_id}")
    return manifest


def _save_manifest(run_dir: Path, manifest: dict) -> None:
    _atomic_write_json(run_dir / "manifest.json", manifest)


def create_run(
    *,
    skill: str = "research",
    topic: str = "",
    codes: Iterable[str] | None = None,
    note: str = "",
    replayed_from: str | None = None,
    runs_dir: str | Path | None = None,
) -> dict:
    """创建一次新的研究运行记录（open 状态）。"""
    skill_name = (skill or "research").strip() or "research"
    if len(skill_name) > 80:
        raise BusinessError("skill 名称过长（最多 80 字符）")
    topic_text = str(topic or "").strip()
    if len(topic_text) > 500:
        raise BusinessError("topic 过长（最多 500 字符）")
    if replayed_from:
        validate_run_id(replayed_from)
    code_list = []
    for code in codes or ():
        text = str(code).strip()
        if text and text not in code_list:
            code_list.append(text)

    root = get_runs_dir(runs_dir)
    _mkdir_private(root)
    now = _now_iso()
    stamp = now.replace("-", "").replace(":", "").replace("T", "-")
    # 时间戳 + 随机后缀，避免并发/同秒冲突
    for _ in range(10):
        run_id = f"{_slugify(skill_name, 'run', 20)}-{stamp}-{secrets.token_hex(3)}"
        run_dir = _run_dir(run_id, runs_dir)
        try:
            run_dir.mkdir(parents=False, exist_ok=False)
            (run_dir / "steps").mkdir(exist_ok=False)
            for created in (run_dir, run_dir / "steps"):
                with contextlib.suppress(OSError):
                    os.chmod(created, 0o700)
            break
        except FileExistsError:
            continue
    else:
        raise BusinessError("无法生成唯一 run_id")

    manifest = {
        "schema_version": RUN_SCHEMA_VERSION,
        "run_id": run_id,
        "skill": skill_name,
        "topic": topic_text,
        "codes": code_list,
        "note": str(note or ""),
        "status": "open",
        "created_at": now,
        "finished_at": None,
        "package_version": __version__,
        "replayed_from": replayed_from,
        "steps": [],
    }
    _save_manifest(run_dir, manifest)
    return manifest


def normalize_command(command: list[str] | tuple[str, ...]) -> tuple[list[str], str, Path]:
    """校验并规范化命令，只允许执行仓库 ``scripts/`` 下的 Python 脚本。

    Returns:
        (normalized_argv, relative_script, absolute_script_path)
    """
    tokens = [str(token) for token in command]
    if tokens and tokens[0] == "--":
        tokens = tokens[1:]
    if not tokens:
        raise BusinessError("缺少要记录的命令；用法：run --run-id <id> -- python3 scripts/xxx.py ...")

    first = tokens[0]
    if first == sys.executable or _PYTHON_RE.match(Path(first).name):
        if len(tokens) < 2:
            raise BusinessError("缺少脚本路径；用法：python3 scripts/xxx.py ...")
        script_token = tokens[1]
        rest = tokens[2:]
    elif first.endswith(".py"):
        script_token = first
        rest = tokens[1:]
    else:
        raise BusinessError("命令必须以 python3 scripts/<脚本>.py 开头（禁止 shell/任意命令）")

    if script_token.startswith("-"):
        raise BusinessError("只允许执行 scripts/ 目录下的 Python 脚本（不支持 -c/-m 等选项）")
    script_path = Path(script_token)
    if not script_path.is_absolute():
        script_path = PROJECT_ROOT / script_path
    try:
        script_path = script_path.resolve(strict=True)
    except OSError as exc:
        raise BusinessError(f"脚本不存在: {script_token}") from exc
    scripts_root = SCRIPTS_DIR.resolve()
    if not script_path.is_relative_to(scripts_root) or script_path.suffix != ".py" or not script_path.is_file():
        raise BusinessError(f"只允许执行 scripts/ 目录下的 Python 脚本: {script_token}")
    rel_script = script_path.relative_to(PROJECT_ROOT.resolve()).as_posix()
    if rel_script not in ALLOWED_RUN_SCRIPTS:
        raise BusinessError(
            f"脚本不在只读研究白名单内: {rel_script}（仅允许 {len(ALLOWED_RUN_SCRIPTS)} 个只读取证脚本）"
        )
    return ["python3", rel_script, *rest], rel_script, script_path


def _parse_json_output(stdout: bytes) -> tuple[bool, dict | None]:
    """尝试把 stdout 解析为 JSON；返回 (valid, summary)。"""
    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return False, None
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        return False, None
    if isinstance(parsed, dict):
        summary: dict[str, Any] = {
            "json_type": "object",
            "top_keys": sorted(str(key) for key in parsed.keys())[:20],
        }
        dq = parsed.get("data_quality")
        if isinstance(dq, dict):
            summary["data_quality"] = {
                key: dq.get(key)
                for key in ("status", "conclusions_allowed", "degraded", "missing", "degraded_fields")
                if key in dq
            }
        validation = parsed.get("validation")
        if isinstance(validation, dict) and "ok" in validation:
            summary["validation_ok"] = bool(validation.get("ok"))
        if "error_code" in parsed:
            summary["error_code"] = parsed.get("error_code")
        return True, summary
    if isinstance(parsed, list):
        return True, {"json_type": "list", "count": len(parsed)}
    return True, {"json_type": type(parsed).__name__}


def _record_step_into_manifest(
    run_dir: Path,
    manifest: dict,
    *,
    name: str | None,
    normalized_argv: list[str],
    rel_script: str,
    script_sha256: str,
    started_at: str,
    finished_at: str,
    duration_ms: int,
    exit_code: int,
    timed_out: bool,
    stdout: bytes,
    stderr: bytes,
) -> dict:
    """在已持有 run 锁的前提下写入步骤快照并更新 manifest。"""
    steps = manifest.setdefault("steps", [])
    if not isinstance(steps, list):
        raise BusinessError(f"运行记录 steps 字段损坏: {manifest.get('run_id')}")
    index = len(steps) + 1
    slug = _slugify(name or Path(rel_script).stem)
    json_valid, summary = _parse_json_output(stdout)
    stdout_name = f"steps/{index:03d}-{slug}.stdout.{'json' if json_valid else 'txt'}"
    stderr_name = f"steps/{index:03d}-{slug}.stderr.txt"
    _atomic_write_bytes(run_dir / stdout_name, stdout)
    _atomic_write_bytes(run_dir / stderr_name, stderr)
    step = {
        "index": index,
        "name": str(name or slug),
        "argv": normalized_argv,
        "script": rel_script,
        "script_sha256": script_sha256,
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": duration_ms,
        "exit_code": exit_code,
        "timed_out": bool(timed_out),
        "stdout_file": stdout_name,
        "stdout_sha256": _sha256_bytes(stdout),
        "stdout_bytes": len(stdout),
        "stderr_file": stderr_name,
        "stderr_sha256": _sha256_bytes(stderr),
        "stderr_bytes": len(stderr),
        "json_valid": json_valid,
        "output_summary": summary,
    }
    steps.append(step)
    _save_manifest(run_dir, manifest)
    return step


def execute_step(
    run_id: str,
    command: list[str] | tuple[str, ...],
    *,
    name: str | None = None,
    timeout: float = 300.0,
    runs_dir: str | Path | None = None,
) -> dict:
    """执行一个受允许的只读脚本步骤并记录快照；返回 {step, stdout_bytes, stderr_bytes}。

    整个「检查 open → 执行 → 记录」过程持有 run 锁：同 run 的并发步骤串行，
    finish 会等待正在执行的步骤完成，避免步骤结果在结束后丢失。
    """
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or timeout <= 0:
        raise BusinessError("timeout 必须为有限正数")
    run_dir = _run_dir(run_id, runs_dir)
    if not (run_dir / "manifest.json").is_file():
        raise BusinessError(f"运行记录不存在: {run_id}")
    normalized, rel_script, script_path = normalize_command(command)
    script_sha256 = _sha256_file(script_path)
    with _file_lock(run_dir / ".lock"):
        manifest = load_manifest(run_id, runs_dir)
        if manifest.get("status") != "open":
            raise BusinessError(f"运行记录已结束（status={manifest.get('status')}），不能运行步骤: {run_id}")
        started_at = _now_iso()
        started = time.perf_counter()
        timed_out = False
        try:
            proc = subprocess.Popen(
                [sys.executable, str(script_path), *normalized[2:]],
                cwd=str(PROJECT_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=(os.name != "nt"),
            )
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
                exit_code = int(proc.returncode)
            except subprocess.TimeoutExpired:
                timed_out = True
                if os.name != "nt":
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError, OSError, AttributeError):
                        with contextlib.suppress(OSError):
                            proc.kill()
                else:
                    with contextlib.suppress(OSError):
                        proc.kill()
                out, err = proc.communicate()
                stdout = out if isinstance(out, bytes) else (out or b"")
                stderr = err if isinstance(err, bytes) else (err or b"")
                stderr += f"\n[run_record] 超时（>{timeout}s）\n".encode("utf-8")
                exit_code = 124
        except OSError as exc:
            raise BusinessError(f"无法执行脚本: {exc}") from exc
        duration_ms = int(round((time.perf_counter() - started) * 1000))
        finished_at = _now_iso()
        step = _record_step_into_manifest(
            run_dir,
            manifest,
            name=name,
            normalized_argv=normalized,
            rel_script=rel_script,
            script_sha256=script_sha256,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            exit_code=exit_code,
            timed_out=timed_out,
            stdout=stdout,
            stderr=stderr,
        )
    return {"step": step, "stdout_bytes": stdout, "stderr_bytes": stderr}


def finish_run(run_id: str, status: str = "completed", runs_dir: str | Path | None = None) -> dict:
    if status not in _FINAL_STATUSES:
        raise BusinessError(f"status 必须是 {'/'.join(_FINAL_STATUSES)}")
    run_dir = _run_dir(run_id, runs_dir)
    if not (run_dir / "manifest.json").is_file():
        raise BusinessError(f"运行记录不存在: {run_id}")
    with _file_lock(run_dir / ".lock"):
        manifest = load_manifest(run_id, runs_dir)
        current = manifest.get("status")
        if current == status:
            return manifest
        if current != "open":
            raise BusinessError(f"运行记录已结束（status={current}），不能改为 {status}")
        manifest["status"] = status
        manifest["finished_at"] = _now_iso()
        _save_manifest(run_dir, manifest)
        return manifest


def list_runs(runs_dir: str | Path | None = None, limit: int | None = None) -> list[dict]:
    root = get_runs_dir(runs_dir)
    if not root.is_dir():
        return []
    rows: list[dict] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or not (child / "manifest.json").is_file():
            continue
        try:
            manifest = load_manifest(child.name, runs_dir)
        except BusinessError as exc:
            rows.append({"run_id": child.name, "error": str(exc)})
            continue
        steps = manifest.get("steps")
        rows.append(
            {
                "run_id": manifest.get("run_id", child.name),
                "skill": manifest.get("skill"),
                "topic": manifest.get("topic"),
                "status": manifest.get("status"),
                "created_at": manifest.get("created_at"),
                "finished_at": manifest.get("finished_at"),
                "step_count": len(steps) if isinstance(steps, list) else None,
                "replayed_from": manifest.get("replayed_from"),
            }
        )
    rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    if limit is not None:
        if limit < 0:
            raise BusinessError("limit 不能为负数")
        rows = rows[:limit]
    return rows


def _resolve_artifact(run_dir: Path, relative: Any) -> Path | None:
    if not isinstance(relative, str) or not relative:
        return None
    root = run_dir.resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root):
        return None
    return candidate


def _verify_artifact(run_dir: Path, step: dict, stream: str, errors: list[str], index: int) -> None:
    rel = step.get(f"{stream}_file")
    path = _resolve_artifact(run_dir, rel)
    if path is None or not path.is_file():
        errors.append(f"步骤 {index} {stream} 快照缺失或路径非法: {rel}")
        return
    try:
        data = path.read_bytes()
    except OSError as exc:
        errors.append(f"步骤 {index} {stream} 快照不可读（{type(exc).__name__}）")
        return
    if _sha256_bytes(data) != step.get(f"{stream}_sha256"):
        errors.append(f"步骤 {index} {stream} sha256 不匹配")
    expected_bytes = step.get(f"{stream}_bytes")
    if isinstance(expected_bytes, int) and len(data) != expected_bytes:
        errors.append(f"步骤 {index} {stream} 字节数不匹配")


def verify_run(run_id: str, runs_dir: str | Path | None = None) -> dict:
    """校验运行记录结构、快照完整性、脚本白名单/源码漂移与哈希一致性。"""
    checks: list[dict] = []
    warnings: list[str] = []
    try:
        run_dir = _run_dir(run_id, runs_dir)
        manifest = load_manifest(run_id, runs_dir)
    except BusinessError as exc:
        detail = str(exc)
        return {
            "ok": False,
            "run_id": run_id,
            "checks": [{"name": "manifest_readable", "ok": False, "detail": detail}],
            "issues": [f"manifest_readable: {detail}"],
            "warnings": [],
        }

    checks.append(
        {
            "name": "schema_version",
            "ok": manifest.get("schema_version") == RUN_SCHEMA_VERSION,
            "detail": f"schema_version={manifest.get('schema_version')}",
        }
    )
    checks.append(
        {
            "name": "manifest_identity",
            "ok": manifest.get("run_id") == run_id and manifest.get("status") in _STATUSES,
            "detail": f"run_id={manifest.get('run_id')}, status={manifest.get('status')}",
        }
    )

    steps = manifest.get("steps")
    structure_errors: list[str] = []
    artifact_errors: list[str] = []
    script_drifts: list[str] = []
    if not isinstance(steps, list):
        structure_errors.append("steps 字段不是数组")
    else:
        for expected_index, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                structure_errors.append(f"步骤 {expected_index} 不是对象")
                continue
            if step.get("index") != expected_index:
                structure_errors.append(f"步骤序号不连续: 期望 {expected_index}, 实际 {step.get('index')}")
            for field in (
                "name",
                "started_at",
                "finished_at",
                "stdout_file",
                "stdout_sha256",
                "stderr_file",
                "stderr_sha256",
                "script",
            ):
                if not isinstance(step.get(field), str) or not step.get(field):
                    structure_errors.append(f"步骤 {expected_index} 缺字段 {field}")
            if not isinstance(step.get("exit_code"), int) or isinstance(step.get("exit_code"), bool):
                structure_errors.append(f"步骤 {expected_index} exit_code 非整数")
            if not isinstance(step.get("timed_out"), bool):
                structure_errors.append(f"步骤 {expected_index} timed_out 非布尔值")
            argv = step.get("argv")
            if not isinstance(argv, list) or len(argv) < 2 or not all(isinstance(token, str) for token in argv):
                structure_errors.append(f"步骤 {expected_index} argv 缺失或格式异常")
            else:
                if argv[0] != "python3" or argv[1] != step.get("script"):
                    structure_errors.append(f"步骤 {expected_index} argv 与 script 不一致")
                if argv[1] not in ALLOWED_RUN_SCRIPTS:
                    structure_errors.append(f"步骤 {expected_index} 脚本不在只读白名单: {argv[1]}")
            script_sha = step.get("script_sha256")
            if not isinstance(script_sha, str) or re.fullmatch(r"[0-9a-f]{64}", script_sha) is None:
                structure_errors.append(f"步骤 {expected_index} script_sha256 缺失或格式异常")
            for stream in ("stdout", "stderr"):
                _verify_artifact(run_dir, step, stream, artifact_errors, expected_index)
            script = step.get("script")
            if isinstance(script, str):
                if script not in ALLOWED_RUN_SCRIPTS:
                    artifact_errors.append(f"步骤 {expected_index} 脚本不在只读白名单: {script}")
                candidate = (PROJECT_ROOT / script).resolve()
                if not candidate.is_relative_to(SCRIPTS_DIR.resolve()) or not candidate.is_file():
                    artifact_errors.append(f"步骤 {expected_index} 脚本不存在: {script}")
                else:
                    try:
                        current_hash = _sha256_file(candidate)
                    except OSError as exc:
                        artifact_errors.append(f"步骤 {expected_index} 脚本不可读（{type(exc).__name__}）")
                    else:
                        if isinstance(script_sha, str) and current_hash != script_sha:
                            script_drifts.append(f"步骤 {expected_index} 脚本已变更: {script}")

    checks.append(
        {
            "name": "steps_structure",
            "ok": not structure_errors,
            "detail": "ok" if not structure_errors else "; ".join(structure_errors),
        }
    )
    checks.append(
        {
            "name": "artifacts_integrity",
            "ok": not artifact_errors,
            "detail": "全部快照存在且 sha256 一致" if not artifact_errors else "; ".join(artifact_errors),
        }
    )
    if script_drifts:
        warnings.extend(script_drifts)
    failed = [item for item in checks if not item["ok"]]
    return {
        "ok": not failed,
        "run_id": run_id,
        "checks": checks,
        "issues": [f"{item['name']}: {item['detail']}" for item in failed],
        "warnings": warnings,
    }


def replay_plan(run_id: str, runs_dir: str | Path | None = None) -> dict:
    """返回原运行的步骤命令计划（不执行）。"""
    manifest = load_manifest(run_id, runs_dir)
    steps = manifest.get("steps")
    if not isinstance(steps, list):
        raise BusinessError(f"运行记录 steps 字段损坏: {run_id}")
    plan = []
    for step in steps:
        if not isinstance(step, dict):
            raise BusinessError(f"运行记录步骤损坏: {run_id}")
        argv = step.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(token, str) for token in argv):
            raise BusinessError(f"运行记录步骤缺少 argv: {run_id}")
        plan.append(
            {
                "index": step.get("index"),
                "name": step.get("name"),
                "argv": argv,
                "script": step.get("script"),
                "exit_code": step.get("exit_code"),
            }
        )
    return {
        "run_id": run_id,
        "status": manifest.get("status"),
        "replayed_from": manifest.get("replayed_from"),
        "steps": plan,
    }


def replay_run(
    run_id: str,
    *,
    execute: bool = False,
    timeout: float = 300.0,
    runs_dir: str | Path | None = None,
) -> dict:
    """回放原运行：默认仅返回计划；``execute=True`` 时创建新运行并逐步重跑。

    执行前强制校验原记录完整性与只读脚本白名单；回放结果同时比对
    stdout/stderr 哈希、退出码与超时标记。CLI 退出码以 ``matches_original``
    为准（与原记录行为一致即 0，发生漂移/失败则为 1）。
    """
    plan = replay_plan(run_id, runs_dir)
    if not execute:
        return {"executed": False, **plan}
    verification = verify_run(run_id, runs_dir)
    if not verification.get("ok"):
        issues = "; ".join(verification.get("issues") or [])
        raise BusinessError(f"源运行记录校验未通过，拒绝回放: {issues}")
    source = load_manifest(run_id, runs_dir)
    new_manifest = create_run(
        skill=str(source.get("skill") or "research"),
        topic=str(source.get("topic") or ""),
        codes=source.get("codes") if isinstance(source.get("codes"), list) else [],
        note=str(source.get("note") or ""),
        replayed_from=run_id,
        runs_dir=runs_dir,
    )
    new_run_id = new_manifest["run_id"]
    step_results = []
    try:
        for step in plan["steps"]:
            result = execute_step(
                new_run_id,
                step["argv"],
                name=step.get("name"),
                timeout=timeout,
                runs_dir=runs_dir,
            )
            recorded = result["step"]
            original = next(
                (s for s in source.get("steps", []) if isinstance(s, dict) and s.get("index") == step.get("index")),
                {},
            )
            stdout_matches = recorded["stdout_sha256"] == original.get("stdout_sha256")
            stderr_matches = recorded["stderr_sha256"] == original.get("stderr_sha256")
            exit_matches = recorded["exit_code"] == original.get("exit_code")
            timeout_matches = recorded["timed_out"] == original.get("timed_out")
            step_results.append(
                {
                    "index": recorded["index"],
                    "name": recorded["name"],
                    "exit_code": recorded["exit_code"],
                    "timed_out": recorded["timed_out"],
                    "stdout_sha256": recorded["stdout_sha256"],
                    "stdout_matches_original": stdout_matches,
                    "stderr_matches_original": stderr_matches,
                    "exit_code_matches_original": exit_matches,
                    "timed_out_matches_original": timeout_matches,
                    "matches_original": stdout_matches and stderr_matches and exit_matches and timeout_matches,
                }
            )
    except Exception as exc:
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("business.research_run.replay", exc)
        finish_run(new_run_id, "aborted", runs_dir=runs_dir)
        raise
    finish_run(new_run_id, "completed", runs_dir=runs_dir)
    return {
        "executed": True,
        "replayed_from": run_id,
        "new_run_id": new_run_id,
        "step_count": len(step_results),
        "all_exit_zero": all(item["exit_code"] == 0 for item in step_results),
        "all_exit_codes_match": all(item["exit_code_matches_original"] for item in step_results),
        "all_stdout_match": all(item["stdout_matches_original"] for item in step_results),
        "all_stderr_match": all(item["stderr_matches_original"] for item in step_results),
        "all_outputs_match": all(
            item["stdout_matches_original"] and item["stderr_matches_original"] for item in step_results
        ),
        "all_timeouts_match": all(item["timed_out_matches_original"] for item in step_results),
        "matches_original": all(item["matches_original"] for item in step_results),
        "steps": step_results,
    }
