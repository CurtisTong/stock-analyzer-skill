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
   按实际入池成员复核 `cross_pool_verified`，不得据此声称时间样本外验证通过。违规 exit 1。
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
7. **K 线预热**（``--warmup``，默认关闭）：正式跑池前对所选池**全部代码**（跨池按代码去重）做与回测
   同参数的日 K 取数（datalen = 引擎口径 ``MIN_HISTORY + total_days + 10``，默认
   130 根；收盘后门禁通过时传 ``require_date=当日`` 强制收线），复用项目
   ``parallel_fetch_dict`` 做受限并发。目的：让同一批代码在正式回测前处于同一取数
   时刻/同一收线状态，降低"缓存混有不同取数时刻 bar"导致的跨运行方差。预热失败
   **不阻断**，统计 requested/ok/not_ready/failed、耗时与末根日期分布写入 warnings/
   报告 ``warmup`` 字段。
8. **严格复跑**（``--strict-reproduce``，默认关闭）：在 ``--reproduce`` 基础上，
   任一策略指标差异 > ``--tolerance-pp`` 即 **exit 1**（单用 ``--reproduce`` 只警告）。
   报告 ``reproduce.ok`` 收紧为"结构成功且（非严格模式或全部在容差内）"，
   同时保留 ``structural_ok`` / ``within_tolerance`` 两个子语义供消费方区分。
9. **正式刷新预设**（``--official``）：等价于 ``--warmup --warmup-finance --reproduce
   --strict-reproduce --verify-last-bar 5``；其余参数仍可覆盖。与显式
   ``--no-warmup`` / ``--no-warmup-finance`` / ``--no-reproduce`` / ``--no-strict-reproduce``
   冲突时 argparse 明确报错（不静默覆盖）；``--force`` 仅允许与 ``--official --dry-run``
   同用（预览不实际跑），正式刷新必须过收盘后门禁。
10. **数据快照指纹**（``--snapshot-sample N``，默认 10，0 关闭）：成功跑完后每池
    用 ``sample_codes`` 等距抽样 N 只代码（跨池按代码去重），取末根
    ``(code, last_day, close, source, adjust)`` 排序后 SHA1 前 16 位作为
    ``snapshot_fingerprint``；与 ``--report-dir`` 中上一份报告的指纹对比，不同则
    写 warning（"数据快照与上次刷新不同，跨运行数值差异需同时段复跑确认"）。
    抽样代码来源/顺序完全确定（不依赖随机种子），同一份数据得到同一指纹。
11. **财务数据预热**（``--warmup-finance``，默认关闭；``--official`` 视为开启）：
    在 K 线预热**之后**、正式跑池**之前**，对所选池全部代码（跨池按代码去重）调用
    **与回测引擎完全同参**的 ``data.get_finance(normalize_finance_code(code))``
    （periods 默认 4、不传 use_cache → 命中 ``backtest/engine.py::_fetch_finance``
    的同一缓存键）。为什么必须做：2026-12-02 两次真实 ``--official`` 中，default 池
    balanced 首跑 -5.32% / 复跑 -12.99%（差 7.67pp），而 ma_volume 两次一致——
    根因是财务数据冷/热缓存不对称（首次取数失败/降级 → 估值/质量因子中性化，
    第二次命中缓存 → 真实值，排序变化）。**仅预热 K 线不够**。统计
    requested/ok/degraded/failed/耗时/problems，失败只 warning 不阻断，报告写入
    ``warmup.finance`` 子字段；``--warmup`` 语义不变（仍只预热 K 线），两开关独立。

退出码：0 成功（含 warning）｜1 池失败/写后校验违规/复跑结构失败/
--strict-reproduce 超差/--strict 末根不符｜2 前置门禁拒绝或 CLI 参数冲突
（门禁可用 --force 绕过；--official 仅允许在 --dry-run 下与 --force 同用）。

用法::

    python3 scripts/dev/oos_refresh.py --dry-run          # 只看门禁与将执行的命令
    python3 scripts/dev/oos_refresh.py --official         # 正式刷新（收盘后 16:00+）
    python3 scripts/dev/oos_refresh.py --official --dry-run -j   # 预览 official 计划
    python3 scripts/dev/oos_refresh.py -j --verify-last-bar 5
    python3 scripts/dev/oos_refresh.py --warmup --warmup-finance --reproduce --strict-reproduce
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
from common.exceptions import DataNotReadyError  # noqa: E402
from data.config import is_trading_day  # noqa: E402
from dev.clock import market_now, now  # noqa: E402
from strategies import oos_validation as _oos  # noqa: E402
from strategies.oos_validation import evaluate_multi_pool  # noqa: E402

OOS_FILE: Path = _oos.OOS_FILE
BACKTEST_SCRIPT = SCRIPTS_DIR / "multi_stock_backtest.py"

DEFAULT_POOL_TYPES = ("default", "large")
DEFAULT_STRATEGIES = ("balanced", "ma_volume_momentum")
ALLOWED_POOL_TYPES = ("default", "large")
ALLOWED_STATUSES = ("in_sample",)

DEFAULT_REPORT_DIR = "reports"
DEFAULT_VERIFY_LAST_BAR = 5
DEFAULT_TOLERANCE_PP = 0.5
DEFAULT_TIMEOUT_SEC = 1800.0
DEFAULT_WINDOW_EPSILON_SEC = 300.0

# K 线预热 / 快照指纹（第九轮新增）。预热取数深度必须与回测引擎一致：
# ``scripts/backtest/engine.py`` 固定 ``datalen = MIN_HISTORY + total_days + 10``
# （MIN_HISTORY=60；multi_stock_backtest 默认 total_days=60 → 130 根）。
# get_kline 的缓存键含 datalen，口径不一致会让预热与回测落在两个缓存桶，
# 达不到"同一批代码处于同一取数时刻"的目的，故由 backtest_kline_datalen() 单源计算。
WARMUP_SCALE = 240
WARMUP_DEFAULT_TOTAL_DAYS = 60
WARMUP_DATALEN_EXTRA = 10
DEFAULT_WARMUP_TIMEOUT_SEC = 600.0
DEFAULT_SNAPSHOT_SAMPLE = 10
SNAPSHOT_FINGERPRINT_LEN = 16

# 财务预热（第十轮新增）：必须与 ``backtest/engine.py::_fetch_finance`` **完全同参**，
# 否则预热写的缓存键与引擎读的缓存键不同，预热无效：
#   engine: get_finance(normalize_finance_code(code))   ← periods 默认 4、use_cache 默认 True
# 这里只记录期数常量用于报告/文档，实际调用**不显式传参**（显式传 periods=4 虽然
# 缓存键相同，但一旦引擎默认值变化就会静默漂移；不传参才是真正的"同参"）。
FINANCE_DEFAULT_PERIODS = 4

# 预热/快照问题明细在报告里的上限（避免 227 只全失败时报告体积失控）。
MAX_PROBLEM_DETAILS = 20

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
# K 线取数口径 / 预热 / 快照公共 helper
# ═══════════════════════════════════════════════════════════════


