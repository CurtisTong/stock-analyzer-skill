"""2026-12-19 选股模块审查（第二轮）修复回归测试。

覆盖本轮修复：
- Phase 1 被硬过滤拒绝的行 score 归零且不进入 Phase 2 短名单
- 文本数据完整性首行按域计数（不再跨域求和）
- 数据质量因子部分失败收紧结论强度
- 全市场财务覆盖率不把未进入排名标的判整批 degraded
- expected_codes 在主动过滤/宏观截断后重建
- 默认不过滤亏损；--exclude-loss 剔除 EPS<=0
- --board-strict/--no-board-strict 阈值生效
- 红利连续性单调、跨年分红连续年数不误清零
- chip cache-only 空结果不污染进程内记忆化
- 因子异常监控跨线程可见
- 事件延迟叠加按 regime overlay 权重；两阶段/单阶段 event 保留原始分
- 行业中性化按因子有效样本数回退
- --full 渲染 PE=None 不崩溃并输出免责声明
- --analyze 跳过 rejected 行
- JSON 模式 SystemExit 转合法错误 JSON；空股票池不误报宏观 RED
- 全市场预筛缺失市值不误删
- 动量/流动性子项 clamp 上限
- refresh_pool --refresh-factors 预热入口
- npm 打包白名单包含券商内置池
"""

from __future__ import annotations

import argparse
import io
import json
from contextlib import redirect_stdout
from datetime import date, datetime
from types import SimpleNamespace

import pytest


def _quote(code="sh600519", name="测试", **extra):
    base = {
        "code": code,
        "name": name,
        "price": 10.0,
        "amount": 1e8,
        "total_cap": 200.0,
        "change_pct": 0.0,
        "pe": 15.0,
        "pb": 2.0,
        "turnover": 1.0,
    }
    base.update(extra)
    return base


class TestPhase1Rejected:
    def test_phase1_hard_filtered_score_zero(self):
        from business.screening_pipeline import analyze_code_phase1

        quote = _quote("sh600001", "*ST测试")
        fin = {
            "eps": 2.0,
            "roe": 20.0,
            "net_profit_yoy": 30.0,
            "revenue_yoy": 25.0,
            "gross_margin": 50.0,
            "debt_ratio": 30.0,
        }
        args = SimpleNamespace(
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            board_strict=True,
            strategy="balanced",
            no_chip=False,
        )
        row = analyze_code_phase1(quote, args, finance_cache={"sh600001": [fin]})
        assert "ST风险" in row["rejected"]
        assert row["score"] == 0.0

    def test_two_stage_top_quotes_skips_rejected(self, monkeypatch):
        import business.screening_pipeline as sp

        quotes = [_quote(f"sh6000{i:02d}") for i in range(12)]
        rejected = {q["code"] for q in quotes[:10]}
        monkeypatch.setattr(sp, "load_universe", lambda args: [q["code"] for q in quotes])
        monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: list(quotes))
        monkeypatch.setattr(sp, "pre_screen_quotes", lambda q, args: q)
        monkeypatch.setattr(sp, "prefetch_finance_all", lambda codes: {c: [{"eps": 1.0}] for c in codes})
        monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kw: ({}, [], []))

        def fake_phase1(q, args, finance_cache, regime=None):
            return {
                "code": q["code"],
                "score": 90.0 if q["code"] in rejected else 60.0,
                "rejected": ["硬过滤"] if q["code"] in rejected else [],
                "price": q["price"],
            }

        seen = []

        def fake_phase2(q, strategy, args, finance_cache, regime=None, kline_cache=None):
            seen.append(q["code"])
            return {"code": q["code"], "score": 70.0, "rejected": [], "price": q["price"]}

        monkeypatch.setattr(sp, "analyze_code_phase1", fake_phase1)
        monkeypatch.setattr(sp, "analyze_code", fake_phase2)
        monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows)
        args = SimpleNamespace(
            full_market=True,
            two_stage=False,
            no_regime=True,
            no_macro=True,
            strategy="balanced",
            top=1,
            no_normalize=True,
            no_constraints=True,
            snapshot=False,
            exclude_sector_momentum=False,
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            no_chip=True,
        )
        result = sp.run_screening(args)
        assert seen == [q["code"] for q in quotes[10:]]
        assert result["rows"]
        assert not any(r.get("rejected") for r in result["rows"])


