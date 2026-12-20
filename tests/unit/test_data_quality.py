"""数据完整性信封（P0-4a）单元测试。

锁定三条硬约束：
1. 缺失域字段一律 None，禁止 0 占位；
2. critical 域缺失/降级时 ``conclusions_allowed`` 为 False（入口据此降结论强度）；
3. Markdown 首行固定输出、且在任何标题之前。
"""

from __future__ import annotations

import json

import pytest

from common import data_quality as dq


@pytest.fixture(autouse=True)
def _no_chain(monkeypatch):
    """默认切断真实降级链来源，用例自己用 events 显式给。"""
    monkeypatch.setattr(dq, "_chain_events", lambda domain, code=None: [])


class TestEnvelopeStatus:
    def test_ok_when_all_required_present(self):
        payload = {"price": 12.3, "kline": [1, 2], "finance": {"roe": 0.1}}
        out = dq.envelope(
            payload,
            required=("quote", "kline", "finance"),
            field_map={"quote": ("price",), "kline": ("kline",), "finance": ("finance",)},
        )
        assert out["data_quality"]["status"] == "ok"
        assert out["data_quality"]["missing"] == []
        assert out["data_quality"]["conclusions_allowed"] is True
        assert out["price"] == 12.3

    def test_missing_domain_nulls_field_instead_of_zero(self):
        """缺失域字段置 None（原值是 0 占位也不许留）。"""
        out = dq.envelope(
            {"price": 0, "change_pct": 0, "kline": None, "finance": {"roe": 0.05}},
            required=("quote", "kline", "finance"),
            field_map={"quote": ("price", "change_pct"), "kline": ("kline",), "finance": ("finance",)},
            failed=("quote",),
        )
        assert out["price"] is None
        assert out["change_pct"] is None
        assert "price" in out["data_quality"]["degraded_fields"]
        assert out["data_quality"]["status"] == "partial"
        assert out["data_quality"]["conclusions_allowed"] is False

    def test_all_required_missing_is_failed(self):
        out = dq.envelope(
            {},
            required=("quote", "kline"),
            field_map={"quote": ("price",), "kline": ("kline",)},
        )
        assert out["data_quality"]["status"] == "failed"
        assert set(out["data_quality"]["missing_domains"]) == {"quote", "kline"}
        assert out["data_quality"]["conclusions_allowed"] is False

    def test_degraded_source_keeps_value_but_lowers_conclusion(self):
        out = dq.envelope(
            {"price": 12.3},
            required=("quote",),
            field_map={"quote": ("price",)},
            events={"quote": ["sina", "xueqiu"]},
        )
        d = out["data_quality"]
        assert d["status"] == "degraded"
        assert out["price"] == 12.3
        assert d["sources"]["quote"] == ["sina", "xueqiu"]
        assert d["conclusions_allowed"] is False
        assert "price" in d["degraded_fields"]

    def test_non_critical_domain_degraded_still_blocks_conclusion(self):
        """用户口径：status != ok 就不给仓位建议，即使降级域不是 critical（宁可保守）。"""
        out = dq.envelope(
            {"price": 12.3, "extra": 1},
            required=("quote", "extra"),
            field_map={"quote": ("price",), "extra": ("extra",)},
            events={"extra": ["cache"]},
        )
        assert out["data_quality"]["status"] == "degraded"
        assert out["data_quality"]["conclusions_allowed"] is False

    def test_explicit_degraded_but_missing_counts_only_as_missing(self):
        """显式 degraded 与"整域缺失"冲突时只算 missing，首行不能同时报缺失和降级。"""
        out = dq.envelope(
            {"price": None},
            required=("quote",),
            field_map={"quote": ("price",)},
            failed=("quote",),
            degraded=("quote",),
        )
        d = out["data_quality"]
        assert d["missing_domains"] == ["quote"]
        assert d["degraded_domains"] == []
        header = dq.render_header(d)
        assert "缺失" in header
        assert "降级源" not in header

    def test_conclusion_keys_nulled_when_not_ok(self):
        out = dq.envelope(
            {"price": None, "score": 88, "advice": "可以买"},
            required=("quote",),
            field_map={"quote": ("price",)},
            conclusion_keys=("score", "advice"),
        )
        assert out["score"] is None
        assert out["advice"] is None
        assert out["data_quality"]["conclusions_allowed"] is False

    def test_legacy_degraded_fields_merged(self):
        out = dq.envelope(
            {"price": 1.0, "data_quality": {"degraded_fields": ["multi_timeframe"]}},
            required=("quote",),
            field_map={"quote": ("price",)},
        )
        assert "multi_timeframe" in out["data_quality"]["degraded_fields"]