def backtest_kline_datalen(total_days: int = WARMUP_DEFAULT_TOTAL_DAYS) -> int:
    """回测引擎的日 K 取数深度（预热/快照必须与回测同口径）。

    ``scripts/backtest/engine.py:simulate_strategy`` 内部为
    ``datalen = MIN_HISTORY + total_days + 10``（MIN_HISTORY=60，
    ``multi_stock_backtest.py`` 默认 total_days=60 → 130）。这里直接引用引擎常量，
    避免 oos_refresh 与回测引擎之间的口径漂移；缓存键含 datalen，一旦不同，
    预热写的缓存桶与回测读的缓存桶不同，预热就失去意义。

    Args:
        total_days: 回测窗口天数（与 ``--total-days`` 一致；本脚本不覆盖该参数）。

    Returns:
        datalen 根数（默认 130）。
    """
    from backtest.engine import MIN_HISTORY

    return MIN_HISTORY + total_days + WARMUP_DATALEN_EXTRA


def _parallel_fetch_dict(items: list[str], fetch_fn: Any, *, label: str = "", timeout: float = 60.0) -> dict[str, Any]:
    """``common.parallel_fetch_dict`` 薄封装（测试 monkeypatch 点，避免真实并发/联网）。"""
    from common import parallel_fetch_dict

    # helper 的 timeout 是 int 秒；clamp 到 >=1 防 0.x 被截成 0 后立即超时。
    return parallel_fetch_dict(items, fetch_fn, timeout=max(1, int(timeout)), label=label)


def _collect_pool_codes(
    pool_types: tuple[str, ...],
) -> tuple[dict[str, list[str]], dict[str, str], list[str]]:
    """加载所选池代码：({pool: codes}, {pool: 来源说明}, 跳过原因)。"""
    per_pool: dict[str, list[str]] = {}
    sources: dict[str, str] = {}
    skipped: list[str] = []
    for pool_type in pool_types:
        codes, source = load_pool_codes(pool_type)
        sources[pool_type] = source
        if not codes:
            skipped.append(f"{pool_type}: {source}")
            continue
        per_pool[pool_type] = codes
    return per_pool, sources, skipped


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
    cross_pool_verified: Optional[bool]
    time_oos_verified: Optional[bool]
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
    2. 实际入池名单去重后与数量及非空指纹一致。
    3. ``time_oos_verified`` / ``validation_status=oos_verified`` 只能由结构化
       ``time_oos`` 证据复算得到（跨池核验不证明时间样本外表现）；其余策略
       保持 ``in_sample`` 且 ``time_oos_verified=false``。按所有已记录池重算
       ``cross_pool_verified``，误报和漏报都视为写侧不一致。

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
        time_status, time_note = _oos.evaluate_time_oos(entry.get("time_oos"))
        time_expected = time_status == "time_oos_verified"
        allowed_statuses = ("in_sample", "oos_verified") if time_expected else ALLOWED_STATUSES
        if status not in allowed_statuses:
            report.violations.append(f"[{strategy}] validation_status 非法：{status!r}（只允许 {allowed_statuses}）")
        else:
            report.statuses[str(strategy)] = str(status)

        cross_pool = entry.get("cross_pool_verified")
        time_oos = entry.get("time_oos_verified")
        if type(cross_pool) is not bool:
            report.violations.append(f"[{strategy}] cross_pool_verified 必须为布尔值")
        if type(time_oos) is not bool or time_oos is not time_expected:
            detail_note = "跨池核验不证明时间样本外表现" if not time_expected else time_note
            report.violations.append(
                f"[{strategy}] time_oos_verified 必须为 {str(time_expected).lower()}，{detail_note}"
            )
        if "error" in entry:
            report.violations.append(f"[{strategy}] 策略记录含回测错误")

        top_ts = _parse_validated_at(entry.get("validated_at"))
        top_problem = _check_window(top_ts, window_start=window_start, window_end=window_end, epsilon_sec=epsilon_sec)
        if top_problem:
            report.violations.append(f"[{strategy}] 顶层 {top_problem}")

        pools = entry.get("pools")
        if not isinstance(pools, dict):
            report.violations.append(f"[{strategy}] 缺少 pools 嵌套结构（无法做双池联合判定）")
            continue

        for pool_type in pool_types:
            pool_record = pools.get(pool_type)
            if not isinstance(pool_record, dict):
                report.violations.append(f"[{strategy}/{pool_type}] 缺少该池记录（本次未写入）")
                continue
            fingerprint = pool_record.get("universe_fingerprint")
            fp_text = fingerprint.strip() if isinstance(fingerprint, str) else ""
            win_rate = pool_record.get("win_rate_pct")
            n_stocks = pool_record.get("n_stocks")
            total_return = pool_record.get("total_return_pct")
            if win_rate is None or not _oos.is_finite_number(win_rate) or not 0 <= win_rate <= 100:
                win_rate = None
            if type(n_stocks) is not int:
                n_stocks = None
            if not _oos.is_finite_number(total_return):
                total_return = None
            ts_raw = pool_record.get("validated_at")
            ts = _parse_validated_at(ts_raw)
            report.rows.append(
                PoolRow(
                    strategy=strategy,
                    pool_type=pool_type,
                    status=str(status),
                    validated_at=ts_raw if isinstance(ts_raw, str) else "",
                    universe_fingerprint=fp_text,
                    cross_pool_verified=cross_pool if isinstance(cross_pool, bool) else None,
                    time_oos_verified=time_oos if isinstance(time_oos, bool) else None,
                    win_rate_pct=float(win_rate) if win_rate is not None else None,
                    n_stocks=int(n_stocks) if n_stocks is not None else None,
                    total_return_pct=float(total_return) if total_return is not None else None,
                )
            )

            ts_problem = _check_window(ts, window_start=window_start, window_end=window_end, epsilon_sec=epsilon_sec)
            if ts_problem:
                report.violations.append(f"[{strategy}/{pool_type}] {ts_problem}")
            if "error" in pool_record:
                report.violations.append(f"[{strategy}/{pool_type}] 池记录含回测错误")
            members = _oos.normalize_universe(pool_record.get("effective_universe_codes"))
            if not members or len(members) != n_stocks:
                report.violations.append(f"[{strategy}/{pool_type}] 实际入池名单缺失或去重后与 n_stocks 不符")
            if not fp_text:
                report.violations.append(f"[{strategy}/{pool_type}] universe_fingerprint 为空（双池独立性无法审计）")
            elif fingerprint != _oos.universe_fingerprint(members):
                report.violations.append(f"[{strategy}/{pool_type}] universe_fingerprint 与实际入池名单不符")
            if win_rate is None or n_stocks is None or total_return is None:
                report.violations.append(
                    f"[{strategy}/{pool_type}] 池指标缺失（win_rate/n_stocks/total_return 需齐全）"
                )

        # 本次只刷新一个池时，其他历史池仍参与联合判定，但不要求在本次窗口内刷新。
        pool_results, fingerprints, timestamps, pool_codes = {}, {}, {}, {}
        for name, pool_record in pools.items():
            if not isinstance(pool_record, dict) or "error" in pool_record:
                pool_record = {}
            pool_results[name] = (
                pool_record.get("win_rate_pct"),
                pool_record.get("n_stocks"),
                pool_record.get("total_return_pct"),
            )
            fingerprints[name] = pool_record.get("universe_fingerprint")
            timestamps[name] = pool_record.get("validated_at")
            pool_codes[name] = pool_record.get("effective_universe_codes")
        recomputed, note = evaluate_multi_pool(pool_results, fingerprints, timestamps, pool_codes=pool_codes)
        if cross_pool is True and recomputed != "cross_pool_verified":
            report.violations.append(f"[{strategy}] cross_pool_verified=true 但池明细不支撑：{note}")
        elif cross_pool is False and recomputed == "cross_pool_verified":
            report.violations.append(f"[{strategy}] cross_pool_verified=false 但池明细已达标（写侧状态不一致）：{note}")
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
# K 线预热（--warmup / --official）
# ═══════════════════════════════════════════════════════════════


