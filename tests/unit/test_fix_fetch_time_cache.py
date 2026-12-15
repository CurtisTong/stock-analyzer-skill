"""P1 回归（2026-11-27 review §4.3）：fetch_time 必须随缓存持久化。

修复前的链路：
    scripts/fetchers/ 全目录**零** fetch_time 赋值 → 缓存里存的是 fetcher 原始 dict，
    而 ``_dict_to_quote`` / ``_dict_to_kline_bar`` / ``_dict_to_finance`` 都用
    ``d.get("fetch_time") or _now_iso()`` 兜底 → **缓存命中时数据时间被重置为
    "读取时刻"**，``data_quality`` 的 ``staleness_seconds ≈ 0``、``stale`` 判级
    永不触发（报价/报告里的 data_time 也永远是"现在"）。

修复方式：在**写缓存之前**把取数时刻固化进将要缓存的 fetcher 原始 dict
（``_stamp_fetch_time``），仍然缓存原始 dict（不改用 ``to_dict()``，
避免"市值/成交额 ×10000"的双重归一化坑）。

因此本文件的断言必须是"缓存命中后 fetch_time == 写缓存时刻"，
而不是"fetch_time 非空"——后者在修复前也成立（假绿）。
"""

from __future__ import annotations

import pytest

FETCHED_AT = "2026-11-27T09:30:00"
READ_AT = "2026-11-27T10:00:00"  # 30 分钟后读取：> 900s stale 阈值


@pytest.fixture
def isolated_cache(monkeypatch, tmp_path):
    """把磁盘缓存重定向到临时目录，并清空（缓存是跨测试共享的全局状态）。"""
    import common.cache as cache_mod

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    cache_mod.clear()
    return cache_mod


@pytest.fixture
def quote_manager(monkeypatch):
    import data as data_mod

    data_mod._load_fetchers()
    mgr = data_mod._quote_manager
    assert mgr is not None
    return mgr


# ──────────────────────────── quote ────────────────────────────


def test_quote_cache_hit_keeps_fetch_time(isolated_cache, quote_manager, monkeypatch):
    """缓存命中后 Quote.fetch_time 必须仍是**取数时刻**，不能变成读取时刻。"""
    import data as data_mod

    calls: list[str] = []

    def fake_fetch(code):
        calls.append(code)
        # 注意：fetcher 不写 fetch_time（与生产 fetcher 行为一致）
        return {
            "code": "sh600989",
            "name": "宝丰能源",
            "price": 10.0,
            "total_cap": 1.05e9,  # 元 → 应归一化为 10.5 亿（只归一化一次）
            "industry": "煤炭",  # 避免走 akshare 行业补全（单测禁网）
            "source": "tencent",
        }

    monkeypatch.setattr(quote_manager, "fetch", fake_fetch)
    monkeypatch.setattr(data_mod, "_now_iso", lambda: FETCHED_AT)

    first = data_mod.get_quote("sh600989")
    assert first is not None
    assert first.fetch_time == FETCHED_AT, "直连取数路径必须带上取数时刻"

    # 写进缓存的仍是 fetcher 原始 dict（含 fetch_time），不是 Quote.to_dict()
    key = isolated_cache.cache_key_for_stock("quote", "sh600989")
    raw = isolated_cache.get_json(key, 900)
    assert isinstance(raw, dict)
    assert raw["fetch_time"] == FETCHED_AT
    assert "is_realtime" not in raw, "缓存必须是 fetcher 原始 dict，不能是 to_dict()（防双重归一化）"
    assert raw["total_cap"] == 1.05e9

    # 读取时刻换成 30 分钟后：缓存命中不得改写 fetch_time
    monkeypatch.setattr(data_mod, "_now_iso", lambda: READ_AT)
    second = data_mod.get_quote("sh600989")
    assert len(calls) == 1, "第二次调用应命中缓存"
    assert second.fetch_time == FETCHED_AT, "缓存命中的 fetch_time 被重置成读取时刻（§4.3 未修复）"
    assert second.total_cap == pytest.approx(10.5), "缓存读回不得双重归一化"


def test_cached_quote_can_be_judged_stale(isolated_cache, quote_manager, monkeypatch):
    """缓存命中得到的旧价必须能被 data_quality 判成 stale（修复前恒 not stale）。"""
    import data as data_mod
    from common.data_quality import envelope_rows

    monkeypatch.setattr(
        quote_manager,
        "fetch",
        lambda code: {"code": "sh600989", "name": "宝丰能源", "price": 10.0, "industry": "煤炭", "source": "tencent"},
    )
    monkeypatch.setattr(data_mod, "_now_iso", lambda: FETCHED_AT)
    data_mod.get_quote("sh600989")

    monkeypatch.setattr(data_mod, "_now_iso", lambda: READ_AT)
    cached_quote = data_mod.get_quote("sh600989")

    payload = envelope_rows([cached_quote.to_dict()], checked_at=READ_AT, staleness_ttl=900)
    dq = payload["data_quality"]
    assert dq["staleness_seconds"] == 1800
    assert "stale" in dq["degraded_fields"], "缓存命中拿到的 30 分钟前旧价必须被判 stale"
    assert dq["status"] != "ok"