class TestQuoteFlags:
    """行情域判级（screener / quote / kline 共用同一口径）。"""

    def test_usable_price_rejects_zero_and_none(self):
        assert dq.usable_price(12.5) is True
        assert dq.usable_price("12.5") is True
        assert dq.usable_price(0) is False
        assert dq.usable_price(-1) is False
        assert dq.usable_price(None) is False
        assert dq.usable_price("abc") is False

    def test_all_missing_is_failed(self):
        assert dq.quote_flags([{"price": None}, {"price": 0}]) == (("quote",), ())

    def test_partial_missing_is_degraded(self):
        assert dq.quote_flags([{"price": None}, {"price": 12.5}]) == ((), ("quote",))

    def test_empty_rows_not_counted_as_missing(self):
        assert dq.quote_flags([]) == ((), ())

    def test_envelope_rows_uses_given_price_key(self):
        """kline 用 close 判价：close 全缺才是 failed，open 缺失不影响。"""
        out = dq.envelope_rows([{"close": None, "open": 1.0}, {"close": None, "open": 2.0}], price_key="close")
        assert out["data_quality"]["status"] == "failed"
        assert out["rows"][0]["open"] == 1.0

    def test_envelope_rows_ok_keeps_rows(self):
        out = dq.envelope_rows([{"price": 12.5}], extra={"strategy": "balanced"})
        assert out["data_quality"]["status"] == "ok"
        assert out["strategy"] == "balanced"
        assert out["rows"][0]["price"] == 12.5


class TestRowLevelCounts:
    """验收条款：降级要落到行级事实（缺 N/M 只），域级计数对使用者没有意义。"""

    def _rows(self, missing: int, total: int = 9) -> list[dict]:
        rows = [{"price": 10.0, "code": f"sh60{i:04d}"} for i in range(total - missing)]
        rows += [{"price": None, "code": f"sz00{i:04d}"} for i in range(missing)]
        return rows

    def test_partial_shows_row_counts(self):
        out = dq.envelope_rows(self._rows(missing=2))
        d = out["data_quality"]
        assert d["status"] == "degraded"
        assert d["degraded"][0] == {"domain": "quote", "missing_rows": 2, "total_rows": 9}
        assert d["degraded_domains"] == ["quote"]
        header = dq.render_header(d)
        assert "degraded 7/9 只报价" in header
        assert "缺 2 只" in header

    def test_all_missing_shows_zero_rows(self):
        out = dq.envelope_rows(self._rows(missing=9))
        d = out["data_quality"]
        assert d["status"] == "failed"
        assert d["missing"][0]["missing_rows"] == 9
        header = dq.render_header(d)
        assert "failed 0/9 只报价" in header
        assert "缺失 9 只" in header

    def test_ok_shows_full_rows(self):
        out = dq.envelope_rows(self._rows(missing=0))
        d = out["data_quality"]
        assert d["status"] == "ok"
        assert "ok 9/9 只报价" in dq.render_header(d)

    def test_price_zero_counts_in_missing_rows(self):
        rows = [{"price": 0}, {"price": 10.0}]
        d = dq.envelope_rows(rows)["data_quality"]
        assert d["degraded"][0]["missing_rows"] == 1
        assert d["degraded"][0]["total_rows"] == 2

    def test_domain_without_rows_keeps_domain_level(self):
        """kline/finance 这类没有行级事实的域，保持域级描述而不是硬编行数。"""
        out = dq.envelope({}, required=("finance",), field_map={"finance": ()}, failed=("finance",))
        d = out["data_quality"]
        assert d["missing"] == [{"domain": "finance"}]
        assert "finance（缺失）" in dq.render_header(d)


