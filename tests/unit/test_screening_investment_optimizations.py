"""选股模块审查优化回归测试（开源量化实践 + 投资理念）。

覆盖三项优化：
1. 可选行业中性化（Barra/Qlib 风格）：行业内截面分位排名，小行业回退全样本，
   缺失值仍保持中性 50；CLI 新增 ``--industry-neutral``。
2. Phase 1 轻量粗筛不再触发事件因子的外部网络请求（事件分延后到 Phase 2），
   避免全市场/板块池粗筛变成 N×6 次 HTTP；缺失按中性 50 参与加权。
3. ``--no-chip`` 在 Phase 1 同样生效（此前只在 Phase 2/单阶段生效，两阶段粗筛
   仍会计算筹码分）；``ScreeningService.screen()`` 默认对齐 CLI 的归一化重算。
"""

from __future__ import annotations

import argparse

import pytest

from business.screening_service import normalize_factors_batch


class TestDeferredEventScores:
    def test_only_shortlist_scored_and_score_adjusted(self):
        import business.screening_service as ss

        rows = [
            {
                "code": f"sh60000{i}",
                "score": 100.0 - i,
                "quality": 80.0,
                "rejected": [],
            }
            for i in range(12)
        ]
        calls = []

        def scorer(code):
            calls.append(code)
            if code == "sh600000":
                return 80.0
            if code == "sh600001":
                return None  # 取数失败 → 保持中性，不阻断
            if code == "sh600002":
                return 20.0
            raise AssertionError("非短名单不应请求事件")

        ss.enrich_deferred_event_scores(rows, "balanced", shortlist_size=3, event_scorer=scorer)

        assert set(calls) == {"sh600000", "sh600001", "sh600002"}
        assert len(calls) == 3
        event_w = ss.get_strategy("balanced")["event"]
        assert rows[0]["event"] == 80.0
        assert rows[0]["score"] == pytest.approx(100.0 + (80.0 - 50.0) * event_w, abs=0.1)
        # None/失败保持原分，不写 event 假值
        assert rows[1]["score"] == 99.0
        assert "event" not in rows[1]
        assert rows[2]["event"] == 20.0
        assert rows[2]["score"] == pytest.approx(98.0 + (20.0 - 50.0) * event_w, abs=0.1)
        # 非短名单保持原样
        assert rows[3]["score"] == 97.0
        assert "event" not in rows[3]

    def test_no_event_weight_skips_scoring(self):
        import business.screening_service as ss

        rows = [{"code": "sh600000", "score": 90.0, "quality": 80.0, "rejected": []}]
        called = []
        ss.enrich_deferred_event_scores(rows, "balanced", 3, event_scorer=lambda code: called.append(code))
        # balanced event 权重 >0 会调用；用自定义策略权重为 0 时不应调用
        rows2 = [{"code": "sh600000", "score": 90.0, "quality": 80.0, "rejected": []}]
        import strategies

        original = strategies.STRATEGIES.get("balanced")
        try:
            monkeypatch_weights = {**original, "event": 0.0}
            strategies.STRATEGIES["balanced"] = monkeypatch_weights
            called.clear()
            ss.enrich_deferred_event_scores(rows2, "balanced", 3, event_scorer=lambda code: called.append(code))
            assert called == []
        finally:
            strategies.STRATEGIES["balanced"] = original

    def test_single_stage_pipeline_defers_event_to_shortlist(self, monkeypatch):
        import business.screening_pipeline as sp
        from types import SimpleNamespace

        seen_flags = []
        captured = {}
        quotes = [
            {"code": "sh600000", "amount": 1e8},
            {"code": "sh600001", "amount": 1e8},
        ]
        monkeypatch.setattr(sp, "load_universe", lambda args: [q["code"] for q in quotes])
        monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: list(quotes))
        monkeypatch.setattr(sp, "prefetch_finance_all", lambda codes: {})
        monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kw: ({}, [], []))

        def fake_analyze(q, strategy, args, finance_cache, regime=None, kline_cache=None):
            seen_flags.append(getattr(args, "include_event", True))
            return {"code": q["code"], "score": 90.0, "quality": 70.0, "rejected": []}

        def fake_enrich(rows, strategy, shortlist_size, **kwargs):
            captured["shortlist_size"] = shortlist_size
            return rows

        monkeypatch.setattr(sp, "analyze_code", fake_analyze)
        monkeypatch.setattr(sp, "enrich_deferred_event_scores", fake_enrich)
        monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows)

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
            exclude_sector_momentum=False,
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            no_chip=False,
        )
        result = sp.run_screening(args)

        assert result["rows"], "单阶段管线应返回结果"
        assert seen_flags == [False, False], "单阶段批量打分必须关闭逐票事件因子"
        assert captured["shortlist_size"] == 15
        # 传给 analyze_code 的是副本，原 args 不应被污染
        assert not hasattr(args, "include_event")

    def test_analyze_code_skips_event_when_include_event_false(self, monkeypatch):
        from business.screening_pipeline import analyze_code
        import business.screening_service as ss
        from common import normalize_quote_code

        def _fail(*args, **kwargs):
            raise AssertionError("include_event=False 不应请求事件数据")

        monkeypatch.setattr("data.event.get_events", _fail)
        monkeypatch.setattr(ss, "chip_score_static", lambda code: 50.0)
        monkeypatch.setattr(
            ss.ScreeningService,
            "_compute_features",
            staticmethod(
                lambda code, bars=None: {
                    "trend": 0,
                    "ret20": 0.0,
                    "ma10": 0,
                    "ma20": 0,
                    "volume_ratio": 1.0,
                    "rsi": 50,
                    "rsi_signal": 0,
                    "macd_signal": 0,
                    "vol_price_signal": 0,
                    "closes": [],
                }
            ),
        )
        quote = {
            "code": "sh600519",
            "name": "贵州茅台",
            "price": 1500.0,
            "amount": 1e9,
            "total_cap": 2000.0,
            "change_pct": 0.0,
            "pe": 25.0,
            "pb": 8.0,
            "turnover": 1.0,
        }
        fin = {
            "eps": 2.0,
            "roe": 20.0,
            "net_profit_yoy": 15.0,
            "revenue_yoy": 12.0,
            "gross_margin": 50.0,
            "debt_ratio": 35.0,
            "ocf_per_share": 2.5,
            "report_date": "2025-12-31",
            "period_type": "annual",
        }
        args = argparse.Namespace(
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            board_strict=False,
            no_chip=False,
            strategy="balanced",
            include_event=False,
        )
        cache = {normalize_quote_code("sh600519"): [fin]}
        row = analyze_code(quote, "balanced", args, finance_cache=cache, kline_cache={"sh600519": []})
        assert row["rejected"] == []
        assert row["score"] > 0
        assert "event" not in row