def test_quote_direct_path_also_carries_fetch_time(quote_manager, monkeypatch):
    """use_cache=False 直连路径同样要带 fetch_time（不落盘也必须可信）。"""
    import data as data_mod

    monkeypatch.setattr(
        quote_manager,
        "fetch",
        lambda code: {"code": "sh600989", "name": "宝丰能源", "price": 10.0, "industry": "煤炭", "source": "tencent"},
    )
    monkeypatch.setattr(data_mod, "_now_iso", lambda: FETCHED_AT)
    quote = data_mod.get_quote("sh600989", use_cache=False)
    assert quote is not None
    assert quote.fetch_time == FETCHED_AT


# ──────────────────────────── kline ────────────────────────────


def test_kline_cache_hit_keeps_fetch_time(isolated_cache, monkeypatch):
    """K 线缓存命中后 KlineBar.fetch_time 必须仍是取数时刻。"""
    import data as data_mod

    data_mod._load_fetchers()
    mgr = data_mod._kline_manager
    calls: list[str] = []

    def fake_fetch(code, **kwargs):
        calls.append(code)
        return [
            {
                "day": "2026-11-27",
                "open": "10.0",
                "high": "10.8",
                "low": "9.9",
                "close": "10.5",
                "volume": "1000",
                "source": "eastmoney",
            }
        ]

    monkeypatch.setattr(mgr, "fetch", fake_fetch)
    monkeypatch.setattr(data_mod, "_now_iso", lambda: FETCHED_AT)

    bars = data_mod.get_kline("sh600989", scale=240, datalen=30)
    assert bars and bars[0].fetch_time == FETCHED_AT
    assert bars[0].adjust == "qfq"  # P0-2 口径仍随 bar 落盘

    monkeypatch.setattr(data_mod, "_now_iso", lambda: READ_AT)
    bars2 = data_mod.get_kline("sh600989", scale=240, datalen=30)
    assert len(calls) == 1, "第二次调用应命中缓存"
    assert bars2[0].fetch_time == FETCHED_AT, "K 线缓存命中的 fetch_time 被重置成读取时刻（§4.3 未修复）"
    assert bars2[0].adjust == "qfq", "写缓存时不得丢掉复权口径"


# ──────────────────────────── finance ────────────────────────────


def test_finance_cache_hit_keeps_fetch_time(isolated_cache, monkeypatch):
    """财务缓存命中后 FinanceRecord.fetch_time 必须仍是取数时刻。"""
    import data as data_mod

    # 资产负债表增强会走 akshare 网络，单测里替换为恒等函数
    try:
        import fetchers.finance.akshare_balance as balance_mod

        monkeypatch.setattr(
            balance_mod,
            "enrich_with_balance_sheet",
            lambda records, code, periods=4: records,
        )
    except ImportError:  # pragma: no cover - akshare 缺失时 get_finance 内部也会跳过
        pass

    data_mod._load_fetchers()
    mgr = data_mod._finance_manager
    calls: list[str] = []

    def fake_fetch(code, periods=4, **kwargs):
        calls.append(code)
        return [
            {
                "REPORT_DATE": "2026-09-30",
                "REPORT_TYPE": "三季报",
                "EPSJB": 1.2,
                "ROEJQ": 12.0,
                "source": "eastmoney",
            }
        ]

    monkeypatch.setattr(mgr, "fetch", fake_fetch)
    monkeypatch.setattr(data_mod, "_now_iso", lambda: FETCHED_AT)

    records, meta = data_mod.get_finance("SH600989", periods=4)
    assert records and records[0].fetch_time == FETCHED_AT
    assert meta.cache_hit is False

    monkeypatch.setattr(data_mod, "_now_iso", lambda: READ_AT)
    records2, meta2 = data_mod.get_finance("SH600989", periods=4)
    assert len(calls) == 1, "第二次调用应命中缓存"
    assert meta2.cache_hit is True
    assert records2[0].fetch_time == FETCHED_AT, "财务缓存命中的 fetch_time 被重置成读取时刻（§4.3 未修复）"
    assert records2[0].eps == pytest.approx(1.2), "缓存读回不得再次 /1e8 或做其它二次换算"