@dataclass
class WarmupProblem:
    """预热未成功的单只代码（含所属池，便于定位）。"""

    code: str
    pools: list[str] = field(default_factory=list)
    status: str = "failed"  # not_ready | failed
    error: str = ""


@dataclass
class WarmupFetch:
    """单票预热取数结果（不抛异常，便于统计失败分类）。"""

    code: str
    status: str  # ok | not_ready | failed
    last_day: str = ""
    close: float = 0.0
    source: str = ""
    adjust: str = ""
    error: str = ""


@dataclass
class WarmupReport:
    """预热计划/执行结果；executed=False 表示仅 dry-run 计划。"""

    enabled: bool
    executed: bool = False
    scale: int = WARMUP_SCALE
    datalen: int = 0
    require_date: Optional[str] = None
    requested: int = 0
    ok: int = 0
    not_ready: int = 0
    failed: int = 0
    duration_sec: float = 0.0
    last_day_distribution: dict[str, int] = field(default_factory=dict)
    per_pool_requested: dict[str, int] = field(default_factory=dict)
    codes_source: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    problems: list[WarmupProblem] = field(default_factory=list)


def _warmup_universe(
    pool_types: tuple[str, ...],
    *,
    require_date: Optional[str],
    datalen: int,
) -> tuple[WarmupReport, dict[str, list[str]]]:
    """构造预热计划，返回 (report, {code: [pool...]})；跨池按代码去重。"""
    report = WarmupReport(enabled=True, scale=WARMUP_SCALE, datalen=datalen, require_date=require_date)
    per_pool, sources, skipped = _collect_pool_codes(pool_types)
    report.codes_source = sources
    report.skipped = skipped
    code_pools: dict[str, list[str]] = {}
    for pool_type, codes in per_pool.items():
        report.per_pool_requested[pool_type] = len(codes)
        for code in codes:
            code_pools.setdefault(code, []).append(pool_type)
    report.requested = len(code_pools)
    return report, code_pools


def plan_warmup(
    pool_types: tuple[str, ...],
    *,
    require_date: Optional[str],
    datalen: Optional[int] = None,
) -> WarmupReport:
    """dry-run 用的预热计划：只统计代码数，不取 K 线、不联网。"""
    report, _ = _warmup_universe(
        pool_types,
        require_date=require_date,
        datalen=backtest_kline_datalen() if datalen is None else datalen,
    )
    return report