# ═══════════════════════════════════════════════════════════════
# 1. 行业中性化
# ═══════════════════════════════════════════════════════════════


class TestIndustryNeutralNormalization:
    def _rows(self):
        # 两个行业各 20 只；A 行业质量分 0-19，B 行业 100-119。
        rows = []
        for i in range(40):
            industry = "银行" if i < 20 else "科技"
            value = float(i) if i < 20 else float(100 + i - 20)
            rows.append({"quality": value, "industry": industry})
        return rows

    def test_global_rank_keeps_sector_gap(self):
        rows = self._rows()
        normed = normalize_factors_batch(rows)
        bank = [normed[i]["quality"] for i in range(20)]
        tech = [normed[i]["quality"] for i in range(20, 40)]
        # 全样本排名下，银行行业整体低于科技行业（行业因子暴露主导排序）
        assert max(bank) < min(tech)

    def test_industry_neutral_ranks_within_each_industry(self):
        rows = self._rows()
        inds = [r["industry"] for r in rows]
        normed = normalize_factors_batch(rows, industries=inds)
        bank = [normed[i]["quality"] for i in range(20)]
        tech = [normed[i]["quality"] for i in range(20, 40)]
        # 行业内重新排名：两个行业都铺满 0-100 分位，行业整体差距被中和
        assert max(bank) == pytest.approx(max(tech))
        assert min(bank) == pytest.approx(min(tech))
        assert max(bank) > 90
        assert min(tech) < 10
        # 行业内相对次序保持
        assert bank[0] < bank[-1]
        assert tech[0] < tech[-1]

    def test_small_industry_falls_back_to_global(self):
        # 37 只 A + 3 只 B（不足 min_group_size=5）：
        # B 行业三只保持全样本高位（约 92-98），不退化成组内 25/50/75 分位
        rows = [{"quality": float(i)} for i in range(37)]
        rows += [{"quality": float(100 + i)} for i in range(3)]
        inds = ["银行"] * 37 + ["小行业"] * 3
        normed = normalize_factors_batch(rows, industries=inds)
        assert normed[37]["quality"] > 90, normed[37]["quality"]
        assert normed[37]["quality"] != pytest.approx(25.0)

    def test_missing_value_stays_neutral_under_industry_neutral(self):
        rows = self._rows()
        rows[0]["quality"] = None
        inds = [r["industry"] for r in rows]
        normed = normalize_factors_batch(rows, industries=inds)
        assert normed[0]["quality"] == 50.0
        # 同行业其余 19 只仍按组内分位
        assert max(normed[i]["quality"] for i in range(1, 20)) > 90

    def test_wrong_length_industries_falls_back_global(self):
        rows = self._rows()
        global_normed = normalize_factors_batch(rows)
        mismatched = normalize_factors_batch(rows, industries=["银行"])
        assert [r["quality"] for r in mismatched] == [r["quality"] for r in global_normed]


