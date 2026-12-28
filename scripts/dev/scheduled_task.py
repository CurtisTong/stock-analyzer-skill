#!/usr/bin/env python3
"""统一调度入口：launchd 心跳驱动，runner 自己判断该跑什么（P0 基础设施）。

为什么不用「每个时点一条 launchd」：macOS 睡眠/关机期间 `StartCalendarInterval`
错过的时点不会补跑，N 条就得写 N 份补跑逻辑。改成**一条 5 分钟心跳 + 由本 runner
判槽**，唤醒后下一次 tick 自然把错过的时点补上。

为什么不用 DSH 会话 schedule 当唯一触发器：它只补「最近一次」漏跑的 occurrence，
且原文写明 `Delivery can repeat after a crash`（可能重复交付），拿它当钟会漏跑和
重跑。DSH 负责「有脑子」的部分，时钟由 launchd + 本 runner 负责。

三层防护（缺一不可）：
1. `is_trading_day()` 前置——**禁止**用 `is_trading_hours()`，后者 08:45/15:05/18:30
   一律 False，会把盘前盘后任务静默跳过；
2. 幂等键 `{date}__{task}__{slot}` + `fcntl.flock` 单实例锁——锁防「同时」，
   幂等键防「先后重复」，只做一层都会被绕过；
3. 数据就绪断言：canary 抽样判整体是否就绪，未就绪 exit 2 且**不写完成标记**，
   下个 tick 重试，到 deadline 仍未开始跑才告警。

设计要求（已定稿）：
- 19:00 的告警判「**仍未开始跑**」，不判「未跑完」：18:50 就绪、19:25 结束是正常的；
- 次日 08:00 对上一交易日的槽兜底重跑，必须在 08:45 盘前任务之前。

用法::

    python3 scripts/dev/scheduled_task.py --list           # 看槽位与今日状态
    python3 scripts/dev/scheduled_task.py --tick           # launchd 每 5 分钟调用
    python3 scripts/dev/scheduled_task.py --task NAME      # 手工跑单个任务
    python3 scripts/dev/scheduled_task.py --tick --dry-run # 空跑：只打日志，不执行

退出码：0 成功/跳过；2 数据未就绪；3 有任务失败。
告警默认只打日志，仅 `--push` 且配置 `STOCK_SCHEDULER_WEBHOOK_URL` 时外发（探针永不外发）。

⚠️ 跑批正确性**禁止**复用 `technical/core.py:stale_trading_days()` 当门槛：
它 >3 个交易日才告警，是为「提示用户」设的，1 天滞后它会放行——详见
`docs/scheduling.md`。
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

import yaml

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SCRIPTS_DIR.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from webhook import ALERT_KEYWORD_ENV, ALERT_WEBHOOK_ENV, WEBHOOK_ENV, send_text_webhook  # noqa: E402

from common.exceptions.silent_fallback import log_silent_fallback  # noqa: E402
from data.config import (  # noqa: E402
    holiday_table_years,
    is_holiday_table_covering,
    is_trading_day,
)

DEFAULT_STATE_DIR = _SCRIPTS_DIR / "data" / ".run"

EXIT_OK = 0
EXIT_DATA_NOT_READY = 2
EXIT_FAILED = 3

# 单个 runner 子进程的默认硬超时（秒）。长任务（backtest/screener）可在
# scheduling.yaml 用 timeout_seconds 覆盖；超时后杀进程组并落 status=timeout，
# 当日不再重试，避免拖住整天心跳。
DEFAULT_TASK_TIMEOUT_SECONDS = 1800

# 数据 stale 比例阈值（screener 层用；runner 层只做 canary）
STALE_RATIO_THRESHOLD = 0.20

# running 状态的最长可信时长（review 2026-11-27 §4.10）。
# 为什么需要：run_task 在真正执行命令**之前**就把 status="running" 落盘，而 decide
# 见到 running 直接 skip_running —— 进程被 kill -9 / 机器重启 / launchd 强杀后，
# 状态文件会永远停在 running，当日槽位从此永远 skip 且 tick 返回 EXIT_OK，**没有
# 任何失败信号**。超过该阈值即视为「旧进程已死」，按失败处理：告警 + 允许重跑。
# 取 2 小时远大于现有槽位（08:45 盘前探针为秒级）的正常耗时，不会把长任务误判。
STALE_RUNNING_THRESHOLD = timedelta(hours=2)


@dataclass(frozen=True)
class Task:
    """一个槽位。

    Attributes:
        name: 任务名（幂等键与日志都用它）
        at: 槽位时刻 "HH:MM"（本地时区）
        command: 要执行的命令；None 表示纯占位（P0 空跑用）
        deadline: 数据就绪重试截止时刻；到点后仍未开始跑才告警
        require_data_date: 是否要求 canary 的末根 K 线日期 == TARGET_DATE
        canaries: canary 代码（3–5 只大票即可，判断整体是否就绪）
        backfill_at: 次日兜底重跑窗口起点（None 表示不兜底）
        timeout_seconds: 子进程硬超时秒数（默认 1800）
    """

    name: str
    at: str
    command: tuple[str, ...] | None = None
    deadline: str = "19:00"
    require_data_date: bool = False
    canaries: tuple[str, ...] = ("sh601857", "sh600519", "sz000001")
    backfill_at: str | None = "08:00"
    probe: bool = False
    timeout_seconds: int = DEFAULT_TASK_TIMEOUT_SECONDS


# 槽位唯一事实源：scripts/config/scheduling.yaml。
# **同一槽位只允许一边负责内容**：08:45 盘前卡的正文由 DSH 会话定时产出并推群，
# 本 runner 只做「取数探针」（指数快照落日志、验证链路与数据就绪），故槽名带
# `_probe`、不推送、不发群。15:05 收盘快照的 DSH 旧调度已移除并完成内容权移交，
# 由 runner 以 runner_state=owner 接管。其余业务槽位在 owner 定死前 runner 不接
# （配置里 runner_state=not_connected / runner_command=null）。
_HERE = Path(__file__).resolve().parent.parent
_PY = sys.executable
SCHEDULING_CONFIG = _HERE / "config" / "scheduling.yaml"
RUNNER_STATES = frozenset({"probe", "owner", "not_connected", "mechanism"})
_PROBE_SUFFIX = "_probe"
BACKFILL_DEADLINE = "08:45"
ALERT_WEBHOOK_ENV = ALERT_WEBHOOK_ENV


def parse_hhmm(value: str) -> dtime:
    hour, _, minute = value.partition(":")
    return dtime(int(hour), int(minute))


def validate_slots(slots: object) -> None:
    """校验槽位配置：时间/名称唯一、owner 单一、probe 命名与命令约束。"""
    if not isinstance(slots, list) or not slots:
        raise ValueError("scheduling.yaml 必须包含非空 slots 列表")
    seen_names: set[str] = set()
    seen_times: set[str] = set()
    for slot in slots:
        if not isinstance(slot, dict):
            raise ValueError(f"槽位必须是 dict: {slot!r}")
        name = slot.get("name")
        at = slot.get("at")
        if not isinstance(name, str) or not name:
            raise ValueError(f"槽位缺少 name: {slot!r}")
        if name in seen_names:
            raise ValueError(f"槽位 name 重复: {name}")
        seen_names.add(name)
        try:
            at_time = parse_hhmm(str(at))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name}: at 非法: {at!r}") from exc
        at_key = f"{at_time.hour:02d}:{at_time.minute:02d}"
        if at_key in seen_times:
            raise ValueError(f"槽位时点重复: {at_key}")
        seen_times.add(at_key)
        deadline = slot.get("deadline", "19:00")
        if parse_hhmm(str(deadline)) < at_time:
            raise ValueError(f"{name}: deadline {deadline} 早于槽位 {at_key}")
        state = slot.get("runner_state")
        if state not in RUNNER_STATES:
            raise ValueError(f"{name}: runner_state 非法: {state!r}")
        owner = slot.get("content_owner")
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError(f"{name}: 缺少 content_owner（一个时点只允许一个内容 owner）")
        command = slot.get("runner_command")
        if state == "probe":
            if not name.endswith(_PROBE_SUFFIX):
                raise ValueError(f"{name}: probe 槽位名必须以 {_PROBE_SUFFIX} 结尾")
            if not isinstance(command, list) or not command:
                raise ValueError(f"{name}: probe 槽位必须配置 runner_command")
        elif state == "owner":
            if not isinstance(command, list) or not command:
                raise ValueError(f"{name}: owner 槽位必须配置 runner_command")
        else:
            if command is not None:
                raise ValueError(f"{name}: runner_state={state} 不应配置 runner_command（禁止接管未定 owner 的槽位）")
        backfill = slot.get("backfill_at")
        if backfill is not None:
            parse_hhmm(str(backfill))
        timeout = slot.get("timeout_seconds")
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
                raise ValueError(f"{name}: timeout_seconds 必须是正整数秒: {timeout!r}")


def load_slots(config_path: Path | str | None = None) -> tuple[dict, ...]:
    path = Path(config_path) if config_path is not None else SCHEDULING_CONFIG
    payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    slots = payload.get("slots") if isinstance(payload, dict) else None
    if not isinstance(slots, list):
        raise ValueError("scheduling.yaml 必须包含 slots 列表")
    validate_slots(slots)
    return tuple(slots)


def build_tasks(slots: tuple[dict, ...] | list[dict] | None = None) -> tuple[Task, ...]:
    """只把 runner_command 非空的槽位转成 Task；未接/兜底机制槽位不进入 TASKS。"""
    entries = tuple(slots) if slots is not None else load_slots()
    validate_slots(list(entries))
    tasks: list[Task] = []
    for slot in entries:
        command = slot.get("runner_command")
        if not command:
            continue
        script = slot.get("runner_script") or command[0]
        args = command[1:]
        resolved = _REPO_ROOT / script if not Path(script).is_absolute() else Path(script)
        if not resolved.is_file():
            raise FileNotFoundError(f"{slot['name']}: runner_command 脚本不存在: {resolved}")
        canaries = slot.get("canaries")
        tasks.append(
            Task(
                name=slot["name"],
                at=slot["at"],
                command=(_PY, str(resolved), *[str(a) for a in args]),
                deadline=slot.get("deadline", "19:00"),
                require_data_date=bool(slot.get("require_data_date", False)),
                canaries=tuple(canaries) if canaries else ("sh601857", "sh600519", "sz000001"),
                backfill_at=slot.get("backfill_at"),
                probe=slot.get("runner_state") == "probe",
                timeout_seconds=slot.get("timeout_seconds") or DEFAULT_TASK_TIMEOUT_SECONDS,
            )
        )
    return tuple(tasks)


SLOTS: tuple[dict, ...] = load_slots()
TASKS: tuple[Task, ...] = build_tasks(SLOTS)


# ---------- 时间与键 ----------


def task_key(day: date, task: Task) -> str:
    """幂等键：日期 + 任务名 + 槽位，槽位用 HHMM 避免文件名里有冒号。"""
    return f"{day.isoformat()}__{task.name}__{task.at.replace(':', '')}"


def previous_trading_day(day: date) -> date:
    probe = day - timedelta(days=1)
    for _ in range(14):
        if is_trading_day(probe):
            return probe
        probe -= timedelta(days=1)
    raise RuntimeError(f"{day} 往前 14 天找不到交易日")


# ---------- 状态存储（幂等） ----------


def state_path(state_dir: Path, key: str) -> Path:
    return state_dir / f"{key}.json"


def read_state(state_dir: Path, key: str) -> dict:
    path = state_path(state_dir, key)
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def write_state(state_dir: Path, key: str, state: dict) -> None:
    import tempfile

    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_path(state_dir, key)
    fd, tmp_name = tempfile.mkstemp(dir=state_dir, prefix=f".{key}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fd = -1
            fh.write(json.dumps(state, ensure_ascii=False, indent=1))
        tmp_path.replace(path)
    except Exception:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        tmp_path.unlink(missing_ok=True)
        raise


def is_done(state: dict) -> bool:
    return state.get("status") == "ok"


def parse_state_time(value: object) -> datetime | None:
    """解析状态文件里的 ISO 时间；缺失/类型错/格式错一律返回 None。

    向后兼容：旧状态文件没有 `started_at`、或被手工改成非法字符串时，绝不能抛
    异常把整轮心跳打断（review 2026-11-27 §4.10 要求「旧状态文件缺 started_at
    时不能崩」）。
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def state_mtime(state_dir: Path, key: str) -> datetime | None:
    """状态文件最后写入时间（旧状态文件缺 started_at 时的兜底年龄依据）。"""
    try:
        return datetime.fromtimestamp(state_path(state_dir, key).stat().st_mtime)
    except OSError:
        return None