class TestDataQualityHeader:
    def test_multi_domain_row_counts_not_summed(self):
        from common import data_quality as dq

        rows = [{"code": f"sh6005{i:02d}", "price": 10.0} for i in range(10)]
        codes = [r["code"] for r in rows]
        payload = dq.envelope_rows(
            rows,
            codes=codes,
            domain_coverage={"kline": (0, 10), "finance": (0, 10)},
        )
        header = dq.render_header(payload["data_quality"])
        assert "ok 10/10 只报价" in header
        assert "30/30" not in header

    def test_degraded_detail_uses_per_domain_unit_and_quote_head_count(self):
        from common import data_quality as dq

        rows = [{"code": f"sh6005{i:02d}", "price": 10.0} for i in range(2)]
        payload = dq.envelope_rows(
            rows,
            codes=[r["code"] for r in rows],
            domain_coverage={"kline": (1, 2), "finance": (0, 2)},
        )
        header = dq.render_header(payload["data_quality"])
        assert "degraded 2/2 只报价" in header
        assert "kline（缺 1 根）" in header
        assert "缺 1 只报价" not in header

    def test_partial_factor_failure_degrades_status(self):
        from common import data_quality as dq

        rows = [{"code": "sh600519", "price": 10.0}]
        payload = dq.envelope_rows(
            rows,
            codes=["sh600519"],
            factor_failures={"event": {"attempts": 10, "failed": 2}},
        )
        quality = payload["data_quality"]
        assert quality["status"] == "degraded"
        assert quality["conclusions_allowed"] is False
        assert quality["degraded_factors"] == ["event"]
        assert "factor.event" in quality["degraded_fields"]


class TestPipelineCoverage:
    def test_full_market_finance_coverage_excludes_unranked(self, monkeypatch):
        import business.screening_pipeline as sp

        quotes = [_quote("sh600000"), _quote("sh600001"), _quote("sh600002")]
        monkeypatch.setattr(sp, "load_universe", lambda args: [q["code"] for q in quotes])
        monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: list(quotes))
        monkeypatch.setattr(sp, "pre_screen_quotes", lambda q, args: q)
        monkeypatch.setattr(
            sp,
            "prefetch_finance_all",
            lambda codes: {"sh600000": [{"eps": 1.0}], "sh600001": [{"eps": 1.0}]},
        )
        monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kw: ({}, [], []))

        def fake_phase1(q, args, finance_cache, regime=None):
            return {"code": q["code"], "score": 10.0, "rejected": [], "price": q["price"]}

        def fake_phase2(q, strategy, args, finance_cache, regime=None, kline_cache=None):
            return {"code": q["code"], "score": 70.0, "rejected": [], "price": q["price"]}

        monkeypatch.setattr(sp, "analyze_code_phase1", fake_phase1)
        monkeypatch.setattr(sp, "analyze_code", fake_phase2)
        monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows)
        args = SimpleNamespace(
            full_market=True,
            two_stage=False,
            no_regime=True,
            no_macro=True,
            strategy="balanced",
            top=5,
            no_normalize=True,
            no_constraints=True,
            snapshot=False,
            exclude_sector_momentum=False,
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            no_chip=True,
        )
        result = sp.run_screening(args)
        assert result["universe_coverage"]["finance_missing"] == 1
        assert result["domain_coverage"]["finance"] == (0, 2)
        from common import data_quality as dq

        payload = dq.envelope_rows(
            result["rows"],
            codes=result["expected_codes"],
            domain_coverage=result["domain_coverage"],
        )
        assert payload["data_quality"]["status"] == "ok"
        assert payload["data_quality"]["conclusions_allowed"] is True

    def test_expected_codes_rebuilt_after_filters(self, monkeypatch):
        import business.screening_pipeline as sp

        requested = ["sh600000", "sh600001", "sh600002", "sh600003", "sh600004"]
        quotes = [_quote(c) for c in requested[:4]]
        monkeypatch.setattr(sp, "load_universe", lambda args: requested)
        monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: list(quotes))
        monkeypatch.setattr(sp, "prefetch_finance_all", lambda codes: {})
        monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kw: ({}, [], []))
        monkeypatch.setattr(
            sp,
            "analyze_code",
            lambda q, strategy, args, finance_cache, regime=None, kline_cache=None: {
                "code": q["code"],
                "score": 60.0,
                "rejected": [],
                "price": q["price"],
            },
        )
        monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows[:2])
        args = SimpleNamespace(
            full_market=False,
            two_stage=False,
            no_regime=True,
            no_macro=True,
            strategy="balanced",
            top=5,
            no_normalize=True,
            no_constraints=True,
            snapshot=False,
            exclude_sector_momentum=True,
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            no_chip=True,
        )
        result = sp.run_screening(args)
        # 主动剔除的 sh600002/03 不算缺报价；真正未返回报价的 sh600004 仍保留在 expected/missing
        assert result["expected_codes"] == ["sh600000", "sh600001", "sh600004"]