class TestApplyFactorNormalization:
    def test_industry_neutral_passed_to_normalizer(self, monkeypatch):
        import business.screening_service as ss

        captured = {}
        original = ss.normalize_factors_batch

        def spy(parts_list, industries=None, min_group_size=5):
            captured["industries"] = industries
            return original(parts_list, industries=industries, min_group_size=min_group_size)

        monkeypatch.setattr(ss, "normalize_factors_batch", spy)
        rows = [
            {
                "code": f"sh60000{i}",
                "industry": "银行" if i < 2 else "科技",
                "rejected": [],
                "score": 0.0,
                "quality": float(i * 10),
            }
            for i in range(3)
        ]
        ss.apply_factor_normalization(rows, "balanced", industry_neutral=True)
        assert captured["industries"] == ["银行", "银行", "科技"]
        # 归一化后缺失因子补中性 50，row 值被就地改写且 score 重算
        assert all(0 <= r["quality"] <= 100 for r in rows)
        assert rows[0]["momentum"] == pytest.approx(50.0, abs=0.5)
        assert all(r["score"] > 0 for r in rows)

    def test_cli_parser_exposes_industry_neutral_flag(self):
        from screener import _build_parser

        args = _build_parser().parse_args(["--industry-neutral"])
        assert args.industry_neutral is True
        assert _build_parser().parse_args([]).industry_neutral is False


