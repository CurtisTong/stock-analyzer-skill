"""异常和中断也应遵守命令行 JSON 协议。"""

import json
import sys

import pytest

from common.cli_base import emit_error, handle_errors
from common.exceptions import RateLimitError, ScreenerTimeoutError


@pytest.mark.parametrize(
    "error,code,exit_code",
    [
        (RuntimeError("internal request details"), "compute_failed", 1),
        (TimeoutError(), "timeout", 1),
        (ScreenerTimeoutError(30, 31), "timeout", 2),
        (RateLimitError("https://example.invalid"), "rate_limited", 1),
        (KeyboardInterrupt(), "interrupted", 130),
    ],
)
def test_json_failure_uses_one_document(monkeypatch, capsys, error, code, exit_code):
    monkeypatch.setattr(sys, "argv", ["example.py", "-j"])
    with pytest.raises(SystemExit) as exc, handle_errors():
        raise error
    assert exc.value.code == exit_code
    streams = capsys.readouterr()
    result = json.loads(streams.out)
    assert result["error_code"] == code and result["error"] in streams.err
    assert "internal request details" not in streams.out


def test_explicit_error_is_not_emitted_twice(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["example.py", "--json"])
    with pytest.raises(SystemExit) as exc, handle_errors():
        emit_error("空结果", True)
    assert exc.value.code == 1
    assert json.loads(capsys.readouterr().out) == {"error": "空结果", "error_code": "no_data"}


def test_debug_trace_stays_on_stderr(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["example.py", "--debug", "--json"])
    with pytest.raises(SystemExit), handle_errors():
        raise RuntimeError("内部详情")
    streams = capsys.readouterr()
    assert "Traceback" in streams.err and "内部详情" in streams.err
    assert "Traceback" not in json.loads(streams.out)["error"]


def test_flag_after_separator_is_positional(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["example.py", "--", "--json"])
    with pytest.raises(SystemExit), handle_errors():
        raise TimeoutError
    streams = capsys.readouterr()
    assert not streams.out and "超时" in streams.err
