"""OOS 双池刷新摘要构造与 Markdown 渲染层（从 scripts/dev/oos_refresh.py 抽离，C2）。

保持与 ``oos_refresh.py`` 完全一致的 JSON / Markdown 契约，并动态读取
``oos_refresh`` 模块上的 ``PKG_ROOT`` / ``_now_naive`` 等常量以兼容全部单测 monkeypatch。
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

_DEFAULT_PKG_ROOT = Path(__file__).resolve().parent.parent.parent
_DEFAULT_WARMUP_SCALE = 240
_DEFAULT_MAX_PROBLEM_DETAILS = 20
_DEFAULT_FINANCE_PERIODS = 4


def _owner_module():
    return sys.modules.get("dev.oos_refresh") or sys.modules.get("oos_refresh")


def _pkg_root() -> Path:
    mod = _owner_module()
    val = getattr(mod, "PKG_ROOT", None) if mod is not None else None
    return val if isinstance(val, Path) else _DEFAULT_PKG_ROOT


def _now_naive() -> datetime:
    mod = _owner_module()
    fn = getattr(mod, "_now_naive", None) if mod is not None else None
    if callable(fn) and fn is not _now_naive:
        return fn()
    return datetime.now()


def _max_problem_details() -> int:
    mod = _owner_module()
    return int(getattr(mod, "MAX_PROBLEM_DETAILS", _DEFAULT_MAX_PROBLEM_DETAILS))


def _warmup_scale() -> int:
    mod = _owner_module()
    return int(getattr(mod, "WARMUP_SCALE", _DEFAULT_WARMUP_SCALE))


def _finance_periods() -> int:
    mod = _owner_module()
    return int(getattr(mod, "FINANCE_DEFAULT_PERIODS", _DEFAULT_FINANCE_PERIODS))


def _progress(message: str) -> None:
    """进度一律走 stderr，保证 -j 模式 stdout 只有 JSON。"""
    print(message, file=sys.stderr, flush=True)


def _relative(path: Path) -> str:
    """报告路径尽量相对仓库根展示；越界时回退绝对路径。"""
    try:
        return str(path.relative_to(_pkg_root()))
    except ValueError:
        return str(path)


def _display_command(cmd: list[str]) -> str:
    """命令回显：解释器用 python3 占位，脚本路径相对仓库根。"""
    parts = list(cmd)
    parts[0] = "python3"
    try:
        parts[1] = _relative(Path(parts[1]))
    except IndexError:
        pass
    return " ".join(parts)


def _finance_warmup_payload(report: Optional[Any]) -> dict[str, Any]:
    """财务预热报告字段（固定 schema：未启用时 enabled=False；phase 记录执行顺序）。"""
    base: dict[str, Any] = {
        "enabled": False,
        "executed": False,
        "requested": 0,
        "ok": 0,
        "degraded": 0,
        "failed": 0,
        "duration_sec": 0.0,
        "phase": "after_kline_before_pools",
        "per_pool_requested": {},
        "codes_source": {},
        "skipped": [],
        "problems": [],
    }
    if report is None:
        return base
    return {
        **base,
        "enabled": report.enabled,
        "executed": report.executed,
        "requested": report.requested,
        "ok": report.ok,
        "degraded": report.degraded,
        "failed": report.failed,
        "duration_sec": report.duration_sec,
        "per_pool_requested": dict(report.per_pool_requested),
        "codes_source": dict(report.codes_source),
        "skipped": list(report.skipped),
        "problems": [asdict(problem) for problem in report.problems[: _max_problem_details()]],
    }


def _warmup_payload(report: Optional[Any], finance: Optional[Any] = None) -> dict[str, Any]:
    """预热报告字段（固定 schema：未启用时 enabled=False，消费方无需判空）。"""
    if report is None:
        payload: dict[str, Any] = {
            "enabled": False,
            "executed": False,
            "scale": _warmup_scale(),
            "datalen": 0,
            "require_date": None,
            "requested": 0,
            "ok": 0,
            "not_ready": 0,
            "failed": 0,
            "duration_sec": 0.0,
            "last_day_distribution": {},
            "per_pool_requested": {},
            "codes_source": {},
            "skipped": [],
            "problems": [],
        }
    else:
        payload = {
            "enabled": report.enabled,
            "executed": report.executed,
            "scale": report.scale,
            "datalen": report.datalen,
            "require_date": report.require_date,
            "requested": report.requested,
            "ok": report.ok,
            "not_ready": report.not_ready,
            "failed": report.failed,
            "duration_sec": report.duration_sec,
            "last_day_distribution": dict(report.last_day_distribution),
            "per_pool_requested": dict(report.per_pool_requested),
            "codes_source": dict(report.codes_source),
            "skipped": list(report.skipped),
            "problems": [asdict(problem) for problem in report.problems[: _max_problem_details()]],
        }
    payload["finance"] = _finance_warmup_payload(finance)
    return payload


def _snapshot_payload(report: Optional[Any]) -> dict[str, Any]:
    """快照指纹报告字段（固定 schema；fingerprint 空串表示未生成）。"""
    if report is None:
        return {
            "enabled": False,
            "executed": False,
            "sample_per_pool": 0,
            "scale": _warmup_scale(),
            "datalen": 0,
            "require_date": None,
            "requested": 0,
            "ok": 0,
            "failed": 0,
            "duration_sec": 0.0,
            "complete": False,
            "fingerprint": "",
            "codes_source": {},
            "skipped": [],
            "samples": [],
            "previous": {},
        }
    return {
        "enabled": report.enabled,
        "executed": report.executed,
        "sample_per_pool": report.sample_per_pool,
        "scale": report.scale,
        "datalen": report.datalen,
        "require_date": report.require_date,
        "requested": report.requested,
        "ok": report.ok,
        "failed": report.failed,
        "duration_sec": report.duration_sec,
        "complete": report.complete,
        "fingerprint": report.fingerprint,
        "codes_source": dict(report.codes_source),
        "skipped": list(report.skipped),
        "samples": [asdict(sample) for sample in report.samples],
        "previous": dict(report.previous),
    }


def build_summary(
    *,
    gate: Any,
    pool_types: tuple[str, ...],
    strategies: tuple[str, ...],
    dry_run: bool,
    runs: list[Any],
    validation: Optional[Any],
    last_bar: Optional[Any],
    reproduce: Optional[Any],
    warnings: list[str],
    notes: list[str],
    exit_code: int,
    verify_last_bar: int = 0,
    reproduce_pool: Optional[str] = None,
    planned_reproduce_command: Optional[list[str]] = None,
    window: Optional[dict[str, Any]] = None,
    report_path: Optional[Path] = None,
    rollback: Optional[Any] = None,
    official: bool = False,
    warmup: Optional[Any] = None,
    finance_warmup: Optional[Any] = None,
    snapshot: Optional[Any] = None,
    strict_reproduce: bool = False,
    snapshot_sample: int = 0,
) -> dict[str, Any]:
    """构造机器可读摘要（-j stdout / 报告文件共用同一结构）。"""
    return {
        "tool": "scripts/dev/oos_refresh.py",
        "generated_at": _now_naive().isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "official": official,
        "gate": asdict(gate),
        "options": {
            "pool_types": list(pool_types),
            "strategies": list(strategies),
            "verify_last_bar": verify_last_bar,
            "reproduce": reproduce is not None or planned_reproduce_command is not None,
            "reproduce_pool": reproduce.pool_type if reproduce else reproduce_pool,
            "strict_reproduce": strict_reproduce,
            "warmup": bool(warmup and warmup.enabled),
            "warmup_finance": bool(finance_warmup and finance_warmup.enabled),
            "snapshot_sample": snapshot_sample,
            "planned_reproduce_command": (
                _display_command(planned_reproduce_command) if planned_reproduce_command else None
            ),
        },
        "window": window,
        "warmup": _warmup_payload(warmup, finance_warmup),
        "snapshot_fingerprint": snapshot.fingerprint if snapshot and snapshot.fingerprint else None,
        "snapshot": _snapshot_payload(snapshot),
        "runs": [
            {
                "pool_type": run.pool_type,
                "command": _display_command(run.command),
                "argv": list(run.command),
                "update_validation": run.update_validation,
                "returncode": run.returncode,
                "duration_sec": run.duration_sec,
                "ok": run.ok,
                "error": run.error,
                "strategies": (run.summary or {}).get("strategies", []),
            }
            for run in runs
        ],
        "validation": (
            {
                "ok": validation.ok,
                "violations": validation.violations,
                "statuses": validation.statuses,
                "rows": [asdict(row) for row in validation.rows],
            }
            if validation
            else None
        ),
        "last_bar": (
            {
                "enabled": last_bar.enabled,
                "expected_date": last_bar.expected_date,
                "checked": last_bar.checked,
                "matched": last_bar.checked - len(last_bar.mismatches),
                "skipped": last_bar.skipped,
                "samples": [asdict(row) for row in last_bar.rows],
            }
            if last_bar
            else None
        ),
        "reproduce": (
            {
                "pool_type": reproduce.pool_type,
                "command": _display_command(reproduce.command),
                "argv": list(reproduce.command),
                "returncode": reproduce.returncode,
                "duration_sec": reproduce.duration_sec,
                "strict": reproduce.strict,
                "ok": reproduce.ok,
                "structural_ok": reproduce.structural_ok,
                "within_tolerance": reproduce.within_tolerance,
                "error": reproduce.error,
                "json_changed": reproduce.json_changed,
                "diffs": reproduce.diffs,
                "warnings": reproduce.warnings,
            }
            if reproduce
            else None
        ),
        "rollback": (
            {
                "performed": rollback.performed,
                "ok": rollback.ok,
                "reason": rollback.reason,
                "pre_run_sha256": rollback.pre_run_sha256,
                "post_rollback_sha256": rollback.post_rollback_sha256,
                "error": rollback.error,
            }
            if rollback
            else None
        ),
        "warnings": warnings,
        "notes": notes,
        "exit_code": exit_code,
        "report_path": _relative(report_path) if report_path else None,
    }


def render_markdown(summary: dict[str, Any]) -> str:
    """把摘要渲染成人类可读 Markdown（默认 stdout 输出）。"""
    lines: list[str] = ["## OOS 双池刷新摘要", ""]
    gate = summary.get("gate") or {}
    lines.append(
        f"- 门禁：{'✅' if gate.get('ok') else '❌'} {gate.get('reason', '')}"
        + ("（--force 绕过）" if gate.get("forced") else "")
    )
    if summary.get("official"):
        lines.append("- 模式：--official（K 线/财务预热 + 复跑 + 严格复跑 + 末根抽样 5 的预设）")
    warmup = summary.get("warmup") or {}
    if warmup.get("enabled"):
        if not warmup.get("executed"):
            lines.append(
                f"- K 线预热（计划）：{warmup.get('requested', 0)} 只代码，scale={warmup.get('scale')} "
                f"datalen={warmup.get('datalen')} require_date={warmup.get('require_date') or '无（--force）'}"
            )
        else:
            lines.append(
                f"- K 线预热：requested {warmup.get('requested', 0)} / ok {warmup.get('ok', 0)} / "
                f"未就绪 {warmup.get('not_ready', 0)} / 失败 {warmup.get('failed', 0)}"
                f"（耗时 {warmup.get('duration_sec')}s，datalen={warmup.get('datalen')}，"
                f"require_date={warmup.get('require_date') or '无'}）"
            )
            distribution = warmup.get("last_day_distribution") or {}
            if distribution:
                detail = "，".join(f"{day}:{count}" for day, count in distribution.items())
                lines.append(f"  - 末根日期分布：{detail}")
            for problem in (warmup.get("problems") or [])[:10]:
                lines.append(
                    f"  - ⚠️ {problem.get('code')}（{','.join(problem.get('pools') or [])}）："
                    f"{problem.get('error')}"
                )
    finance_warmup = warmup.get("finance") or {}
    if finance_warmup.get("enabled"):
        if not finance_warmup.get("executed"):
            lines.append(
                f"- 财务预热（计划）：{finance_warmup.get('requested', 0)} 只代码"
                f"（与 engine._fetch_finance 同参：get_finance(normalize_finance_code(code))，"
                f"periods 默认 {_finance_periods()}）"
            )
            for pool_type, count in (finance_warmup.get("per_pool_requested") or {}).items():
                lines.append(
                    f"  - {pool_type}: {count} 只（{finance_warmup.get('codes_source', {}).get(pool_type, '?')}）"
                )
        else:
            lines.append(
                f"- 财务预热：requested {finance_warmup.get('requested', 0)} / "
                f"ok {finance_warmup.get('ok', 0)} / 降级 {finance_warmup.get('degraded', 0)} / "
                f"失败 {finance_warmup.get('failed', 0)}（耗时 {finance_warmup.get('duration_sec')}s）"
            )
            for problem in (finance_warmup.get("problems") or [])[:10]:
                lines.append(
                    f"  - ⚠️ {problem.get('code')}（{','.join(problem.get('pools') or [])}，"
                    f"{problem.get('status')}）：{problem.get('error')}"
                )
    if summary.get("window"):
        window = summary["window"]
        lines.append(f"- 运行窗口：{window.get('start')} ~ {window.get('end')}（±{window.get('epsilon_sec')}s 容差）")
    planned_reproduce = (summary.get("options") or {}).get("planned_reproduce_command")
    if planned_reproduce:
        lines.append(f"- 复跑（不写 JSON）：`{planned_reproduce}`")
    snapshot = summary.get("snapshot") or {}
    if snapshot.get("enabled"):
        if not snapshot.get("executed"):
            lines.append(
                f"- 数据快照指纹（计划）：每池抽样 {snapshot.get('sample_per_pool')} 只，"
                f"requested {snapshot.get('requested', 0)} 只（datalen={snapshot.get('datalen')}）"
            )
        else:
            fingerprint = snapshot.get("fingerprint") or "未生成"
            lines.append(
                f"- 数据快照指纹：`{fingerprint}`（样本 {snapshot.get('ok', 0)}/{snapshot.get('requested', 0)}，"
                f"complete={snapshot.get('complete')}）"
            )
            previous = snapshot.get("previous") or {}
            if previous.get("checked"):
                state = "不同 ⚠️" if previous.get("changed") else "一致 ✅"
                lines.append(
                    f"  - 与上一份报告（{previous.get('previous_report')}）对比：{state}"
                    f"（{previous.get('previous_fingerprint')} → {previous.get('current_fingerprint')}）"
                )
            elif previous.get("reason"):
                lines.append(f"  - 与上一份报告对比：跳过（{previous.get('reason')}）")
            for sample in snapshot.get("samples") or []:
                if not sample.get("ok"):
                    lines.append(
                        f"  - ⚠️ {sample.get('pool_type')}/{sample.get('code')}：{sample.get('error') or '采样失败'}"
                    )

    runs = summary.get("runs") or []
    if runs:
        lines.append("- 串行执行：")
        for run in runs:
            if summary.get("dry_run"):
                lines.append(f"  - `{run['command']}`")
            else:
                mark = "✅" if run.get("ok") else "❌"
                lines.append(
                    f"  - {run['pool_type']}：{mark} exit={run.get('returncode')} "
                    f"耗时 {run.get('duration_sec')}s" + (f"；{run['error']}" if run.get("error") else "")
                )

    validation = summary.get("validation")
    if validation:
        count = len(validation.get("rows") or [])
        if validation.get("ok"):
            lines.append(f"- 写后校验：✅ 通过（{count} 行策略×池记录，时间窗口/指纹/状态一致）")
        else:
            lines.append(f"- 写后校验：❌ {len(validation.get('violations') or [])} 项违规")
            for problem in validation.get("violations") or []:
                lines.append(f"  - {problem}")
        rows = validation.get("rows") or []
        if rows:
            lines += [
                "",
                "| 策略 | 池 | 状态 | 跨池通过 | 胜率% | 收益% | n | 指纹 | validated_at |",
                "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
            for row in rows:
                win_rate = "-" if row.get("win_rate_pct") is None else f"{row['win_rate_pct']:.2f}"
                total = "-" if row.get("total_return_pct") is None else f"{row['total_return_pct']:+.2f}"
                n_stocks = "-" if row.get("n_stocks") is None else str(row["n_stocks"])
                lines.append(
                    f"| {row['strategy']} | {row['pool_type']} | {row['status']} | "
                    f"{row['cross_pool_verified']} | {win_rate} | {total} "
                    f"| {n_stocks} | {row.get('universe_fingerprint') or '⚠️空'} | {row.get('validated_at') or '⚠️缺失'} |"
                )

    last_bar = summary.get("last_bar")
    if last_bar:
        if not last_bar.get("enabled"):
            lines.append("- 末根抽样：已关闭（--verify-last-bar 0）")
        else:
            matched = last_bar.get("matched", 0)
            checked = last_bar.get("checked", 0)
            mark = "✅" if matched == checked else "⚠️"
            lines.append(f"- 末根抽样：{mark} {matched}/{checked} 匹配 {last_bar.get('expected_date')}")
            for sample in last_bar.get("samples") or []:
                if not sample.get("ok"):
                    lines.append(
                        f"  - {sample['pool_type']}/{sample['code']}：期望 {sample['expected_date']}，"
                        f"实际 {sample.get('actual_date') or '无'}（{sample.get('error') or '不符'}）"
                    )
            for skipped in last_bar.get("skipped") or []:
                lines.append(f"  - 跳过：{skipped}")

    reproduce = summary.get("reproduce")
    if reproduce:
        mark = "✅" if reproduce.get("ok") else "❌"
        mode = "严格：超差即失败" if reproduce.get("strict") else "仅警告：超差不阻断"
        lines.append(
            f"- 复跑一致性（{reproduce['pool_type']} 池，不写 JSON；{mode}）：{mark} "
            f"耗时 {reproduce.get('duration_sec')}s" + (f"；{reproduce['error']}" if reproduce.get("error") else "")
        )
        if reproduce.get("strict"):
            lines.append(
                f"  - 容差判定：within_tolerance={reproduce.get('within_tolerance')}，"
                f"structural_ok={reproduce.get('structural_ok')}"
            )
        for warning in reproduce.get("warnings") or []:
            lines.append(f"  - {warning}")
        for diff in reproduce.get("diffs") or []:
            lines.append(
                f"  - {diff['strategy']}.{diff['metric']}：首轮 {diff['baseline']:.3f} → "
                f"复跑 {diff['reproduced']:.3f}（Δ {diff['delta_pp']:+.3f}pp）"
            )

    rollback = summary.get("rollback")
    if rollback and rollback.get("performed"):
        mark = "✅" if rollback.get("ok") else "❌"
        lines.append(
            f"- 失败回滚：{mark} OOS JSON 已恢复运行前快照"
            + ("" if rollback.get("ok") else f"（{rollback.get('error') or '失败'}）")
        )

    warnings = summary.get("warnings") or []
    for warning in warnings:
        lines.append(f"- 风险：{warning}")
    for note in summary.get("notes") or []:
        lines.append(f"- 说明：{note}")
    if summary.get("report_path"):
        lines.append(f"- 报告：`{summary['report_path']}`")
    lines += [
        "",
        f"结论：{'✅ 通过' if summary.get('exit_code') == 0 else '❌ 未通过'}（exit {summary.get('exit_code')}）",
    ]
    return "\n".join(lines)


def _report_path(report_dir: Path) -> Path:
    """生成 reports/oos_refresh_<timestamp>.json（同秒冲突时加序号）。"""
    stamp = _now_naive().strftime("%Y%m%d_%H%M%S")
    candidate = report_dir / f"oos_refresh_{stamp}.json"
    index = 2
    while candidate.exists():
        candidate = report_dir / f"oos_refresh_{stamp}_{index}.json"
        index += 1
    return candidate


def write_report(path: Path, summary: dict[str, Any]) -> None:
    """原子落盘报告（先写 tmp 再 replace，避免半截文件）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _emit_gate_failure(gate: Any, json_output: bool) -> None:
    """门禁拒绝出口：JSON 模式 stdout 合法 JSON，文本模式提示写 stderr。"""
    message = f"❌ 前置门禁未通过：{gate.reason}。收盘后（>= 15:00 交易日）再跑；确需应急加 --force（报告会标注风险）。"
    if json_output:
        print(
            json.dumps(
                {
                    "tool": "scripts/dev/oos_refresh.py",
                    "error": gate.reason,
                    "error_code": "gate_not_ready",
                    "gate": asdict(gate),
                    "hint": "收盘后（>= 15:00 交易日）再跑；确需应急加 --force（报告会标注风险）",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    print(message, file=sys.stderr, flush=True)