class TestRenderHeader:
    def test_ok_header_has_no_warning(self):
        header = dq.render_header({"status": "ok", "required": ["quote"], "sources": {"quote": ["tencent"]}})
        assert header.startswith("> 数据完整性：ok")
        assert "⚠️" not in header
        assert "tencent" in header

    def test_degraded_header_warns_and_downgrades(self):
        header = dq.render_header(
            {
                "status": "partial",
                "required": ["quote", "finance"],
                "missing": ["finance"],
                "degraded": [],
                "sources": {},
                "conclusions_allowed": False,
            }
        )
        assert header.startswith("> ⚠️ 数据完整性：partial 1/2")
        assert "finance（缺失）" in header
        assert "暂停方向与仓位判断" in header

    def test_header_never_empty(self):
        assert dq.render_header({}).startswith("> 数据完整性")
        assert dq.render_header(None).startswith("> 数据完整性")

    def test_header_without_data_quality_is_uncollected_not_ok(self):
        """未采集 ≠ ok：没有 data_quality 时不许暗示数据完整，也不许出现 ok。"""
        for payload in (None, {}):
            header = dq.render_header(payload)
            assert "未采集" in header
            assert "ok" not in header.lower()
            assert "见数据来源" not in header


class TestNullPaths:
    def test_nested_path_nulled(self):
        payload = {"totals": {"pnl": 0, "pnl_pct": 0.0}}
        changed = dq.null_paths(payload, ["totals.pnl", "totals.pnl_pct", "totals.nope"])
        assert payload["totals"]["pnl"] is None
        assert payload["totals"]["pnl_pct"] is None
        assert changed == ["totals.pnl", "totals.pnl_pct"]


class TestScreenerJsonEnvelope:
    def test_json_payload_has_top_level_data_quality(self, capsys):
        import screener

        screener._emit_json_with_validation(
            [{"code": "sh600519", "score": 88, "price": 1442.0}], "balanced", envelope=True
        )
        payload = json.loads(capsys.readouterr().out)
        assert "data_quality" in payload
        assert payload["data_quality"]["status"] in dq.STATUSES
        assert payload["rows"][0]["code"] == "sh600519"
        assert payload["rows"][0]["_validation_status"]

    def test_default_json_is_bare_array(self, capsys):
        """默认 --json 仍是裸数组（向后兼容），只有 --json-envelope 才包信封。"""
        import screener

        screener._emit_json_with_validation([{"code": "sh600519", "price": 1442.0}], "balanced")
        payload = json.loads(capsys.readouterr().out)
        assert isinstance(payload, list)
        assert payload[0]["code"] == "sh600519"

    def test_all_rows_without_price_is_failed(self, capsys):
        """rows 里 price 全为 None → quote 域 failed，观察不出"ok"。"""
        import screener

        screener._emit_json_with_validation([{"price": None}, {"price": None}], "balanced", envelope=True)
        payload = json.loads(capsys.readouterr().out)
        d = payload["data_quality"]
        assert d["status"] == "failed"
        assert d["missing_domains"] == ["quote"]
        assert d["conclusions_allowed"] is False
        header = dq.render_header(d)
        assert "⚠️" in header
        assert "failed" in header

    def test_partial_rows_without_price_is_degraded(self, capsys):
        import screener

        screener._emit_json_with_validation([{"price": None}, {"price": 12.5}], "balanced", envelope=True)
        d = json.loads(capsys.readouterr().out)["data_quality"]
        assert d["status"] == "degraded"
        assert d["degraded_domains"] == ["quote"]
        assert d["conclusions_allowed"] is False

    def test_zero_price_counts_as_missing_quote(self, capsys):
        """price=0 是占位，不是行情，按缺失算（硬约束：不许 0 占位）。"""
        import screener

        screener._emit_json_with_validation([{"price": 0}], "balanced", envelope=True)
        d = json.loads(capsys.readouterr().out)["data_quality"]
        assert d["status"] == "failed"
        assert d["conclusions_allowed"] is False


