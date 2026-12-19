"""数据获取模块排查修复回归测试。

覆盖：
1. 三条 failover 路径异常分类统一：4xx 不熔断、5xx 熔断 + 风控弱信号、
   429 标记退避、403 冷却整组；manager 重试 403 也冷却；
2. manager 血缘补齐 circuit_open / rate_limiter_skip / not_handled；
3. quote/kline/finance 工厂同样应用 data_source.yaml 配置；
4. 批量行情接入熔断/限流/风控/缓存并回写，不再旁路；
5. _dict_to_quote 纯转换（无行业补全网），行业随取数结果缓存；
6. xueqiu 网络异常向上抛；缓存读遇文件消失按未命中；代码白名单拒绝末尾换行；
7. probe_code_exists 把新增跳过事件视为“无法判定”。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from common.fetcher_base import (
    BaseFetcher,
    DataFetcherManager,
    NOT_HANDLED,
    fetch_with_breaker,
    fetch_with_fallback,
    invoke_fetcher_with_guards,
)
from common.exceptions import HTTPStatusError, NetworkError, RateLimitError


@pytest.fixture(autouse=True)
def _reset_globals():
    from common import circuit_breaker as cb_mod
    from common.rate_limiter import reset_rate_limiter

    reset_rate_limiter()
    with cb_mod._circuit_breakers_lock:
        cb_mod._circuit_breakers.clear()
    yield
    reset_rate_limiter()
    with cb_mod._circuit_breakers_lock:
        cb_mod._circuit_breakers.clear()


class _Fetcher(BaseFetcher):
    def __init__(self, name: str, priority: int = 10, *, action=None, payload=None):
        super().__init__(name, priority=priority)
        self.action = action
        self.payload = payload if payload is not None else {"src": name}
        self.calls = 0

    def fetch(self, code: str = "", **kwargs):
        self.calls += 1
        if isinstance(self.action, BaseException):
            raise self.action
        if self.action is NOT_HANDLED:
            return NOT_HANDLED
        return self.payload


class _SeqFetcher(_Fetcher):
    def __init__(self, name: str, priority: int, actions: list, payload=None):
        super().__init__(name, priority, payload=payload)
        self.actions = list(actions)

    def fetch(self, code: str = "", **kwargs):
        self.calls += 1
        act = self.actions.pop(0) if self.actions else None
        if isinstance(act, BaseException):
            raise act
        if act is NOT_HANDLED:
            return NOT_HANDLED
        return self.payload


# ═══════════════════════════════════════════════════════════════
# 1. 统一异常分类
# ═══════════════════════════════════════════════════════════════


def test_breaker_4xx_not_counted_5xx_counted():
    f404 = _Fetcher("x404_eastmoney", action=HTTPStatusError("u", 404, "nf"))
    assert fetch_with_breaker(f404, "600519") is None
    assert f404.circuit_breaker.failure_count == 0

    f500 = _Fetcher("x500_eastmoney", action=HTTPStatusError("u", 500, "err"))
    assert fetch_with_breaker(f500, "600519") is None
    assert f500.circuit_breaker.failure_count == 1

    import common.risk_group as rg

    assert rg.stats()["consecutive_failures"].get("eastmoney") == 1


def test_breaker_and_fallback_429_mark_rate_limit_backoff():
    from common.rate_limiter import is_provider_disabled, reset_rate_limiter

    f = _Fetcher("a_sina", action=RateLimitError("u"))
    assert fetch_with_breaker(f, "600519") is None
    assert f.circuit_breaker.failure_count == 0
    assert is_provider_disabled("sina") is True

    reset_rate_limiter()
    a = _Fetcher("a_sina", priority=10, action=RateLimitError("u"))
    b = _Fetcher("b_tencent", priority=5)
    assert fetch_with_fallback([a, b], "600519") == {"src": "b_tencent"}
    assert a.circuit_breaker.failure_count == 0
    assert is_provider_disabled("sina") is True


def test_manager_5xx_trips_breaker_4xx_does_not():
    from common import risk_group as rg

    f500 = _Fetcher("m500_eastmoney", action=HTTPStatusError("u", 503, "busy"))
    mgr = DataFetcherManager([f500])
    assert mgr.fetch("600519") is None
    assert f500.circuit_breaker.failure_count == 1
    assert [e["event"] for e in mgr.fallback_chain("600519")] == ["http_error"]
    assert rg.stats()["consecutive_failures"].get("eastmoney") == 1

    f404 = _Fetcher("m404_tencent", action=HTTPStatusError("u", 404, "nf"))
    mgr2 = DataFetcherManager([f404])
    assert mgr2.fetch("600519") is None
    assert f404.circuit_breaker.failure_count == 0


def test_manager_retry_403_cools_risk_group():
    from common import risk_group as rg

    a = _SeqFetcher(
        "r_eastmoney",
        10,
        [RateLimitError("u"), HTTPStatusError("u", 403, "blocked")],
    )
    b = _Fetcher("r_tencent", priority=5)
    mgr = DataFetcherManager([a, b])
    assert mgr.fetch("600519") == {"src": "r_tencent"}
    assert rg.is_cooling_down("eastmoney") is True


def test_code_trailing_newline_rejected():
    f = _Fetcher("n_tencent")
    assert fetch_with_breaker(f, "600519\n") is None
    assert f.calls == 0
    mgr = DataFetcherManager([f])
    assert mgr.fetch("600519\n") is None
    assert f.calls == 0


# ═══════════════════════════════════════════════════════════════
# 2. 血缘盲区补齐
# ═══════════════════════════════════════════════════════════════


def test_manager_lineage_records_circuit_open_and_not_handled():
    a = _Fetcher("a_eastmoney", priority=10)
    a.circuit_breaker.state = a.circuit_breaker.state.OPEN
    a.circuit_breaker.last_failure_time = time.monotonic()
    a.circuit_breaker.failure_count = 99
    b = _Fetcher("b_sina", priority=8, action=NOT_HANDLED)
    c = _Fetcher("c_tencent", priority=5)
    mgr = DataFetcherManager([a, b, c])
    assert mgr.fetch("600519") == {"src": "c_tencent"}
    events = [e["event"] for e in mgr.fallback_chain("600519")]
    assert events == ["circuit_open", "not_handled"]


def test_manager_lineage_records_rate_limiter_skip():
    from common.rate_limiter import get_rate_limiter

    get_rate_limiter().mark_429("eastmoney")
    a = _Fetcher("a_eastmoney", priority=10)
    b = _Fetcher("b_tencent", priority=5)
    mgr = DataFetcherManager([a, b])
    assert mgr.fetch("600519") == {"src": "b_tencent"}
    assert a.calls == 0
    assert [e["event"] for e in mgr.fallback_chain("600519")] == ["rate_limiter_skip"]


def test_probe_treats_skip_events_as_unknown(monkeypatch):
    from common import cli_base

    monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: None)
    monkeypatch.setattr(
        "data.get_last_fallback_chain",
        lambda domain="quote", code=None: [
            {"provider": "tencent", "name": "tencent", "event": "circuit_open", "detail": ""}
        ],
    )
    assert cli_base.probe_code_exists("sh600519") is None


# ═══════════════════════════════════════════════════════════════
# 3. 全数据域工厂生效 YAML 配置
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    ("domain", "section", "provider"),
    [
        ("quote", "quote_sources", "efinance"),
        ("kline", "kline_sources", "efinance"),
        ("finance", "finance_sources", "akshare"),
    ],
)
def test_quote_kline_finance_factories_apply_yaml_config(domain, section, provider):
    from config.loader import ConfigLoader
    import fetchers

    cfg = ConfigLoader.load("data_source.yaml")[section][provider]
    built = fetchers.get_fetchers_by_domain(domain)
    target = next(f for f in built if f.provider == provider)
    assert target.priority == cfg["priority"]
    if "timeout" in cfg:
        assert target.timeout == cfg["timeout"]
    if "retry" in cfg:
        assert target.retry == cfg["retry"]
    assert fetchers.is_source_config_applied(domain) is True


# ═══════════════════════════════════════════════════════════════
# 4. 批量行情接入保护与缓存
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def isolated_cache(monkeypatch, tmp_path):
    import common.cache as cache_mod

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr("data.config.get_quote_cache_ttl", lambda: 900)
    cache_mod.clear()
    return cache_mod


def _raw_quote(code: str = "sh600519") -> dict:
    return {
        "code": "600519",
        "name": "贵州茅台",
        "price": "10.0",
        "prev_close": "9.9",
        "source": "tencent",
        "industry": "白酒",
    }


def test_batch_quote_uses_cache_written_by_first_call(monkeypatch, isolated_cache):
    import data as data_mod
    from common import plain_code
    from fetchers.quote.tencent_quote import TencentQuoteFetcher

    calls = []

    def fake_many(self, codes, batch_size=60):
        calls.append(list(codes))
        return {plain_code(c): _raw_quote(c) for c in codes}

    monkeypatch.setattr(TencentQuoteFetcher, "fetch_many", fake_many)
    first = data_mod._get_quotes_tencent_batch(["sh600519"], use_cache=True)
    assert "sh600519" in first
    q = first["sh600519"]
    assert q.evidence is not None and q.evidence.cache_hit is False
    assert q.fetch_time
    assert len(calls) == 1
    assert isolated_cache.get(cache_key := isolated_cache.cache_key_for_stock("quote", "sh600519"), 900)
    assert cache_key

    # 第二次 use_cache=True 应命中缓存，不再调用 fetch_many
    monkeypatch.setattr(
        TencentQuoteFetcher,
        "fetch_many",
        lambda self, codes, batch_size=60: pytest.fail("cache hit should not refetch"),
    )
    second = data_mod._get_quotes_tencent_batch(["sh600519"], use_cache=True)
    assert second["sh600519"].evidence.cache_hit is True
    assert second["sh600519"].fetch_time == q.fetch_time


def test_batch_quote_respects_risk_group_cooldown(monkeypatch, isolated_cache):
    import data as data_mod
    import common.risk_group as rg
    from fetchers.quote.tencent_quote import TencentQuoteFetcher

    rg.mark_blocked("tencent")
    monkeypatch.setattr(
        TencentQuoteFetcher,
        "fetch_many",
        lambda self, codes, batch_size=60: pytest.fail("cooling provider should be skipped"),
    )
    assert data_mod._get_quotes_tencent_batch(["sh600519"], use_cache=False) == {}


def test_invoke_guards_reports_500_and_empty(monkeypatch):
    class _Bulk(_Fetcher):
        def __init__(self, fn):
            super().__init__("bulk_test", priority=1)
            self.fn = fn
            self.successes = 0
            self.failures = 0

        def on_success(self):
            self.successes += 1
            super().on_success()

        def on_failure(self):
            self.failures += 1
            super().on_failure()

    bad = _Bulk(lambda codes: (_ for _ in ()).throw(HTTPStatusError("u", 500, "err")))
    assert invoke_fetcher_with_guards(bad, bad.fn, ["sh600519"]) is None
    assert bad.failures == 1
    assert bad.circuit_breaker.failure_count == 1

    empty = _Bulk(lambda codes: {})
    assert invoke_fetcher_with_guards(empty, empty.fn, ["sh600519"], treat_empty=True) == {}
    assert empty.successes == 0  # 空结果不算成功，不能清零风控/熔断计数


# ═══════════════════════════════════════════════════════════════
# 5. _dict_to_quote 纯转换 + 行业随取数缓存
# ═══════════════════════════════════════════════════════════════


def test_dict_to_quote_does_not_hit_network(monkeypatch):
    import data as data_mod

    monkeypatch.setattr(
        data_mod,
        "_resolve_industry",
        lambda d, c: pytest.fail("_dict_to_quote 不应触发行业补全网络调用"),
    )
    q = data_mod._dict_to_quote({"code": "600519", "price": "10", "source": "tencent"}, "sh600519")
    assert q.industry == ""


def test_get_quote_enriches_industry_once_and_caches(monkeypatch, isolated_cache):
    import data as data_mod
    from data.types import QuoteEvidence

    class _FakeManager:
        def fetch_with_evidence(self, code):
            return ({"code": "600519", "name": "贵州茅台", "price": "10.0", "source": "tencent"}, "tencent", [])

    calls = []

    def fake_resolve(d, code):
        calls.append(code)
        return "煤炭行业"

    monkeypatch.setattr(data_mod, "_load_fetchers", lambda: None)
    monkeypatch.setattr(data_mod, "_quote_manager", _FakeManager())
    monkeypatch.setattr(data_mod, "_resolve_industry", fake_resolve)

    first = data_mod.get_quote("sh600519", use_cache=True)
    second = data_mod.get_quote("sh600519", use_cache=True)
    assert first.industry == second.industry == "煤炭行业"
    assert len(calls) == 1, "缓存命中不得再次触发行业补全"
    assert second.evidence.cache_hit is True
    assert isinstance(second.evidence, QuoteEvidence)


# ═══════════════════════════════════════════════════════════════
# 6. xueqiu 异常传播 / 缓存竞态
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "exc",
    [
        NetworkError("u", "timeout"),
        RateLimitError("u"),
        HTTPStatusError("u", 500, ""),
    ],
)
def test_xueqiu_propagates_network_errors(monkeypatch, exc):
    from fetchers.quote import xueqiu_quote as mod

    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(mod, "http_get_with_headers", boom)
    with pytest.raises(type(exc)):
        mod.XueqiuQuoteFetcher().fetch("sh600519")


def test_cache_get_returns_none_when_file_disappears(monkeypatch, isolated_cache):
    import common.cache as cache_mod

    cache_mod.put("racekey", b"value")

    def missing(self):
        raise FileNotFoundError

    monkeypatch.setattr(Path, "read_bytes", missing)
    assert cache_mod.get("racekey", 60) is None


# ═══════════════════════════════════════════════════════════════
# 7. get_finance 降级/无效结果短 TTL 缓存
# ═══════════════════════════════════════════════════════════════


def _patch_finance_env(monkeypatch, tmp_path, rows):
    import common.cache as cache_mod
    import data as data_mod

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    cache_mod.clear()
    monkeypatch.setattr(data_mod, "_load_fetchers", lambda: None)
    monkeypatch.setattr(
        "fetchers.finance.akshare_balance.enrich_with_balance_sheet",
        lambda result, *a, **k: result,
    )
    monkeypatch.setattr(data_mod, "_now_iso", lambda: "2026-12-15T10:00:00")

    calls: list[str] = []

    class _FakeFinanceManager:
        last_error = None

        def fetch(self, code, **kwargs):
            calls.append(code)
            return [dict(r) for r in rows]

    monkeypatch.setattr(data_mod, "_finance_manager", _FakeFinanceManager())
    return data_mod, cache_mod, calls


def test_get_finance_degraded_fields_uses_short_cache(monkeypatch, tmp_path):
    rows = [
        {
            "REPORT_DATE": "2024-12-31",
            "EPSJB": "1.5",
            "ROEJQ": "not-a-number",
            "TOTALOPERATEREVETZ": "20.0",
            "source": "eastmoney",
        }
    ]
    data_mod, cache_mod, calls = _patch_finance_env(monkeypatch, tmp_path, rows)

    records, meta = data_mod.get_finance("SH600989", periods=1)
    assert len(calls) == 1
    assert meta.cache_hit is False
    assert "roe" in meta.degraded_fields and meta.is_degraded is True
    assert records[0].eps == 1.5 and records[0].roe is None

    # 第二次命中短缓存：不再打源，仍标记 degraded_fields/cache_hit
    records2, meta2 = data_mod.get_finance("SH600989", periods=1)
    assert len(calls) == 1, "degraded_fields 结果必须短缓存，不能每次重取"
    assert meta2.cache_hit is True and meta2.is_degraded is True
    assert meta2.degraded_fields == meta.degraded_fields
    assert records2[0].eps == 1.5

    key = cache_mod.cache_key_for_stock("finance", "SH600989", periods=1)
    assert cache_mod.get_json(f"{key}_degraded", data_mod._FINANCE_SHORT_CACHE_TTL)


def test_get_finance_all_zero_invalid_records_uses_short_cache(monkeypatch, tmp_path):
    rows = [
        {
            "REPORT_DATE": "2024-12-31",
            "EPSJB": "0",
            "ROEJQ": "0",
            "TOTALOPERATEREVETZ": "0",
            "PARENTNETPROFITTZ": "0",
            "XSMLL": "0",
            "source": "eastmoney",
        }
    ]
    data_mod, _cache_mod, calls = _patch_finance_env(monkeypatch, tmp_path, rows)

    records, meta = data_mod.get_finance("SH600989", periods=1)
    assert len(calls) == 1
    assert records and not data_mod._is_valid_records(records)
    assert meta.is_degraded is True and meta.degraded_fields

    _records2, meta2 = data_mod.get_finance("SH600989", periods=1)
    assert len(calls) == 1, "核心字段全零的无效结果也必须短缓存"
    assert meta2.cache_hit is True and meta2.is_degraded is True


def test_get_finance_degraded_short_cache_expires_after_ttl(monkeypatch, tmp_path):
    import os

    rows = [{"REPORT_DATE": "2024-12-31", "EPSJB": "1.5", "ROEJQ": "bad", "source": "eastmoney"}]
    data_mod, cache_mod, calls = _patch_finance_env(monkeypatch, tmp_path, rows)

    data_mod.get_finance("SH600989", periods=1)
    assert len(calls) == 1
    key = cache_mod.cache_key_for_stock("finance", "SH600989", periods=1)
    path = cache_mod.CACHE_DIR / f"{key}_degraded.cache"
    old = time.time() - (data_mod._FINANCE_SHORT_CACHE_TTL + 100)
    os.utime(path, (old, old))

    data_mod.get_finance("SH600989", periods=1)
    assert len(calls) == 2, "超过短 TTL 后应重新取数尝试恢复"