class TestFilters:
    def test_default_loss_not_filtered_and_flags(self):
        from business.screening_service import ScreeningService

        svc = ScreeningService()
        quote = _quote("sh600000")
        fin = {"eps": -1.0, "roe": -5.0}
        reasons, _ = svc._hard_filter(quote, fin, {"min_amount": 0, "min_cap": 0})
        assert reasons == []
        reasons, _ = svc._hard_filter(quote, fin, {"min_amount": 0, "min_cap": 0, "exclude_loss": True})
        assert reasons == ["EPS<=0"]
        reasons, _ = svc._hard_filter(quote, fin, {"min_amount": 0, "min_cap": 0, "filter_loss": True})
        assert reasons == ["EPS<0(亏损)"]

    def test_board_relax_changes_growth_board_thresholds(self):
        from business.screening_service import ScreeningService

        svc = ScreeningService()
        quote = _quote("sz300001", amount=2500 * 10000, total_cap=17.0)
        fin = {"eps": 1.0, "roe": 10.0}
        strict, _ = svc._hard_filter(quote, fin, {"min_amount": 5000, "min_cap": 40, "board_relax": False})
        relaxed, _ = svc._hard_filter(quote, fin, {"min_amount": 5000, "min_cap": 40, "board_relax": True})
        assert any("成交额" in r for r in strict)
        assert any("市值" in r for r in strict)
        assert relaxed == []

    def test_pre_screen_missing_cap_not_dropped(self, monkeypatch):
        import data.market_snapshot as ms
        from business.universe_loader import pre_screen_quotes

        monkeypatch.setattr(
            ms,
            "get_market_snapshot",
            lambda days=20: {"avg_amount_yuan": 0.0, "median_cap": 0.0},
        )
        quote = _quote("sh600519", total_cap=None, missing_fields=["total_cap"])
        out = pre_screen_quotes([quote], SimpleNamespace(board_limit=0))
        assert [q["code"] for q in out] == ["sh600519"]


