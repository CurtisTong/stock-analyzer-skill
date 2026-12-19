"""2026-12-19 选股模块审查问题修复回归测试。

覆盖：
- P0-1 Phase1 chip 只读缓存不发网络
- P0-2 K线批量取数失败显式返回告警与剔除代码
- P0-3 红利因子缺失不再用 PE 代理；支持真实股息率/DPS/连续分红年数
- P1-6 未知行业（综合/默认）不受板块集中度上限误伤
- P1-7 质量因子高分端不再封顶 100
- P2-8 亏损过滤不再输出重复拒绝理由
- P1-5/P2-9 数据质量信封含 kline/finance 覆盖率与因子级失败降级
"""

from __future__ import annotations

import argparse
from datetime import datetime
from types import SimpleNamespace

import pytest


class TestChipPhase1Offline:
    def test_chip_cache_only_does_not_call_network(self, monkeypatch, tmp_path):
        import common.cache as cache_mod
        import data.chip as data_chip
        from strategies.factors import chip as chip_factor

        monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
        called = []
        monkeypatch.setattr(data_chip, "get_holders", lambda *a, **k: called.append(1) or [])
        chip_factor._HOLDERS_MEMO.clear()
        try:
            with chip_factor.chip_cache_only():
                score = chip_factor.chip_score_static("sh600519")
        finally:
            chip_factor._HOLDERS_MEMO.clear()
        assert score == 50.0
        assert called == []

    def test_compute_phase1_parts_uses_offline_chip(self, monkeypatch, tmp_path):
        import common.cache as cache_mod
        import business.screening_service as ss
        import data.chip as data_chip

        monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
        called = []
        monkeypatch.setattr(data_chip, "get_holders", lambda *a, **k: called.append(1) or [])
        monkeypatch.setattr(ss, "compute_phase_factors", lambda *a, **k: {"quality": 80.0})
        monkeypatch.setattr(
            "strategies.factors.chip._HOLDERS_MEMO",
            {},
        )
        parts = ss.compute_phase1_parts(
            {"eps": 1.0},
            {"code": "sh600519"},
            "默认",
            weights={"quality": 0.9, "chip": 0.1},
        )
        assert parts["chip"] == 50.0
        assert called == []


class TestKlineFailureExplicit:
    def test_intraday_failure_returns_warning_and_excluded_codes(self, monkeypatch):
        from dev import clock
        import business.screening_service as ss
        import data as data_mod

        clock.freeze(datetime(2026, 12, 18, 10, 0))
        bars = [SimpleNamespace(day="2026-12-17", close=10.0, open=10.0, high=10.1, low=9.9, volume=1000)]

        def fake_get_kline(code, scale=240, datalen=240, **kwargs):
            if code == "sz000001":
                raise RuntimeError("source timeout")
            return bars

        monkeypatch.setattr(data_mod, "get_kline", fake_get_kline)
        try:
            cache, warnings, excluded = ss.prefetch_kline_after_close(["sh600519", "sz000001"], timeout=5)
        finally:
            clock.unfreeze()
        assert set(cache) == {"sh600519"}
        assert excluded == ["sz000001"]
        assert warnings and "K线取数失败: 1/2" in warnings[0]


class TestRealDividendFactor:
    def test_missing_dividend_data_returns_none_not_pe_proxy(self):
        from strategies.factors.dividend import dividend_score

        # 只有 PE、没有任何真实分红字段 → 不得再返回 48 分 PE 代理
        score = dividend_score({"price": 10.0, "pe": 5.0}, {"eps": 2.0, "roe": 20.0}, "默认")
        assert score is None

    def test_real_yield_dps_and_continuity_scored(self):
        from strategies.factors.dividend import dividend_score

        score = dividend_score(
            {"price": 10.0, "pe": 10.0},
            {
                "eps": 1.0,
                "dps": 0.3,
                "consecutive_dividend_years": 5,
                "dividend_yield": 3.0,
            },
            "默认",
        )
        assert score is not None and score > 80

    def test_none_consecutive_is_missing_not_zero(self):
        from strategies.factors.dividend import _count_dividend_years, dividend_score

        assert _count_dividend_years({"consecutive_dividend_years": None}) is None
        score = dividend_score(
            {"price": 10.0, "pe": 10.0},
            {"eps": 1.0, "dps": 0.2, "consecutive_dividend_years": None},
            "默认",
        )
        # 缺失连续性/分红率按中性计，不按 -12 惩罚
        assert score is not None and score >= 50

    def test_finance_record_maps_dividend_fields(self):
        from data import _dict_to_finance

        r = _dict_to_finance(
            {
                "eps": 1.0,
                "dividend_yield": "2.5",
                "dps": "0.5",
                "CONSECUTIVE_DIVIDEND_YEARS": "5",
            }
        )
        assert r.dividend_yield == pytest.approx(2.5)
        assert r.dps == pytest.approx(0.5)
        assert r.consecutive_dividend_years == 5
        missing = _dict_to_finance({"eps": 1.0})
        assert missing.consecutive_dividend_years is None
        assert missing.dividend_yield is None

    def test_dividend_parser_ttm_and_years(self):
        from data.dividend import _parse_dividend_records

        records = [
            {
                "PRETAX_BONUS_RMB": 20.0,
                "EX_DIVIDEND_DATE": "2026-06-01",
                "REPORT_DATE": "2025-12-31",
                "ASSIGN_PROGRESS": "实施分配",
            },
            {
                "PRETAX_BONUS_RMB": 10.0,
                "EX_DIVIDEND_DATE": "2025-06-01",
                "REPORT_DATE": "2024-12-31",
                "ASSIGN_PROGRESS": "实施分配",
            },
        ]
        snap = _parse_dividend_records(records, as_of=datetime(2026, 12, 19).date())
        assert snap["dps"] == pytest.approx(2.0)
        assert snap["consecutive_dividend_years"] == 2
        assert snap["latest_ex_date"] == "2026-06-01"


