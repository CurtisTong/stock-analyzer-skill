"""A1 盘中实时报价新鲜度门禁与直连模式单元测试。"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

_BEIJING = timezone(timedelta(hours=8))


def _freeze_beijing(monkeypatch, dt: datetime) -> None:
    import dev.clock as clock_mod

    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=_BEIJING)
    monkeypatch.setattr(clock_mod, "market_now", lambda: aware)


def _sample_tencent_line(raw_time: str = "20261230101530", volume_ratio: str = "1.85") -> str:
    parts = ["0"] * 52
    parts[0] = "1"
    parts[1] = "贵州茅台"
    parts[2] = "600519"
    parts[3] = "1516.44"
    parts[4] = "1486.41"
    parts[5] = "1490.00"
    parts[30] = raw_time
    parts[31] = "30.03"
    parts[32] = "2.02"
    parts[33] = "1520.00"
    parts[34] = "1488.00"
    parts[36] = "25000"
    parts[37] = "379000"
    parts[38] = "0.20"
    parts[39] = "22.5"
    parts[44] = "19000.0"
    parts[45] = "19000.0"
    parts[46] = "8.1"
    parts[47] = "1635.05"
    parts[48] = "1337.77"
    parts[49] = volume_ratio
    return f'v_sh600519="{"~".join(parts)}";'


def test_parse_tencent_line_extracts_quote_time_and_volume_ratio():
    from common.parsers import parse_tencent_line

    rec = parse_tencent_line(_sample_tencent_line("20261230101530", "1.85"))
    assert rec["quote_time"] == "2026-12-30T10:15:30"
    assert rec["volume_ratio"] == "1.85"


def test_parse_sina_line_extracts_quote_time():
    from common.parsers import parse_sina_quote_line

    fields = ["0"] * 33
    fields[0] = "贵州茅台"
    fields[1] = "1490.0"
    fields[2] = "1486.41"
    fields[3] = "1516.44"
    fields[4] = "1520.0"
    fields[5] = "1488.0"
    fields[8] = "2500000"
    fields[9] = "3790000000"
    fields[30] = "2026-12-30"
    fields[31] = "10:15:30"
    line = f'var hq_str_sh600519="{",".join(fields)}";'
    rec = parse_sina_quote_line(line)
    assert rec["quote_time"] == "2026-12-30T10:15:30"


def test_call_auction_hours_uses_short_quote_ttl(monkeypatch):
    from data.config import get_config, get_quote_cache_ttl, is_call_auction_hours

    cfg = get_config()
    # 交易日 09:10：盘前非竞价 → 盘后长 TTL
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 9, 10))
    assert is_call_auction_hours() is False
    assert get_quote_cache_ttl() == cfg.quote_cache_ttl

    # 交易日 09:20：早盘集合竞价 → 短 TTL
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 9, 20))
    assert is_call_auction_hours() is True
    assert get_quote_cache_ttl() == cfg.intraday_quote_cache_ttl

    # 交易日 09:35：连续竞价 → 短 TTL
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 9, 35))
    assert is_call_auction_hours() is False
    assert get_quote_cache_ttl() == cfg.intraday_quote_cache_ttl


def test_should_refetch_cached_quote_across_session_boundaries(monkeypatch):
    from data import _should_refetch_cached_quote

    # 1. 开盘后（09:31）不复用当日盘前（09:20）缓存
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 9, 31, 0))
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T09:20:00"}) is True
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T09:30:30"}) is False

    # 2. 竞价期（09:20）不复用当日竞价前（09:10）缓存；隔日缓存由磁盘 TTL/max_age_sec 拦截
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 9, 20, 0))
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T09:10:00"}) is True
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-29T15:05:00"}, max_age_sec=900) is True
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T09:19:00"}) is False

    # 3. 收盘后（15:05）不复用当日盘中（14:55）缓存
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 15, 5, 0))
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T14:55:00"}) is True
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T15:01:00"}) is False

    # 4. 显式 max_age_sec 超时穿透
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 10, 10, 0))
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T10:09:20"}, max_age_sec=30) is True
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-30T10:09:40"}, max_age_sec=30) is False

    # 5. 非交易日（2027-01-01 元旦）不因跨时段误穿透
    _freeze_beijing(monkeypatch, datetime(2027, 1, 1, 15, 5, 0))
    assert _should_refetch_cached_quote({"fetch_time": "2026-12-31T15:05:00"}) is False


def test_get_quote_refetches_stale_cache_on_session_boundary_and_max_age(monkeypatch, tmp_path: Path):
    import data as data_mod
    from common import cache

    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 15, 5, 0))

    # 写入一条 14:55 的当日盘中缓存
    key = cache.cache_key_for_stock("quote", "sh600519")
    cache.set_json(
        key,
        {
            "code": "600519",
            "name": "贵州茅台",
            "price": 1500.0,
            "prev_close": 1486.0,
            "source": "tencent",
            "fetch_time": "2026-12-30T14:55:00",
            "quote_time": "2026-12-30T14:55:00",
            "volume_ratio": "1.2",
        },
    )

    calls: list[str] = []

    class _FakeMgr:
        def fetch_with_evidence(self, code: str):
            calls.append(code)
            return (
                {
                    "code": "600519",
                    "name": "贵州茅台",
                    "price": 1516.44,
                    "prev_close": 1486.0,
                    "source": "tencent",
                    "quote_time": "2026-12-30T15:00:00",
                    "volume_ratio": "1.85",
                },
                "tencent",
                [],
            )

    monkeypatch.setattr(data_mod, "_load_fetchers", lambda: None)
    monkeypatch.setattr(data_mod, "_quote_manager", _FakeMgr())

    # 即使缓存未超过 900s，收盘后仍须穿透重拉盘中缓存
    q = data_mod.get_quote("sh600519", use_cache=True)
    assert q is not None
    assert calls == ["sh600519"]
    assert q.price == pytest.approx(1516.44)
    assert q.quote_time == "2026-12-30T15:00:00"
    assert q.volume_ratio == pytest.approx(1.85)

    # 10 秒后缓存仍有效（不重拉），但指定 max_age_sec=5 时穿透重拉
    _freeze_beijing(monkeypatch, datetime(2026, 12, 30, 15, 5, 10))
    q_cached = data_mod.get_quote("sh600519", use_cache=True)
    assert q_cached is not None
    assert len(calls) == 1

    q_fresh = data_mod.get_quote("sh600519", use_cache=True, max_age_sec=5)
    assert q_fresh is not None
    assert len(calls) == 2


def test_quote_cli_fresh_and_max_age_flags(monkeypatch, capsys):
    import quote as quote_cli

    captured: dict = {}

    def _fake_fetch_batch(codes, use_cache=True, max_age_sec=None):
        captured["codes"] = codes
        captured["use_cache"] = use_cache
        captured["max_age_sec"] = max_age_sec
        return [
            {
                "code": "sh600519",
                "name": "贵州茅台",
                "price": 1516.44,
                "change_pct": 2.02,
                "pe": 22.5,
                "turnover": 0.2,
                "total_cap": 19000.0,
                "source": "tencent",
                "fetch_time": "2026-12-30T10:15:30",
                "quote_time": "2026-12-30T10:15:30",
                "volume_ratio": 1.85,
            }
        ]

    monkeypatch.setattr(quote_cli, "fetch_batch", _fake_fetch_batch)
    monkeypatch.setattr(
        sys, "argv", ["quote.py", "sh600519", "--fresh", "--max-age-sec", "15", "-j", "--json-envelope"]
    )
    quote_cli.main()
    out = json.loads(capsys.readouterr().out)
    assert captured["use_cache"] is False
    assert captured["max_age_sec"] == 15
    assert out["rows"][0]["quote_time"] == "2026-12-30T10:15:30"
    assert out["rows"][0]["volume_ratio"] == pytest.approx(1.85)