def _warmup_one(code: str, *, scale: int, datalen: int, require_date: Optional[str]) -> WarmupFetch:
    """单票预热取数：成功返回末根元信息，失败分类返回（不阻断整批）。"""
    try:
        bars = _get_kline(code, scale, datalen, require_date)
    except DataNotReadyError as exc:
        # 数据源尚未刷新到 require_date：可重试类失败，单独计数。
        return WarmupFetch(code=code, status="not_ready", error=f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # noqa: BLE001 - 单票失败不阻断整批预热，必须留痕
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("dev.oos_refresh.warmup_one", exc)
        return WarmupFetch(code=code, status="failed", error=f"{type(exc).__name__}: {exc}")
    if not bars:
        return WarmupFetch(code=code, status="failed", error="K 线为空（停牌/退市/代码无效）")
    last = bars[-1]
    return WarmupFetch(
        code=code,
        status="ok",
        last_day=str(getattr(last, "day", "") or ""),
        close=float(getattr(last, "close", 0.0) or 0.0),
        source=str(getattr(last, "source", "") or ""),
        adjust=str(getattr(last, "adjust", "") or ""),
    )


def run_warmup(
    pool_types: tuple[str, ...],
    *,
    require_date: Optional[str],
    datalen: Optional[int] = None,
    timeout_sec: float = DEFAULT_WARMUP_TIMEOUT_SEC,
) -> WarmupReport:
    """正式跑池前预热所选池全部代码（共享参数，并行受限，失败不阻断）。

    Args:
        pool_types: 本次要跑的池类型。
        require_date: 收盘后门禁通过时为当日日期（强制末根收线）；--force 时为 None。
        datalen: 取数深度；None 时按回测引擎口径 ``MIN_HISTORY + total_days + 10``。
        timeout_sec: 整批预热的并行取数总超时（超时未返回的代码计入 failed）。

    Returns:
        WarmupReport（统计 requested/ok/not_ready/failed、耗时、末根日期分布）。
    """
    depth = backtest_kline_datalen() if datalen is None else datalen
    report, code_pools = _warmup_universe(pool_types, require_date=require_date, datalen=depth)
    if not code_pools:
        report.executed = True
        return report

    codes = list(code_pools)

    def _fetch(code: str) -> WarmupFetch:
        return _warmup_one(code, scale=report.scale, datalen=depth, require_date=require_date)

    started = time.monotonic()
    results = _parallel_fetch_dict(codes, _fetch, label="oos_refresh:warmup", timeout=timeout_sec)
    report.executed = True
    report.duration_sec = round(time.monotonic() - started, 2)

    distribution: dict[str, int] = {}
    for code in codes:
        result = results.get(code)
        if result is None:
            result = WarmupFetch(code=code, status="failed", error="并行预热未返回结果（超时或取数异常）")
        if result.status == "ok":
            report.ok += 1
            day = result.last_day or "?"
            distribution[day] = distribution.get(day, 0) + 1
        elif result.status == "not_ready":
            report.not_ready += 1
            report.problems.append(
                WarmupProblem(code=code, pools=code_pools[code], status="not_ready", error=result.error)
            )
        else:
            report.failed += 1
            report.problems.append(
                WarmupProblem(code=code, pools=code_pools[code], status="failed", error=result.error)
            )
    report.last_day_distribution = dict(sorted(distribution.items()))
    return report


def warmup_warnings(report: Optional[WarmupReport]) -> list[str]:
    """把预热失败/末根不一致翻译成 warnings（不阻断主流程）。"""
    if report is None or not report.enabled or not report.executed:
        return []
    warnings: list[str] = []
    if report.not_ready or report.failed:
        warnings.append(
            f"⚠️ K 线预热未完全成功：requested {report.requested} / ok {report.ok} / "
            f"未就绪 {report.not_ready} / 失败 {report.failed}；预热失败不阻断，"
            "但正式回测可能仍看到不同取数时刻的 bar"
        )
    if len(report.last_day_distribution) > 1:
        detail = "，".join(f"{day}:{count}" for day, count in report.last_day_distribution.items())
        warnings.append(
            f"⚠️ 预热后末根日期分布不一致（{detail}），池内仍有不同收线状态；" "跨运行数值差异需同时段复跑确认"
        )
    return warnings


# ═══════════════════════════════════════════════════════════════
# 财务数据预热（--warmup-finance / --official）
# ═══════════════════════════════════════════════════════════════


@dataclass
class FinanceWarmupProblem:
    """财务预热单只代码的非 ok 结果（含所属池，便于定位）。"""

    code: str
    pools: list[str] = field(default_factory=list)
    status: str = "failed"  # degraded | failed
    error: str = ""


@dataclass
class FinanceWarmupFetch:
    """单票财务预热取数结果（不抛异常，便于统计降级/失败分类）。"""

    code: str
    status: str  # ok | degraded | failed
    periods: int = 0
    source: str = ""
    is_degraded: bool = False
    error: str = ""


@dataclass
class FinanceWarmupReport:
    """财务预热计划/执行结果；executed=False 表示仅 dry-run 计划。

    分类是**互斥三分**（requested = ok + degraded + failed）：
    - ``ok``：拿到非空 records 且 meta 未标记降级；
    - ``degraded``：``FinanceMeta.is_degraded=True``（字段缺失/期数截断），或
      records 为空但取数无异常（引擎会按"财务缺失"处理 → 估值/质量因子中性化）；
    - ``failed``：取数抛异常（engine 侧同样吞掉异常继续回测，故只 warning）。
    """

    enabled: bool
    executed: bool = False
    requested: int = 0
    ok: int = 0
    degraded: int = 0
    failed: int = 0
    duration_sec: float = 0.0
    per_pool_requested: dict[str, int] = field(default_factory=dict)
    codes_source: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    problems: list[FinanceWarmupProblem] = field(default_factory=list)


def _get_finance(code: str) -> tuple[list[Any], Any]:
    """财务取数薄封装（测试 monkeypatch 点，避免真实联网/长回测）。

    **必须与 engine._fetch_finance 同参，否则预热无效**：
    ``backtest/engine.py::_fetch_finance`` 的调用是
    ``get_finance(normalize_finance_code(code))``——periods 用默认 4、use_cache 用
    默认 True。这里同样只传归一化后的代码、**不传任何关键字参数**：
    get_finance 的缓存键含 periods（``cache_key_for_stock("finance", code, periods=4)``），
    一旦预热路径与引擎路径的参数不同就会落在两个缓存桶，预热等于没做。
    """
    from common import normalize_finance_code
    from data import get_finance

    return get_finance(normalize_finance_code(code))


def _finance_universe(
    pool_types: tuple[str, ...],
) -> tuple[FinanceWarmupReport, dict[str, list[str]]]:
    """构造财务预热计划，返回 (report, {code: [pool...]})；跨池按代码去重。

    代码集合与 K 线预热一致（同一个 ``_collect_pool_codes``），只是取数入口不同。
    """
    report = FinanceWarmupReport(enabled=True)
    per_pool, sources, skipped = _collect_pool_codes(pool_types)
    report.codes_source = sources
    report.skipped = skipped
    code_pools: dict[str, list[str]] = {}
    for pool_type, codes in per_pool.items():
        report.per_pool_requested[pool_type] = len(codes)
        for code in codes:
            code_pools.setdefault(code, []).append(pool_type)
    report.requested = len(code_pools)
    return report, code_pools


def plan_finance_warmup(pool_types: tuple[str, ...]) -> FinanceWarmupReport:
    """dry-run 用的财务预热计划：只统计代码数，不调用 get_finance、不联网。"""
    report, _ = _finance_universe(pool_types)
    return report


def _finance_warmup_one(code: str) -> FinanceWarmupFetch:
    """单票财务预热：按 ok/degraded/failed 三分返回，失败不阻断整批。

    分类优先级（互斥）：异常 → failed；``is_degraded`` 或空 records → degraded；
    其余非空 records → ok。
    """
    try:
        records, meta = _get_finance(code)
    except Exception as exc:  # noqa: BLE001 - 单票失败不阻断整批预热，必须留痕
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("dev.oos_refresh.finance_warmup_one", exc)
        return FinanceWarmupFetch(code=code, status="failed", error=f"{type(exc).__name__}: {exc}")

    is_degraded = bool(getattr(meta, "is_degraded", False))
    source = str(getattr(meta, "source", "") or "")
    actual_periods = getattr(meta, "actual_periods", 0)
    periods = int(actual_periods) if isinstance(actual_periods, int) else len(records or [])
    if is_degraded or not records:
        if is_degraded:
            fields = getattr(meta, "degraded_fields", None) or []
            detail = f"FinanceMeta.is_degraded=True（缺失字段：{','.join(str(f) for f in fields) or '未标注'}）"
        else:
            detail = "财务 records 为空（无异常，判定为降级：引擎将按财务缺失中性化）"
        return FinanceWarmupFetch(
            code=code,
            status="degraded",
            periods=periods,
            source=source,
            is_degraded=is_degraded,
            error=detail,
        )
    return FinanceWarmupFetch(code=code, status="ok", periods=periods, source=source)


def run_finance_warmup(
    codes_by_pool: dict[str, list[str]],
    timeout_sec: float = DEFAULT_WARMUP_TIMEOUT_SEC,
    *,
    codes_source: Optional[dict[str, str]] = None,
    skipped: Optional[list[str]] = None,
) -> FinanceWarmupReport:
    """在 K 线预热之后、正式跑池之前预热财务数据（失败不阻断）。

    Args:
        codes_by_pool: {pool_type: codes}，由调用方用与 K 线预热相同的
            ``_collect_pool_codes`` 得到；内部跨池按代码去重。
        timeout_sec: 整批并行取数总超时（超时未返回的代码计入 failed），
            复用 ``--warmup-timeout-sec``。
        codes_source: 池代码来源说明（报告用）。
        skipped: 取不到代码的池说明（报告用）。

    Returns:
        FinanceWarmupReport（requested/ok/degraded/failed/耗时/problems）。
    """
    report = FinanceWarmupReport(enabled=True)
    report.codes_source = dict(codes_source or {})
    report.skipped = list(skipped or [])
    code_pools: dict[str, list[str]] = {}
    for pool_type, codes in codes_by_pool.items():
        report.per_pool_requested[pool_type] = len(codes)
        for code in codes:
            code_pools.setdefault(code, []).append(pool_type)
    report.requested = len(code_pools)
    if not code_pools:
        report.executed = True
        return report

    codes = list(code_pools)
    started = time.monotonic()
    results = _parallel_fetch_dict(codes, _finance_warmup_one, label="oos_refresh:finance_warmup", timeout=timeout_sec)
    report.executed = True
    report.duration_sec = round(time.monotonic() - started, 2)

    for code in codes:
        result = results.get(code)
        if result is None:
            result = FinanceWarmupFetch(
                code=code,
                status="failed",
                error="并行财务预热未返回结果（超时或取数异常）",
            )
        if result.status == "ok":
            report.ok += 1
        elif result.status == "degraded":
            report.degraded += 1
            report.problems.append(
                FinanceWarmupProblem(code=code, pools=code_pools[code], status="degraded", error=result.error)
            )
        else:
            report.failed += 1
            report.problems.append(
                FinanceWarmupProblem(code=code, pools=code_pools[code], status="failed", error=result.error)
            )
    return report


def finance_warmup_warnings(report: Optional[FinanceWarmupReport]) -> list[str]:
    """把财务预热降级/失败翻译成 warning（不阻断主流程、不改变退出码）。"""
    if report is None or not report.enabled or not report.executed:
        return []
    if not report.requested or not (report.degraded or report.failed):
        return []
    return [
        f"⚠️ 财务预热未完全成功：requested {report.requested} / ok {report.ok} / "
        f"降级 {report.degraded} / 失败 {report.failed}；"
        "缺失财务数据的策略（如 balanced）可能跨运行漂移"
    ]


# ═══════════════════════════════════════════════════════════════
# 数据快照指纹（--snapshot-sample / --official）
# ═══════════════════════════════════════════════════════════════


@dataclass
class SnapshotSample:
    """快照单样本：回测同口径取数的末根元信息。"""

    pool_type: str
    code: str
    last_day: str = ""
    close: Optional[float] = None
    source: str = ""
    adjust: str = ""
    ok: bool = False
    error: str = ""


@dataclass
class SnapshotReport:
    """数据快照指纹报告；fingerprint 由 ok 样本的排序元组 SHA1 前 16 位得到。"""

    enabled: bool
    executed: bool = False
    sample_per_pool: int = 0
    scale: int = WARMUP_SCALE
    datalen: int = 0
    require_date: Optional[str] = None
    requested: int = 0
    ok: int = 0
    failed: int = 0
    duration_sec: float = 0.0
    samples: list[SnapshotSample] = field(default_factory=list)
    codes_source: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    fingerprint: str = ""
    previous: dict[str, Any] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.requested > 0 and self.ok == self.requested


def sample_snapshot_codes(
    pool_types: tuple[str, ...],
    n: int,
) -> tuple[list[tuple[str, str]], dict[str, str], list[str]]:
    """确定性抽样：每池按 ``sample_codes`` 等距抽样，跨池按代码去重（先到先得）。

    Returns:
        ([(pool_type, code)...], {pool: 来源}, 跳过原因)。
    """
    picked: list[tuple[str, str]] = []
    sources: dict[str, str] = {}
    skipped: list[str] = []
    if n <= 0:
        return picked, sources, skipped
    seen: set[str] = set()
    for pool_type in pool_types:
        codes, source = load_pool_codes(pool_type)
        sources[pool_type] = source
        if not codes:
            skipped.append(f"{pool_type}: {source}")
            continue
        for code in sample_codes(codes, n):
            if code in seen:
                continue
            seen.add(code)
            picked.append((pool_type, code))
    return picked, sources, skipped


def _snapshot_plan_details(
    pool_types: tuple[str, ...],
    sample_per_pool: int,
    *,
    require_date: Optional[str],
    datalen: int,
) -> tuple[SnapshotReport, list[tuple[str, str]]]:
    report = SnapshotReport(
        enabled=sample_per_pool > 0,
        sample_per_pool=sample_per_pool,
        scale=WARMUP_SCALE,
        datalen=datalen,
        require_date=require_date,
    )
    if sample_per_pool <= 0:
        return report, []
    picked, sources, skipped = sample_snapshot_codes(pool_types, sample_per_pool)
    report.codes_source = sources
    report.skipped = skipped
    report.requested = len(picked)
    return report, picked


def plan_snapshot(
    pool_types: tuple[str, ...],
    sample_per_pool: int,
    *,
    require_date: Optional[str],
    datalen: Optional[int] = None,
) -> SnapshotReport:
    """dry-run 用的快照计划：只统计抽样代码数，不取 K 线。"""
    report, _ = _snapshot_plan_details(
        pool_types,
        sample_per_pool,
        require_date=require_date,
        datalen=backtest_kline_datalen() if datalen is None else datalen,
    )
    return report


def _snapshot_one(
    pool_type: str,
    code: str,
    *,
    scale: int,
    datalen: int,
    require_date: Optional[str],
) -> SnapshotSample:
    """单票快照取数（失败留痕，不阻断整批）。"""
    sample = SnapshotSample(pool_type=pool_type, code=code)
    try:
        bars = _get_kline(code, scale, datalen, require_date)
    except DataNotReadyError as exc:
        sample.error = f"{type(exc).__name__}: {exc}"
        return sample
    except Exception as exc:  # noqa: BLE001 - 抽样是诊断项，失败不阻断主流程
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("dev.oos_refresh.snapshot_one", exc)
        sample.error = f"{type(exc).__name__}: {exc}"
        return sample
    if not bars:
        sample.error = "K 线为空（停牌/退市/代码无效）"
        return sample
    last = bars[-1]
    sample.last_day = str(getattr(last, "day", "") or "")
    sample.close = float(getattr(last, "close", 0.0) or 0.0)
    sample.source = str(getattr(last, "source", "") or "")
    sample.adjust = str(getattr(last, "adjust", "") or "")
    sample.ok = bool(sample.last_day)
    if not sample.ok:
        sample.error = "末根缺少 day 字段"
    return sample


def compute_snapshot_fingerprint(
    samples: list[SnapshotSample],
    *,
    length: int = SNAPSHOT_FINGERPRINT_LEN,
) -> str:
    """由 ok 样本的 (code, last_day, close, source, adjust) 排序后 SHA1 前 length 位。

    排序 + 定长序列化保证指纹只由数据内容决定，与输入顺序/池顺序无关；
    close 统一保留 4 位小数，避免浮点尾差（如 12.340000000001）造成同值不同指纹。
    """
    rows = [
        [sample.code, sample.last_day, round(float(sample.close or 0.0), 4), sample.source, sample.adjust]
        for sample in samples
        if sample.ok
    ]
    if not rows:
        return ""
    rows.sort()
    payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:length]


