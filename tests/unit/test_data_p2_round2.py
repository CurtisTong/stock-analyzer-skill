"""data 层第二轮修复回归（2026-11-30 review §13.5 第 2 条 / P1-3、P1-4、P2-6、P2-3·P1-9）。

本文件锁死四件事：

1. **指数代码归一化丢前缀（P1-3）**：身份以**请求侧**代码为准。修复前
   ``quote.py sh000001`` 返回 ``sz000001``（与平安银行同键）、``sz399001``
   返回裸 ``399001``——根因是 ``_dict_to_quote`` 拿 fetcher 回包裸代码再归一化，
   按数字段把 000001 猜成深市、把 399001 当无前缀代码。
2. **多标的行情血缘错配（P1-4）**：``envelope_rows(codes=...)`` 必须按标的取链，
   失败标的（sh999999）的降级链不许贴到成功行，未返回标的要计入 missing_rows。
3. **时区口径（P2-6）**：``is_trading_day`` / ``zt_pool`` / ``sentiment_panel`` /
   ``market_snapshot`` 的"今日"一律北京时间。冻结 UTC 周五 16:30
   （= 北京周六 00:30）不许判成交易日。
4. **行情 staleness（P2-3/P1-9）**：缓存命中的 ``data_time`` 必须是数据自身
   ``fetch_time``；收盘后（>=15:00 北京）读到当日 ``fetch_time < 15:00`` 的
   盘中价必须降级，不能 status=ok。

全部离线：monkeypatch 掉网络与管理器，不依赖系统时钟。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pytest

from common import data_quality as dq

# ═══════════════════════════════════════════════════════════════
# 公共 fixture / helper
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def isolated_cache(monkeypatch, tmp_path):
    """把磁盘缓存重定向到临时目录并清空（缓存是跨测试共享的全局状态）。"""
    import common.cache as cache_mod

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    cache_mod.clear()
    return cache_mod


@pytest.fixture
def fake_quote_manager(monkeypatch):
    """加载真实 fetcher 管理器，但把 fetch 换成测试替身（不连网）。"""
    import data as data_mod

    data_mod._load_fetchers()
    manager = data_mod._quote_manager
    assert manager is not None
    return manager


def _quote_payload(code: str = "000001", name: str = "上证指数", price: float = 3674.49) -> dict:
    """腾讯口径的 fetcher 原始 dict（code 是回包裸代码，industry 非空避免行业补全联网）。"""
    return {
        "code": code,
        "name": name,
        "price": price,
        "prev_close": 3606.49,
        "source": "tencent",
        "industry": "指数",
    }


def _patch_chains(monkeypatch, chains: dict, winners: dict | None = None) -> None:
    """按标的注入降级链 / 胜出源（替代 manager 的进程级全局血缘表）。"""
    monkeypatch.setattr(dq, "_chain_events", lambda domain, code=None: list(chains.get(code, [])))
    monkeypatch.setattr(dq, "_winner_provider", lambda domain, code=None: (winners or {}).get(code))


def _inject_utc_host_clock(monkeypatch, utc_dt: datetime) -> None:
    """模拟本地时区为 UTC 的主机：now() 返回 UTC 墙钟，now(tz) 返回换算值。"""

    def _now(tz=None):
        if tz is None:
            return utc_dt.replace(tzinfo=None)
        return utc_dt.astimezone(tz)

    from dev import clock

    monkeypatch.setattr(clock, "_now_func", _now)


def _inject_beijing_wall_clock(monkeypatch, naive_bj: datetime) -> None:
    """模拟注入北京墙上钟的 naive 时钟（conftest freeze_time 的形态）。"""

    def _now(tz=None):
        if tz is None:
            return naive_bj
        return naive_bj.replace(tzinfo=tz)

    from dev import clock

    monkeypatch.setattr(clock, "_now_func", _now)


# ═══════════════════════════════════════════════════════════════
# 1. P1-3 指数代码归一化：以请求侧代码为身份
# ═══════════════════════════════════════════════════════════════


class TestRequestedCodeIdentity:
    @pytest.mark.parametrize(
        ("requested", "returned_code", "expected"),
        [
            ("sh000001", "000001", "sh000001"),  # 上证指数：回包裸 000001 不许猜成 sz000001
            ("sz000001", "000001", "sz000001"),  # 平安银行：同一裸代码，请求侧是深市
            ("sz399001", "399001", "sz399001"),  # 深证成指：回包连前缀都没有
            ("sh000300", "000300", "sh000300"),  # 沪深300
            ("sh600519", "600519", "sh600519"),  # 个股不回归
            ("sh518880", "518880", "sh518880"),  # ETF 不回归
        ],
    )
    def test_get_quote_uses_requested_code(self, fake_quote_manager, monkeypatch, requested, returned_code, expected):
        """单只行情：Quote.code 必须等于请求侧归一化代码，而不是回包裸代码。"""
        import data as data_mod

        monkeypatch.setattr(fake_quote_manager, "fetch", lambda code: _quote_payload(returned_code))
        quote = data_mod.get_quote(requested, use_cache=False)
        assert quote is not None
        assert quote.code == expected

    def test_dict_to_quote_prefers_requested_code(self):
        """_dict_to_quote 的兜底契约：请求侧代码优先，回包 code 只作校验。"""
        import data as data_mod

        quote = data_mod._dict_to_quote(_quote_payload("399001", "深证成指"), "sz399001")
        assert quote.code == "sz399001"
        # 不传请求侧代码时保持旧行为（直接构造方/手工 dict 兼容）
        assert data_mod._dict_to_quote(_quote_payload("600519")).code == "sh600519"

    def test_cache_hit_keeps_requested_code(self, isolated_cache, fake_quote_manager, monkeypatch):
        """缓存命中也必须保留请求侧身份：缓存的是 fetcher 原始裸代码 dict。"""
        import data as data_mod

        calls: list[str] = []
        monkeypatch.setattr(fake_quote_manager, "fetch", lambda code: calls.append(code) or _quote_payload())
        first = data_mod.get_quote("sh000001")
        second = data_mod.get_quote("sh000001")
        assert first is not None and second is not None
        assert first.code == second.code == "sh000001"
        assert len(calls) == 1, "第二次应命中缓存"

    def test_tencent_batch_uses_requested_code(self, monkeypatch):
        """批量路径（≥200 只）同样按请求侧代码回填，不能把指数挂到个股身份上。"""
        import data as data_mod
        from fetchers.quote.tencent_quote import TencentQuoteFetcher

        monkeypatch.setattr(
            TencentQuoteFetcher,
            "fetch_many",
            lambda self, codes, batch_size=60: {"000001": _quote_payload()},
        )
        out = data_mod._get_quotes_tencent_batch(["sh000001"])
        assert list(out) == ["sh000001"]
        assert out["sh000001"].code == "sh000001"


# ═══════════════════════════════════════════════════════════════
# 2. P1-4 多标的行情血缘：按标的取链 + 统计未返回标的
# ═══════════════════════════════════════════════════════════════


class TestMultiCodeLineage:
    def test_missing_code_counted_and_chain_not_attached(self, monkeypatch):
        """成功行的 sources 只能是自己的链；失败标的的链进 sources_by_code。"""
        _patch_chains(
            monkeypatch,
            {
                "sh600519": [],
                "sh999999": [
                    {"provider": "tencent", "name": "腾讯", "event": "empty", "detail": "无数据"},
                    {"provider": "sina", "name": "新浪", "event": "empty", "detail": "无数据"},
                ],
            },
            winners={"sh600519": "tencent"},
        )
        out = dq.envelope_rows(
            [{"code": "sh600519", "price": 1465.5, "fetch_time": "2026-11-30T14:00:00"}],
            checked_at="2026-11-30T14:01",
            staleness_ttl=900,
            codes=["sh600519", "sh999999"],
            requested_count=2,
        )
        d = out["data_quality"]
        assert d["status"] == "degraded"
        assert d["row_counts"]["quote"] == {"missing_rows": 1, "total_rows": 2}
        assert d["missing_codes"] == ["sh999999"]
        assert d["requested_codes"] == ["sh600519", "sh999999"]
        # 关键断言：成功行的链为空 → 顶层 sources 不能出现失败标的的链
        assert d["sources"] == {}
        assert d["sources_detail"] == {}
        assert d["sources_by_code"] == {"sh600519": [], "sh999999": ["tencent", "sina"]}
        assert d["winners"] == {"quote": "tencent"}
        assert d["conclusions_allowed"] is False

    def test_success_row_chain_is_its_own(self, monkeypatch):
        """成功行自身经历过降级（如 tencent empty → sina 成功）时，链归属该行。"""
        _patch_chains(
            monkeypatch,
            {
                "sh600519": [{"provider": "tencent", "name": "腾讯", "event": "empty", "detail": "无数据"}],
                "sh999999": [{"provider": "xueqiu", "name": "雪球", "event": "http_error", "detail": "400"}],
            },
            winners={"sh600519": "sina"},
        )
        out = dq.envelope_rows(
            [{"code": "sh600519", "price": 1465.5, "fetch_time": "2026-11-30T14:00:00"}],
            checked_at="2026-11-30T14:01",
            staleness_ttl=900,
            codes=["sh600519", "sh999999"],
            requested_count=2,
        )
        d = out["data_quality"]
        assert d["sources"] == {"quote": ["tencent"]}
        assert [e["provider"] for e in d["sources_detail"]["quote"]] == ["tencent"]
        assert d["sources_by_code"]["sh999999"] == ["xueqiu"]

    def test_all_requested_missing_is_failed(self, monkeypatch):
        """请求 2 只、一只都没返回 → failed，missing_rows=2/2。"""
        _patch_chains(monkeypatch, {"sh999999": [{"provider": "tencent", "event": "empty"}], "sh999998": []})
        out = dq.envelope_rows(
            [],
            checked_at="2026-11-30T14:01",
            staleness_ttl=0,
            codes=["sh999999", "sh999998"],
            requested_count=2,
        )
        d = out["data_quality"]
        assert d["status"] == "failed"
        assert d["missing_domains"] == ["quote"]
        assert d["missing"][0] == {"domain": "quote", "missing_rows": 2, "total_rows": 2}
        assert d["missing_codes"] == ["sh999999", "sh999998"]
        assert d["conclusions_allowed"] is False
        assert "failed 0/2 只报价" in dq.render_header(d)

    def test_requested_count_without_codes(self, monkeypatch):
        """只给 requested_count 时也要把未返回标的计入缺失（向后兼容旧调用方）。"""
        _patch_chains(monkeypatch, {})
        out = dq.envelope_rows(
            [{"code": "sh600519", "price": 1465.5}],
            checked_at="2026-11-30T14:01",
            staleness_ttl=0,
            requested_count=3,
        )
        d = out["data_quality"]
        assert d["row_counts"]["quote"] == {"missing_rows": 2, "total_rows": 3}
        assert d["status"] == "degraded"

    def test_without_codes_stays_backward_compatible(self, monkeypatch):
        """不传 codes/requested_count 时行为与旧版一致（无新增 per-code 键）。"""
        _patch_chains(monkeypatch, {})
        out = dq.envelope_rows([{"code": "sh600519", "price": 1465.5}])
        d = out["data_quality"]
        assert d["status"] == "ok"
        assert "sources_by_code" not in d
        assert "missing_codes" not in d

    def test_quote_cli_envelope_counts_missing(self, monkeypatch, capsys):
        """quote.py 批量信封端到端：把请求侧代码透传给 envelope_rows。"""
        import quote
        from data.types import Quote

        quote_obj = Quote(
            code="sh600519",
            name="贵州茅台",
            price=1465.5,
            source="tencent",
            industry="白酒",
            fetch_time=datetime.now().isoformat(),
        )
        monkeypatch.setattr(quote, "get_quotes", lambda codes, use_cache=True: [quote_obj])
        monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: 0)
        _patch_chains(monkeypatch, {})
        monkeypatch.setattr(sys, "argv", ["quote.py", "sh600519,sh999999", "-j", "--json-envelope"])

        quote.main()

        payload = json.loads(capsys.readouterr().out)
        assert [row["code"] for row in payload["rows"]] == ["sh600519"]
        assert payload["data_quality"]["row_counts"]["quote"] == {"missing_rows": 1, "total_rows": 2}
        assert payload["data_quality"]["missing_codes"] == ["sh999999"]
        assert payload["data_quality"]["conclusions_allowed"] is False


# ═══════════════════════════════════════════════════════════════
# 3. P2-6 时区口径：交易日 / 今日取日统一北京时间
# ═══════════════════════════════════════════════════════════════


class TestTradingDayTimezone:
    def test_utc_friday_evening_is_beijing_saturday(self, monkeypatch):
        """UTC 周五 16:30 = 北京周六 00:30 → is_trading_day() 必须 False（修复前 True）。"""
        from data.config import is_trading_day

        _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 16, 30, tzinfo=timezone.utc))
        assert is_trading_day() is False

    def test_beijing_monday_morning_is_trading_day(self, monkeypatch):
        """北京周一 09:00（UTC 周一 01:00）→ True。"""
        from data.config import is_trading_day

        _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 23, 1, 0, tzinfo=timezone.utc))
        assert is_trading_day() is True

    def test_beijing_wall_clock_freeze_still_works(self, monkeypatch):
        """conftest 形态的无参 naive 时钟（北京墙上钟）不破坏判定。"""
        from data.config import is_trading_day

        _inject_beijing_wall_clock(monkeypatch, datetime(2026, 11, 23, 9, 0))
        assert is_trading_day() is True
        _inject_beijing_wall_clock(monkeypatch, datetime(2026, 11, 21, 9, 0))  # 周六
        assert is_trading_day() is False

    def test_2027_a_share_holidays_loaded(self):
        """2027 年上交所/深交所法定休市日与节后开市日判定正确。"""
        from datetime import date
        from data.config import is_trading_day

        for closed in (
            date(2027, 1, 1),  # 元旦
            date(2027, 2, 5),  # 春节（除夕）
            date(2027, 2, 12),  # 春节末工作日
            date(2027, 4, 5),  # 清明
            date(2027, 5, 3),  # 劳动节
            date(2027, 6, 9),  # 端午
            date(2027, 9, 15),  # 中秋
            date(2027, 10, 1),  # 国庆
            date(2027, 10, 7),  # 国庆末工作日
        ):
            assert is_trading_day(closed) is False, f"{closed} 应为非交易日"

        for opened in (
            date(2027, 1, 4),  # 元旦后开市
            date(2027, 2, 15),  # 春节后开市
            date(2027, 4, 6),  # 清明后开市
            date(2027, 5, 6),  # 劳动节后开市
            date(2027, 10, 8),  # 国庆后开市
        ):
            assert is_trading_day(opened) is True, f"{opened} 应为交易日"

    def test_zt_pool_uses_beijing_today(self, monkeypatch):
        """涨停池默认 date：UTC 周五 16:30 必须请求北京周六（20261121）。"""
        import technical.sentiment
        import data.zt_pool as zt

        monkeypatch.setattr(zt, "_cache", {})
        monkeypatch.setattr(zt, "_cache_ts", 0.0)
        _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 16, 30, tzinfo=timezone.utc))
        captured: dict = {}

        def _fake_http(url, params=None):
            captured.update(params or {})
            return {"data": {"pool": []}}

        monkeypatch.setattr(technical.sentiment, "_EASTMONEY_UT", "token", raising=True)
        monkeypatch.setattr(technical.sentiment, "_http_get_json", _fake_http, raising=True)
        assert zt.get_zt_pool() == {}
        assert captured["date"] == "20261121"

    def test_sentiment_panel_uses_beijing_today(self, monkeypatch):
        """情绪面板默认 date 同样按北京时间（UTC 周五 16:30 → 20261121）。"""
        import data.sentiment_panel as panel

        monkeypatch.setattr(panel, "_cache", {})
        monkeypatch.setattr(panel, "_cache_ts", 0.0)
        _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 16, 30, tzinfo=timezone.utc))
        seen: list[str] = []

        def _fake_fetch(endpoint, date):
            seen.append(date)
            return [], True

        monkeypatch.setattr(panel, "_fetch_pool", _fake_fetch)
        panel.refresh_panel()
        assert seen and set(seen) == {"20261121"}

    def test_market_snapshot_updated_uses_beijing_time(self, monkeypatch, tmp_path):
        """快照 updated 用北京时间（aware +08:00），跨日不漂移。"""
        import data.market_snapshot as ms

        monkeypatch.setattr(ms, "DATA_DIR", tmp_path, raising=False)
        _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 16, 30, tzinfo=timezone.utc))
        monkeypatch.setattr("business.universe_loader.load_full_market_universe", lambda: [])
        snapshot = ms.get_market_snapshot()
        assert snapshot["updated"].startswith("2026-11-21T00:30")

    def test_market_snapshot_freshness_uses_beijing_time(self, monkeypatch):
        import data.market_snapshot as ms

        _inject_utc_host_clock(monkeypatch, datetime(2026, 11, 20, 16, 30, tzinfo=timezone.utc))
        assert ms._is_fresh({"updated": "2026-11-21T00:00:00+08:00"}, 3600) is True
        assert ms._is_fresh({"updated": "2026-11-20T22:00:00+08:00"}, 3600) is False


# ═══════════════════════════════════════════════════════════════
# 4. P2-3/P1-9 行情 staleness：数据时间 + 收盘后盘中价判级
# ═══════════════════════════════════════════════════════════════


class TestQuoteStaleness:
    def test_cached_data_time_is_fetch_time(self, isolated_cache, fake_quote_manager, monkeypatch):
        """缓存命中时 data_time 必须是数据自身 fetch_time，不是读取时刻。"""
        import data as data_mod

        monkeypatch.setattr(data_mod, "_now_iso", lambda: "2026-11-30T14:50:00")
        monkeypatch.setattr(fake_quote_manager, "fetch", lambda code: _quote_payload("600519", "贵州茅台", 1465.5))
        quote = data_mod.get_quote("sh600519")
        assert quote is not None
        assert quote.fetch_time == "2026-11-30T14:50:00"

        _patch_chains(monkeypatch, {})
        out = dq.envelope_rows([quote.to_dict()], checked_at="2026-11-30T15:05", staleness_ttl=900)
        d = out["data_quality"]
        assert d["data_time"] == "2026-11-30T14:50:00"
        assert d["staleness_seconds"] == 900
        assert d["intraday_after_close"] is True
        assert d["stale"] is True
        assert d["status"] == "degraded"
        assert d["conclusions_allowed"] is False

    def test_intraday_price_after_close_is_degraded(self, monkeypatch):
        """收盘后读到当日 14:50 的盘中价：即使未超 TTL 也不许 status=ok。"""
        _patch_chains(monkeypatch, {})
        out = dq.envelope_rows(
            [{"code": "sh600519", "price": 1465.5, "fetch_time": "2026-11-30T14:50:00"}],
            checked_at="2026-11-30T15:05",
            staleness_ttl=900,
        )
        d = out["data_quality"]
        assert d["status"] == "degraded"
        assert d["stale"] is True
        assert d["intraday_after_close"] is True
        assert d["conclusions_allowed"] is False
        assert "收盘后仍为盘中价" in dq.render_header(d)
        # 值保留：陈旧/盘中 ≠ 缺失
        assert out["rows"][0]["price"] == 1465.5

    def test_close_price_after_close_stays_ok(self, monkeypatch):
        """收盘后拿到 15:01 的收盘价：不算盘中价，正常 ok。"""
        _patch_chains(monkeypatch, {})
        out = dq.envelope_rows(
            [{"code": "sh600519", "price": 1465.5, "fetch_time": "2026-11-30T15:01:00"}],
            checked_at="2026-11-30T15:05",
            staleness_ttl=900,
        )
        d = out["data_quality"]
        assert d["intraday_after_close"] is False
        assert d["stale"] is False
        assert d["status"] == "ok"
        assert d["conclusions_allowed"] is True

    def test_during_trading_intraday_price_is_not_stale(self, monkeypatch):
        """盘中读到 5 分钟前的价：属于正常盘中快照，不误杀。"""
        _patch_chains(monkeypatch, {})
        out = dq.envelope_rows(
            [{"code": "sh600519", "price": 1465.5, "fetch_time": "2026-11-30T14:50:00"}],
            checked_at="2026-11-30T14:55",
            staleness_ttl=900,
        )
        d = out["data_quality"]
        assert d["intraday_after_close"] is False
        assert d["status"] == "ok"

    def test_frozen_clock_cache_after_close_is_degraded(self, isolated_cache, fake_quote_manager, monkeypatch):
        """冻结时钟 + 构造缓存：14:50 缓存的盘中价在 15:05 读取必须降级。"""
        import data as data_mod
        from data.config import get_quote_cache_ttl
        from dev import clock

        monkeypatch.setattr(data_mod, "_now_iso", lambda: "2026-11-30T14:50:00")
        monkeypatch.setattr(fake_quote_manager, "fetch", lambda code: _quote_payload("600519", "贵州茅台", 1465.5))
        assert data_mod.get_quote("sh600519") is not None  # 写缓存（14:50 的盘中价）

        _patch_chains(monkeypatch, {})
        clock.freeze(datetime(2026, 11, 30, 15, 5))  # 北京 15:05，已收盘
        try:
            cached = data_mod.get_quote("sh600519")
            assert cached is not None
            assert cached.fetch_time == "2026-11-30T14:50:00"
            ttl = get_quote_cache_ttl()
            assert ttl == 900, "收盘后应使用盘后 TTL"
            d = dq.envelope_rows([cached.to_dict()], staleness_ttl=ttl)["data_quality"]
            assert d["data_time"] == "2026-11-30T14:50:00"
            assert d["stale"] is True
            assert d["intraday_after_close"] is True
            assert d["status"] == "degraded"
            assert d["conclusions_allowed"] is False
        finally:
            clock.unfreeze()
