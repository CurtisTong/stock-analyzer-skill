"""2026-11-30 审查第五轮（§16.5-1）：Quote 缺失字段的剩余消费端。

第四轮已给 ``Quote`` 加 ``missing_fields`` / ``is_missing()``，并让 ``to_dict()``
对缺失估值字段输出 None；但 ``sector.py`` / ``hot_rank.py`` /
``sector_etf_strength.py`` 仍直接读 ``quote.pe/turnover/total_cap``（缺失时属性
是 0.0 占位），把"未知"误读成"极便宜 / 零换手 / 小市值"。本文件锁定：

1. sector.py：JSON 输出缺失估值/换手 → None + missing_fields；表格渲染 "-"。
2. hot_rank.py：缺失换手率不参与"无成交"剔除、热度分用中性代理（非 0）、
   多日榜/历史榜显式标注缺失，表格缺失显示 N/A。
3. sector_etf_strength.py：ETF 行缺失换手率 → None（表格 N/A），不显示 0.00。
4. screening_service._hard_filter：total_cap 缺失不按市值过滤（不误报"市值过小"），
   只在 warnings 如实写"市值缺失，跳过市值硬过滤"；Quote.to_dict() 路径同样生效。
"""

from __future__ import annotations

import pytest

from data.types import Quote


def _quote(**kwargs) -> Quote:
    base = dict(code="sh600519", name="贵州茅台", price=10.0, change_pct=1.0, amount=1e8)
    base.update(kwargs)
    return Quote(**base)


# ═══════════════════════════════════════════════════════════════
# 1. sector.py：板块标的行情摘要 / 表格展示
# ═══════════════════════════════════════════════════════════════


class TestSectorQuoteMissing:
    def _patch_quotes(self, monkeypatch, quotes):
        import sector

        monkeypatch.setattr(sector, "parallel_map", lambda fn, codes, timeout=30: {q.code: q for q in quotes})
        return sector

    def test_fetch_sector_quotes_missing_valuation_returns_none(self, monkeypatch):
        """缺失 PE/PB/换手/总市值：JSON 行输出 None（不再 0.0 伪值）+ missing_fields。"""
        q = _quote(missing_fields=("pe", "pb", "turnover", "total_cap"))
        sector = self._patch_quotes(monkeypatch, [q])

        rows = sector.fetch_sector_quotes(["sh600519"])

        assert len(rows) == 1
        row = rows[0]
        assert row["pe"] is None, "缺失 PE 不得输出 0.0（会被当极便宜）"
        assert row["pb"] is None
        assert row["turnover"] is None, "缺失换手率不得输出 0.0（会被当零换手）"
        assert row["total_cap"] is None, "缺失市值不得输出 0.0（会被当小市值）"
        assert set(row["missing_fields"]) == {"pe", "pb", "turnover", "total_cap"}

    def test_fetch_sector_quotes_present_values_preserved(self, monkeypatch):
        """非缺失的真实值原样保留（缺失语义不误伤正常行情）。"""
        q = _quote(pe=12.5, pb=1.2, turnover=3.4, total_cap=100.0)
        sector = self._patch_quotes(monkeypatch, [q])

        row = sector.fetch_sector_quotes(["sh600519"])[0]

        assert (row["pe"], row["pb"], row["turnover"], row["total_cap"]) == (12.5, 1.2, 3.4, 100.0)
        assert row["missing_fields"] == []

    def test_print_table_renders_missing_as_dash(self, monkeypatch, capsys):
        """表格展示：缺失 PE/PB/换手列显示 "-"，不显示 0.0/0.00。"""
        q = _quote(missing_fields=("pe", "pb", "turnover", "total_cap"))
        sector = self._patch_quotes(monkeypatch, [q])
        rows = sector.fetch_sector_quotes(["sh600519"])

        sector.print_table(rows, {})

        out = capsys.readouterr().out
        line = next(line for line in out.splitlines() if line.startswith("sh600519"))
        tokens = line.split()
        # 代码 名称 现价 涨跌% PE PB ROE 净利增% 换手%
        assert tokens[4] == "-", f"PE 缺失应显示 '-'，实际 {tokens[4]}"
        assert tokens[5] == "-", f"PB 缺失应显示 '-'，实际 {tokens[5]}"
        assert tokens[8] == "-", f"换手率缺失应显示 '-'，实际 {tokens[8]}"


