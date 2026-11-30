"""K 线复权口径契约与腾讯 host 兜底回归（2026-11-30 review §5 P0-4）。

修复前：
1. 腾讯 K 线硬编码 ``web.ifzq.gtimg.cn``（已被 WAF 恒 501），前复权源常年少一条，
   且 501 会白白消耗重试/延迟。
2. ``get_kline(adjust="qfq")`` 在降级到新浪不复权源时只打 debug 日志后**照常返回**，
   调用方拿到"号称前复权、实际不复权"的数据；缓存口径"空串 = 任意口径"也会放行。
"""

from __future__ import annotations

import json

import pytest

import data as data_mod
from common.exceptions import KlineAdjustMismatchError, NetworkError


class _FakeManager:
    """最小 DataFetcherManager 替身：只实现 fetch。"""

    def __init__(self, records):
        self.records = records
        self.calls = 0

    def fetch(self, code, **kwargs):
        self.calls += 1
        return self.records


def _sina_records(n: int = 5) -> list:
    return [
        {
            "day": f"2026-11-{20 + i:02d}",
            "open": 10.0 + i,
            "high": 10.5 + i,
            "low": 9.5 + i,
            "close": 10.2 + i,
            "volume": 1000,
            "source": "sina",
        }
        for i in range(n)
    ]


@pytest.fixture()
def fake_kline_manager(monkeypatch):
    def _install(records):
        manager = _FakeManager(records)
        monkeypatch.setattr(data_mod, "_kline_manager", manager)
        monkeypatch.setattr(data_mod, "_load_fetchers", lambda: None)
        return manager

    return _install


# ──────────────────────────── 口径契约 ────────────────────────────


def test_qfq_request_mismatch_returns_bars_but_logs_warning(fake_kline_manager, caplog):
    """默认（strict_adjust=False）：仍返回数据（保持降级韧性），但必须 WARNING 且透出真实口径。"""
    fake_kline_manager(_sina_records())
    with caplog.at_level("WARNING", logger="data"):
        bars = data_mod.get_kline("sh600519", scale=240, datalen=5, use_cache=False, adjust="qfq")
    assert bars, "降级时仍应返回数据（不改变既有容错行为）"
    assert bars[-1].adjust == "none"
    assert any(
        "复权口径不匹配" in record.message % record.args if record.args else False for record in caplog.records
    ) or any("口径不匹配" in record.getMessage() for record in caplog.records), (
        "口径不匹配必须打 WARNING（修复前是 debug，调用方不可见）"
    )


def test_qfq_request_mismatch_strict_raises(fake_kline_manager):
    """strict_adjust=True：口径不一致必须显式失败，供强口径调用方接管。"""
    fake_kline_manager(_sina_records())
    with pytest.raises(KlineAdjustMismatchError) as exc_info:
        data_mod.get_kline("sh600519", scale=240, datalen=5, use_cache=False, adjust="qfq", strict_adjust=True)
    err = exc_info.value
    assert err.requested == "qfq"
    assert err.actual == "none"
    assert err.code == "sh600519"


def test_qfq_request_matching_source_no_warning(fake_kline_manager, caplog):
    """口径一致（腾讯/东财 qfq）时不得误报。"""
    records = _sina_records()
    for record in records:
        record["source"] = "tencent"
    fake_kline_manager(records)
    with caplog.at_level("WARNING", logger="data"):
        bars = data_mod.get_kline("sh600519", scale=240, datalen=5, use_cache=False, adjust="qfq")
    assert bars[0].adjust == "qfq"
    assert not [r for r in caplog.records if "复权口径" in r.getMessage()]


def test_infer_adjust_marks_akshare_and_baostock_as_qfq():
    """akshare 请求 adjust="qfq"、baostock 请求 adjustflag="2"（前复权），必须能自证口径。"""
    assert data_mod._infer_kline_adjust({"source": "akshare"}) == "qfq"
    assert data_mod._infer_kline_adjust({"source": "baostock"}) == "qfq"
    assert data_mod._infer_kline_adjust({"source": "sina"}) == "none"
    assert data_mod._infer_kline_adjust({"source": "eastmoney"}) == "qfq"
    assert data_mod._infer_kline_adjust({"source": "unknown_src"}) == ""


# ──────────────────────────── 腾讯 host 兜底 ────────────────────────────


def test_tencent_kline_falls_back_to_second_host(monkeypatch):
    """首选 host 失败时必须尝试兜底 host，而不是直接向 manager 认输。"""
    import fetchers.kline.tencent_kline as tk

    payload = {
        "code": 0,
        "data": {
            "sh600519": {
                "qfqday": [
                    ["2026-11-20", "10.0", "10.2", "10.5", "9.9", "1000"],
                    ["2026-11-21", "10.2", "10.3", "10.6", "10.0", "1100"],
                ]
            }
        },
    }
    calls: list[str] = []

    def fake_http_get(url, **kwargs):
        calls.append(url)
        if "web.ifzq.gtimg.cn" in url:
            raise NetworkError(url, "HTTP 501")
        return json.dumps(payload)

    monkeypatch.setattr(tk, "http_get", fake_http_get)
    records = tk.TencentKlineFetcher().fetch("sh600519", scale=240, datalen=2)
    assert records and len(records) == 2
    assert len(calls) >= 1
    assert any("ifzq.gtimg.cn" in url for url in calls)


def test_tencent_kline_all_hosts_fail_raises(monkeypatch):
    """全部 host 失败时抛最后一个网络异常（交给 manager 熔断/换源）。"""
    import fetchers.kline.tencent_kline as tk

    def fake_http_get(url, **kwargs):
        raise NetworkError(url, "boom")

    monkeypatch.setattr(tk, "http_get", fake_http_get)
    with pytest.raises(NetworkError):
        tk.TencentKlineFetcher().fetch("sh600519", scale=240, datalen=2)