def run_snapshot(
    pool_types: tuple[str, ...],
    *,
    sample_per_pool: int,
    require_date: Optional[str],
    datalen: Optional[int] = None,
    timeout_sec: float = DEFAULT_WARMUP_TIMEOUT_SEC,
) -> SnapshotReport:
    """成功跑完后按确定性抽样计算数据快照指纹（失败只留痕，不影响退出码）。"""
    depth = backtest_kline_datalen() if datalen is None else datalen
    report, picked = _snapshot_plan_details(
        pool_types,
        sample_per_pool,
        require_date=require_date,
        datalen=depth,
    )
    if not report.enabled or not picked:
        report.executed = True
        return report

    codes = [code for _, code in picked]
    pool_by_code = {code: pool_type for pool_type, code in picked}

    def _fetch(code: str) -> SnapshotSample:
        return _snapshot_one(
            pool_by_code[code],
            code,
            scale=report.scale,
            datalen=depth,
            require_date=require_date,
        )

    started = time.monotonic()
    results = _parallel_fetch_dict(codes, _fetch, label="oos_refresh:snapshot", timeout=timeout_sec)
    report.executed = True
    report.duration_sec = round(time.monotonic() - started, 2)
    for pool_type, code in picked:
        sample = results.get(code)
        if sample is None:
            sample = SnapshotSample(
                pool_type=pool_type,
                code=code,
                error="并行快照未返回结果（超时或取数异常）",
            )
        report.samples.append(sample)
        if sample.ok:
            report.ok += 1
        else:
            report.failed += 1
    report.fingerprint = compute_snapshot_fingerprint(report.samples)
    return report


