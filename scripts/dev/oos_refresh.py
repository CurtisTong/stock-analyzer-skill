#!/usr/bin/env python3
"""OOS 双池刷新的一键脚本化入口（2026-11-30 审查第七轮 §18.5-4）。

为什么需要它：第五、六轮 OOS 重跑靠**手工命令 + 两次复跑对账**，踩过这些坑：
收盘后立刻跑拿到受上游 bar 修订影响的半根/旧 bar、两个池被并行任务抢缓存、
写完 `data/strategy_oos_validation.json` 没人校验池级时间戳与宇宙指纹是否真的
更新。本脚本把「门禁 → 串行两池 → 写后校验 → 末根抽样 → 复跑一致性」做成
一条可门禁、可复核的命令（dev 工具，不进 commands.json）。

设计要点（与手工命令的关系见 docs/strategy-validation.md「一键重跑（脚本化）」）：

1. **前置门禁**：默认要求北京时间交易日且 >= 15:00。判定**单源复用**
   ``business.screening_service.after_close_require_date(240)``（与 screener /
   backtest 引擎同一口径），非交易日/盘中拒绝并 exit 2；``--force`` 放行但
   在报告里标注风险（结果可能受盘中半根 bar / 上游修订影响）。
2. **串行两池**：按 ``--pool-types`` 顺序 subprocess 调
   ``scripts/multi_stock_backtest.py --strategies ... --update-validation
   --pool-type <p> -j``，捕获 stdout 必须是纯 JSON、exit code 与耗时；
   **任一池失败立即停止**，不再写第二个池（避免半套 JSON 被误当双池验证）。
3. **写后校验**：读 ``data/strategy_oos_validation.json``，逐策略逐池校验
   `validated_at` 落在本次运行窗口（±ε）、`universe_fingerprint` 非空、
   `validation_status` 合法，并用 ``strategies.oos_validation.evaluate_multi_pool``
   （读侧同一状态机）复核 "oos_verified 必须由池明细支撑"。违规 exit 1。
4. **末根抽样**：``--verify-last-bar N``（默认 5，0 关闭）从两个池各抽 N 只代码，
   ``get_kline(code, 240, 5, require_date=当日)`` 校验末根 = 当日；不匹配默认只
   报告（``--strict`` 才阻断）。取不到池代码则跳过并说明。
5. **复跑一致性**（``--reproduce``）：第一轮完成后对 ``--reproduce-pool`` 再跑一次
   **不带 `--update-validation`** 的回测（CLI 上可行：不传该 flag 就不会写 JSON），
   对比每策略 total_return_pct / win_rate_pct，差异超过 ``--tolerance-pp`` 给警告；
   并在复跑前后对 OOS JSON 做 SHA256 对比，证明第二轮没有写坏验证文件。
   取舍：不做"备份 JSON 后恢复"——那反而可能在失败路径留下半截文件；不写就不需要恢复。
6. **输出**：``-j/--json`` 时 stdout 只有机器可读 JSON（进度一律 stderr），
   默认输出 Markdown 摘要；``--report-dir``（默认 ``reports/``，gitignored）
   落盘 ``oos_refresh_<timestamp>.json`` 供复盘审计。

退出码：0 成功（含 warning）｜1 池失败/写后校验违规/复跑结构失败/--strict 末根不符
｜2 前置门禁拒绝（可用 --force 绕过）。

用法::

    python3 scripts/dev/oos_refresh.py --dry-run          # 只看门禁与将执行的命令
    python3 scripts/dev/oos_refresh.py                    # 16:00 后正式串行两池
    python3 scripts/dev/oos_refresh.py -j --verify-last-bar 5
    python3 scripts/dev/oos_refresh.py --reproduce        # 额外复跑 default 池对账
    python3 scripts/dev/oos_refresh.py --force            # 非收盘后应急（报告标注风险）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = PKG_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from business.screening_service import after_close_require_date  # noqa: E402
from data.config import is_trading_day  # noqa: E402
from dev.clock import market_now, now  # noqa: E402
from strategies import oos_validation as _oos  # noqa: E402
from strategies.oos_validation import evaluate_multi_pool  # noqa: E402

OOS_FILE: Path = _oos.OOS_FILE
BACKTEST_SCRIPT = SCRIPTS_DIR / "multi_stock_backtest.py"

DEFAULT_POOL_TYPES = ("default", "large")
DEFAULT_STRATEGIES = ("balanced", "ma_volume_momentum")
ALLOWED_POOL_TYPES = ("default", "large")
ALLOWED_STATUSES = ("in_sample", "oos_verified")

DEFAULT_REPORT_DIR = "reports"
DEFAULT_VERIFY_LAST_BAR = 5
DEFAULT_TOLERANCE_PP = 0.5
DEFAULT_TIMEOUT_SEC = 1800.0
DEFAULT_WINDOW_EPSILON_SEC = 300.0

# 市场收盘时间（15:00）；与 business.screening_service 的口径保持一致，
# 这里只用于把 after_close_require_date 的 None 翻译成可读拒绝原因。
_MARKET_CLOSE_MINUTE = 15 * 60

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_GATE = 2


# ═══════════════════════════════════════════════════════════════
# 前置门禁
# ═══════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class GateResult:
    """门禁结果。require_date 非空 = 已收盘交易日（末根应为该日）。"""

    ok: bool
    forced: bool
    reason: str
    require_date: Optional[str] = None
    expected_date: str = ""
    warning: str = ""


def check_gate(force: bool = False) -> GateResult:
    """默认要求"北京时间交易日且 >= 15:00"，复用收盘后 require_date 单源。

    判定单源 = ``business.screening_service.after_close_require_date(240)``：
    只有交易日且 >= 15:00 才返回当日日期。这里不重复实现时间/节假日判断，
    只在它返回 None 时读 ``market_now()`` / ``is_trading_day()`` 生成人话原因。

    Args:
        force: True 时非收盘后也放行，但返回 forced=True + warning。

    Returns:
        GateResult；ok=False 时调用方应 exit 2 并提示 ``--force``。
    """
    current = market_now()
    today = current.date().isoformat()
    require_date = after_close_require_date(240)
    if require_date is not None:
        return GateResult(
            ok=True,
            forced=False,
            reason=f"收盘后交易日（北京时间 {current:%H:%M}），末根应为 {require_date}",
            require_date=require_date,
            expected_date=require_date,
        )

    trading = is_trading_day(current.date())
    if not trading:
        reason = f"非交易日（北京时间 {today}），当日没有可校验的收盘 bar"
    elif current.hour * 60 + current.minute < _MARKET_CLOSE_MINUTE:
        reason = f"盘中（北京时间 {current:%H:%M}），收盘后（>= 15:00）才可重跑"
    else:
        reason = "after_close_require_date(240) 未返回当日（收盘后单源判定未通过）"

    if force:
        return GateResult(
            ok=True,
            forced=True,
            reason=reason,
            require_date=None,
            expected_date=today,
            warning=(
                f"⚠️ --force 绕过前置门禁（{reason}）；结果可能受盘中半根 bar / "
                "上游收盘 bar 修订影响，仅用于应急排查"
            ),
        )
    return GateResult(ok=False, forced=False, reason=reason, expected_date=today)


# ═══════════════════════════════════════════════════════════════
# 子进程执行（串行两池）
# ═══════════════════════════════════════════════════════════════


def _python_exe() -> str:
    """当前解释器（保持 venv / 用户 python3 选择一致）。"""
    return sys.executable or "python3"


def build_pool_command(pool_type: str, strategies: tuple[str, ...], *, update_validation: bool = True) -> list[str]:
    """构造单池回测命令。

    写模式（update_validation=True）：``--strategies ... --update-validation
    --pool-type <p> -j``；复跑模式不传 ``--update-validation`` → 不写 JSON。
    """
    cmd = [
        _python_exe(),
        str(BACKTEST_SCRIPT),
        "--strategies",
        ",".join(strategies),
        "--pool-type",
        pool_type,
        "-j",
    ]
    if update_validation:
        cmd.insert(4, "--update-validation")
    return cmd


def _run_subprocess(cmd: list[str], *, timeout_sec: float) -> subprocess.CompletedProcess:
    """subprocess.run 薄封装（测试 monkeypatch 点）。

    cwd 固定仓库根：multi_stock_backtest 的报告路径/缓存路径都相对仓库根。
    """
    return subprocess.run(
        cmd,
        cwd=str(PKG_ROOT),
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )


@dataclass
class PoolRun:
    """单池执行结果（含 stdout JSON 摘要与失败诊断）。"""

    pool_type: str
    command: list[str]
    update_validation: bool = True
    returncode: Optional[int] = None
    duration_sec: float = 0.0
    summary: Optional[dict[str, Any]] = None
    error: str = ""
    stdout_head: str = ""
    stderr_tail: str = ""

    @property
    def ok(self) -> bool:
        return self.error == "" and self.returncode == 0


def _parse_pool_stdout(stdout: str, strategies: tuple[str, ...]) -> tuple[Optional[dict[str, Any]], str]:
    """解析子进程 stdout：必须是纯 JSON，且每个请求策略都有有效指标。"""
    if not stdout.strip():
        return None, "stdout 为空（期望纯 JSON 摘要）"
    try:
        summary = json.loads(stdout)
    except json.JSONDecodeError as exc:
        head = stdout.strip().splitlines()[0][:200] if stdout.strip() else ""
        return None, f"stdout 不是纯 JSON：{exc}（首行 {head!r}）"
    if not isinstance(summary, dict):
        return None, f"stdout JSON 顶层不是对象：{type(summary).__name__}"
    rows = summary.get("strategies")
    if not isinstance(rows, list) or not rows:
        return None, "stdout JSON 缺少 strategies 列表"
    by_name = {row.get("strategy"): row for row in rows if isinstance(row, dict)}
    problems = []
    for name in strategies:
        row = by_name.get(name)
        if row is None:
            problems.append(f"{name} 不在 strategies 中")
        elif row.get("error"):
            problems.append(f"{name} 回测失败：{str(row['error'])[:80]}")
        elif row.get("total_return_pct") is None:
            problems.append(f"{name} 无有效指标（total_return_pct 为 None）")
    if problems:
        return summary, "；".join(problems)
    if summary.get("has_result") is False:
        return summary, "has_result=false（多股票回测无有效结果）"
    return summary, ""


def run_pool(
    pool_type: str,
    strategies: tuple[str, ...],
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    update_validation: bool = True,
) -> PoolRun:
    """跑单池回测：捕获 exit code / 耗时 / stdout 纯 JSON，失败不抛异常。"""
    cmd = build_pool_command(pool_type, strategies, update_validation=update_validation)
    run = PoolRun(pool_type=pool_type, command=cmd, update_validation=update_validation)
    started = time.monotonic()
    try:
        proc = _run_subprocess(cmd, timeout_sec=timeout_sec)
    except subprocess.TimeoutExpired:
        run.duration_sec = round(time.monotonic() - started, 2)
        run.error = f"子进程超时（>{timeout_sec:.0f}s）"
        return run
    except OSError as exc:
        run.duration_sec = round(time.monotonic() - started, 2)
        run.error = f"子进程启动失败：{type(exc).__name__}: {exc}"
        return run

    run.duration_sec = round(time.monotonic() - started, 2)
    run.returncode = proc.returncode
    run.stdout_head = (proc.stdout or "").strip()[:300]
    run.stderr_tail = (proc.stderr or "").strip()[-800:]
    summary, parse_error = _parse_pool_stdout(proc.stdout or "", strategies)
    run.summary = summary
    if proc.returncode != 0:
        run.error = f"exit code {proc.returncode}"
        if proc.stderr:
            run.error += f"；stderr 尾部：{run.stderr_tail[-300:]}"
    elif parse_error:
        run.error = parse_error
    return run


def execute_round(
    pool_types: tuple[str, ...],
    strategies: tuple[str, ...],
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    dry_run: bool = False,
) -> list[PoolRun]:
    """按顺序串行跑各池；**任一池失败立即停止**（不继续写下一池）。"""
    runs: list[PoolRun] = []
    for pool_type in pool_types:
        if dry_run:
            runs.append(PoolRun(pool_type=pool_type, command=build_pool_command(pool_type, strategies)))
            continue
        run = run_pool(pool_type, strategies, timeout_sec=timeout_sec)
        runs.append(run)
        if not run.ok:
            break
    return runs


# ═══════════════════════════════════════════════════════════════
# 写后校验（读 data/strategy_oos_validation.json）
# ═══════════════════════════════════════════════════════════════


@dataclass
class PoolRow:
    """写后校验里的"每策略每池"关键指标行。"""

    strategy: str
    pool_type: str
    status: str
    validated_at: str
    universe_fingerprint: str
    win_rate_pct: Optional[float] = None
    n_stocks: Optional[int] = None
    total_return_pct: Optional[float] = None


@dataclass
class ValidationReport:
    """写后校验结果：rows 供输出表格，violations 非空即 exit 1。"""

    rows: list[PoolRow] = field(default_factory=list)
    violations: list[str] = field(default_factory=list)
    statuses: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.violations


def _to_naive_local(value: datetime) -> datetime:
    """把 datetime 归一成本机 naive 墙上钟（与 save_oos_result 的写入口径一致）。"""
    if value.tzinfo is None:
        return value
    return value.astimezone().replace(tzinfo=None)


def _now_naive() -> datetime:
    """当前本机 naive 时间（测试可 monkeypatch ``now``）。"""
    return _to_naive_local(now())


def _parse_validated_at(value: Any) -> Optional[datetime]:
    """解析池级/顶层时间戳（兼容 Z / 带时区 / naive）；失败返回 None。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return _to_naive_local(parsed)