class TestQualityNoSaturation:
    def test_extreme_quality_scores_stay_below_100_and_distinct(self):
        from strategies.factors.quality import quality_score

        high = {
            "report_date": "2025-12-31",
            "roe": 25.0,
            "net_profit_yoy": 80.0,
            "revenue_yoy": 60.0,
            "gross_margin": 70.0,
            "debt_ratio": 15.0,
            "eps": 5.0,
            "ocf_per_share": 6.0,
            "consecutive_dividend_years": 10,
            "audit_opinion": "标准无保留意见",
        }
        higher = {
            **high,
            "roe": 60.0,
            "net_profit_yoy": 400.0,
            "revenue_yoy": 300.0,
            "gross_margin": 95.0,
            "debt_ratio": 2.0,
            "ocf_per_share": 12.0,
        }
        s_high = quality_score(high)
        s_higher = quality_score(higher)
        assert 0 < s_high < 100
        assert s_high < s_higher <= 100


class TestUnknownIndustryNotCapped:
    def test_comprehensive_industry_not_subject_to_sector_cap(self):
        from business.universe_loader import apply_portfolio_constraints

        rows = []
        for i in range(15):
            rows.append({"code": f"sh{600000 + i}", "industry": "默认", "industry_standard": "综合", "score": 90 - i})
        for i in range(3):
            rows.append({"code": f"sh{601000 + i}", "industry": "银行", "industry_standard": "银行", "score": 70 - i})
            rows.append({"code": f"sh{602000 + i}", "industry": "科技", "industry_standard": "电子", "score": 65 - i})
        result = apply_portfolio_constraints(rows, sector_cap=0.30, mark_dropped_rejected=True)
        accepted = [r for r in result if not r.get("rejected")]
        comprehensive = [r for r in accepted if r["industry_standard"] == "综合"]
        assert len(comprehensive) == 15
        assert len(accepted) == 21


class TestLossFilterNoDuplicate:
    def test_exclude_loss_single_reason(self):
        from business.screening_service import ScreeningService

        quote = {
            "code": "sh600000",
            "name": "亏损股",
            "total_cap": 100,
            "amount": 1e8,
            "change_pct": 0,
        }
        reasons, _ = ScreeningService()._hard_filter(
            quote,
            {"eps": -1.0, "roe": -5.0},
            {"min_amount": 0, "min_cap": 0, "exclude_loss": True},
        )
        assert reasons.count("EPS<=0") == 1
        assert "EPS<0(亏损)" not in reasons


class TestDataQualityCoverage:
    def test_domain_coverage_and_factor_failure_degrade(self):
        from common import data_quality as dq

        rows = [{"code": "sh600519", "price": 1500.0}]
        payload = dq.envelope_rows(
            rows,
            codes=["sh600519", "sz000001"],
            domain_coverage={"kline": (1, 2), "finance": (0, 2)},
            factor_failures={"event": {"attempts": 5, "failed": 5}},
        )
        q = payload["data_quality"]
        assert q["required"] == ["quote", "kline", "finance"]
        assert q["row_counts"]["kline"] == {"missing_rows": 1, "total_rows": 2}
        assert q["row_counts"]["finance"] == {"missing_rows": 0, "total_rows": 2}
        assert q["status"] == "degraded"
        assert q["conclusions_allowed"] is False
        assert "factor.event" in q["degraded_fields"]
        assert q["degraded_factors"] == ["event"]

    def test_factor_failure_monitor(self, monkeypatch):
        from strategies.factors import registry

        registry.reset_factor_monitor()

        def boom(**kwargs):
            raise RuntimeError("api down")

        registry.register_factor("test_boom_factor", compute_fn=boom, phase=1, args_style="code")
        try:
            registry.compute_all_factors({}, {}, {}, "默认", "sh600519", weights={"test_boom_factor": 1.0})
            failures = registry.get_factor_failures()
        finally:
            with registry._FACTORS_LOCK:
                registry._FACTORS.pop("test_boom_factor", None)
        assert failures["test_boom_factor"]["attempts"] == 1
        assert failures["test_boom_factor"]["failed"] == 1
        assert "api down" in failures["test_boom_factor"]["sample_error"]