class TestDividendAndChip:
    def test_continuity_monotonic(self):
        from strategies.factors.dividend import _score_continuity

        values = [_score_continuity(y) for y in range(0, 11)]
        assert all(b > a for a, b in zip(values, values[1:]))
        assert all(_score_continuity(y) == 24.0 for y in range(10, 13))

    def test_dividend_parser_early_year_keeps_consecutive_years(self):
        from data.dividend import _parse_dividend_records

        records = [
            {
                "PRETAX_BONUS_RMB": 20.0,
                "EX_DIVIDEND_DATE": "2025-06-15",
                "REPORT_DATE": "2024-12-31",
                "ASSIGN_PROGRESS": "实施分配",
            }
        ]
        snap = _parse_dividend_records(records, as_of=date(2026, 3, 1))
        assert snap["consecutive_dividend_years"] == 1
        assert snap["dps"] == pytest.approx(2.0)

    def test_dividend_parser_skips_future_and_plan_only(self):
        from data.dividend import _parse_dividend_records

        records = [
            {
                "PRETAX_BONUS_RMB": 10.0,
                "EX_DIVIDEND_DATE": "2027-06-15",
                "REPORT_DATE": "2026-12-31",
                "ASSIGN_PROGRESS": "实施分配",
            },
            {
                "PRETAX_BONUS_RMB": 5.0,
                "REPORT_DATE": "2025-12-31",
                "ASSIGN_PROGRESS": "董事会预案",
            },
            {"PRETAX_BONUS_RMB": 3.0, "REPORT_DATE": "2024-12-31"},
        ]
        snap = _parse_dividend_records(records, as_of=date(2026, 12, 19))
        assert snap["consecutive_dividend_years"] is None
        assert snap["dps"] == 0.0

    def test_quality_balance_sheet_fields_mapped(self):
        from data import _dict_to_finance

        rec = _dict_to_finance(
            {
                "ACCOUNTS_RECE": 1e8,
                "CASH_AND_EQUIVALENTS": 2e8,
                "SHORT_BORROW": 5e7,
                "RELATED_REVENUE": 3e7,
            }
        )
        assert rec.accounts_receivable == pytest.approx(1.0)
        assert rec.cash_and_equivalents == pytest.approx(2.0)
        assert rec.short_term_borrowing == pytest.approx(0.5)
        assert rec.related_party_revenue == pytest.approx(0.3)

    def test_chip_cache_only_empty_not_memoized(self, monkeypatch, tmp_path):
        import common.cache as cache_mod
        import data.chip as data_chip
        from strategies.factors import chip as chip_factor

        monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
        chip_factor._HOLDERS_MEMO.clear()
        called = []
        monkeypatch.setattr(data_chip, "get_holders", lambda *a, **k: called.append(1) or [])
        try:
            with chip_factor.chip_cache_only():
                assert chip_factor.chip_score_static("sh600519") == 50.0
            assert called == []
            # 退出只读上下文后应重新尝试取数，不被之前的空结果记忆化阻挡
            assert chip_factor.chip_score_static("sh600519") == 50.0
            assert called == [1]
        finally:
            chip_factor._HOLDERS_MEMO.clear()