def _as_number(value: Any, *, integer: bool = False) -> Optional[float | int]:
    """JSON 数值字段宽容解析；None/非法 → None（不填 0，避免假指标）。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = int(value) if integer else float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number


def _check_window(
    ts: Optional[datetime],
    *,
    window_start: datetime,
    window_end: datetime,
    epsilon_sec: float,
) -> str:
    """时间戳是否落在 [start-ε, end+ε]；返回空串 = 通过，否则返回问题描述。"""
    if ts is None:
        return "缺少可解析的 validated_at"
    low = window_start.timestamp() - epsilon_sec
    high = window_end.timestamp() + epsilon_sec
    if ts.timestamp() < low:
        return f"validated_at={ts.isoformat(timespec='seconds')} 早于本次运行开始（疑似旧结果未刷新）"
    if ts.timestamp() > high:
        return f"validated_at={ts.isoformat(timespec='seconds')} 晚于本次运行结束（时钟/未来时间异常）"
    return ""


def validate_oos_file(
    oos_path: Path,
    *,
    strategies: tuple[str, ...],
    pool_types: tuple[str, ...],
    window_start: datetime,
    window_end: datetime,
    epsilon_sec: float = DEFAULT_WINDOW_EPSILON_SEC,
) -> ValidationReport:
    """写后校验：池级时间戳/指纹/状态合法性 + 与池明细的一致性。

    校验项（对应 §18.5-4 的三个坑）：
    1. 每个请求策略的每个请求池都有 ``validated_at``，且落在本次运行窗口内
       （防"写后未刷新，读到上一轮旧结果"）；
    2. 每个池 ``universe_fingerprint`` 非空（防"双池指纹缺失 → 独立性失效"）；
    3. ``validation_status`` ∈ {in_sample, oos_verified}；且用读侧同一状态机
       ``evaluate_multi_pool`` 复核：oos_verified 必须由两池明细支撑，
       池明细已达标却记录 in_sample 也视为写侧不一致。

    Args:
        oos_path: 待校验 JSON 路径（测试注入 tmp_path）。
        strategies: 本次运行的策略名元组。
        pool_types: 本次运行的池类型元组（顺序即期望顺序）。
        window_start/window_end: 本次运行窗口（naive 本机时间）。
        epsilon_sec: 窗口容差（秒），默认 300s。

    Returns:
        ValidationReport（rows 为表格行，violations 为问题列表）。
    """
    report = ValidationReport()
    try:
        raw = oos_path.read_text(encoding="utf-8")
    except OSError as exc:
        report.violations.append(f"无法读取 {oos_path}：{type(exc).__name__}: {exc}")
        return report
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        report.violations.append(f"{oos_path.name} 不是合法 JSON：{exc}")
        return report
    if not isinstance(data, dict):
        report.violations.append(f"{oos_path.name} 顶层不是对象（{type(data).__name__}）")
        return report

    for strategy in strategies:
        entry = data.get(strategy)
        if not isinstance(entry, dict):
            report.violations.append(f"[{strategy}] JSON 中缺少该策略记录（写侧未覆盖）")
            continue

        status = entry.get("validation_status")
        if status not in ALLOWED_STATUSES:
            report.violations.append(f"[{strategy}] validation_status 非法：{status!r}（只允许 {ALLOWED_STATUSES}）")
        else:
            report.statuses[strategy] = status

        top_ts = _parse_validated_at(entry.get("validated_at"))
        top_problem = _check_window(top_ts, window_start=window_start, window_end=window_end, epsilon_sec=epsilon_sec)
        if top_problem:
            report.violations.append(f"[{strategy}] 顶层 {top_problem}")

        pools = entry.get("pools")
        if not isinstance(pools, dict):
            report.violations.append(f"[{strategy}] 缺少 pools 嵌套结构（无法做双池联合判定）")
            continue

        pool_results: dict[str, tuple[float, int, float]] = {}
        fingerprints: dict[str, str] = {}
        timestamps: dict[str, Any] = {}
        for pool_type in pool_types:
            detail = pools.get(pool_type)
            if not isinstance(detail, dict):
                report.violations.append(f"[{strategy}/{pool_type}] 缺少该池记录（本次未写入）")
                continue
            fingerprint = detail.get("universe_fingerprint")
            fp_text = fingerprint.strip() if isinstance(fingerprint, str) else ""
            win_rate = _as_number(detail.get("win_rate_pct"))
            n_stocks = _as_number(detail.get("n_stocks"), integer=True)
            total_return = _as_number(detail.get("total_return_pct"))
            ts_raw = detail.get("validated_at")
            ts = _parse_validated_at(ts_raw)
            report.rows.append(
                PoolRow(
                    strategy=strategy,
                    pool_type=pool_type,
                    status=str(status),
                    validated_at=ts_raw if isinstance(ts_raw, str) else "",
                    universe_fingerprint=fp_text,
                    win_rate_pct=float(win_rate) if win_rate is not None else None,
                    n_stocks=int(n_stocks) if n_stocks is not None else None,
                    total_return_pct=float(total_return) if total_return is not None else None,
                )
            )

            ts_problem = _check_window(ts, window_start=window_start, window_end=window_end, epsilon_sec=epsilon_sec)
            if ts_problem:
                report.violations.append(f"[{strategy}/{pool_type}] {ts_problem}")
            if not fp_text:
                report.violations.append(f"[{strategy}/{pool_type}] universe_fingerprint 为空（双池独立性无法审计）")
            if win_rate is None or n_stocks is None or total_return is None:
                report.violations.append(
                    f"[{strategy}/{pool_type}] 池指标缺失（win_rate/n_stocks/total_return 需齐全）"
                )
                continue
            pool_results[pool_type] = (float(win_rate), int(n_stocks), float(total_return))
            fingerprints[pool_type] = fp_text
            timestamps[pool_type] = ts_raw

        # 状态与池明细的粗一致性：直接复用读侧状态机（阈值/指纹/TTL 单源）
        if status in ALLOWED_STATUSES and len(pool_results) == len(pool_types):
            recomputed, note = evaluate_multi_pool(pool_results, fingerprints, timestamps)
            if status == "oos_verified" and recomputed != "oos_verified":
                report.violations.append(
                    f"[{strategy}] validation_status=oos_verified 但池明细不支撑：{note}（阈值/指纹/时间戳需复跑）"
                )
            elif status == "in_sample" and recomputed == "oos_verified":
                report.violations.append(
                    f"[{strategy}] 记录 in_sample 但池明细已满足 oos_verified（写侧状态不一致）：{note}"
                )
    return report


# ═══════════════════════════════════════════════════════════════
# 末根抽样校验
# ═══════════════════════════════════════════════════════════════


@dataclass
class LastBarSample:
    pool_type: str
    code: str
    expected_date: str
    actual_date: str = ""
    ok: bool = False
    error: str = ""


@dataclass
class LastBarReport:
    enabled: bool
    expected_date: str
    rows: list[LastBarSample] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def checked(self) -> int:
        return len(self.rows)

    @property
    def mismatches(self) -> list[LastBarSample]:
        return [row for row in self.rows if not row.ok]


def _load_sector_codes() -> list[str]:
    """default 池代码：scripts/data/sector_stocks.json 全量（14 板块 × ~20）。"""
    path = SCRIPTS_DIR / "data" / "sector_stocks.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    codes: list[str] = []
    for value in data.values():
        if isinstance(value, list):
            codes.extend(str(code) for code in value if isinstance(code, str))
    return sorted(set(codes))


def _load_csi300_codes() -> list[str]:
    """兜底代码源：scripts/data/csi300_stocks.json 的 constituents。"""
    path = SCRIPTS_DIR / "data" / "csi300_stocks.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    constituents = data.get("constituents") if isinstance(data, dict) else None
    if not isinstance(constituents, list):
        return []
    return sorted({str(code) for code in constituents if isinstance(code, str)})


def load_pool_codes(pool_type: str) -> tuple[list[str], str]:
    """加载抽样用池代码，返回 (codes, 来源说明)；取不到返回 ([], 原因)。

    large 池优先复用 ``multi_stock_backtest.DEFAULT_CODES``（与真实回测同一
    股票池单源），default 池读 sector 池文件；两者都失败时兜底 csi300 名单。
    """
    if pool_type == "large":
        try:
            from multi_stock_backtest import DEFAULT_CODES

            codes = sorted({str(code) for code in DEFAULT_CODES})
            if codes:
                return codes, "multi_stock_backtest.DEFAULT_CODES"
        except (ImportError, AttributeError) as exc:
            fallback_reason = f"multi_stock_backtest.DEFAULT_CODES 不可用（{type(exc).__name__}）"
        else:
            fallback_reason = "multi_stock_backtest.DEFAULT_CODES 为空"
    else:
        codes = _load_sector_codes()
        if codes:
            return codes, "scripts/data/sector_stocks.json"
        fallback_reason = "scripts/data/sector_stocks.json 为空或不可读"

    csi = _load_csi300_codes()
    if csi:
        return csi, f"scripts/data/csi300_stocks.json（{fallback_reason}）"
    return [], f"取不到 {pool_type} 池代码（{fallback_reason}，csi300 名单也不可用）"


def sample_codes(codes: list[str], n: int) -> list[str]:
    """确定性等距抽样（跨板块均匀覆盖，不依赖随机种子）。"""
    unique = sorted(set(codes))
    if n <= 0 or not unique:
        return []
    if n >= len(unique):
        return unique
    step = len(unique) / n
    sampled = [unique[int(i * step)] for i in range(n)]
    return list(dict.fromkeys(sampled))


def _get_kline(code: str, scale: int, datalen: int, require_date: Optional[str]) -> list[Any]:
    """get_kline 薄封装（测试 monkeypatch 点，避免真实联网/长回测）。"""
    from data import get_kline

    return get_kline(code, scale, datalen, require_date=require_date)


def verify_last_bars(
    *,
    pool_types: tuple[str, ...],
    n: int,
    expected_date: str,
    require_date: Optional[str],
) -> LastBarReport:
    """从每个池抽 N 只代码校验末根日期 = 当日（--verify-last-bar 0 时关闭）。"""
    report = LastBarReport(enabled=n > 0, expected_date=expected_date)
    if n <= 0:
        return report
    for pool_type in pool_types:
        codes, source = load_pool_codes(pool_type)
        if not codes:
            report.skipped.append(f"{pool_type}: {source}")
            continue
        for code in sample_codes(codes, n):
            sample = LastBarSample(pool_type=pool_type, code=code, expected_date=expected_date)
            try:
                bars = _get_kline(code, 240, 5, require_date)
            except Exception as exc:
                # 抽样是诊断项：单票失败不阻断主流程，但必须留痕（CI silent-except 门禁）
                from common.exceptions.silent_fallback import log_silent_fallback

                log_silent_fallback("dev.oos_refresh.verify_last_bars", exc)
                sample.error = f"{type(exc).__name__}: {exc}"
            else:
                sample.actual_date = str(getattr(bars[-1], "day", "")) if bars else ""
                sample.ok = sample.actual_date == expected_date
                if not sample.ok and not sample.error:
                    sample.error = "末根日期与当日不符" if sample.actual_date else "K 线为空"
            report.rows.append(sample)
    return report


# ═══════════════════════════════════════════════════════════════
# 复跑一致性（第二轮不写 JSON）
# ═══════════════════════════════════════════════════════════════


@dataclass
class ReproduceResult:
    """第二轮复跑结果：与第一轮同池指标对比 + JSON 是否被意外改写。"""

    pool_type: str
    command: list[str]
    returncode: Optional[int] = None
    duration_sec: float = 0.0
    diffs: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    json_changed: bool = False

    @property
    def ok(self) -> bool:
        return self.error == "" and not self.json_changed


_COMPARE_METRICS = ("total_return_pct", "win_rate_pct")


def compare_round_metrics(
    baseline: dict[str, Any],
    reproduced: dict[str, Any],
    strategies: tuple[str, ...],
    tolerance_pp: float,
) -> tuple[list[dict[str, Any]], list[str], str]:
    """对比两轮 stdout JSON 的策略指标，返回 (diffs, warnings, error)。

    差异单位 = 百分点（两个指标本身都是 %）；|Δ| > tolerance_pp 只警告不阻断。
    """
    baseline_rows = {row.get("strategy"): row for row in baseline.get("strategies") or [] if isinstance(row, dict)}
    reproduced_rows = {row.get("strategy"): row for row in reproduced.get("strategies") or [] if isinstance(row, dict)}
    diffs: list[dict[str, Any]] = []
    warnings: list[str] = []
    for strategy in strategies:
        first = baseline_rows.get(strategy)
        second = reproduced_rows.get(strategy)
        if first is None or second is None:
            return diffs, warnings, f"{strategy} 在两轮 stdout 中缺行，无法对比复跑一致性"
        for metric in _COMPARE_METRICS:
            a = _as_number(first.get(metric))
            b = _as_number(second.get(metric))
            if a is None or b is None:
                return diffs, warnings, f"{strategy}.{metric} 缺失（首轮 {a!r} / 复跑 {b!r}）"
            delta = round(float(b) - float(a), 4)
            within = abs(delta) <= tolerance_pp
            diffs.append(
                {
                    "strategy": strategy,
                    "metric": metric,
                    "baseline": float(a),
                    "reproduced": float(b),
                    "delta_pp": delta,
                    "within_tolerance": within,
                }
            )
            if not within:
                warnings.append(
                    f"⚠️ {strategy}.{metric} 复跑差异 {delta:+.3f}pp 超出容差 ±{tolerance_pp}pp"
                    f"（首轮 {float(a):.3f} / 复跑 {float(b):.3f}）"
                )
    return diffs, warnings, ""


def _file_sha256(path: Path) -> Optional[str]:
    """文件内容 SHA256；不存在/不可读返回 None。"""
    try:
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


# ═══════════════════════════════════════════════════════════════
# 失败回滚（运行前 OOS JSON 快照）
# ═══════════════════════════════════════════════════════════════


@dataclass(frozen=True)
class OosSnapshot:
    """运行前 OOS JSON 快照；existed=False 表示运行前文件不存在。"""

    existed: bool
    data: bytes = b""
    sha256: str = ""


@dataclass
class RollbackResult:
    """失败路径回滚结果（是否执行 / 是否成功 / 前后 SHA256）。"""

    performed: bool = False
    reason: str = ""
    pre_run_sha256: str = ""
    post_rollback_sha256: str = ""
    ok: bool = False
    error: str = ""


def snapshot_oos_file(path: Path) -> OosSnapshot:
    """读取运行前 OOS JSON 快照（失败路径回滚用）。

    为什么需要（2026-12-01 第八轮真实首跑暴露）：写侧
    ``multi_stock_backtest.py --update-validation`` 在**子进程内部**先打印 JSON
    摘要、后写 ``data/strategy_oos_validation.json``；当某策略回测失败
    （``total_return_pct`` 全 None）时写侧仍会按 0 值 + 请求股票数落盘（实测
    balanced 失败后 default 池被写成 0.0 胜率 / n=227，而真实入池为 224）。
    门禁脚本发现"池失败"时子进程已经写完——没有快照就会把半套/无效池记录留在
    git tracked 文件里，下一轮读到脏数据。运行前留一份内存快照，失败时回滚。
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return OosSnapshot(existed=False)
    except OSError as exc:
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("dev.oos_refresh.snapshot_oos_file", exc)
        return OosSnapshot(existed=False)
    return OosSnapshot(existed=True, data=data, sha256=hashlib.sha256(data).hexdigest())