# ═══════════════════════════════════════════════════════════════
# 2. hot_rank.py：筛选 / 热度分 / 展示
# ═══════════════════════════════════════════════════════════════


class TestHotRankQuoteMissing:
    def test_filter_eligible_keeps_missing_turnover(self):
        """换手率缺失 ≠ 无成交：不得因 0.0 占位被剔除；真实换手 0 仍剔除。"""
        import hot_rank

        missing = _quote(code="sh600519", missing_fields=("turnover",))
        real_zero = _quote(code="sz000001", turnover=0.0)
        no_amount = _quote(code="sz000002", amount=0.0, turnover=5.0)

        eligible = hot_rank._filter_eligible([missing, real_zero, no_amount])

        assert [q.code for q in eligible] == ["sh600519"]

    def test_hot_score_missing_turnover_uses_neutral_not_zero(self):
        """缺失换手率 → 中性代理（热度 > 0）；真实 0 换手仍为 0 分。"""
        import hot_rank

        assert hot_rank._hot_score(1e8, 0.0, turnover_missing=True) > 0, "缺失不得让热度归零"
        assert hot_rank._hot_score(1e8, 0.0, turnover_missing=True) == pytest.approx(
            hot_rank._hot_score(1e8, hot_rank._NEUTRAL_TURNOVER)
        )
        assert hot_rank._hot_score(1e8, 0.0) == 0, "真实 0 换手维持原语义（0 分）"

    def test_rank_today_missing_turnover_not_zeroed(self, monkeypatch, capsys):
        """单日榜：缺失换手的票热度分用中性代理（非 0），JSON 中 turnover 为 None。"""
        import hot_rank

        missing = _quote(code="sh600519", missing_fields=("turnover",))
        normal = _quote(code="sz000001", amount=5e7, turnover=5.0)
        monkeypatch.setattr(
            hot_rank, "_fetch_quotes_batched", lambda codes, batch=600, per_timeout=180: [missing, normal]
        )

        rows = hot_rank.rank_today(["sh600519", "sz000001"], top=10)

        by_code = {q.code: q for q in rows}
        assert by_code["sh600519"].hot_score > 0, "缺失换手率不得把热门票打成 0 分"
        assert by_code["sh600519"].to_dict()["turnover"] is None, "to_dict 路径自然拿到 None"
        assert "turnover" in by_code["sh600519"].to_dict()["missing_fields"]

        # 表格展示：缺失换手列必须是 N/A，不能是 0.00
        hot_rank._print_table(
            rows,
            cols=["code", "name", "price", "change_pct", "turnover", "amount", "hot_score"],
            headers=["#", "代码", "名称", "现价", "涨跌%", "换手%", "成交额(元)", "热度分"],
            top=10,
        )
        out = capsys.readouterr().out
        assert "N/A" in out
        assert " 0.00 " not in out

    def test_rank_recent_days_marks_missing_turnover(self, monkeypatch):
        """多日榜：换手率缺失显式标记，且热度分仍按中性代理计算（不为 0）。"""
        import hot_rank

        missing = _quote(code="sh600519", missing_fields=("turnover",))
        monkeypatch.setattr(hot_rank, "rank_today", lambda codes, top=100: [missing])
        bars = [
            # amount 可用：直接累计，不依赖 K 线换手率
            type("B", (), {"amount": 1e6, "amount_missing": False, "volume": 0, "high": 0, "low": 0, "close": 0})(),
            type("B", (), {"amount": 2e6, "amount_missing": False, "volume": 0, "high": 0, "low": 0, "close": 0})(),
        ]
        monkeypatch.setattr(
            hot_rank,
            "parallel_map",
            lambda fn, items, timeout=60: {code: bars for code in items},
        )

        rows = hot_rank.rank_recent_days(["sh600519"], days=2, top=10)

        assert rows and rows[0]["turnover_missing"] is True
        assert rows[0]["hot_score"] == pytest.approx(3e6 * __import__("math").log1p(1.0))

    def test_rank_historical_marks_missing_circulating_cap(self, monkeypatch):
        """历史榜：流通市值缺失 → 换手估算用中性代理并标注依据，不静默当真实换手。"""
        import hot_rank
        import fetchers.kline.sina_kline as sina_kline

        missing = _quote(code="sh600519", missing_fields=("circulating_cap",))

        class _FakeFetcher:
            def fetch(self, code, scale=240, datalen=100):
                return [
                    {
                        "day": "2026-11-20",
                        "open": 10.0,
                        "high": 11.0,
                        "low": 9.0,
                        "close": 10.0,
                        "volume": 1_000_000,
                        "pct_chg": 1.0,
                    }
                ]

        monkeypatch.setattr(hot_rank, "rank_today", lambda codes, top=100: [missing])
        monkeypatch.setattr(sina_kline, "SinaKlineFetcher", _FakeFetcher)

        rows = hot_rank.rank_historical(["sh600519"], "2026-11-20", top=10)

        assert rows and rows[0]["turnover_est"] == pytest.approx(hot_rank._NEUTRAL_TURNOVER)
        assert rows[0]["turnover_est_basis"] == "中性代理(流通市值缺失)"


