"""monitor.py 真实探活（--probe）回归（2026-11-30 review §6.1 P1-2）。

修复前 `--sources` 只读 enabled+熔断状态（新进程恒全绿），腾讯 K 线恒 501、
akshare 恒 AttributeError 时仍显示"可用"，而 guardrails 指示 LLM 用它探活。

注意：scripts/monitor.py 与 scripts/monitor/ 包同名，Python 会优先加载包，
本测试用 importlib 直接加载顶层文件（同 test_monitor_cli.py 的做法）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

PKG_ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(scope="module")
def monitor_cli():
    spec = importlib.util.spec_from_file_location("monitor_cli_probe", PKG_ROOT / "scripts" / "monitor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _patch_domains(monkeypatch, quote_fn, kline_fn, finance_fn):
    import finance
    import kline
    import quote

    monkeypatch.setattr(quote, "fetch_batch", lambda codes, use_cache=True: quote_fn())
    monkeypatch.setattr(kline, "fetch", lambda *a, **k: kline_fn())
    monkeypatch.setattr(finance, "fetch", lambda *a, **k: finance_fn())


def test_check_probe_all_ok(monitor_cli, monkeypatch):
    _patch_domains(
        monkeypatch,
        lambda: [{"source": "tencent"}],
        lambda: [{"day": "2026-11-27", "source": "eastmoney"}],
        lambda: [{"source": "eastmoney"}],
    )
    report = monitor_cli.check_probe()
    assert report["summary"] == {"total": 3, "ok": 3, "failed": 0}
    assert report["domains"]["quote"]["source"] == "tencent"
    assert "✅" in monitor_cli.format_probe(report)


def test_check_probe_reports_failure(monitor_cli, monkeypatch):
    def _boom():
        raise RuntimeError("HTTP 501 WAF")

    _patch_domains(monkeypatch, lambda: [{"source": "tencent"}], _boom, lambda: [{"source": "eastmoney"}])
    report = monitor_cli.check_probe()
    assert report["summary"]["ok"] == 2
    assert report["summary"]["failed"] == 1
    assert "HTTP 501" in report["domains"]["kline"]["error"]
    assert "❌" in monitor_cli.format_probe(report)


def test_check_probe_empty_is_failure(monitor_cli, monkeypatch):
    _patch_domains(monkeypatch, lambda: [], lambda: [{"source": "sina"}], lambda: [{"source": "eastmoney"}])
    report = monitor_cli.check_probe()
    assert report["domains"]["quote"]["ok"] is False
    assert "empty" in report["domains"]["quote"]["error"]


@pytest.mark.parametrize("argv_flag", [["--probe"], ["--probe", "-j"]])
def test_main_probe_flag_runs(monitor_cli, monkeypatch, capsys, argv_flag):
    _patch_domains(
        monkeypatch,
        lambda: [{"source": "tencent"}],
        lambda: [{"source": "eastmoney"}],
        lambda: [{"source": "eastmoney"}],
    )
    monkeypatch.setattr("sys.argv", ["monitor.py", *argv_flag])
    monitor_cli.main()
    out = capsys.readouterr().out
    assert "quote" in out and "kline" in out and "finance" in out
