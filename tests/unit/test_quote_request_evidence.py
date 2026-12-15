"""报价证据只属于本次请求。全部使用内存数据源、缓存和固定时点。"""

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

import data
import quote
from common import data_quality as dq
from common.fetcher_base import DataFetcherManager
from data.types import Quote

CODE = "sh600519"
OTHER = "sz000001"
NOW = "2026-12-15T15:05"


def raw(code=CODE, source=""):
    return {"code": code, "source": source, "price": 10, "industry": "测试"}


@pytest.fixture
def providers(monkeypatch):
    first, second = [Mock(provider=name, priority=priority) for name, priority in [("primary", 2), ("backup", 1)]]
    first.name, second.name = "primary_quote", "backup_quote"
    first.fetch.return_value = None
    second.fetch.return_value = raw()
    manager = DataFetcherManager([first, second])
    monkeypatch.setattr(data, "_quote_manager", manager)
    monkeypatch.setattr(data, "_load_fetchers", lambda: None)
    monkeypatch.setattr(data, "_now_iso", lambda: NOW)
    monkeypatch.setattr("data.config.get_quote_cache_ttl", lambda: 900)
    cache = {}
    monkeypatch.setattr(data.cache, "get_json", lambda key, ttl: json.loads(cache[key]) if key in cache else None)
    monkeypatch.setattr(data.cache, "set_json", lambda key, value: cache.update({key: json.dumps(value)}))
    return manager, first, second, cache


def quality(q):
    return dq.envelope_rows([q.to_dict()], expected_codes=[CODE], checked_at=NOW)["data_quality"]


def test_same_code_concurrent_results_keep_own_chain_and_source(providers):
    _, first, _, _ = providers
    waiting, resume = threading.Event(), threading.Event()

    def first_call():
        q = data.get_quote(CODE, use_cache=False)
        waiting.set()
        assert resume.wait(5)
        return quality(q)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(first_call)
        assert waiting.wait(5)
        first.fetch.return_value = raw()
        direct = data.get_quote(CODE, use_cache=False)
        resume.set()
        fallback = future.result()
    assert fallback["winners_by_code"] == {CODE: "backup"}
    assert fallback["sources_by_code"] == {CODE: ["primary"]}
    assert fallback["degraded_codes"] == [CODE]
    assert quality(direct)["status"] == "ok"
    assert quality(direct)["winners"] == {"quote": "primary"}


def test_failure_clears_winner_and_preserves_failed_batch_evidence(providers, monkeypatch):
    manager, first, second, _ = providers
    assert manager.fetch(CODE)
    second.fetch.return_value = None
    monkeypatch.setattr("common.parallel_map", lambda fn, codes, timeout: {c: fn(c) for c in codes})
    rows = quote.fetch_batch([CODE], use_cache=False)
    assert rows == [] and manager.success_provider(CODE) is None
    first.fetch.return_value = raw()
    manager.fetch(CODE)
    failed = dq.envelope_rows(rows, expected_codes=[CODE])["data_quality"]
    assert failed["sources_by_code"] == {CODE: ["primary", "backup"]}
    assert failed["winners_by_code"] == {CODE: None}


def test_cache_round_trip_keeps_chain_without_exception_text_or_extra_json_keys(providers):
    manager, first, _, cache = providers
    first.fetch.side_effect = RuntimeError("https://example.invalid/?token=private-value")
    direct = data.get_quote(CODE)
    first.fetch.side_effect = None
    first.fetch.return_value = raw(source="primary")
    manager.fetch(CODE)
    cached = data.get_quote(CODE)
    assert cached.to_dict().keys() == Quote().to_dict().keys()
    assert quality(cached)["sources_by_code"] == {CODE: ["primary"]}
    assert quality(cached)["winners_by_code"] == {CODE: "backup"}
    assert quality(cached)["cache_hit_by_code"] == {CODE: True}
    assert quality(direct)["cache_hit_by_code"] == {CODE: False}
    assert "private-value" not in json.dumps([cache, quality(cached), quality(direct)])