def _previous_report_path(report_dir: Path, current_report_path: Optional[Path]) -> Optional[Path]:
    """report-dir 中上一份 oos_refresh 报告（按文件名时间戳排序取最新，排除本次）。"""
    try:
        candidates = sorted(report_dir.glob("oos_refresh_*.json"))
    except OSError:
        return None
    current = current_report_path.resolve() if current_report_path else None
    existing: list[Path] = []
    for path in candidates:
        try:
            if current is not None and path.resolve() == current:
                continue
        except OSError:
            continue
        existing.append(path)
    return existing[-1] if existing else None


def compare_snapshot_with_previous(
    report_dir: Path,
    *,
    current_report_path: Optional[Path],
    fingerprint: str,
) -> dict[str, Any]:
    """与 report-dir 中上一份报告的 snapshot_fingerprint 对比。

    Returns:
        {checked, changed, previous_report, previous_fingerprint,
         current_fingerprint, reason}。
    """
    comparison: dict[str, Any] = {
        "checked": False,
        "changed": False,
        "previous_report": "",
        "previous_fingerprint": "",
        "current_fingerprint": fingerprint,
        "reason": "",
    }
    previous = _previous_report_path(report_dir, current_report_path)
    if previous is None:
        comparison["reason"] = "报告目录中没有上一份 oos_refresh 报告，跳过指纹对比"
        return comparison
    comparison["previous_report"] = _relative(previous)
    try:
        data = json.loads(previous.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        comparison["reason"] = f"上一份报告不可读：{type(exc).__name__}"
        return comparison
    previous_fingerprint = data.get("snapshot_fingerprint") if isinstance(data, dict) else None
    if not isinstance(previous_fingerprint, str) or not previous_fingerprint:
        snapshot = data.get("snapshot") if isinstance(data, dict) else None
        alt = snapshot.get("fingerprint") if isinstance(snapshot, dict) else None
        previous_fingerprint = alt if isinstance(alt, str) else ""
    if not previous_fingerprint:
        comparison["reason"] = "上一份报告没有 snapshot_fingerprint（旧版报告或当时未采样）"
        return comparison
    comparison["checked"] = True
    comparison["previous_fingerprint"] = previous_fingerprint
    comparison["changed"] = previous_fingerprint != fingerprint
    return comparison


def snapshot_warnings(report: Optional[SnapshotReport]) -> list[str]:
    """快照抽样失败/指纹缺失/与上次不同 → warnings（不改变退出码）。"""
    if report is None or not report.enabled or not report.executed:
        return []
    warnings: list[str] = []
    if report.failed:
        warnings.append(
            f"⚠️ 数据快照抽样 {report.failed}/{report.requested} 只失败（complete={report.complete}），"
            "指纹不完整，跨运行对比置信度下降"
        )
    if not report.fingerprint:
        warnings.append("⚠️ 数据快照指纹未能生成（无成功样本），无法做跨运行数据稳定性对比")
    previous = report.previous or {}
    if previous.get("checked") and previous.get("changed"):
        warnings.append(
            "⚠️ 数据快照与上次刷新不同"
            f"（上次 {previous.get('previous_fingerprint')} → 本次 {previous.get('current_fingerprint')}），"
            "跨运行数值差异需同时段复跑确认"
        )
    return warnings


# ═══════════════════════════════════════════════════════════════
# 复跑一致性（第二轮不写 JSON）
# ═══════════════════════════════════════════════════════════════


@dataclass
class ReproduceResult:
    """第二轮复跑结果：与第一轮同池指标对比 + JSON 是否被意外改写。

    ``ok`` 是**终态判定**：结构成功（无 error / JSON 未改写）且
    （非严格模式 or 全部指标在容差内）。``strict=False``（默认）时超容差只警告，
    ``ok`` 仍为 True；``strict=True``（--strict-reproduce）时超容差即 ok=False。
    需要区分"结构是否成功"与"数值是否在容差内"的消费方读
    ``structural_ok`` / ``within_tolerance``。
    """

    pool_type: str
    command: list[str]
    returncode: Optional[int] = None
    duration_sec: float = 0.0
    diffs: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""
    json_changed: bool = False
    strict: bool = False

    @property
    def structural_ok(self) -> bool:
        return self.error == "" and not self.json_changed

    @property
    def within_tolerance(self) -> bool:
        return bool(self.diffs) and all(bool(diff.get("within_tolerance")) for diff in self.diffs)

    @property
    def ok(self) -> bool:
        if not self.structural_ok:
            return False
        return self.within_tolerance if self.strict else True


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
    strict: bool = False,
) -> ReproduceResult:
    """对指定池复跑一次（不带 --update-validation），对比指标且证明 JSON 未被改写。

    Args:
        strict: True（--strict-reproduce）时，任一指标差异超容差即 ``ok=False``；
            False（默认，--reproduce 单用）只把超差写入 warnings，``ok`` 仍为 True。
    """
    path = OOS_FILE if oos_path is None else oos_path
    result = ReproduceResult(
        pool_type=pool_type,
        command=build_pool_command(pool_type, strategies, update_validation=False),
        strict=strict,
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


def _finance_warmup_payload(report: Optional[FinanceWarmupReport]) -> dict[str, Any]:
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
        "problems": [asdict(problem) for problem in report.problems[:MAX_PROBLEM_DETAILS]],
    }


def _warmup_payload(
    report: Optional[WarmupReport],
    finance: Optional[FinanceWarmupReport] = None,
) -> dict[str, Any]:
    """预热报告字段（固定 schema：未启用时 enabled=False，消费方无需判空）。

    ``finance`` 子字段是第十轮新增的**财务数据预热**（与 K 线预热并列、互不影响）；
    旧消费方只读原有 K 线字段即可，忽略 ``finance`` 不破坏兼容。
    """
    if report is None:
        payload: dict[str, Any] = {
            "enabled": False,
            "executed": False,
            "scale": WARMUP_SCALE,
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
            "problems": [asdict(problem) for problem in report.problems[:MAX_PROBLEM_DETAILS]],
        }
    payload["finance"] = _finance_warmup_payload(finance)
    return payload