class TestBrokerSectorAndConstraintFixes:
    """复盘券商选股过程发现的问题回归。"""

    def test_rejected_row_keeps_quote_metadata_for_data_quality(self):
        from business.screening_service import AnalyzeContext, ScreeningService
        from common import data_quality as dq

        quote = {
            "code": "sh601162",
            "name": "天风证券",
            "price": 2.97,
            "change_pct": -1.33,
            "amount": 2.18e8,
            "total_cap": 299.2,
            "pe": 1710.45,
            "pb": 1.2,
        }
        ctx = AnalyzeContext(
            code="sh601162",
            quote=quote,
            fin_records=[{"eps": -0.01, "report_date": "2026-09-30", "period_type": "cumulative"}],
            strategy="defensive",
            filters={"min_amount": 5000, "min_cap": 40, "exclude_loss": True},
            kline_bars=[],
            no_chip=True,
        )
        row = ScreeningService()._analyze_stock(ctx)
        assert row["rejected"] and any("EPS<=0" in r for r in row["rejected"])
        # 硬过滤剔除行仍携带行情价格：不再把"已剔除但报价有效"误判为缺报价
        assert row["price"] == 2.97
        quality = dq.envelope_rows([row], codes=["sh601162"])["data_quality"]
        assert quality["status"] == "ok", quality
        assert quality["conclusions_allowed"] is True

    def test_single_sector_pool_skips_sector_cap(self):
        from business.universe_loader import apply_portfolio_constraints

        rows = [
            {
                "code": f"sh{600000 + i}",
                "industry": "券商" if i % 2 else "默认",
                "industry_standard": "非银金融",
                "score": 100 - i,
                "trend": "上升",
                "rejected": [],
            }
            for i in range(20)
        ]
        result = apply_portfolio_constraints(rows, sector_cap=0.30, mark_dropped_rejected=True)
        assert len(result) == 20, "单一行业券商池不应被30%板块上限截断"
        assert all(not r.get("rejected") for r in result)

    def test_dropped_rows_marked_rejected_when_enabled(self):
        from business.universe_loader import apply_portfolio_constraints

        rows = [
            {
                "code": f"sh{600000 + i}",
                "industry": "银行" if i < 15 else "科技",
                "score": 100 - i,
                "trend": "上升",
                "rejected": [],
            }
            for i in range(20)
        ]
        result = apply_portfolio_constraints(rows, sector_cap=0.30, mark_dropped_rejected=True)
        accepted = [r for r in result if not r.get("rejected")]
        dropped = [r for r in result if r.get("rejected")]
        assert len(accepted) == 11  # 银行 6 + 科技 5
        assert len(dropped) == 9
        assert all(any("板块集中度超限" in reason for reason in r["rejected"]) for r in dropped)
        # 默认行为不变（不保留被截断行）
        legacy = apply_portfolio_constraints(rows, sector_cap=0.30)
        assert len(legacy) == 11

    def test_rejected_input_rows_preserved_and_not_counted(self):
        from business.universe_loader import apply_portfolio_constraints

        rows = [
            {
                "code": f"sh{600000 + i}",
                "industry": "银行" if i < 8 else "科技",
                "score": 100 - i,
                "trend": "上升",
                "rejected": ["硬过滤原因"] if i >= 8 else [],
            }
            for i in range(10)
        ]
        # 8 bank accepted? 2 rejected tech; len=10 -> cap=3 banks; rejected rows kept
        result = apply_portfolio_constraints(rows, sector_cap=0.30, mark_dropped_rejected=True)
        rejected_rows = [r for r in result if r.get("rejected")]
        assert len(rejected_rows) >= 2
        assert all(
            "硬过滤原因" in r["rejected"] or any("板块集中度" in x for x in r["rejected"]) for r in rejected_rows
        )

    def test_broker_sector_alias_loads_verified_pool(self):
        import argparse
        from business.universe_loader import load_universe

        for sector in ("券商", "证券"):
            args = argparse.Namespace(codes=None, full_market=False, sector=sector, exclude_board="")
            codes = load_universe(args)
            assert len(codes) == 44, len(codes)
            assert "sh600030" in codes and "sz300059" in codes
            assert "sh600837" not in codes  # 已换股停牌/合并，不纳入

    def test_missing_requested_quote_is_disclosed_as_degraded(self, monkeypatch):
        from types import SimpleNamespace
        import business.screening_pipeline as sp
        from screener import _json_payload_for_rows

        quote = {
            "code": "sh600030",
            "name": "中信证券",
            "price": 25.15,
            "amount": 1e8,
            "total_cap": 2000.0,
            "change_pct": -0.16,
        }
        monkeypatch.setattr(sp, "load_universe", lambda args: ["sh600030", "sh600999"])
        monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: [quote])
        monkeypatch.setattr(sp, "prefetch_finance_all", lambda codes: {})
        monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kw: ({}, [], []))
        monkeypatch.setattr(
            sp,
            "analyze_code",
            lambda q, strategy, args, finance_cache, regime=None, kline_cache=None: {
                "code": q["code"],
                "name": q["name"],
                "price": q["price"],
                "score": 70.0,
                "rejected": [],
            },
        )
        monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows)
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
            exclude_sector_momentum=False,
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            no_chip=False,
        )
        result = sp.run_screening(args)
        assert result["expected_codes"] == ["sh600030", "sh600999"]
        payload = _json_payload_for_rows(result["rows"], "balanced", expected_codes=result["expected_codes"])
        dq = payload["data_quality"]
        assert dq["status"] == "degraded"
        assert dq["missing_codes"] == ["sh600999"]
        assert dq["conclusions_allowed"] is False
        assert dq["row_counts"]["quote"]["missing_rows"] == 1
        assert dq["row_counts"]["quote"]["total_rows"] == 2
        # 输出行保持调用方已排序/已附加字段的形状，不被 codes 过滤/重排
        assert payload["rows"] == result["rows"]

    def test_broker_industry_names_classified(self):
        from classifier import infer_industry
        from common.industry_taxonomy import canonical_industry

        for name, code in (
            ("中信建投", "sh601066"),
            ("中金公司", "sh601995"),
            ("国泰海通", "sh601211"),
            ("东方财富", "sz300059"),
            ("哈投股份", "sh600864"),
            ("中国银河", "sh601881"),
        ):
            assert infer_industry(name, code) == "券商", name
            assert canonical_industry("默认", name=name, code=code) == "非银金融", name
        # 不影响既有"中国平安→默认"行为
        assert infer_industry("中国平安", "sh601318") == "默认"