# ═══════════════════════════════════════════════════════════════
# 3. sector_etf_strength.py：ETF 行情摘要 / 表格展示
# ═══════════════════════════════════════════════════════════════


class TestSectorEtfStrengthQuoteMissing:
    def test_fetch_etf_quotes_missing_fields_become_none(self, monkeypatch):
        """ETF 行情：缺失换手/市值/PE → None + missing_fields（不再 0.0）。"""
        import sector_etf_strength as ses

        q = _quote(code="sh512690", name="白酒ETF", missing_fields=("turnover", "total_cap", "pe"))
        monkeypatch.setattr(ses, "get_quotes", lambda codes, use_cache=True: [q])

        quotes = ses._fetch_etf_quotes(["sh512690"])

        quote = quotes["sh512690"]
        assert quote["turnover"] is None
        assert quote["total_cap"] is None
        assert quote["pe"] is None
        assert set(quote["missing_fields"]) == {"turnover", "total_cap", "pe"}

    def test_fetch_one_quote_missing_fields_become_none(self, monkeypatch):
        """单票/指数行情：缺失估值字段同样输出 None（pe 不再走 getattr 的 0.0）。"""
        import sector_etf_strength as ses

        q = _quote(code="sh600519", missing_fields=("pe", "total_cap", "turnover"))
        monkeypatch.setattr(ses, "get_quotes", lambda codes, use_cache=True: [q])

        quote = ses._fetch_one_quote("sh600519")

        assert quote is not None
        assert quote["pe"] is None and quote["total_cap"] is None and quote["turnover"] is None

    def test_compute_etf_strength_and_table_use_na_for_missing_turnover(self, monkeypatch, capsys):
        """ETF 强度表：换手率缺失显示 N/A（不显示 0.00）。"""
        import sector_etf_strength as ses

        q = _quote(code="sh512690", name="白酒ETF", change_pct=2.0, missing_fields=("turnover", "total_cap", "pe"))
        monkeypatch.setattr(ses, "get_quotes", lambda codes, use_cache=True: [q])
        etf_quotes = ses._fetch_etf_quotes(["sh512690"])
        rows = ses.compute_etf_strength(
            [{"code": "sh512690", "name": "白酒ETF", "category": "消费", "bk_code": None}],
            etf_quotes,
        )

        assert rows[0]["turnover"] is None
        payload = {
            "as_of": "2026-12-01",
            "etfs": rows,
            "strong_sectors": [],
            "weak_sectors": [],
            "stock_sector_compare": None,
            "data_quality": {"etf_ok_count": 1, "etf_total_count": 1, "degraded_fields": []},
        }
        ses._print_table(payload)
        out = capsys.readouterr().out
        assert "N/A" in out
        assert "0.00" not in out