def test_clean_cache_stays_clean_after_other_request_falls_back(providers):
    manager, first, _, _ = providers
    first.fetch.return_value = raw(source="primary")
    data.get_quote(CODE)
    first.fetch.return_value = None
    manager.fetch(CODE)
    assert manager.success_provider(CODE) == "backup"
    cached = data.get_quote(CODE)
    assert quality(cached)["status"] == "ok"
    assert quality(cached)["unknown_chain_codes"] == []
    single = dq.envelope(cached.to_dict(), required=("quote",), code=CODE)["data_quality"]
    assert single["status"] == "ok" and single["winners"] == {"quote": "primary"}
    assert single["quote_cache_hit"] and single["quote_chain_known"]


def test_legacy_archive_is_a_copy_and_tracks_latest_completed_code(providers):
    manager, first, _, _ = providers
    manager.fetch(CODE)
    manager.fallback_chain(CODE)[0]["event"] = "changed"
    assert manager.last_fallback_chain[0]["event"] == "empty"
    manager.fetch(OTHER)
    first.fetch.return_value = raw()
    manager.fetch(CODE)
    assert manager.last_fallback_chain == [] and manager.success_provider() == "primary"


def test_old_cache_unknown_and_batch_success_cannot_borrow_manager_history(providers, monkeypatch):
    manager, _, _, _ = providers
    manager.fetch(CODE)
    monkeypatch.setattr(data.cache, "get_json", lambda key, ttl: raw())
    old = data.get_quote(CODE)
    legacy = quality(old)
    assert legacy["sources_by_code"] == {CODE: []}
    assert legacy["winners_by_code"] == {CODE: None}
    assert legacy["cache_hit_by_code"] == {CODE: True}
    assert legacy["unknown_chain_codes"] == legacy["degraded_codes"] == [CODE]
    assert "缓存降级链未知" in dq.render_header(legacy)
    assert not old.fetch_time
    monkeypatch.setattr(
        "fetchers.quote.tencent_quote.TencentQuoteFetcher.fetch_many", lambda self, codes: {CODE: raw()}
    )
    monkeypatch.setattr(data, "_TENCENT_BATCH_THRESHOLD", 1)
    batch = quality(data.get_quotes([CODE])[0])
    assert batch["status"] == "ok" and batch["winners"] == {"quote": "tencent"}
    assert batch["sources_by_code"] == {CODE: []}
    assert batch["cache_hit_by_code"] == {CODE: False}


@pytest.mark.parametrize("old,close", [("2026-12-15T06:50Z", True), ("2026-12-14T15:00", False)])
@pytest.mark.parametrize("expected", [[CODE, OTHER], None])
def test_newer_quote_does_not_hide_other_quotes_age(old, close, expected):
    rows = [{**raw(), "fetch_time": old}, {**raw(OTHER), "fetch_time": "2026-12-15T15:00"}]
    q = dq.envelope_rows(rows, expected_codes=expected, checked_at=NOW, staleness_ttl=900)["data_quality"]
    assert q["status"] == "degraded" and q["stale"] and not q["conclusions_allowed"]
    assert q["intraday_after_close"] is close
    assert q["degraded_codes"] == [CODE]
    assert "stale" in q["degraded_fields"]
    if close:
        assert q["staleness_seconds"] == 900 and "收盘后仍为盘中价" in dq.render_header(q)
    disabled = dq.envelope_rows(rows, expected_codes=expected, checked_at=NOW, staleness_ttl=0)["data_quality"]
    assert disabled["status"] == "ok" and disabled["degraded_codes"] == []


def test_degraded_codes_exclude_missing_and_rejected_duplicates():
    rows = [{**raw(), "is_minimal": True}, raw(), {**raw(OTHER), "pe": "--"}]
    q = dq.envelope_rows(rows, expected_codes=[CODE, OTHER, "600001"])["data_quality"]
    assert q["degraded_codes"] == [OTHER] and q["missing_codes"] == ["sh600001"]


def test_finance_header_uses_statement_units():
    q = dq.envelope({}, required=("finance",), row_stats={"finance": (0, 2)})["data_quality"]
    assert "2/2 只股票财报" in dq.render_header(q)