class TestFactorMonitoringAndScoring:
    def test_worker_thread_event_failure_visible_to_main(self, monkeypatch):
        from business.screening_service import enrich_deferred_event_scores
        from strategies.factors.registry import get_factor_failures, reset_factor_monitor

        reset_factor_monitor()
        rows = [{"code": "sh600000", "score": 90.0, "quality": 80.0, "rejected": []}]

        def scorer(code):
            raise RuntimeError("event down")

        enrich_deferred_event_scores(rows, "balanced", shortlist_size=3, event_scorer=scorer)
        failures = get_factor_failures()
        assert failures["event"]["failed"] == 1
        assert failures["event"]["attempts"] >= 1
        reset_factor_monitor()

    def test_deferred_event_uses_regime_overlay_weight(self):
        from business.screening_service import enrich_deferred_event_scores, get_strategy
        from strategies.regime import compute_overlay_weights
        from strategies.regime.classifier import RegimeState

        rows = [{"code": "sh600000", "score": 100.0, "quality": 80.0, "rejected": []}]
        regime = RegimeState.BEAR
        weight = compute_overlay_weights(get_strategy("balanced"), regime)["event"]
        enrich_deferred_event_scores(rows, "balanced", 3, event_scorer=lambda code: 80.0, regime=regime)
        assert rows[0]["score"] == pytest.approx(100.0 + 30.0 * weight, abs=0.1)

    def test_apply_normalization_keeps_raw_event_and_recomputes_score(self):
        from business.screening_service import apply_factor_normalization

        rows = [
            {
                "code": f"sh60000{i}",
                "score": 0.0,
                "quality": float(10 * i),
                "valuation": float(20 * i),
                "event": float(10 + 40 * i),
                "rejected": [],
            }
            for i in range(3)
        ]
        raw_events = [r["event"] for r in rows]
        apply_factor_normalization(rows, "balanced")
        assert [r["event"] for r in rows] == raw_events
        assert all(r["score"] > 0 for r in rows)

    def test_industry_neutral_uses_valid_sample_count_per_factor(self):
        from business.screening_service import normalize_factors_batch

        parts = [{"quality": v} for v in (10.0, 20.0, None, None, None)] + [{"quality": float(i)} for i in range(5)]
        industries = ["电子"] * 5 + ["银行"] * 5
        global_out = normalize_factors_batch(parts)
        local_out = normalize_factors_batch(parts, industries=industries)
        # 电子行业只有 2 个有效样本 <5 → 该因子回退全样本结果
        for i in (0, 1):
            assert local_out[i]["quality"] == pytest.approx(global_out[i]["quality"])

    def test_momentum_liquidity_subscore_upper_bounds(self):
        from strategies.factors.liquidity import liquidity_score
        from strategies.factors.momentum import momentum_score

        base_features = {
            "trend": 1,
            "ret20": 20.0,
            "volume_ratio": 2.0,
            "macd_signal": 1,
            "rsi": 60,
            "vol_price_signal": 1,
        }
        base_quote = {"turnover": 6.0, "pe": 0, "industry": "默认"}
        capped = momentum_score(base_features, base_quote)
        extreme = momentum_score(
            {**base_features, "ret20": 500.0, "volume_ratio": 100.0},
            {"turnover": 100.0, "pe": 0, "industry": "默认"},
        )
        assert extreme == pytest.approx(capped)
        assert extreme <= 30 + 22 + 12 + 6 + 10 + 5 + 8

        maxed = liquidity_score({"code": "sh600519", "amount": 1e12, "total_cap": 1e4, "turnover": 2})
        at_threshold = liquidity_score({"code": "sh600519", "amount": 5e8, "total_cap": 150, "turnover": 2})
        assert maxed == pytest.approx(at_threshold)
        assert maxed <= 42 + 28 + 24


class TestCliAndRendering:
    def test_render_full_handles_none_pe_and_prints_disclaimer(self):
        import screener

        row = {
            "code": "sh600519",
            "name": "贵州茅台",
            "board": "主板",
            "industry": "食品饮料",
            "score": 80.0,
            "quality": 80.0,
            "valuation": 70.0,
            "momentum": 60.0,
            "liquidity": 50.0,
            "chip": 50.0,
            "pe": None,
            "roe": 15.0,
            "rsi": 50,
            "ret20": 1.0,
            "trend": "上升",
            "macd_signal": 1,
            "vol_price": "放量",
            "rejected": [],
        }
        buf = io.StringIO()
        with redirect_stdout(buf):
            screener.render([row], "balanced", 10)
        out = buf.getvalue()
        assert "None" not in out
        assert out.rstrip().endswith(screener.SCREENER_DISCLAIMER)

    def test_deep_analysis_skips_rejected_rows(self, monkeypatch):
        import subprocess

        import screener

        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(stdout="", stderr="", returncode=0)

        monkeypatch.setattr(subprocess, "run", fake_run)
        rows = [
            {"code": "sh600000", "name": "剔除1", "score": 99.0, "rejected": ["板块超限"]},
            {"code": "sh600001", "name": "剔除2", "score": 0.0, "rejected": ["ST风险"]},
            {"code": "sh600519", "name": "正常", "score": 80.0, "rejected": []},
        ]
        args = SimpleNamespace(analyze_top=2, json_output=False)
        buf = io.StringIO()
        with redirect_stdout(buf):
            stats, count = screener._run_deep_analysis(rows, args)
        assert stats is None
        assert count == 1
        assert len(calls) == 1 and calls[0][-1] == "sh600519"

    def test_json_mode_systemexit_becomes_error_json(self, monkeypatch, capsys):
        import screener

        def boom(*args, **kwargs):
            raise SystemExit("未在内置标的库找到板块: 不存在板块")

        monkeypatch.setattr(screener, "run_screening", boom)
        parser = screener._build_parser()
        args = parser.parse_args(["-j", "--codes", "sh600519"])
        with pytest.raises(SystemExit) as exc_info:
            screener._run_main(args, parser)
        assert exc_info.value.code == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["error_code"] == "invalid_input"
        assert "不存在板块" in payload["error"]

    def test_empty_universe_halted_json_uses_no_data(self, monkeypatch, capsys):
        import screener

        monkeypatch.setattr(
            screener,
            "run_screening",
            lambda *a, **k: {
                "halted": True,
                "halted_reason": "empty_universe",
                "rows": [],
                "data_warnings": [],
            },
        )
        parser = screener._build_parser()
        args = parser.parse_args(["-j", "--codes", "sh600519"])
        with pytest.raises(SystemExit) as exc_info:
            screener._run_main(args, parser)
        assert exc_info.value.code == 1
        payload = json.loads(capsys.readouterr().out)
        assert payload["error_code"] == "no_data"