class TestChainEventsDetail:
    """P0-4c：降级链不能只留 provider 名——「为什么切」必须进信封。"""

    def test_sources_detail_keeps_event_and_detail(self, monkeypatch):
        monkeypatch.setattr(
            dq,
            "_chain_events",
            lambda domain, code=None: [
                {"provider": "tencent", "name": "腾讯", "event": "429", "detail": "Too Many Requests"},
                {"provider": "sina", "name": "新浪", "event": "empty", "detail": "无数据"},
            ],
        )
        out = dq.envelope({"price": 12.3}, required=("quote",), field_map={"quote": ("price",)})
        d = out["data_quality"]
        assert d["sources"]["quote"] == ["tencent", "sina"]
        assert [e["event"] for e in d["sources_detail"]["quote"]] == ["429", "empty"]
        assert d["sources_detail"]["quote"][1]["detail"] == "无数据"

    def test_chain_providers_stays_backward_compatible(self, monkeypatch):
        """老接口只回 provider 名（去重、保持顺序），细节走 sources_detail。"""
        monkeypatch.setattr(
            dq,
            "_chain_events",
            lambda domain, code=None: [
                {"provider": "a", "name": "A", "event": "error", "detail": ""},
                {"provider": "a", "name": "A", "event": "error", "detail": "重复"},
                {"provider": "b", "name": "B", "event": "empty", "detail": ""},
            ],
        )
        assert dq._chain_providers("quote", None) == ["a", "b"]

    def test_precollected_events_carry_no_detail(self):
        """调用方用 events= 预采时只有名字，不能凭空造 event/detail。"""
        out = dq.envelope(
            {"price": 12.3},
            required=("quote",),
            field_map={"quote": ("price",)},
            events={"quote": ["sina"]},
        )
        d = out["data_quality"]
        assert d["sources"] == {"quote": ["sina"]}
        assert d["sources_detail"] == {}

    def test_malformed_chain_entries_are_skipped(self, monkeypatch):
        monkeypatch.setattr(
            dq,
            "_chain_events",
            lambda domain, code=None: ["oops", {}, {"name": "雪球"}],
        )
        out = dq.envelope({"price": 12.3}, required=("quote",), field_map={"quote": ("price",)})
        # 条目畸形时不许凭空造 provider / 伪造降级：宁可知情地"没记录"
        assert out["data_quality"]["sources"] == {}
        assert out["data_quality"]["status"] == "ok"


class TestStaleness:
    """P0-4c：缓存命中的旧价不许渲染成 ok。"""

    def _checked(self):
        return "2026-11-27T10:00"

    def test_stale_quote_degrades_but_keeps_value(self):
        out = dq.envelope_rows(
            [{"price": 10.0, "fetch_time": "2026-11-27T09:00"}],
            checked_at=self._checked(),
            staleness_ttl=900,
        )
        d = out["data_quality"]
        assert d["stale"] is True
        assert d["staleness_seconds"] == 3600
        assert d["data_time"] == "2026-11-27T09:00"
        assert d["status"] == "degraded"
        assert d["conclusions_allowed"] is False
        # 值保留：陈旧 ≠ 缺失，用 None 覆盖会制造新的假数据
        assert out["rows"][0]["price"] == 10.0
        # envelope_rows 不声明 field_map，因此只标记 stale 本身
        assert d["degraded_fields"] == ["stale"]

    def test_fresh_quote_stays_ok(self):
        out = dq.envelope_rows(
            [{"price": 10.0, "fetch_time": "2026-11-27T09:59:30"}],
            checked_at=self._checked(),
            staleness_ttl=900,
        )
        d = out["data_quality"]
        assert d["stale"] is False
        assert d["staleness_seconds"] == 30
        assert d["status"] == "ok"
        assert d["conclusions_allowed"] is True

    def test_ttl_zero_disables_judgement(self):
        out = dq.envelope_rows(
            [{"price": 10.0, "fetch_time": "2026-11-27T08:00"}],
            checked_at=self._checked(),
            staleness_ttl=0,
        )
        d = out["data_quality"]
        assert d["stale"] is False
        assert d["staleness_seconds"] == 7200  # 仍然上报，只是不判级
        assert d["status"] == "ok"

    def test_missing_domain_stays_missing_even_if_stale(self):
        out = dq.envelope_rows(
            [{"price": None, "fetch_time": "2026-11-27T08:00"}], checked_at=self._checked(), staleness_ttl=900
        )
        d = out["data_quality"]
        assert d["missing_domains"] == ["quote"]
        assert d["degraded_domains"] == []  # 缺失与陈旧不重复计
        assert d["status"] == "failed"

    def test_data_time_override_wins(self):
        out = dq.envelope(
            {"price": 10.0, "fetch_time": "2026-11-27T09:59"},
            required=("quote",),
            field_map={"quote": ("price",)},
            checked_at=self._checked(),
            data_time="2026-11-27T07:00",
            staleness_ttl=900,
        )
        assert out["data_quality"]["data_time"] == "2026-11-27T07:00"
        assert out["data_quality"]["stale"] is True

    def test_unparseable_time_is_not_stale(self):
        out = dq.envelope_rows([{"price": 10.0, "fetch_time": "昨天"}], checked_at=self._checked(), staleness_ttl=900)
        d = out["data_quality"]
        assert d["data_time"] is None
        assert d["staleness_seconds"] is None
        assert d["stale"] is False

    def test_rows_use_newest_timestamp(self):
        out = dq.envelope_rows(
            [
                {"price": 10.0, "fetch_time": "2026-11-27T07:00"},
                {"price": 11.0, "fetch_time": "2026-11-27T09:59"},
            ],
            checked_at=self._checked(),
            staleness_ttl=900,
        )
        assert out["data_quality"]["data_time"] == "2026-11-27T09:59"
        assert out["data_quality"]["stale"] is False

    def test_header_shows_data_time_and_age(self):
        out = dq.envelope_rows(
            [{"price": 10.0, "fetch_time": "2026-11-27T09:00"}],
            checked_at=self._checked(),
            staleness_ttl=900,
        )
        header = dq.render_header(out["data_quality"])
        assert "数据陈旧 3600s" in header
        assert "⚠️" in header

    def test_header_ok_shows_data_time(self):
        out = dq.envelope_rows(
            [{"price": 10.0, "fetch_time": "2026-11-27T09:50"}],
            checked_at=self._checked(),
            staleness_ttl=900,
        )
        assert "数据 2026-11-27T09:50" in dq.render_header(out["data_quality"])