def restore_oos_file(path: Path, snapshot: OosSnapshot) -> RollbackResult:
    """把 OOS JSON 回滚到运行前内容（原子写；运行前不存在则删除本次写入）。"""
    result = RollbackResult(performed=True, pre_run_sha256=snapshot.sha256)
    try:
        if snapshot.existed:
            tmp = path.with_suffix(path.suffix + ".rollback.tmp")
            tmp.write_bytes(snapshot.data)
            tmp.replace(path)
        else:
            path.unlink(missing_ok=True)
    except OSError as exc:
        result.error = f"{type(exc).__name__}: {exc}"
        return result

    current = _file_sha256(path)
    result.post_rollback_sha256 = current or ""
    if snapshot.existed:
        result.ok = current == snapshot.sha256
    else:
        result.ok = current is None
    if not result.ok:
        result.error = "回滚后 SHA256 与运行前快照不一致"
    return result


def run_reproduce(
    pool_type: str,
    strategies: tuple[str, ...],
    baseline_summary: dict[str, Any],
    *,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    tolerance_pp: float = DEFAULT_TOLERANCE_PP,
    oos_path: Optional[Path] = None,
) -> ReproduceResult:
    """对指定池复跑一次（不带 --update-validation），对比指标且证明 JSON 未被改写。"""
    path = OOS_FILE if oos_path is None else oos_path
    result = ReproduceResult(
        pool_type=pool_type,
        command=build_pool_command(pool_type, strategies, update_validation=False),
    )
    before = _file_sha256(path)
    started = time.monotonic()
    try:
        proc = _run_subprocess(result.command, timeout_sec=timeout_sec)
    except subprocess.TimeoutExpired:
        result.duration_sec = round(time.monotonic() - started, 2)
        result.error = f"复跑子进程超时（>{timeout_sec:.0f}s）"
        return result
    except OSError as exc:
        result.duration_sec = round(time.monotonic() - started, 2)
        result.error = f"复跑子进程启动失败：{type(exc).__name__}: {exc}"
        return result
    result.duration_sec = round(time.monotonic() - started, 2)
    result.returncode = proc.returncode

    after = _file_sha256(path)
    if before is not None and after is not None and before != after:
        result.json_changed = True
        result.error = "复跑未带 --update-validation 却改写了 OOS JSON（写侧行为异常）"
        return result
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip()[-300:]
        result.error = f"复跑 exit code {proc.returncode}；stderr 尾部：{tail}"
        return result
    summary, parse_error = _parse_pool_stdout(proc.stdout or "", strategies)
    if parse_error or summary is None:
        result.error = f"复跑 stdout 不是纯 JSON：{parse_error}"
        return result
    diffs, warnings, compare_error = compare_round_metrics(baseline_summary, summary, strategies, tolerance_pp)
    result.diffs = diffs
    result.warnings = warnings
    result.error = compare_error
    return result