class TestIndustryTaxonomy:
    def test_standard_name_returned_as_is(self):
        from common.industry_taxonomy import canonical_industry

        for name in ("银行", "电子", "食品饮料", "电力设备", "非银金融"):
            assert canonical_industry(name) == name

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("科技", "电子"),
            ("消费", "食品饮料"),
            ("周期", "基础化工"),
            ("制造", "机械设备"),
            ("能源", "石油石化"),
            ("资源", "有色金属"),
            ("金融", "非银金融"),
            ("券商", "非银金融"),
            ("地产", "房地产"),
            ("医药", "医药生物"),
            ("半导体", "电子"),
            ("软件", "计算机"),
            ("新能源", "电力设备"),
            ("新能源车", "汽车"),
            ("军工", "国防军工"),
        ],
    )
    def test_coarse_labels_mapped_to_shenwan_level1(self, raw, expected):
        from common.industry_taxonomy import canonical_industry

        assert canonical_industry(raw) == expected

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("酿酒行业", "食品饮料"),
            ("软件开发", "计算机"),
            ("半导体及元件", "电子"),
            ("化学制药", "医药生物"),
            ("银行业", "银行"),
            ("电力行业", "公用事业"),
            ("电力设备", "电力设备"),
            ("证券", "非银金融"),
            ("房地产开发", "房地产"),
            ("石油加工", "石油石化"),
            ("钢铁行业", "钢铁"),
            ("通信设备", "通信"),
            ("农牧饲渔", "农林牧渔"),
        ],
    )
    def test_raw_industry_names_mapped(self, raw, expected):
        from common.industry_taxonomy import canonical_industry

        assert canonical_industry(raw) == expected

    def test_coarse_label_refined_by_stock_name(self):
        from common.industry_taxonomy import canonical_industry

        # 粗标签"科技" + 名称含"软件" → 计算机；"消费" + 名称含"家电" → 家用电器
        assert canonical_industry("科技", name="用友软件") == "计算机"
        assert canonical_industry("消费", name="美的家电") == "家用电器"

    def test_unknown_falls_back_to_comprehensive(self):
        from common.industry_taxonomy import canonical_industry

        assert canonical_industry("无法识别的行业xyz") == "综合"
        assert canonical_industry("", name="完全未知名称", code="sh699999") == "综合"

    def test_screening_row_outputs_industry_standard(self):
        from business.screening_service import ResultRowContext, build_result_row

        row = build_result_row(
            ResultRowContext(
                code="sh600519",
                quote_dict={"name": "贵州茅台", "price": 1500.0},
                fin={},
                features={"ret20": 0, "rsi": 50, "macd_signal": 0, "vol_price_signal": 0, "trend": 0},
                industry="酿酒行业",
                total=50.0,
                parts={},
                rejected=[],
            )
        )
        assert row["industry"] == "酿酒行业"
        assert row["industry_standard"] == "食品饮料"

    def test_industry_neutral_groups_by_standard_industry(self, monkeypatch):
        import business.screening_service as ss

        captured = {}
        original = ss.normalize_factors_batch

        def spy(parts_list, industries=None, min_group_size=5):
            captured["industries"] = industries
            return original(parts_list, industries=industries, min_group_size=min_group_size)

        monkeypatch.setattr(ss, "normalize_factors_batch", spy)
        rows = [
            {
                "code": f"sh60000{i}",
                "industry": "科技" if i < 2 else "消费",
                "industry_standard": "电子" if i < 2 else "食品饮料",
                "rejected": [],
                "score": 0.0,
                "quality": float(i * 10),
            }
            for i in range(3)
        ]
        ss.apply_factor_normalization(rows, "balanced", industry_neutral=True)
        assert captured["industries"] == ["电子", "电子", "食品饮料"]


# ═══════════════════════════════════════════════════════════════
# 2. Phase 1 延迟事件因子（禁止粗筛触发 N×6 网络请求）
# ═══════════════════════════════════════════════════════════════