# ═══════════════════════════════════════════════════════════════
# 4. screening_service._hard_filter：total_cap 缺失去向
# ═══════════════════════════════════════════════════════════════


class TestHardFilterTotalCapMissing:
    def _fin(self) -> dict:
        return {"eps": 2.0, "roe": 15.0, "debt_ratio": 30.0, "report_date": "2026-09-30"}

    def test_missing_total_cap_not_reported_as_small_cap(self):
        """total_cap 缺失：不触发市值硬过滤、不打印"市值过小"，只给可读 warning。"""
        from business.screening_service import ScreeningService

        quote = {
            "code": "sh600519",
            "name": "贵州茅台",
            "amount": 1e8,
            "change_pct": 0.0,
            "total_cap": None,
            "missing_fields": ["total_cap"],
        }

        reasons, warnings = ScreeningService()._hard_filter(quote, self._fin(), {"min_amount": 0, "min_cap": 40})

        assert not any("市值" in r for r in reasons), f"缺失不得误报市值过小: {reasons}"
        assert not any("过小" in r for r in reasons), reasons
        assert "市值缺失，跳过市值硬过滤" in warnings, warnings

    def test_missing_total_cap_via_quote_to_dict(self):
        """生产路径（Quote.to_dict() → None + missing_fields）同样不误报市值过小。"""
        from business.screening_service import ScreeningService

        quote = _quote(amount=1e8, missing_fields=("total_cap", "pe", "turnover")).to_dict()
        assert quote["total_cap"] is None

        reasons, warnings = ScreeningService()._hard_filter(quote, self._fin(), {"min_amount": 0, "min_cap": 40})

        assert not any("市值" in r for r in reasons), reasons
        assert "市值缺失，跳过市值硬过滤" in warnings

    def test_real_small_cap_still_rejected(self):
        """真实小市值仍按原语义硬过滤（缺失处理不放松正常判定）。"""
        from business.screening_service import ScreeningService

        quote = {
            "code": "sh600519",
            "name": "小盘股",
            "amount": 1e8,
            "change_pct": 0.0,
            "total_cap": 5.0,
            "missing_fields": [],
        }

        reasons, warnings = ScreeningService()._hard_filter(quote, self._fin(), {"min_amount": 0, "min_cap": 40})

        assert any("市值" in r for r in reasons), reasons
        assert "市值缺失，跳过市值硬过滤" not in warnings

    def test_missing_cap_but_cap_filter_disabled_no_warning(self):
        """min_cap<=0（未启用市值过滤）：缺失无需告警（没有被跳过的判定）。"""
        from business.screening_service import ScreeningService

        quote = {
            "code": "sh600519",
            "name": "贵州茅台",
            "amount": 1e8,
            "change_pct": 0.0,
            "total_cap": None,
            "missing_fields": ["total_cap"],
        }

        reasons, warnings = ScreeningService()._hard_filter(quote, self._fin(), {"min_amount": 0, "min_cap": 0})

        assert not any("市值" in r for r in reasons), reasons
        assert "市值缺失，跳过市值硬过滤" not in warnings

    def test_minimal_source_zero_placeholder_is_missing(self):
        """最小源（is_minimal）的 total_cap=0 是占位：按缺失处理，不判"市值过小"。"""
        from business.screening_service import ScreeningService

        quote = {
            "code": "sh600519",
            "name": "贵州茅台",
            "amount": 1e8,
            "change_pct": 0.0,
            "total_cap": 0.0,
            "is_minimal": True,
        }

        reasons, warnings = ScreeningService()._hard_filter(quote, self._fin(), {"min_amount": 0, "min_cap": 40})

        assert not any("市值" in r for r in reasons), reasons
        assert "市值缺失，跳过市值硬过滤" in warnings