def _snapshot_payload(report: Optional[SnapshotReport]) -> dict[str, Any]:
    """快照指纹报告字段（固定 schema；fingerprint 空串表示未生成）。"""
    if report is None:
        return {
            "enabled": False,
            "executed": False,
            "sample_per_pool": 0,
            "scale": WARMUP_SCALE,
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
    official: bool = False,
    warmup: Optional[WarmupReport] = None,
    finance_warmup: Optional[FinanceWarmupReport] = None,
    snapshot: Optional[SnapshotReport] = None,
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
                f"periods 默认 {FINANCE_DEFAULT_PERIODS}）"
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
        description="OOS 双池刷新一键入口：门禁 → 预热 → 串行两池 → 写后校验 → 末根抽样 → 复跑一致性 → 快照指纹",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 scripts/dev/oos_refresh.py --dry-run\n"
            "  python3 scripts/dev/oos_refresh.py --official --dry-run -j   # 预览 official 计划\n"
            "  python3 scripts/dev/oos_refresh.py --official                # 收盘后正式刷新\n"
            "  python3 scripts/dev/oos_refresh.py -j --verify-last-bar 5\n"
            "  python3 scripts/dev/oos_refresh.py --warmup --warmup-finance --reproduce --strict-reproduce\n"
        ),
    )
    parser.add_argument(
        "--official",
        action="store_true",
        help=(
            "正式刷新预设：等价 --warmup --warmup-finance --reproduce --strict-reproduce --verify-last-bar 5"
            "（其余参数仍可覆盖；与 --no-warmup/--no-warmup-finance/--no-reproduce/"
            "--no-strict-reproduce 冲突时报错）"
        ),
    )
    parser.add_argument(
        "--warmup",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "正式跑池前对所选池全部代码做同参数 K 线预热（datalen=回测口径，收盘后传 require_date）；"
            "默认关闭，--no-warmup 显式关闭（--official 预设开启）。语义不变：只预热 K 线，不含财务"
        ),
    )
    parser.add_argument(
        "--warmup-finance",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "正式跑池前对所选池全部代码预热财务数据（与 engine._fetch_finance 同参："
            "get_finance(normalize_finance_code(code))，periods 默认 4）；默认关闭，"
            "--no-warmup-finance 显式关闭（--official 预设开启；可脱离 --warmup 单独使用）"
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
        "--reproduce",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="第一轮后对 --reproduce-pool 再跑一次（不写 JSON）并对比指标（默认关闭；--no-reproduce 显式关闭）",
    )
    parser.add_argument(
        "--strict-reproduce",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "复跑指标差异超 --tolerance-pp 即 exit 1（需同时启用 --reproduce；"
            "默认关闭，--no-strict-reproduce 显式关闭）"
        ),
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
        "--snapshot-sample",
        type=int,
        default=DEFAULT_SNAPSHOT_SAMPLE,
        metavar="N",
        help=f"成功跑完后每池抽样 N 只代码生成数据快照指纹（默认 {DEFAULT_SNAPSHOT_SAMPLE}；0=关闭）",
    )
    parser.add_argument(
        "--warmup-timeout-sec",
        type=float,
        default=DEFAULT_WARMUP_TIMEOUT_SEC,
        metavar="SEC",
        help=f"整批 K 线预热/财务预热/快照的并行取数总超时（默认 {DEFAULT_WARMUP_TIMEOUT_SEC:.0f}s）",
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
    """解析并校验 CLI 参数（非法值/冲突走 argparse.error → exit 2）。

    ``--official`` 的预设解析规则（显式参数优先，但显式关闭与预设冲突即报错）：
    - 三态 flag（warmup/warmup-finance/reproduce/strict-reproduce）默认 None；None 时由
      official 决定，显式 True/False 以 CLI 为准；
    - ``--official`` + ``--no-warmup`` / ``--no-warmup-finance`` / ``--no-reproduce`` /
      ``--no-strict-reproduce`` → 明确报错（不静默覆盖预设）；选择"报错"而非"覆盖"
      是因为 official 是"正式刷新必须完整"的预设，静默降级会让人误以为预热做了；
    - ``--official`` + ``--force`` 只在 ``--dry-run`` 预览时允许，正式运行报错
      （正式刷新必须过收盘后门禁）。
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    official = bool(args.official)
    if official and args.force and not args.dry_run:
        parser.error("--official 不能与 --force 同用：正式刷新必须通过收盘后门禁（仅 --dry-run 预览允许）")
    conflicts: list[str] = []
    if official:
        if args.warmup is False:
            conflicts.append("--no-warmup")
        if args.warmup_finance is False:
            conflicts.append("--no-warmup-finance")
        if args.reproduce is False:
            conflicts.append("--no-reproduce")
        if args.strict_reproduce is False:
            conflicts.append("--no-strict-reproduce")
    if conflicts:
        parser.error(
            "--official 已预设开启 --warmup/--warmup-finance/--reproduce/--strict-reproduce；"
            f"与之冲突的参数：{', '.join(conflicts)}（去掉这些显式关闭参数即可）"
        )
    args.warmup = official if args.warmup is None else bool(args.warmup)
    args.warmup_finance = official if args.warmup_finance is None else bool(args.warmup_finance)
    args.reproduce = official if args.reproduce is None else bool(args.reproduce)
    args.strict_reproduce = official if args.strict_reproduce is None else bool(args.strict_reproduce)
    if args.strict_reproduce and not args.reproduce:
        parser.error("--strict-reproduce 需同时启用 --reproduce（或直接使用 --official）")

    pool_types = _split_csv(args.pool_types)
    invalid = [pool for pool in pool_types if pool not in ALLOWED_POOL_TYPES]
    if not pool_types or invalid:
        parser.error(f"--pool-types 非法：{args.pool_types!r}（只允许 {', '.join(ALLOWED_POOL_TYPES)}）")
    strategies = _split_csv(args.strategies)
    if not strategies:
        parser.error("--strategies 不能为空")
    if args.verify_last_bar < 0:
        parser.error("--verify-last-bar 必须 >= 0")
    if args.snapshot_sample < 0:
        parser.error("--snapshot-sample 必须 >= 0")
    if args.tolerance_pp < 0:
        parser.error("--tolerance-pp 必须 >= 0")
    if args.timeout_sec <= 0:
        parser.error("--timeout-sec 必须 > 0")
    if args.warmup_timeout_sec <= 0:
        parser.error("--warmup-timeout-sec 必须 > 0")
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
        warmup_plan: Optional[WarmupReport] = None
        if args.warmup:
            warmup_plan = plan_warmup(pool_types, require_date=gate.require_date)
            _progress(
                f"   预热（计划）: requested {warmup_plan.requested} 只，scale={warmup_plan.scale} "
                f"datalen={warmup_plan.datalen} require_date={warmup_plan.require_date or '无（--force）'}"
            )
            for pool_type, count in warmup_plan.per_pool_requested.items():
                _progress(f"      {pool_type}: {count} 只（{warmup_plan.codes_source.get(pool_type, '?')}）")
        finance_warmup_plan: Optional[FinanceWarmupReport] = None
        if args.warmup_finance:
            # dry-run 只给计划：plan_finance_warmup 不调用 get_finance（不联网）。
            finance_warmup_plan = plan_finance_warmup(pool_types)
            _progress(
                f"   财务预热（计划）: requested {finance_warmup_plan.requested} 只，"
                "与 engine._fetch_finance 同参（get_finance(normalize_finance_code(code))，"
                f"periods 默认 {FINANCE_DEFAULT_PERIODS}），在 K 线预热之后、正式跑池之前"
            )
            for pool_type, count in finance_warmup_plan.per_pool_requested.items():
                _progress(f"      {pool_type}: {count} 只（{finance_warmup_plan.codes_source.get(pool_type, '?')}）")
        snapshot_plan: Optional[SnapshotReport] = None
        if args.snapshot_sample > 0:
            snapshot_plan = plan_snapshot(pool_types, int(args.snapshot_sample), require_date=gate.require_date)
            _progress(
                f"   数据快照（计划）: 每池抽样 {snapshot_plan.sample_per_pool} 只，"
                f"requested {snapshot_plan.requested} 只，datalen={snapshot_plan.datalen}"
            )
        reproduce_cmd: Optional[list[str]] = None
        if args.reproduce:
            reproduce_cmd = build_pool_command(args.reproduce_pool, strategies, update_validation=False)
            mode = "严格：超差即失败" if args.strict_reproduce else "仅警告"
            _progress(f"   复跑（不写 JSON，{mode}）: {_display_command(reproduce_cmd)}")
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
            official=bool(args.official),
            warmup=warmup_plan,
            finance_warmup=finance_warmup_plan,
            snapshot=snapshot_plan,
            strict_reproduce=bool(args.strict_reproduce),
            snapshot_sample=int(args.snapshot_sample),
        )
        _print_summary(summary, json_output)
        return EXIT_OK

    report_dir = Path(args.report_dir)
    if not report_dir.is_absolute():
        report_dir = PKG_ROOT / report_dir
    report_path = _report_path(report_dir)

    warmup: WarmupReport
    if args.warmup:
        _progress(
            f"🔥 K 线预热：所选池全部代码，scale={WARMUP_SCALE} "
            f"datalen={backtest_kline_datalen()} require_date={gate.require_date or '无（--force）'}"
        )
        warmup = run_warmup(
            pool_types,
            require_date=gate.require_date,
            timeout_sec=float(args.warmup_timeout_sec),
        )
        _progress(
            f"   预热完成：requested {warmup.requested} / ok {warmup.ok} / "
            f"未就绪 {warmup.not_ready} / 失败 {warmup.failed}（耗时 {warmup.duration_sec}s）"
        )
        for warmup_problem in warmup.problems[:10]:
            _progress(f"   ⚠️ {warmup_problem.code}（{','.join(warmup_problem.pools)}）：{warmup_problem.error}")
        for warning in warmup_warnings(warmup):
            warnings.append(warning)
            _progress(f"   {warning}")
    else:
        warmup = WarmupReport(enabled=False)

    # 第十轮：财务数据预热（顺序固定为 K 线预热之后、正式跑池之前）。
    # 2026-12-02 两次真实 --official 证明仅预热 K 线不够：balanced 的跨运行漂移
    # 根因是 get_finance 冷/热缓存不对称（首次降级 → 估值/质量因子中性化）。
    finance_warmup: FinanceWarmupReport
    if args.warmup_finance:
        per_pool_codes, codes_source, skipped_codes = _collect_pool_codes(pool_types)
        _progress(
            "💰 财务预热：所选池全部代码，与 engine._fetch_finance 同参"
            f"（get_finance(normalize_finance_code(code))，periods 默认 {FINANCE_DEFAULT_PERIODS}）"
        )
        finance_warmup = run_finance_warmup(
            per_pool_codes,
            float(args.warmup_timeout_sec),
            codes_source=codes_source,
            skipped=skipped_codes,
        )
        _progress(
            f"   财务预热完成：requested {finance_warmup.requested} / ok {finance_warmup.ok} / "
            f"降级 {finance_warmup.degraded} / 失败 {finance_warmup.failed}"
            f"（耗时 {finance_warmup.duration_sec}s）"
        )
        for finance_problem in finance_warmup.problems[:10]:
            _progress(
                f"   ⚠️ {finance_problem.code}（{','.join(finance_problem.pools)}，"
                f"{finance_problem.status}）：{finance_problem.error}"
            )
        for warning in finance_warmup_warnings(finance_warmup):
            warnings.append(warning)
            _progress(f"   {warning}")
    else:
        finance_warmup = FinanceWarmupReport(enabled=False)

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
            for violation in validation.violations:
                _progress(f"   - {violation}")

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
                            f"容差 ±{args.tolerance_pp}pp，"
                            f"{'超差即失败' if args.strict_reproduce else '超差仅警告'}）"
                        )
                        reproduce = run_reproduce(
                            args.reproduce_pool,
                            strategies,
                            first_run.summary,
                            timeout_sec=float(args.timeout_sec),
                            tolerance_pp=float(args.tolerance_pp),
                            oos_path=OOS_FILE,
                            strict=bool(args.strict_reproduce),
                        )
                        for warning in reproduce.warnings:
                            _progress(f"   {warning}")
                        if reproduce.error:
                            _progress(f"   ❌ {reproduce.error}")
                        elif args.strict_reproduce and not reproduce.within_tolerance:
                            _progress("   ❌ --strict-reproduce：复跑差异超出容差")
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
        if reproduce.error or reproduce.json_changed:
            failure_reasons.append("复跑一致性失败（结构错误/JSON 被改写）")
        else:
            failure_reasons.append(f"--strict-reproduce：复跑指标差异超出容差 ±{args.tolerance_pp}pp")
    if last_bar is not None and args.strict and last_bar.mismatches:
        exit_code = EXIT_FAILED
        failure_reasons.append(f"--strict：末根抽样 {len(last_bar.mismatches)} 只不符")
    if exit_code == EXIT_FAILED:
        notes.append("未通过原因：" + "；".join(failure_reasons))

    # 数据快照指纹：只在本次运行成功（exit 0）后采集，避免在半套/失败结果上
    # 生成"稳定"证据；与 report-dir 上一份报告对比，不同则 warning（不改变退出码）。
    snapshot: SnapshotReport
    if exit_code == EXIT_OK and int(args.snapshot_sample) > 0:
        _progress(f"🧾 数据快照指纹：每池抽样 {args.snapshot_sample} 只代码")
        snapshot = run_snapshot(
            pool_types,
            sample_per_pool=int(args.snapshot_sample),
            require_date=gate.require_date,
            timeout_sec=float(args.warmup_timeout_sec),
        )
        if snapshot.fingerprint:
            snapshot.previous = compare_snapshot_with_previous(
                report_dir,
                current_report_path=report_path,
                fingerprint=snapshot.fingerprint,
            )
        else:
            snapshot.previous = {
                "checked": False,
                "changed": False,
                "reason": "快照指纹未生成，跳过与上一份报告对比",
            }
        _progress(f"   快照：样本 {snapshot.ok}/{snapshot.requested}，指纹 {snapshot.fingerprint or '未生成'}")
        previous = snapshot.previous or {}
        if previous.get("checked"):
            _progress(
                f"   与上一份报告（{previous.get('previous_report')}）对比："
                f"{'不同 ⚠️' if previous.get('changed') else '一致 ✅'}"
            )
        elif previous.get("reason"):
            _progress(f"   与上一份报告对比：跳过（{previous.get('reason')}）")
        warnings.extend(snapshot_warnings(snapshot))
        for warning in snapshot_warnings(snapshot):
            _progress(f"   {warning}")
    elif int(args.snapshot_sample) > 0:
        snapshot = SnapshotReport(
            enabled=True,
            sample_per_pool=int(args.snapshot_sample),
            datalen=backtest_kline_datalen(),
            require_date=gate.require_date,
        )
        notes.append("本次运行未通过（exit != 0），跳过数据快照指纹采集")
    else:
        snapshot = SnapshotReport(enabled=False)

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
        official=bool(args.official),
        warmup=warmup,
        finance_warmup=finance_warmup,
        snapshot=snapshot,
        strict_reproduce=bool(args.strict_reproduce),
        snapshot_sample=int(args.snapshot_sample),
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