class TestValidatedFallback:
    """备用源故障切换：入口已完成域质量校验时只披露，不拦截结论。"""

    def test_validated_fallback_discloses_without_blocking(self, monkeypatch):
        monkeypatch.setattr(
            dq,
            "_chain_events",
            lambda domain, code=None: (
                [{"provider": "eastmoney", "name": "东财", "event": "error", "detail": "NetworkError"}]
                if domain == "kline"
                else []
            ),
        )
        out = dq.envelope(
            {"price": 12.3, "kline": [1, 2], "score": 88},
            required=("quote", "kline"),
            field_map={"quote": ("price",), "kline": ("kline",)},
            conclusion_keys=("score",),
            validated_fallback=("kline",),
        )
        d = out["data_quality"]
        assert d["status"] == "ok"
        assert d["degraded_domains"] == []
        assert d["fallback_domains"] == ["kline"]
        assert d["sources"]["kline"] == ["eastmoney"]
        assert d["conclusions_allowed"] is True
        assert out["score"] == 88 and out["kline"] == [1, 2]
        assert "备用源 kline" in dq.render_header(d)

    def test_unvalidated_fallback_still_degrades(self, monkeypatch):
        monkeypatch.setattr(
            dq,
            "_chain_events",
            lambda domain, code=None: (
                [{"provider": "eastmoney", "name": "东财", "event": "error", "detail": ""}] if domain == "kline" else []
            ),
        )
        out = dq.envelope(
            {"price": 12.3, "kline": [1, 2], "score": 88},
            required=("quote", "kline"),
            field_map={"quote": ("price",), "kline": ("kline",)},
            conclusion_keys=("score",),
        )
        d = out["data_quality"]
        assert d["status"] == "degraded"
        assert d["degraded_domains"] == ["kline"]
        assert d["fallback_domains"] == []
        assert d["conclusions_allowed"] is False and out["score"] is None

    def test_validated_fallback_does_not_override_explicit_degradation(self, monkeypatch):
        monkeypatch.setattr(
            dq,
            "_chain_events",
            lambda domain, code=None: [{"provider": "eastmoney", "event": "error"}] if domain == "kline" else [],
        )
        out = dq.envelope(
            {"price": 12.3, "kline": [1, 2], "score": 88},
            required=("quote", "kline"),
            field_map={"quote": ("price",), "kline": ("kline",)},
            conclusion_keys=("score",),
            degraded=("kline",),
            validated_fallback=("kline",),
        )
        d = out["data_quality"]
        assert d["status"] == "degraded"
        assert d["degraded_domains"] == ["kline"]
        assert d["fallback_domains"] == []
        assert d["conclusions_allowed"] is False and out["score"] is None