# ═══════════════════════════════════════════════════════════════
# 汇总输出 / 报告
# ═══════════════════════════════════════════════════════════════


def _progress(message: str) -> None:
    """进度一律走 stderr，保证 -j 模式 stdout 只有 JSON。"""
    print(message, file=sys.stderr, flush=True)


def _relative(path: Path) -> str:
    """报告路径尽量相对仓库根展示；越界时回退绝对路径。"""
    try:
        return str(path.relative_to(PKG_ROOT))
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


def build_summary(
    *,
    gate: GateResult,
    pool_types: tuple[str, ...],
    strategies: tuple[str, ...],
    dry_run: bool,
    runs: list[PoolRun],
    validation: Optional[ValidationReport],
    last_bar: Optional[LastBarReport],
    reproduce: Optional[ReproduceResult],
    warnings: list[str],
    notes: list[str],
    exit_code: int,
    verify_last_bar: int = 0,
    reproduce_pool: Optional[str] = None,
    planned_reproduce_command: Optional[list[str]] = None,
    window: Optional[dict[str, Any]] = None,
    report_path: Optional[Path] = None,
    rollback: Optional[RollbackResult] = None,
) -> dict[str, Any]:
    """构造机器可读摘要（-j stdout / 报告文件共用同一结构）。"""
    return {
        "tool": "scripts/dev/oos_refresh.py",
        "generated_at": _now_naive().isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "gate": asdict(gate),
        "options": {
            "pool_types": list(pool_types),
            "strategies": list(strategies),
            "verify_last_bar": verify_last_bar,
            "reproduce": reproduce is not None or planned_reproduce_command is not None,
            "reproduce_pool": reproduce.pool_type if reproduce else reproduce_pool,
            "planned_reproduce_command": (
                _display_command(planned_reproduce_command) if planned_reproduce_command else None
            ),
        },
        "window": window,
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
                "ok": reproduce.ok,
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
    if summary.get("window"):
        window = summary["window"]
        lines.append(f"- 运行窗口：{window.get('start')} ~ {window.get('end')}（±{window.get('epsilon_sec')}s 容差）")
    planned_reproduce = (summary.get("options") or {}).get("planned_reproduce_command")
    if planned_reproduce:
        lines.append(f"- 复跑（不写 JSON）：`{planned_reproduce}`")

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
                "| 策略 | 池 | 状态 | 胜率% | 收益% | n | 指纹 | validated_at |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |",
            ]
            for row in rows:
                win_rate = "-" if row.get("win_rate_pct") is None else f"{row['win_rate_pct']:.2f}"
                total = "-" if row.get("total_return_pct") is None else f"{row['total_return_pct']:+.2f}"
                n_stocks = "-" if row.get("n_stocks") is None else str(row["n_stocks"])
                lines.append(
                    f"| {row['strategy']} | {row['pool_type']} | {row['status']} | {win_rate} | {total} "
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
        lines.append(
            f"- 复跑一致性（{reproduce['pool_type']} 池，不写 JSON）：{mark} "
            f"耗时 {reproduce.get('duration_sec')}s" + (f"；{reproduce['error']}" if reproduce.get("error") else "")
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


def _emit_gate_failure(gate: GateResult, json_output: bool) -> None:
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


# ═══════════════════════════════════════════════════════════════
# CLI
# ═══════════════════════════════════════════════════════════════


def _split_csv(raw: str) -> tuple[str, ...]:
    """逗号分隔参数 → 去空去重元组（保持输入顺序）。"""
    return tuple(dict.fromkeys(part.strip() for part in raw.split(",") if part.strip()))


def build_parser() -> argparse.ArgumentParser:
    """构造 argparse（dev 工具，不进 commands.json；参数见模块 docstring）。"""
    parser = argparse.ArgumentParser(
        description="OOS 双池刷新一键入口：门禁 → 串行两池 → 写后校验 → 末根抽样 → 复跑一致性",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 scripts/dev/oos_refresh.py --dry-run\n"
            "  python3 scripts/dev/oos_refresh.py\n"
            "  python3 scripts/dev/oos_refresh.py -j --verify-last-bar 5\n"
            "  python3 scripts/dev/oos_refresh.py --reproduce --tolerance-pp 0.5\n"
        ),
    )
    parser.add_argument(
        "--pool-types",
        default=",".join(DEFAULT_POOL_TYPES),
        help=f"逗号分隔池类型（可选 {', '.join(ALLOWED_POOL_TYPES)}；默认 {','.join(DEFAULT_POOL_TYPES)}）",
    )
    parser.add_argument(
        "--strategies",
        default=",".join(DEFAULT_STRATEGIES),
        help=f"逗号分隔策略列表（默认 {','.join(DEFAULT_STRATEGIES)}）",
    )
    parser.add_argument("--force", action="store_true", help="绕过收盘后门禁（非交易日/盘中运行，报告标注风险）")
    parser.add_argument("--dry-run", action="store_true", help="只打印门禁与将执行的命令，不跑子进程、不写报告")
    parser.add_argument(
        "-j", "--json", action="store_true", dest="json_output", help="stdout 输出纯 JSON 摘要（进度走 stderr）"
    )
    parser.add_argument(
        "--verify-last-bar",
        type=int,
        default=DEFAULT_VERIFY_LAST_BAR,
        metavar="N",
        help=f"每池抽样 N 只代码校验末根=当日（默认 {DEFAULT_VERIFY_LAST_BAR}；0=关闭）",
    )
    parser.add_argument("--strict", action="store_true", help="末根抽样不匹配时 exit 1（默认只报告不阻断）")
    parser.add_argument(
        "--reproduce", action="store_true", help="第一轮后对 --reproduce-pool 再跑一次（不写 JSON）并对比指标"
    )
    parser.add_argument("--reproduce-pool", default="default", help="复跑对比的池类型（默认 default）")
    parser.add_argument(
        "--tolerance-pp",
        type=float,
        default=DEFAULT_TOLERANCE_PP,
        metavar="PP",
        help=f"复跑指标容差（百分点，默认 {DEFAULT_TOLERANCE_PP}）",
    )
    parser.add_argument(
        "--report-dir",
        default=DEFAULT_REPORT_DIR,
        help=f"报告落盘目录（默认 {DEFAULT_REPORT_DIR}/，gitignored）",
    )
    parser.add_argument(
        "--timeout-sec",
        type=float,
        default=DEFAULT_TIMEOUT_SEC,
        metavar="SEC",
        help=f"单池子进程超时（默认 {DEFAULT_TIMEOUT_SEC:.0f}s）",
    )
    parser.add_argument(
        "--window-epsilon-sec",
        type=float,
        default=DEFAULT_WINDOW_EPSILON_SEC,
        metavar="SEC",
        help=f"写后校验时间窗口容差（默认 {DEFAULT_WINDOW_EPSILON_SEC:.0f}s）",
    )
    return parser


def _parse_cli_args(
    argv: Optional[list[str]],
) -> tuple[argparse.Namespace, tuple[str, ...], tuple[str, ...]]:
    """解析并校验 CLI 参数（非法值走 argparse.error → exit 2）。"""
    parser = build_parser()
    args = parser.parse_args(argv)

    pool_types = _split_csv(args.pool_types)
    invalid = [pool for pool in pool_types if pool not in ALLOWED_POOL_TYPES]
    if not pool_types or invalid:
        parser.error(f"--pool-types 非法：{args.pool_types!r}（只允许 {', '.join(ALLOWED_POOL_TYPES)}）")
    strategies = _split_csv(args.strategies)
    if not strategies:
        parser.error("--strategies 不能为空")
    if args.verify_last_bar < 0:
        parser.error("--verify-last-bar 必须 >= 0")
    if args.tolerance_pp < 0:
        parser.error("--tolerance-pp 必须 >= 0")
    if args.timeout_sec <= 0:
        parser.error("--timeout-sec 必须 > 0")
    if args.window_epsilon_sec < 0:
        parser.error("--window-epsilon-sec 必须 >= 0")
    if args.reproduce and args.reproduce_pool not in pool_types:
        parser.error(f"--reproduce-pool={args.reproduce_pool!r} 不在 --pool-types 中")

    return args, pool_types, strategies


def main(argv: Optional[list[str]] = None) -> int:
    """主流程：返回进程退出码（0 成功 / 1 失败 / 2 门禁拒绝）。"""
    try:
        args, pool_types, strategies = _parse_cli_args(argv)
    except SystemExit as exc:  # argparse 参数错误（exit 2）
        return int(exc.code or EXIT_GATE)

    json_output: bool = bool(args.json_output)

    gate = check_gate(force=bool(args.force))
    _progress(f"🚪 门禁：{'✅ ' if gate.ok else '❌ '}{gate.reason}")
    if not gate.ok:
        _emit_gate_failure(gate, json_output)
        return EXIT_GATE

    warnings: list[str] = []
    if gate.warning:
        warnings.append(gate.warning)
        _progress(gate.warning)

    if args.dry_run:
        runs = execute_round(pool_types, strategies, dry_run=True)
        _progress("🧪 dry-run：不执行子进程、不写报告")
        for run in runs:
            _progress(f"   {run.pool_type}: {_display_command(run.command)}")
        reproduce_cmd: Optional[list[str]] = None
        if args.reproduce:
            reproduce_cmd = build_pool_command(args.reproduce_pool, strategies, update_validation=False)
            _progress(f"   复跑（不写 JSON）: {_display_command(reproduce_cmd)}")
        summary = build_summary(
            gate=gate,
            pool_types=pool_types,
            strategies=strategies,
            dry_run=True,
            runs=runs,
            validation=None,
            last_bar=None,
            reproduce=None,
            warnings=warnings,
            notes=["dry-run：未执行子进程、未校验 JSON、未落盘报告"],
            exit_code=EXIT_OK,
            verify_last_bar=int(args.verify_last_bar),
            reproduce_pool=args.reproduce_pool if args.reproduce else None,
            planned_reproduce_command=reproduce_cmd,
        )
        _print_summary(summary, json_output)
        return EXIT_OK

    report_dir = Path(args.report_dir)
    if not report_dir.is_absolute():
        report_dir = PKG_ROOT / report_dir
    report_path = _report_path(report_dir)
    # 2026-12-01 第八轮真实首跑暴露：写侧 --update-validation 在子进程内先打印
    # JSON、后写 tracked OOS JSON；池失败时仍可能写入半套/无效池记录。运行前
    # 留内存快照，失败路径回滚，避免把脏数据留给下一轮读取。
    oos_snapshot = snapshot_oos_file(OOS_FILE)

    window_start = _now_naive()
    _progress(f"⏱️  运行窗口起点：{window_start.isoformat(timespec='seconds')}")
    runs = execute_round(pool_types, strategies, timeout_sec=float(args.timeout_sec))
    window_end = _now_naive()
    _progress(
        f"⏱️  运行窗口终点：{window_end.isoformat(timespec='seconds')}（总耗时 {sum(r.duration_sec for r in runs):.1f}s）"
    )
    all_pools_ok = all(run.ok for run in runs)
    notes: list[str] = []
    if not all_pools_ok:
        completed = [run.pool_type for run in runs if run.ok]
        failed = next((run for run in runs if not run.ok), None)
        notes.append(
            f"串行在 {failed.pool_type if failed else '?'} 池失败后停止；已完成池：{', '.join(completed) or '无'}"
        )

    validation: Optional[ValidationReport] = None
    last_bar: Optional[LastBarReport] = None
    reproduce: Optional[ReproduceResult] = None

    if not all_pools_ok:
        notes.append("池执行失败，跳过写后校验/末根抽样/复跑（避免在半套结果上给出通过结论）")
    else:
        validation = validate_oos_file(
            OOS_FILE,
            strategies=strategies,
            pool_types=pool_types,
            window_start=window_start,
            window_end=window_end,
            epsilon_sec=float(args.window_epsilon_sec),
        )
        if validation.ok:
            _progress(f"✅ 写后校验通过（{len(validation.rows)} 行策略×池）")
        else:
            _progress(f"❌ 写后校验 {len(validation.violations)} 项违规：")
            for problem in validation.violations:
                _progress(f"   - {problem}")

        if validation.ok:
            if args.verify_last_bar > 0:
                expected_date = gate.require_date or gate.expected_date
                _progress(f"🔍 末根抽样：每池 {args.verify_last_bar} 只，期望末根 {expected_date}")
                last_bar = verify_last_bars(
                    pool_types=pool_types,
                    n=int(args.verify_last_bar),
                    expected_date=expected_date,
                    require_date=expected_date,
                )
                for sample in last_bar.mismatches:
                    _progress(
                        f"   ⚠️ {sample.pool_type}/{sample.code}: 期望 {sample.expected_date}，"
                        f"实际 {sample.actual_date or '无'}（{sample.error or '不符'}）"
                    )
                for skipped in last_bar.skipped:
                    _progress(f"   ⏭️ 跳过：{skipped}")
            else:
                _progress("🔍 末根抽样：已关闭（--verify-last-bar 0）")
                last_bar = LastBarReport(enabled=False, expected_date=gate.require_date or gate.expected_date)

            if args.reproduce:
                skip_reproduce = bool(last_bar and args.strict and last_bar.mismatches)
                if skip_reproduce:
                    notes.append("末根抽样不符且 --strict，跳过复跑")
                else:
                    first_run = next((run for run in runs if run.pool_type == args.reproduce_pool), None)
                    if first_run is None or first_run.summary is None:
                        notes.append(f"--reproduce-pool={args.reproduce_pool} 无第一轮结果，跳过复跑")
                    else:
                        _progress(
                            f"🔁 复跑 {args.reproduce_pool} 池做一致性对比（不写 JSON，"
                            f"容差 ±{args.tolerance_pp}pp）"
                        )
                        reproduce = run_reproduce(
                            args.reproduce_pool,
                            strategies,
                            first_run.summary,
                            timeout_sec=float(args.timeout_sec),
                            tolerance_pp=float(args.tolerance_pp),
                            oos_path=OOS_FILE,
                        )
                        for warning in reproduce.warnings:
                            _progress(f"   {warning}")
                        if reproduce.error:
                            _progress(f"   ❌ {reproduce.error}")
                        else:
                            _progress(f"   {'✅' if reproduce.ok else '⚠️'} 复跑一致性检查完成")
        else:
            notes.append("写后校验未通过，跳过末根抽样/复跑（先修数据再验证末根）")

    # 终态判定
    exit_code = EXIT_OK
    failure_reasons: list[str] = []
    if not all_pools_ok:
        exit_code = EXIT_FAILED
        failure_reasons.append("存在池执行失败")
    elif validation is not None and not validation.ok:
        exit_code = EXIT_FAILED
        failure_reasons.append("写后校验违规")
    if reproduce is not None and (not reproduce.ok):
        exit_code = EXIT_FAILED
        failure_reasons.append("复跑一致性失败")
    if last_bar is not None and args.strict and last_bar.mismatches:
        exit_code = EXIT_FAILED
        failure_reasons.append(f"--strict：末根抽样 {len(last_bar.mismatches)} 只不符")
    if exit_code == EXIT_FAILED:
        notes.append("未通过原因：" + "；".join(failure_reasons))

    # 失败路径回滚 OOS JSON（快照在运行前采集；成功路径不回滚）
    rollback: Optional[RollbackResult] = None
    if exit_code != EXIT_OK:
        rollback = restore_oos_file(OOS_FILE, oos_snapshot)
        if rollback.ok:
            notes.append("已回滚 data/strategy_oos_validation.json 到运行前快照（失败路径不留半套结果）")
            _progress("🧯 已回滚 OOS JSON 到运行前快照")
        else:
            exit_code = EXIT_FAILED
            failure_reasons.append(f"OOS JSON 回滚失败：{rollback.error}")
            notes.append(f"⚠️ OOS JSON 回滚失败：{rollback.error}")
            _progress(f"❌ OOS JSON 回滚失败：{rollback.error}")

    window = {
        "start": window_start.isoformat(timespec="seconds"),
        "end": window_end.isoformat(timespec="seconds"),
        "epsilon_sec": float(args.window_epsilon_sec),
    }
    summary = build_summary(
        gate=gate,
        pool_types=pool_types,
        strategies=strategies,
        dry_run=False,
        runs=runs,
        validation=validation,
        last_bar=last_bar,
        reproduce=reproduce,
        warnings=warnings,
        notes=notes,
        exit_code=exit_code,
        verify_last_bar=int(args.verify_last_bar),
        reproduce_pool=args.reproduce_pool if args.reproduce else None,
        window=window,
        report_path=report_path,
        rollback=rollback,
    )
    try:
        write_report(report_path, summary)
        _progress(f"📝 报告已写入：{_relative(report_path)}")
    except OSError as exc:
        summary["warnings"].append(f"报告落盘失败：{type(exc).__name__}: {exc}")
        _progress(f"⚠️ 报告落盘失败：{type(exc).__name__}: {exc}")

    _print_summary(summary, json_output)
    return exit_code


def _print_summary(summary: dict[str, Any], json_output: bool) -> None:
    """stdout 终态输出：JSON 或 Markdown（两者互斥，JSON 模式不混入任何文本）。"""
    if json_output:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(summary))


if __name__ == "__main__":
    raise SystemExit(main())
