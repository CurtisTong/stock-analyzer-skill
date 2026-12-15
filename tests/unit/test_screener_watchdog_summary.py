"""watchdog 超时路径必须结算降级汇总（v1.34.0）。

背景：全市场筛选跑满 deadline 时 watchdog 走 ``os._exit(2)`` 硬退出，
``_run_main`` 的收尾路径被完全绕过——正常路径那行"降级汇总"在**最需要它的
场景**（超时）恰好不会出现。本用例锁死：超时回调在退出前把汇总打到 stderr，
且汇总失败不得影响退出码。
"""

from __future__ import annotations

import logging

import pytest

from common.exceptions import silent_fallback as sf
from common.screener_watchdog import WatchdogContext


@pytest.fixture(autouse=True)
def _reset():
    sf.reset_dedupe()
    yield
    sf.reset_dedupe()


def _install_exit_spy(monkeypatch):
    """拦截 os._exit，记录退出码而不是真的杀进程。"""
    calls: list[int] = []
    monkeypatch.setattr("os._exit", lambda code: calls.append(code))
    return calls


def test_timeout_prints_fallback_summary_before_exit(monkeypatch, capsys):
    sf.log_silent_fallback("fetchers.quote.eastmoney", ConnectionError("upstream reset"))
    sf.log_silent_fallback("fetchers.quote.eastmoney", ConnectionError("upstream reset"))
    exits = _install_exit_spy(monkeypatch)

    WatchdogContext(deadline_sec=600)._on_timeout()

    err = capsys.readouterr().err
    assert "Watchdog timeout (600s)" in err
    assert "降级汇总（本进程）" in err
    assert "已告警 1 条" in err
    assert "抑制重复 1 次" in err
    assert exits == [2]


def test_timeout_without_degradation_exits_cleanly(monkeypatch, capsys):
    exits = _install_exit_spy(monkeypatch)

    WatchdogContext(deadline_sec=30)._on_timeout()

    err = capsys.readouterr().err
    assert "Watchdog timeout (30s)" in err
    assert "降级汇总" not in err  # 无降级时不打空汇总
    assert exits == [2]


def test_summary_failure_does_not_block_exit(monkeypatch, capsys):
    """汇总渲染本身炸了也必须退出——退出路径不允许二次异常。"""

    def _boom(*_a, **_k):
        raise RuntimeError("summary exploded")

    monkeypatch.setattr(sf, "format_silent_fallback_summary", _boom)
    exits = _install_exit_spy(monkeypatch)

    WatchdogContext(deadline_sec=10)._on_timeout()

    assert exits == [2]
