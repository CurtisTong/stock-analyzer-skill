"""网络型 CLI 契约用例的环境容错：可审计、受限、不改变断言语义的重试。

背景
----
``tests/unit/test_cli_contract_aggregators.py`` 与
``tests/unit/test_fix_cli_contract_p2026.py`` 用子进程驱动真实 CLI（``-j``）。
其中一部分用例的**输入侧依赖外部数据源状态**：数据源限流（429 /
Push2RateLimitError）、连接被重置（Remote end closed）、超时、宏观 RED 等瞬时
状态会让 CLI 走 ``handle_errors()`` 兜底分支（stdout 为空 / 非 JSON / 非预期退出
码），表现为"全量跑单点失败、单跑通过"。

本模块只做一件事：把"疑似环境性失败"识别出来，有限重试，并把重试过程记录成
可审计的 ``AttemptRecord``；**断言语义完全不变**——重试用尽后返回最后一次结果，
由调用方按原断言正常 fail。

边界（哪些绝不重试）
--------------------
1. stdout 是合法 JSON 且带 ``error_code``：这是 CLI 自己给出的确定性业务失败
   （``no_data`` / ``compute_failed`` / ``halted_by_risk`` 等），属于契约输出，
   重试只会掩盖真实契约缺陷。
2. stderr 没有环境关键词：按结构性契约缺陷处理（例如 "AssertionError"/traceback
   打印到 stderr 但无任何网络/限流/超时信号）。
3. ``subprocess.TimeoutExpired``：超时本身就可能是环境波动，但重试会成倍放大 CI
   时长，不在本 helper 覆盖范围；保持调用方既有的一次性失败语义（直接抛出）。
4. 非法 JSON 且无环境关键词：JSON 结构契约失败，不重试。

默认 predicate（保守）
----------------------
``is_environmental_failure(cp)`` 为 True 当且仅当：

- 本次不是"成功"（``returncode != 0`` 或 stdout 为空）；**且**
- stderr 命中 ``ENVIRONMENT_KEYWORDS``（限流/超时/连接/空数据）；**且**
- stdout 不是带 ``error_code`` 的合法 JSON。

即 spec 的"非预期 exit code 且 stderr 含关键词 / stdout 为空但 stderr 含关键词"，
并额外把"CLI 已给出确定性 JSON 失败"排除在重试之外。

用法
----
::

    from tests.helpers.cli_retry import run_cli_with_retry

    cp = run_cli_with_retry("kline.py", "-j", "sh999999")
    assert cp.returncode != 0, f"kline 失败仍 rc=0；{cp.retry_note}"
    payload = cp.json()  # 解析失败时 AssertionError 里自动带重试记录

    # 成功路径 / 契约路径可在需要时传自定义 predicate（仍建议保守）
    cp = run_cli_with_retry("backtest.py", ..., predicate=my_predicate)
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent

# 环境性失败关键词（小写匹配 stderr）。只收"网络/限流/超时/空数据"这一层，
# 不放"失败/错误"等泛词，避免把真实契约失败误判为环境抖动。
ENVIRONMENT_KEYWORDS: tuple[str, ...] = (
    # 限流
    "429",
    "too many requests",
    "rate limit",
    "rate-limit",
    "ratelimit",
    "rate_limit",
    "push2ratelimiterror",
    "限流",
    "请求过多",
    "请求频率",
    "接口频繁",
    "频率超过",
    # 超时
    "timeout",
    "timed out",
    "time out",
    "超时",
    # 连接
    "connection",
    "connectionerror",
    "connection refused",
    "connection reset",
    "remote end closed",
    "断开了连接",
    "连接被",
    "网络断开",
    # 空数据（数据源侧"没有返回"而非"标的确实无数据"）
    "no_data",
    "no data",
    "empty data",
    "空数据",
    "数据为空",
)


def matched_environment_keywords(stderr: str) -> tuple[str, ...]:
    """返回 stderr 命中的环境关键词（保持出现顺序，便于审计）。"""
    text = (stderr or "").lower()
    return tuple(kw for kw in ENVIRONMENT_KEYWORDS if kw in text)


def has_environment_signal(stderr: str) -> bool:
    """stderr 是否出现已知环境性失败信号。"""
    return bool(matched_environment_keywords(stderr))


def _try_json(stdout: str) -> object | None:
    try:
        return json.loads(stdout)
    except (json.JSONDecodeError, TypeError):
        return None


def is_deterministic_cli_failure(cp: subprocess.CompletedProcess) -> bool:
    """stdout 是否为 CLI 自己给出的确定性 JSON 失败（带 error_code）。

    这类输出是契约的一部分（如 ``{"error": ..., "error_code": "no_data"}``），
    出现即表示 CLI 正常走了失败分支，不能当环境抖动重试。
    """
    payload = _try_json(cp.stdout)
    return isinstance(payload, dict) and bool(payload.get("error_code"))


def is_environmental_failure(cp: subprocess.CompletedProcess) -> bool:
    """默认 predicate：保守判定"环境性失败"（见模块 docstring）。"""
    if cp.returncode == 0 and cp.stdout.strip():
        return False  # 成功，无需重试
    if not has_environment_signal(cp.stderr):
        return False  # 无环境信号 → 结构性契约失败，不重试
    return not is_deterministic_cli_failure(cp)


@dataclass(frozen=True)
class AttemptRecord:
    """单次尝试的可审计记录。"""

    number: int  # 1-based
    returncode: int
    stdout_chars: int
    environmental: bool  # predicate 判定结果
    evidence: tuple[str, ...]  # 命中的环境关键词（空 = 未命中）

    def describe(self) -> str:
        flag = "环境性失败（有剩余 attempts 则重试）" if self.environmental else "非环境性失败或成功（停止）"
        evidence = f"；命中: {', '.join(self.evidence)}" if self.evidence else ""
        return f"第 {self.number} 次: exit={self.returncode}, stdout={self.stdout_chars} 字, {flag}{evidence}"


@dataclass(frozen=True)
class CliRetryResult:
    """重试后的最终结果（CompletedProcess 的轻量替身，便于断言与审计）。"""

    script: str
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    attempts: tuple[AttemptRecord, ...]

    @property
    def environmental_retries(self) -> int:
        """实际发生的环境性重试次数（= 总尝试数 - 1，仅当最后一次仍有环境信号）。"""
        return sum(1 for record in self.attempts[:-1] if record.environmental)

    @property
    def retry_note(self) -> str:
        """审计用说明：最终失败信息里带上"已重试 N 次（环境性）"。"""
        n = self.environmental_retries
        if n == 0:
            return "未重试"
        evidence = sorted({kw for record in self.attempts[:-1] for kw in record.evidence})
        hit = f"；命中: {', '.join(evidence)}" if evidence else ""
        return f"已重试 {n} 次（环境性{hit}）"

    def json(self) -> object:
        """解析 stdout；失败时 AssertionError 自动带重试记录（可审计）。"""
        try:
            return json.loads(self.stdout)
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"{self.script} {' '.join(self.args)}: stdout 不是合法 JSON（{exc}）；"
                f"{self.retry_note}；stdout 前 200 字: {self.stdout[:200]!r}"
            ) from exc

    def describe(self) -> str:
        lines = [f"$ python {self.script} {' '.join(self.args)}"]
        lines.extend(f"  {record.describe()}" for record in self.attempts)
        lines.append(f"  {self.retry_note}")
        return "\n".join(lines)


def _run_once(script: str, args: tuple[str, ...], *, timeout: float, cwd: Path) -> subprocess.CompletedProcess:
    """执行一次 CLI；独立成函数便于单测 monkeypatch（不真的起子进程）。"""
    return subprocess.run(
        [sys.executable, str(cwd / "scripts" / script), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(cwd),
    )


def run_cli_with_retry(
    script: str,
    *args: str,
    attempts: int = 2,
    delay: float = 1.0,
    predicate: Callable[[subprocess.CompletedProcess], bool] | None = None,
    timeout: float = 180,
    cwd: Path | str | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> CliRetryResult:
    """跑``scripts/<script> <args>``，仅对 predicate 判定的环境性失败有限重试。

    Args:
        script: ``scripts/`` 下的脚本文件名（如 ``"kline.py"``）。
        *args: 透传给脚本的参数。
        attempts: 最多尝试次数（含首次），默认 2。
        delay: 两次尝试之间的等待秒数；``0`` 表示不等待（单测可注入）。
        predicate: 环境性失败判定；默认 ``is_environmental_failure``（保守）。
            仅当返回 True 时重试；返回 False 立即返回该次结果。
        timeout: 单次子进程超时（秒）。``TimeoutExpired`` 直接抛出，不重试
            （见模块 docstring 边界 3）。
        cwd: 仓库根目录；默认本文件推得的项目根。
        sleep: 等待函数（默认 ``time.sleep``），单测可注入以记录延迟。

    Returns:
        CliRetryResult：最后一次尝试的 stdout/stderr/returncode + 全部尝试记录。
        重试不改变断言语义：调用方按原断言判断最终结果即可。
    """
    if attempts < 1:
        raise ValueError(f"attempts 必须 >= 1，实际 {attempts}")
    if delay < 0:
        raise ValueError(f"delay 必须 >= 0，实际 {delay}")

    judge = predicate or is_environmental_failure
    root = Path(cwd) if cwd is not None else PROJECT_ROOT
    records: list[AttemptRecord] = []
    cp: subprocess.CompletedProcess | None = None

    for index in range(1, attempts + 1):
        cp = _run_once(script, tuple(args), timeout=timeout, cwd=root)
        environmental = bool(judge(cp))
        evidence = matched_environment_keywords(cp.stderr)
        records.append(
            AttemptRecord(
                number=index,
                returncode=cp.returncode,
                stdout_chars=len(cp.stdout or ""),
                environmental=environmental,
                evidence=evidence,
            )
        )
        if not environmental or index == attempts:
            break
        if delay > 0:
            sleep(delay)

    assert cp is not None  # attempts >= 1 保证至少执行一次
    return CliRetryResult(
        script=script,
        args=tuple(args),
        returncode=cp.returncode,
        stdout=cp.stdout or "",
        stderr=cp.stderr or "",
        attempts=tuple(records),
    )