class TestScreenServiceKline:
    def test_screen_excludes_not_ready_codes(self, monkeypatch):
        import business.screening_service as ss
        from data.types import Quote

        monkeypatch.setattr(ss.ScreeningService, "_prefetch_finance", lambda self, codes: {})
        monkeypatch.setattr(
            ss,
            "prefetch_kline_after_close",
            lambda codes, **kw: (
                {"sh600519": [object()]},
                ["K线未刷新: sz000001 被剔除"],
                ["sz000001"],
            ),
        )
        monkeypatch.setattr(
            ss.ScreeningService,
            "_analyze_stock",
            lambda self, ctx: {
                "code": ctx.code,
                "name": "测试",
                "price": 10.0,
                "score": 70.0,
                "rejected": [],
            },
        )
        quotes = [
            Quote(code="600519", name="贵州茅台", price=10.0, amount=1e8, total_cap=200.0, pe=15.0, pb=2.0),
            Quote(code="000001", name="平安银行", price=10.0, amount=1e8, total_cap=200.0, pe=15.0, pb=2.0),
        ]
        monkeypatch.setattr(ss, "get_quotes", lambda codes: list(quotes))
        out = ss.ScreeningService().screen(["sh600519", "sz000001"], envelope=True)
        assert [r["code"] for r in out["rows"]] == ["sh600519"]
        dq = out["data_quality"]
        assert dq["row_counts"]["kline"]["missing_rows"] == 1
        assert "sz000001" not in dq.get("requested_codes", [])


class TestRefreshWarmup:
    def test_refresh_factors_warmup_path(self, monkeypatch, capsys):
        import refresh_pool

        captured = []

        def fake_warm(codes):
            captured.extend(codes)
            return {"codes": len(codes), "dividend": len(codes), "chip": len(codes)}

        monkeypatch.setattr(
            refresh_pool, "init_from_default", lambda top_n=20, dry_run=False: {"消费": ["sh600519", "sz000858"]}
        )
        monkeypatch.setattr(refresh_pool, "_warm_factor_caches", fake_warm)
        monkeypatch.setattr("sys.argv", ["refresh_pool.py", "--default", "--refresh-factors", "-j"])
        refresh_pool.main()
        payload = json.loads(capsys.readouterr().out)
        assert payload["status"] == "ok"
        assert payload["factors"]["dividend"] == 2
        assert set(captured) == {"sh600519", "sz000858"}

    def test_npm_files_include_broker_pool(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[2]
        pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
        assert "scripts/data/broker_stocks.json" in pkg["files"]
