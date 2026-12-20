"""通过数据层注入合成记录，验证探活、只读诊断和退出码。"""

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

import data
from data.types import FinanceMeta, FinanceRecord, KlineBar, Quote

PKG_ROOT = Path(__file__).resolve().parent.parent.parent


@pytest.fixture(scope="module")
def monitor_cli():
    spec = importlib.util.spec_from_file_location("monitor_cli_probe", PKG_ROOT / "scripts" / "monitor.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def sources(monkeypatch):
    monkeypatch.setattr("dev.clock.market_now", lambda: datetime(2026, 12, 15, 15, 5))
    quote = Quote(code="sh600519", source="tencent", price=10, fetch_time="2026-12-15T15:05:00")
    klines = [
        KlineBar(day=f"2026-12-{day:02d}", open=10, close=10, low=9, high=11, volume=100, source="sample", adjust="qfq")
        for day in (9, 10, 11, 14, 15)
    ]
    finance = [
        FinanceRecord(report_date=day, eps=1, source="sample")
        for day in ("2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31")
    ]
    monkeypatch.setattr(data, "get_quote", lambda code, use_cache: quote)
    monkeypatch.setattr(data, "get_kline", lambda code, **kwargs: klines)
    monkeypatch.setattr(data, "get_finance", lambda code, **kwargs: (finance, FinanceMeta(source="sample")))
    return quote, klines, finance


def test_check_probe_all_ok(monitor_cli, sources):
    report = monitor_cli.check_probe()
    assert report["summary"] == {"total": 3, "ok": 3, "failed": 0}
    assert report["domains"]["quote"]["source"] == "tencent"
    assert report["domains"]["finance"]["report_date"] == "2026-09-30"
    assert report["domains"]["kline"]["last_day"] == "2026-12-15"
    assert "✅" in monitor_cli.format_probe(report)


def test_check_probe_reports_failure(monitor_cli, sources, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("HTTP 501 WAF")

    monkeypatch.setattr(data, "get_kline", boom)
    report = monitor_cli.check_probe()
    assert report["summary"]["ok"] == 2
    assert report["summary"]["failed"] == 1
    assert "HTTP 501" in report["domains"]["kline"]["error"]
    assert "❌" in monitor_cli.format_probe(report)


def test_check_probe_empty_is_failure(monitor_cli, sources, monkeypatch):
    monkeypatch.setattr(data, "get_quote", lambda *a, **k: None)
    report = monitor_cli.check_probe()
    assert report["domains"]["quote"]["ok"] is False
    assert "empty" in report["domains"]["quote"]["error"]


@pytest.mark.parametrize("argv_flag", [["--probe"], ["--probe", "-j"]])
def test_main_probe_flag_runs(monitor_cli, sources, monkeypatch, capsys, argv_flag):
    monkeypatch.setattr(sys, "argv", ["monitor.py", *argv_flag])
    monitor_cli.main()
    out = capsys.readouterr().out
    assert "quote" in out and "kline" in out and "finance" in out


def test_strict_probe_blocks_bad_rows_but_keeps_evidence(monitor_cli, sources, monkeypatch, capsys):
    quote, bars, records = sources
    quote.fetch_time = "2026-12-15T14:59:00"
    bars[-1].adjust = "none"
    records[1].report_date = records[0].report_date
    monkeypatch.setattr(sys, "argv", ["monitor.py", "--probe", "--strict", "-j"])
    with pytest.raises(SystemExit) as exc:
        monitor_cli.main()
    assert exc.value.code == 1
    result = json.loads(capsys.readouterr().out)
    assert result["summary"]["ok"] == 0 and result["unavailable_domains"] == []
    assert result["degraded_domains"] == ["quote", "kline", "finance"]
    assert "报价过期" in result["domains"]["quote"]["error"]
    assert result["domains"]["kline"]["adjust"] == "mixed"
    assert "报告期重复" in result["domains"]["finance"]["error"]


def test_nonempty_unusable_samples_are_not_healthy(monitor_cli, sources):
    quote, bars, records = sources
    quote.price = float("nan")
    for bar in bars:
        bar.close = 0
    for row in records:
        row.eps = None
    result = monitor_cli.check_probe()
    assert result["unavailable_domains"] == ["quote", "kline", "finance"]
    json.dumps(result, allow_nan=False)


def test_targeted_probe_skips_unrequested_domains(monitor_cli, monkeypatch, capsys):
    calls = []

    def fetch(code, **kwargs):
        calls.append((code, kwargs))
        return []

    monkeypatch.setattr(data, "get_quote", lambda *a, **k: pytest.fail("不应请求报价"))
    monkeypatch.setattr(data, "get_finance", lambda *a, **k: pytest.fail("不应请求财报"))
    monkeypatch.setattr(data, "get_kline", fetch)
    monkeypatch.setattr(sys, "argv", ["monitor.py", "--probe", "--code", "000001", "--domain", "kline", "-j"])
    monitor_cli.main()
    assert calls == [("sz000001", {"scale": 240, "datalen": 5, "use_cache": False, "adjust": "qfq"})]
    assert json.loads(capsys.readouterr().out)["summary"] == {"total": 1, "ok": 0, "failed": 1}


@pytest.mark.parametrize("flags", [["--cache"], ["--sources"], [], ["--help"], ["--strict"], ["--cache", "--cleanup"]])
def test_read_only_diagnostics_never_clean_cache(monitor_cli, monkeypatch, tmp_path, capsys, flags):
    monkeypatch.setattr(monitor_cli, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(monitor_cli, "check_sources", lambda: {})
    monkeypatch.setattr(monitor_cli, "check_source_scores", lambda: {"scores": [], "summary": {}})
    for cleanup in ("cleanup_by_size", "cleanup_tmp_files"):
        monkeypatch.setattr(data.cache, cleanup, lambda **kwargs: pytest.fail("只读操作不清理缓存"))
    monkeypatch.setattr(monitor_cli, "cache_cleanup", lambda: pytest.fail("参数冲突不执行清理"))
    monkeypatch.setattr(sys, "argv", ["monitor.py", *flags, "-j"])
    if "--help" in flags or "--strict" in flags or "--cleanup" in flags:
        with pytest.raises(SystemExit) as exc:
            monitor_cli.main()
        assert exc.value.code == (0 if "--help" in flags else 2)
    else:
        monitor_cli.main()
        json.loads(capsys.readouterr().out)


def test_cleanup_consumes_configured_limits_and_count(monitor_cli, monkeypatch, capsys):
    """--cleanup 消费 YAML 的 max_age/max_size，并按文件数上限回收超限缓存。"""
    monkeypatch.setattr(monitor_cli, "cache_cleanup", lambda max_age_seconds=0: 1)
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: 0)
    monkeypatch.setattr("common.cache.cleanup_by_size", lambda **kwargs: 1)
    monkeypatch.setattr("common.cache.cleanup_by_count", lambda max_files=0: 2)
    monkeypatch.setattr("common.cache._effective_cache_limits", lambda: (1000, 604800))
    monkeypatch.setattr(sys, "argv", ["monitor.py", "--cleanup", "-j"])
    monitor_cli.main()
    assert json.loads(capsys.readouterr().out) == {"cleaned_files": 4}