def running_started_at(state: dict, mtime: datetime | None = None) -> datetime | None:
    """running 的起点：优先 started_at，旧状态文件没有则退回状态文件 mtime。"""
    started = parse_state_time(state.get("started_at"))
    if started is not None:
        return started
    return mtime


def is_stale_running(
    state: dict,
    now: datetime,
    mtime: datetime | None = None,
    threshold: timedelta | None = None,
) -> bool:
    """running 是否已超过可信时长（视为进程已死）。

    无法判定年龄（既无 started_at 也无 mtime）时返回 False：保持原有
    `skip_running` 语义，宁可少重启一次，也不因信息缺失误判并发跑两份。
    """
    if state.get("status") != "running":
        return False
    started = running_started_at(state, mtime)
    if started is None:
        return False
    limit = STALE_RUNNING_THRESHOLD if threshold is None else threshold
    return now - started > limit


# ---------- 单实例锁 ----------


@contextmanager
def task_lock(state_dir: Path, task: Task):
    """非阻塞单实例锁；拿不到锁 yield False。"""
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / f"{task.name}.lock"
    with open(path, "w", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


# ---------- 数据就绪（canary 抽样） ----------


def probe_data_date(codes: tuple[str, ...]) -> dict[str, str]:
    """取每只 canary 的末根日 K 日期（只读公开 API，不做全池扫描）。

    **必须 `use_cache=False`**：`get_kline()` 命中缓存时不比对末根日期，TTL 1 小时内
    会把旧 K 线原样返回。走缓存的话「数据未就绪」会一直成立到 TTL 过期，重试永远
    过不去；3 只 canary 穿透取数成本可忽略。
    """
    from data import get_kline

    result: dict[str, str] = {}
    for code in codes:
        try:
            bars = get_kline(code, 240, 3, use_cache=False)
        except Exception as exc:
            # 取不到就是「未就绪」，交给上层决定重试；但要留痕，否则重试原因无从排查
            log_silent_fallback("dev.scheduled_task.probe_data_date", exc)
            result[code] = ""
            continue
        result[code] = bars[-1].to_dict().get("day", "") if bars else ""
    return result


def data_ready(codes: tuple[str, ...], target: date) -> tuple[bool, dict[str, str]]:
    """canary 的末根日期是否都已到 target（None/空 codes 视为就绪）。"""
    if not codes:
        return True, {}
    found = probe_data_date(codes)
    expected = target.isoformat()
    return all(day == expected for day in found.values()), found


# ---------- 判定与执行 ----------


def decide(
    task: Task,
    now: datetime,
    state: dict,
    trading: bool,
    *,
    mtime: datetime | None = None,
) -> str:
    """返回该槽位在这一刻应当做什么：skip_* / run / alert_*。

    `mtime` 是状态文件的修改时间，仅在旧状态文件缺 `started_at` 时作为年龄兜底
    （向后兼容，见 `running_started_at`）。
    """
    if is_done(state):
        return "skip_done"
    if not trading:
        return "skip_not_trading_day"
    if now.time() < parse_hhmm(task.at):
        return "skip_not_due"
    status = state.get("status")
    if status == "running":
        if is_stale_running(state, now, mtime):
            # review 2026-11-27 §4.10：进程被杀后状态永远停在 running，
            # 旧逻辑在这里直接 skip_running → 当日永远跳过且无任何告警。
            return "alert_stale_running"
        return "skip_running"
    if status == "deadline_missed":
        # 已过 deadline 且已告警过一次：停止重试，不再每 5 分钟刷屏
        return "skip_deadline_missed"
    if status == "timeout":
        # 已因单任务超时被终止并告警过：当日不再重试，避免长任务反复拖住心跳
        return "skip_timeout"
    if now.time() >= parse_hhmm(task.deadline):
        if not state.get("started_at"):
            # 「仍未开始跑」才告警；已开跑但没结束是正常的长任务
            return "alert_not_started"
        if status == "data_not_ready":
            # 反向漏洞（review 2026-11-27 §4.10）：已 started 但数据一直没就绪，
            # 原来既命不中 alert_not_started（started_at 非空），又每 5 分钟
            # 无限重试、永远返回 EXIT_OK。到 deadline 必须告警并停止重试。
            return "alert_data_not_ready"
    return "run"


def _run_command(command: list[str], env: dict[str, str], timeout_seconds: int) -> tuple[int, bool]:
    """执行槽位命令；超时杀整个进程组（含 scheduled_job 孙进程），返回 (exit, timed_out)。"""
    proc = subprocess.Popen(  # noqa: S603 - 命令由代码内常量化，非用户输入
        list(command),
        cwd=_REPO_ROOT,
        env=env,
        start_new_session=True,
    )
    try:
        return proc.wait(timeout=timeout_seconds), False
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return EXIT_FAILED, True


def _send_webhook(message: str, url: str, timeout: float = 5.0) -> bool:
    """发送兼容企业微信/钉钉的 text webhook（委托 webhook.send_text_webhook）。"""
    keyword = os.environ.get(ALERT_KEYWORD_ENV, "").strip()
    if keyword:
        return send_text_webhook(message, url, timeout=timeout, keyword=keyword)
    return send_text_webhook(message, url, timeout=timeout)


def _notify(message: str, enable_push: bool) -> None:
    """失败/告警通知：始终打日志；仅 --push 且配置 webhook 时外发。"""
    print(f"ALERT {message}", flush=True)
    if not enable_push:
        return
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    if not url:
        print(f"(push 未配置 {WEBHOOK_ENV}，已跳过) {message}", flush=True)
        return
    ok = _send_webhook(message, url)
    print(f"(push {'已发送' if ok else '发送失败'}) {message}", flush=True)


def run_task(
    task: Task,
    now: datetime,
    state_dir: Path,
    *,
    dry_run: bool = False,
    push: bool = False,
    target_date: date | None = None,
    restart_stale: bool = False,
) -> int:
    """执行一个槽位，写幂等状态，返回退出码。

    restart_stale=True 表示调用方（tick）已判定旧状态是「卡死的 running」，允许
    清掉并重跑（review 2026-11-27 §4.10）。仍先抢 flock：若旧进程其实还活着并
    持有锁，这里会走「已有实例在跑」分支，不会并发起第二份。
    """
    if task.probe:
        push = False  # 探针只留日志，禁止外发群消息
    day = target_date or now.date()
    key = task_key(day, task)
    state = read_state(state_dir, key)

    if is_done(state):
        print(f"SKIP {task.name} {key} 已完成")
        return EXIT_OK

    if dry_run:
        print(f"DRY-RUN {task.name} {key} 本应执行: {task.command}")
        return EXIT_OK

    with task_lock(state_dir, task) as acquired:
        if not acquired:
            print(f"SKIP {task.name} 已有实例在跑")
            return EXIT_OK

        state = read_state(state_dir, key)
        if is_done(state):
            return EXIT_OK

        stale_from: str | None = None
        if restart_stale and state.get("status") == "running":
            # 只记录证据，不单独落 failed：本次立刻写 running 覆盖，重跑结果更权威
            stale_from = str(state.get("started_at") or "unknown")
            print(
                f"STALE {task.name} 清除卡死的 running 状态（started_at={stale_from}），重新执行",
                flush=True,
            )

        state = {
            "task": task.name,
            "slot": task.at,
            "date": day.isoformat(),
            "status": "running",
            "started_at": now.isoformat(timespec="seconds"),
        }
        if stale_from is not None:
            # 审计：留下「这次是被 stale 判定重启的」证据，--list/排障可复查
            state["stale_from"] = stale_from
        write_state(state_dir, key, state)

        if task.require_data_date:
            ready, found = data_ready(task.canaries, day)
            state["canary"] = found
            if not ready:
                state["status"] = "data_not_ready"
                state["finished_at"] = datetime.now().isoformat(timespec="seconds")
                write_state(state_dir, key, state)
                print(f"DATA-NOT-READY {task.name} 目标日 {day} canary={found}")
                return EXIT_DATA_NOT_READY

        env = dict(os.environ)
        env.update({"TARGET_DATE": day.isoformat(), "SLOT": task.at, "TASK": task.name})

        if task.command is None:
            state["status"] = "ok"
            state["exit"] = EXIT_OK
            state["finished_at"] = datetime.now().isoformat(timespec="seconds")
            write_state(state_dir, key, state)
            print(f"OK {task.name} {key}（占位任务）")
            return EXIT_OK

        timed_out = False
        try:
            code, timed_out = _run_command(list(task.command), env, task.timeout_seconds)
        except OSError as exc:
            code = EXIT_FAILED
            print(f"ERROR {task.name}: {exc}", file=sys.stderr)

        state["exit"] = code
        state["finished_at"] = datetime.now().isoformat(timespec="seconds")
        if timed_out:
            state["status"] = "timeout"
            state["timed_out"] = True
            state["timeout_seconds"] = task.timeout_seconds
            _notify(f"{task.name} 超时（>{task.timeout_seconds}s），已终止进程组并停止当日重试", push)
        elif code == EXIT_OK:
            state["status"] = "ok"
        elif code == EXIT_DATA_NOT_READY:
            state["status"] = "data_not_ready"
            _notify(f"{task.name} 数据未就绪(exit 2)，等待重试", push)
        else:
            state["status"] = "failed"
            _notify(f"{task.name} 失败(exit {code})", push)
        write_state(state_dir, key, state)
        print(f"DONE {task.name} {key} status={state['status']} exit={code}")
        return code


def tick(
    now: datetime,
    tasks: tuple[Task, ...],
    state_dir: Path,
    *,
    dry_run: bool = False,
    push: bool = False,
) -> int:
    """launchd 心跳入口：判断并执行到期的槽位。"""
    today = now.date()
    trading = is_trading_day(today)
    results: dict[str, int] = {}

    if not is_holiday_table_covering(today):
        # 整年缺失时，该年所有节假日都会被当成交易日——必须显式告警，不许静默放行
        print(
            f"ALERT 节假日表未覆盖 {today.year} 年（已覆盖 {sorted(holiday_table_years())}），"
            "该年休市日会被当作交易日",
            flush=True,
        )

    priority = {EXIT_OK: 0, EXIT_DATA_NOT_READY: 1, EXIT_FAILED: 2}

    def _merge_result(name: str, code: int) -> None:
        previous = results.get(name, EXIT_OK)
        if priority.get(code, 2) > priority.get(previous, 0):
            results[name] = code
        else:
            results.setdefault(name, code)

    # 次日兜底必须在所有当日槽位之前串行执行（08:00 → 08:45 盘前，不并行）。
    if trading:
        for task in tasks:
            if not task.backfill_at:
                continue
            prev = previous_trading_day(today)
            if is_done(read_state(state_dir, task_key(prev, task))):
                continue
            window_start = parse_hhmm(task.backfill_at)
            window_end = min(parse_hhmm(task.at), parse_hhmm(BACKFILL_DEADLINE))
            if not (window_start <= now.time() < window_end):
                continue
            print(f"BACKFILL {task.name} 目标日 {prev}", flush=True)
            code = run_task(
                task,
                now,
                state_dir,
                dry_run=dry_run,
                push=push and not task.probe,
                target_date=prev,
            )
            _merge_result(task.name, code)

    for task in tasks:
        task_push = push and not task.probe
        key = task_key(today, task)
        state = read_state(state_dir, key)
        # mtime 兜底：旧状态文件没有 started_at 时，用文件最后写入时间判 running 年龄
        decision = decide(task, now, state, trading, mtime=state_mtime(state_dir, key))
        if decision == "skip_done":
            _merge_result(task.name, EXIT_OK)
            continue
        if decision == "skip_not_trading_day":
            print(f"SKIP {task.name} 今日非交易日")
            _merge_result(task.name, EXIT_OK)
            continue
        if decision == "skip_not_due":
            _merge_result(task.name, EXIT_OK)
            continue
        if decision == "skip_running":
            print(f"SKIP {task.name} 正在运行")
            _merge_result(task.name, EXIT_OK)
            continue
        if decision == "skip_deadline_missed":
            # 已过 deadline 且已告警过一次：停止重试，也不再重复刷告警
            print(f"SKIP {task.name} 已过 deadline 且已告警，停止重试")
            _merge_result(task.name, EXIT_OK)
            continue
        if decision == "skip_timeout":
            print(f"SKIP {task.name} 已因超时终止，停止当日重试")
            _merge_result(task.name, EXIT_FAILED)
            continue
        if decision == "alert_stale_running":
            # 进程被杀后状态卡在 running：显式告警 + 允许重跑（run_task 仍会先抢
            # flock，旧进程若真活着则不会并发起第二份）
            _notify(
                f"{task.name} 状态 running 已超过 {STALE_RUNNING_THRESHOLD}"
                f"（started_at={state.get('started_at', '无')}），疑似进程被杀，按失败处理并重跑",
                task_push,
            )
            code = run_task(
                task, now, state_dir, dry_run=dry_run, push=task_push, target_date=today, restart_stale=True
            )
            _merge_result(task.name, code)
            continue
        if decision == "alert_not_started":
            _notify(f"{task.name} 到 {task.deadline} 仍未开始跑（数据可能未就绪）", task_push)
            state["status"] = "deadline_missed"
            state["alerted_at"] = now.isoformat(timespec="seconds")
            write_state(state_dir, key, state)
            _merge_result(task.name, EXIT_DATA_NOT_READY)
            continue
        if decision == "alert_data_not_ready":
            # 已 started 但数据到 deadline 仍未就绪：告警 + 落 deadline_missed，
            # 后续 tick 走 skip_deadline_missed，停止无限重试（review §4.10）
            _notify(f"{task.name} 已开跑但数据到 {task.deadline} 仍未就绪，停止重试（当日槽位作废）", task_push)
            state["status"] = "deadline_missed"
            state["alerted_at"] = now.isoformat(timespec="seconds")
            write_state(state_dir, key, state)
            _merge_result(task.name, EXIT_DATA_NOT_READY)
            continue
        code = run_task(task, now, state_dir, dry_run=dry_run, push=task_push, target_date=today)
        _merge_result(task.name, code)

    if not tasks:
        print(f"TICK {now.isoformat(timespec='seconds')} trading_day={trading} " f"tasks=0（P0：未接入业务槽位）")
        return EXIT_OK

    print(f"TICK {now.isoformat(timespec='seconds')} trading_day={trading} results={results}")
    if any(code not in (EXIT_OK, EXIT_DATA_NOT_READY) for code in results.values()):
        return EXIT_FAILED
    if any(code == EXIT_DATA_NOT_READY for code in results.values()):
        return EXIT_DATA_NOT_READY
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="统一调度入口（launchd 心跳驱动）")
    parser.add_argument("--tick", action="store_true", help="心跳：判断并执行到期槽位")
    parser.add_argument("--task", help="只跑指定任务")
    parser.add_argument("--list", action="store_true", help="列出已接入的 runner 任务与今日状态")
    parser.add_argument("--slots", action="store_true", help="列出 scheduling.yaml 全部规划槽位与归属")
    parser.add_argument("--dry-run", action="store_true", help="只打日志，不执行命令")
    parser.add_argument(
        "--push",
        action="store_true",
        help=f"失败时推 webhook（需环境变量 {WEBHOOK_ENV}，探针永不外发，默认关）",
    )
    parser.add_argument("--state-dir", default=str(DEFAULT_STATE_DIR), help="状态目录")
    args = parser.parse_args(argv)

    state_dir = Path(args.state_dir)
    now = datetime.now()

    if args.slots:
        for slot in SLOTS:
            key = f"{{date}}__{slot['name']}__{slot['at'].replace(':', '')}"
            print(
                f"  {slot['at']} {slot['name']:<18} state={slot['runner_state']:<13} "
                f"owner={slot['content_owner']} key={key}"
            )
        return EXIT_OK

    if args.list:
        trading = is_trading_day(now.date())
        print(f"今日 {now.date()} trading_day={trading}")
        for task in TASKS:
            state = read_state(state_dir, task_key(now.date(), task))
            print(f"  {task.at} {task.name:<16} status={state.get('status', 'pending')}")
        if not TASKS:
            print("  （P0：尚未接入业务槽位）")
        return EXIT_OK

    if args.task:
        matched = [t for t in TASKS if t.name == args.task]
        if not matched:
            print(f"❌ 未知任务: {args.task}；已注册: {[t.name for t in TASKS]}", file=sys.stderr)
            return EXIT_FAILED
        return run_task(matched[0], now, state_dir, dry_run=args.dry_run, push=args.push and not matched[0].probe)

    if args.tick:
        return tick(now, TASKS, state_dir, dry_run=args.dry_run, push=args.push)

    parser.print_help()
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