class TestPhase1DefersEventFactor:
    def test_phase1_excludes_event_from_factor_compute(self, monkeypatch):
        import business.screening_service as ss

        calls = {}

        def fake_phase_factors(phase, fin, quote, features, industry, code, exclude=None, weights=None):
            calls["phase"] = phase
            calls["exclude"] = set(exclude or ())
            return {"quality": 80.0}

        monkeypatch.setattr(ss, "compute_phase_factors", fake_phase_factors)
        monkeypatch.setattr(ss, "chip_score_static", lambda code: 70.0)

        parts = ss.compute_phase1_parts(
            {"eps": 1.0},
            {"code": "sh600519"},
            "默认",
            weights={"quality": 0.5, "chip": 0.4, "event": 0.1},
        )

        assert calls["phase"] == 1
        assert "event" in calls["exclude"], "Phase1 必须跳过需网络的事件因子"
        assert parts["chip"] == 70.0
        assert "event" not in parts
        # 缺失 event 在加权时按中性 50 计入（0.5*80 + 0.4*70 + 0.1*50）
        score = ss.compute_weighted_score(
            parts,
            "balanced",
            regime=None,
        )
        assert isinstance(score, float)

    def test_no_chip_skips_chip_compute_in_phase1(self, monkeypatch):
        import business.screening_service as ss

        def _fail(*args, **kwargs):
            raise AssertionError("include_chip=False 时不应计算筹码因子")

        monkeypatch.setattr(ss, "compute_phase_factors", lambda *a, **k: {"quality": 80.0})
        monkeypatch.setattr(ss, "chip_score_static", _fail)

        parts = ss.compute_phase1_parts(
            {"eps": 1.0},
            {"code": "sh600519"},
            "默认",
            weights={"quality": 0.9, "chip": 0.1},
            include_chip=False,
        )
        assert parts["chip"] == 50.0

    def test_analyze_code_phase1_honors_no_chip(self, monkeypatch):
        import business.screening_service as ss
        from business.screening_pipeline import analyze_code_phase1
        from common import normalize_quote_code

        def _fail(*args, **kwargs):
            raise AssertionError("--no-chip 下 Phase1 不应计算筹码因子")

        monkeypatch.setattr(ss, "chip_score_static", _fail)
        quote = {
            "code": "sh600519",
            "name": "贵州茅台",
            "price": 1500.0,
            "amount": 1e9,
            "total_cap": 2000.0,
            "change_pct": 0.0,
            "pe": 25.0,
            "pb": 8.0,
            "turnover": 1.0,
        }
        fin = {
            "eps": 2.0,
            "roe": 20.0,
            "net_profit_yoy": 15.0,
            "revenue_yoy": 12.0,
            "gross_margin": 50.0,
            "debt_ratio": 35.0,
            "ocf_per_share": 2.5,
            "report_date": "2025-12-31",
            "period_type": "annual",
        }
        args = argparse.Namespace(
            min_amount=0,
            min_cap=0,
            exclude_loss=False,
            board_strict=False,
            no_chip=True,
            strategy="balanced",
        )
        cache = {normalize_quote_code("sh600519"): [fin]}
        row = analyze_code_phase1(quote, args, finance_cache=cache, regime=None)
        assert row["rejected"] == []
        assert row["chip"] == 50.0


# ═══════════════════════════════════════════════════════════════
# 3. ScreeningService.screen 与 CLI 归一化口径对齐
# ═══════════════════════════════════════════════════════════════


class TestScreenNormalizationAlignment:
    def _stub(self, monkeypatch, rows):
        import business.screening_service as ss

        def _prefetch_kline(self, codes, scale=240, datalen=240):
            return {}

        monkeypatch.setattr(ss.ScreeningService, "_prefetch_finance", lambda self, codes: {})
        monkeypatch.setattr(ss.ScreeningService, "_prefetch_kline", _prefetch_kline)
        monkeypatch.setattr(ss.ScreeningService, "_analyze_stock", lambda self, ctx: dict(rows[ctx.code]))

        from data.types import Quote

        quotes = [
            Quote(code=code[2:], name=f"测试{code}", price=10.0, amount=1e8, total_cap=200.0, pe=15.0, pb=2.0)
            for code in rows
        ]
        monkeypatch.setattr(ss, "get_quotes", lambda codes: list(quotes))

    def test_screen_normalizes_by_default_and_can_skip(self, monkeypatch):
        import business.screening_service as ss

        codes = ["sh600519", "sh600520", "sh600521"]
        raw_rows = {
            code: {
                "code": code,
                "name": "测试",
                "industry": "银行",
                "score": float(idx * 10),
                "rejected": [],
                "quality": float(idx * 10),
                "valuation": 60.0,
            }
            for idx, code in enumerate(codes)
        }
        self._stub(monkeypatch, raw_rows)
        svc = ss.ScreeningService()

        normalized = svc.screen(codes, strategy="balanced", normalize=True, industry_neutral=True)
        raw = svc.screen(codes, strategy="balanced", normalize=False)

        assert [r["quality"] for r in normalized] != [r["quality"] for r in raw]
        assert normalized[0]["quality"] != 0.0  # 3 只小样本走 MAD 归一化
        assert sorted(r["quality"] for r in raw) == [0.0, 10.0, 20.0]
        assert all(r["score"] > 0 for r in normalized)
