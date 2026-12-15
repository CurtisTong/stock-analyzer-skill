"""tests/helpers/cli_retry.py 自测：重试判定 / 次数 / 记录 / 可注入延迟。

这些用例不真的起子进程（monkeypatch ``_run_once``），只验证 helper 的
"什么算环境性失败、何时重试、如何审计"三条语义，避免 helper 自己被网络环境
影响。真实 CLI 的接入效果由 ``test_cli_contract_aggregators.py`` /
``test_fix_cli_contract_p2026.py`` 的子进程用例覆盖。
"""

from __future__ import annotations

import subprocess

import pytest

from tests.helpers import cli_retry
from tests.helpers.cli_retry import (
    AttemptRecord,
    CliRetryResult,
    is_environmental_failure,
    matched_environment_keywords,
    run_cli_with_retry,
)


def _cp(returncode: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(args=["fake"], returncode=returncode, stdout=stdout, stderr=stderr)


class _FakeRunner:
    """按序返回预设结果的假子进程执行器（记录调用次数）。"""

    def __init__(self, sequence):
        self.sequence = list(sequence)
        self.calls = 0
        self.seen: list[tuple[str, tuple[str, ...]]] = []

    def __call__(self, script, args, *, timeout, cwd):
        self.seen.append((script, tuple(args)))
        item = self.sequence[self.calls]
        self.calls += 1
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def fake_runner(monkeypatch):
    """返回一个安装器：install(sequence) -> _FakeRunner，并接管 _run_once。"""

    def install(sequence) -> _FakeRunner:
        runner = _FakeRunner(sequence)
        monkeypatch.setattr(cli_retry, "_run_once", runner)
        return runner

    return install


# ═══════════════════════════════════════════════════════════════
# 1. 默认 predicate：环境性 vs 契约性
# ═══════════════════════════════════════════════════════════════


class TestDefaultPredicate:
    @pytest.mark.parametrize(
        "cp",
        [
            pytest.param(_cp(returncode=0, stdout='{"ok": 1}'), id="success"),
            # CLI 自己给出的确定性 JSON 失败：即使 stderr 有限流词也不重试
            pytest.param(
                _cp(returncode=1, stdout='{"error": "x", "error_code": "no_data"}', stderr="HTTP 429 rate limit"),
                id="deterministic-json-failure",
            ),
            # 非 0 退出但无环境关键词：结构性契约失败
            pytest.param(
                _cp(returncode=1, stdout="", stderr="Traceback (most recent call last): AssertionError: boom"),
                id="nonzero-no-env-keyword",
            ),
            # 非 JSON stdout 且无环境关键词：JSON 结构契约失败
            pytest.param(_cp(returncode=1, stdout="这不是 JSON", stderr="boom"), id="non-json-no-keyword"),
        ],
    )
    def test_not_environmental(self, cp):
        assert is_environmental_failure(cp) is False

    @pytest.mark.parametrize(
        "cp",
        [
            pytest.param(_cp(returncode=1, stdout="", stderr="HTTP 429 Too Many Requests"), id="429-empty-stdout"),
            pytest.param(_cp(returncode=1, stdout="", stderr="ReadTimeout: timeout after 10s"), id="timeout"),
            pytest.param(
                _cp(returncode=1, stdout="", stderr="ConnectionResetError: Remote end closed connection"),
                id="remote-end-closed",
            ),
            pytest.param(
                _cp(returncode=1, stdout="", stderr="Push2RateLimitError: 东方财富接口限流，请稍后重试"),
                id="chinese-rate-limit",
            ),
            # stdout 为空（即使 rc=0）也是非成功 + 环境词 → 环境性
            pytest.param(_cp(returncode=0, stdout="", stderr="连接超时（timeout）"), id="empty-stdout-rc0"),
            # stdout 非 JSON 文本 + 环境词 → 环境性（而非 JSON 结构契约失败）
            pytest.param(_cp(returncode=1, stdout="progress...", stderr="Connection refused"), id="non-json-env"),
        ],
    )
    def test_environmental(self, cp):
        assert is_environmental_failure(cp) is True

    def test_keyword_evidence_is_auditable(self):
        cp = _cp(returncode=1, stdout="", stderr="HTTP 429 rate limit; ReadTimeout")
        evidence = matched_environment_keywords(cp.stderr)
        assert "429" in evidence
        assert "rate limit" in evidence
        assert "timeout" in evidence


# ═══════════════════════════════════════════════════════════════
# 2. run_cli_with_retry：重试/不重试/次数/记录
# ═══════════════════════════════════════════════════════════════


class TestRunCliWithRetry:
    def test_environmental_failure_retried_then_success(self, fake_runner):
        runner = fake_runner(
            [
                _cp(returncode=1, stdout="", stderr="HTTP 429 rate limit exceeded"),
                _cp(returncode=0, stdout='{"kline": []}'),
            ]
        )
        result = run_cli_with_retry("kline.py", "-j", "sh999999", attempts=2, delay=0)

        assert runner.calls == 2
        assert result.returncode == 0
        assert result.stdout == '{"kline": []}'
        assert len(result.attempts) == 2
        assert result.attempts[0].environmental is True
        assert result.attempts[1].environmental is False
        assert result.environmental_retries == 1
        assert result.retry_note == "已重试 1 次（环境性；命中: 429, rate limit）"

    def test_contract_failure_not_retried(self, fake_runner):
        """合法 JSON + error_code 是 CLI 的确定性失败输出，重试会掩盖契约缺陷。"""
        runner = fake_runner(
            [
                _cp(
                    returncode=1,
                    stdout='{"error": "无数据", "error_code": "no_data"}',
                    stderr="HTTP 429 rate limit",
                )
            ]
        )
        result = run_cli_with_retry("kline.py", "-j", "sh999999", attempts=3, delay=0)

        assert runner.calls == 1
        assert result.returncode == 1
        assert result.retry_note == "未重试"

    def test_nonzero_exit_without_keyword_not_retried(self, fake_runner):
        runner = fake_runner([_cp(returncode=1, stdout="", stderr="AssertionError: contract broken")])
        result = run_cli_with_retry("kline.py", "-j", "sh999999", attempts=3, delay=0)

        assert runner.calls == 1
        assert result.attempts[0].environmental is False

    def test_attempts_exhausted_returns_last_result(self, fake_runner):
        runner = fake_runner(
            [
                _cp(returncode=1, stdout="", stderr="429 rate limit"),
                _cp(returncode=1, stdout="", stderr="429 rate limit"),
                _cp(returncode=1, stdout="", stderr="429 rate limit"),
            ]
        )
        result = run_cli_with_retry("screener.py", "-j", attempts=3, delay=0)

        assert runner.calls == 3
        assert result.returncode == 1
        assert result.retry_note.startswith("已重试 2 次（环境性")
        assert len(result.attempts) == 3

    def test_attempts_recorded_in_order(self, fake_runner):
        fake_runner(
            [
                _cp(returncode=1, stdout="", stderr="429"),
                _cp(returncode=1, stdout="abc", stderr="timeout"),
                _cp(returncode=0, stdout="{}"),
            ]
        )
        result = run_cli_with_retry("kline.py", attempts=3, delay=0)

        assert [record.number for record in result.attempts] == [1, 2, 3]
        assert [record.returncode for record in result.attempts] == [1, 1, 0]
        assert [record.stdout_chars for record in result.attempts] == [0, 3, 2]
        assert result.attempts[0] == AttemptRecord(
            number=1, returncode=1, stdout_chars=0, environmental=True, evidence=("429",)
        )

    def test_delay_injected(self, fake_runner):
        fake_runner(
            [
                _cp(returncode=1, stdout="", stderr="429"),
                _cp(returncode=1, stdout="", stderr="429"),
                _cp(returncode=0, stdout="{}"),
            ]
        )
        slept: list[float] = []
        run_cli_with_retry("kline.py", attempts=3, delay=2.5, sleep=slept.append)
        assert slept == [2.5, 2.5]

    def test_delay_zero_does_not_sleep(self, fake_runner):
        fake_runner([_cp(returncode=1, stdout="", stderr="429"), _cp(returncode=0, stdout="{}")])
        slept: list[float] = []
        run_cli_with_retry("kline.py", attempts=2, delay=0, sleep=slept.append)
        assert slept == []

    def test_custom_predicate_overrides_default(self, fake_runner):
        runner = fake_runner(
            [_cp(returncode=1, stdout="weird", stderr="no known keyword"), _cp(returncode=1, stdout="")]
        )
        result = run_cli_with_retry("kline.py", attempts=2, delay=0, predicate=lambda cp: True)
        assert runner.calls == 2
        assert len(result.attempts) == 2

    def test_custom_predicate_can_stop_retry(self, fake_runner):
        runner = fake_runner([_cp(returncode=1, stdout="", stderr="429 rate limit")])
        result = run_cli_with_retry("kline.py", attempts=3, delay=0, predicate=lambda cp: False)
        assert runner.calls == 1
        assert result.retry_note == "未重试"

    def test_timeout_expired_propagates_without_retry(self, fake_runner):
        runner = fake_runner([subprocess.TimeoutExpired(cmd=["x"], timeout=1)])
        with pytest.raises(subprocess.TimeoutExpired):
            run_cli_with_retry("kline.py", attempts=2, delay=0)
        assert runner.calls == 1

    @pytest.mark.parametrize("kwargs", [{"attempts": 0}, {"attempts": -1}, {"delay": -1.0}])
    def test_invalid_arguments_rejected(self, kwargs):
        with pytest.raises(ValueError):
            run_cli_with_retry("kline.py", **kwargs)


# ═══════════════════════════════════════════════════════════════
# 3. 可审计输出：json()/describe() 带重试记录
# ═══════════════════════════════════════════════════════════════


class TestAuditableFailure:
    def test_json_parse_failure_carries_retry_note(self):
        result = CliRetryResult(
            script="kline.py",
            args=("-j",),
            returncode=1,
            stdout="not-json",
            stderr="",
            attempts=(
                AttemptRecord(1, 1, 0, True, ("429",)),
                AttemptRecord(2, 1, len("not-json"), False, ("429",)),
            ),
        )
        with pytest.raises(AssertionError) as exc_info:
            result.json()
        message = str(exc_info.value)
        assert "已重试 1 次（环境性" in message
        assert "not-json" in message

    def test_describe_lists_every_attempt(self):
        result = CliRetryResult(
            script="backtest.py",
            args=("-j", "--codes", "sh999999"),
            returncode=1,
            stdout="",
            stderr="429",
            attempts=(
                AttemptRecord(1, 1, 0, True, ("429",)),
                AttemptRecord(2, 1, 0, True, ("429",)),
            ),
        )
        text = result.describe()
        assert "第 1 次" in text
        assert "第 2 次" in text
        assert "已重试 1 次（环境性" in text  # 最后一次仍环境性，但不再重试

    def test_retry_note_merges_evidence(self):
        result = CliRetryResult(
            script="kline.py",
            args=(),
            returncode=1,
            stdout="",
            stderr="",
            attempts=(
                AttemptRecord(1, 1, 0, True, ("429", "timeout")),
                AttemptRecord(2, 1, 0, True, ("connection",)),
                AttemptRecord(3, 1, 0, False, ()),
            ),
        )
        note = result.retry_note
        assert "已重试 2 次（环境性" in note
        for keyword in ("429", "timeout", "connection"):
            assert keyword in note
