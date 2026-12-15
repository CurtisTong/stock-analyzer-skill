"""2026-11-27 审查 P1 回归测试：业务层/股票池/组合风险/排雷数据。

覆盖 7 项（编号见 docs/code-review-2026-11-27.md §4.9）：
1. ``--no-finance`` 必然崩溃：score 被 data_quality 信封置 None 后，
   stock.render_text / render_brief 必须降级渲染"评分不可用"，而不是 AttributeError。
2. 硬过滤软警告在入选行被丢弃：build_result_row 必须带 warnings。
3. 默认股票池混入 ``_meta`` 伪代码：load_universe 默认池不得含元数据键名。
4. 业务层 print 污染 screener --json 的 stdout：预筛选/动态板块日志必须走 stderr。
5. stock_analysis 丢弃 FinanceMeta 与财报时效：财务降级/过期时
   data_quality.conclusions_allowed 必须为 False。
8. 组合 VaR/CVaR 与持仓无关：z 值按 confidence 查表、vol 参与聚合并标注降级。
9. 质押比例固化在两年前快照：必须显式传最近的候选交易日并标记陈旧降级。

所有断言都针对旧实现会失败的行为（不是"只断言不抛异常"）。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

# ═══════════════════════════════════════════════════════════════
# 1. --no-finance / score=None 渲染降级
# ═══════════════════════════════════════════════════════════════


@pytest.fixture(autouse=True)
def _no_fallback_chain(monkeypatch):
    """切断真实降级链，避免用例依赖历史 provider 记录。"""
    from common import data_quality as dq

    monkeypatch.setattr(dq, "_chain_events", lambda domain, code=None: [])
    monkeypatch.setattr(dq, "_winner_provider", lambda domain, code=None: None)


def _no_finance_payload() -> dict:
    """模拟 --no-finance：没有 finance 域，但技术面/评分都已产出。"""
    return {
        "code": "sh600989",
        "name": "宝丰能源",
        "price": 19.67,
        "change_pct": -1.99,
        "kline_count": 240,
        "technical": {
            "ma": "空头排列",
            "rsi": 55.0,
            "macd_signal": 0,
            "kdj": "金叉",
            "boll_position": 0.5,
            "volume_signal": 0,
            "patterns": [],
        },
        "score": {"score": 45.2, "grade": "中性", "buy_signals": ["MACD金叉"], "sell_signals": []},
        "data_failed": [],
    }


class TestNoFinanceRenderDegrade:
    """P1：critical 域缺失 → score=None，文本渲染不得崩溃。"""

    def test_render_text_handles_null_score(self):
        import stock

        enriched = stock._with_data_quality(_no_finance_payload(), "sh600989")
        # 前置：信封确实按设计清空了结论字段（旧代码下一行直接 AttributeError）
        assert enriched["score"] is None

        out = stock.render_text(enriched)

        assert "评分不可用" in out
        assert "数据不足" in out
        assert "评级:" not in out  # 不再输出伪造的 0.0 分/评级
        assert "45.2" not in out

    def test_render_brief_handles_null_score(self):
        import stock

        enriched = stock._with_data_quality(_no_finance_payload(), "sh600989")
        assert enriched["score"] is None

        out = stock.render_brief(enriched)

        assert "综合评分不可用" in out
        assert "暂不研判" in out
        # 旧实现 score_val=0 会误判为"谨慎回避"，这里不得出现
        assert "谨慎回避" not in out
        assert "数据完整性" not in out  # 首行信封由 main 单独打印，不重复进 body

    def test_normal_score_still_renders(self):
        """回归护栏：评分正常的路径不得被这条降级逻辑带偏。"""
        import stock

        payload = _no_finance_payload()
        payload["finance"] = {"roe": 27.0, "net_profit_yoy": 59.0}
        enriched = stock._with_data_quality(payload, "sh600989")

        assert enriched["score"]["score"] == 45.2
        out = stock.render_text(enriched)
        assert "综合评分: 45.2" in out
        assert "评分不可用" not in out


# ═══════════════════════════════════════════════════════════════
# 2. 硬过滤软警告透传到入选行
# ═══════════════════════════════════════════════════════════════


class TestScreeningWarningsReachSelectedRow:
    """P1：财务过期时降级的硬过滤条件必须出现在入选行的 warnings 里。"""

    @staticmethod
    def _ctx():
        from business.screening_service import AnalyzeContext

        return AnalyzeContext(
            code="sh600989",
            quote={
                "code": "sh600989",
                "name": "宝丰能源",
                "price": 19.0,
                "amount": 5e8,
                "total_cap": 600.0,
                "change_pct": -1.0,
                "pe": 15.0,
                "pb": 2.0,
            },
            fin_records=[
                {
                    "eps": 0.5,
                    # 2024-09-30 早于应披露的最新期 → 财务硬过滤降级为软警告
                    "report_date": "2024-09-30",
                    "roe": 10.0,
                    "revenue_yoy": 5.0,
                    "net_profit_yoy": 10.0,
                    "goodwill_ratio": 45.0,  # > 30% 阈值，财务过期时降级为警告
                    "pledge_ratio": 0.0,
                }
            ],
            strategy="balanced",
            filters={"filter_loss": True, "min_amount": 1000, "min_cap": 10},
            kline_bars=[],
            phase1=False,
            regime="neutral",
            no_chip=True,
        )

    def test_selected_row_carries_filter_warnings(self):
        from business.screening_service import ScreeningService

        row = ScreeningService()._analyze_stock(self._ctx())

        assert row is not None
        assert row["rejected"] == []
        # 旧实现：入选行只有 rejected=[]，warnings 字段完全不存在
        assert row["warnings"], "入选行必须带出硬过滤软警告"
        assert any("过期" in w for w in row["warnings"])
        assert any("商誉" in w for w in row["warnings"])

    def test_build_result_row_defaults_warnings_to_list(self):
        """向后兼容：未传 warnings 时输出 []，绝不输出 None。"""
        from business.screening_service import ResultRowContext, build_result_row

        row = build_result_row(
            ResultRowContext(
                code="sh600519",
                quote_dict={"name": "贵州茅台"},
                fin={},
                features={},
                industry="白酒",
                total=50.0,
                parts={},
                rejected=[],
            )
        )

        assert row["warnings"] == []


# ═══════════════════════════════════════════════════════════════
# 3. 默认股票池不得混入 _meta 伪代码
# ═══════════════════════════════════════════════════════════════


class TestUniverseMetaKeysExcluded:
    """P2：load_universe 默认池跳过 ``_`` 前缀键（实测旧实现 232 只含 5 个伪代码）。"""

    def test_default_pool_has_no_meta_keys(self, tmp_path: Path, monkeypatch):
        import business.universe_loader as ul

        (tmp_path / "sector_stocks.json").write_text(
            json.dumps(
                {
                    "_meta": {
                        "updated": "2026-11-19",
                        "source": "preset_default",
                        "total_sectors": 2,
                        "total_stocks": 3,
                        "note": "元数据说明",
                    },
                    "白酒": ["sh600519", "sz000858"],
                    "医药": ["sh600276"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        args = SimpleNamespace(codes=None, full_market=False, sector=None, exclude_board=None)
        codes = ul.load_universe(args)

        assert set(codes) == {"sh600519", "sz000858", "sh600276"}
        for meta_key in ("note", "source", "total_sectors", "total_stocks", "updated"):
            assert meta_key not in codes

    def test_sector_branch_also_skips_meta(self, tmp_path: Path, monkeypatch):
        import business.universe_loader as ul

        (tmp_path / "sector_stocks.json").write_text(
            json.dumps({"_meta": {"note": "x"}, "白酒": ["sh600519"]}, ensure_ascii=False),
            encoding="utf-8",
        )
        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        args = SimpleNamespace(codes=None, full_market=False, sector="白酒", exclude_board=None)
        assert ul.load_universe(args) == ["sh600519"]


# ═══════════════════════════════════════════════════════════════
# 4. 业务层日志不得污染 stdout（screener --json 契约）
# ═══════════════════════════════════════════════════════════════


class TestPreScreenWritesToStderr:
    """P1：pre_screen_quotes 的进度日志必须写 stderr，stdout 必须是纯 JSON。"""

    def test_pre_screen_stdout_is_empty(self, capsys, monkeypatch):
        import business.universe_loader as ul
        from data import market_snapshot

        monkeypatch.setattr(
            market_snapshot,
            "get_market_snapshot",
            lambda: {"avg_amount_yuan": 2e8, "median_cap": 80.0},
        )
        quotes = [
            {
                "code": "sh600519",
                "name": "贵州茅台",
                "amount": 5e8,
                "total_cap": 20000.0,
            }
        ]
        args = SimpleNamespace(board_limit=0)

        result = ul.pre_screen_quotes(quotes, args)

        captured = capsys.readouterr()
        assert len(result) == 1
        assert captured.out == "", f"stdout 被污染：{captured.out!r}"
        assert "全市场预筛选" in captured.err

    def test_dynamic_sector_logs_to_stderr(self, tmp_path: Path, monkeypatch, capsys):
        import business.universe_loader as ul

        (tmp_path / "sector_mapping.json").write_text(
            json.dumps({"白酒": {"bk_codes": ["BK0477"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)
        monkeypatch.setattr("refresh_pool.fetch_multiple_boards", lambda codes: [{"code": "sh600519"}])
        monkeypatch.setattr("refresh_pool.build_sector_pool", lambda stocks, top_n=30: ["sh600519"])

        pool = ul._try_fetch_from_mapping("白酒")

        captured = capsys.readouterr()
        assert pool == ["sh600519"]
        assert captured.out == ""
        assert "动态获取板块" in captured.err


# ═══════════════════════════════════════════════════════════════
# 5. stock_analysis 透传 FinanceMeta / 财报时效 → 降结论强度
# ═══════════════════════════════════════════════════════════════


class _FakeFuture:
    def __init__(self, value=None, exc=None):
        self._value = value
        self._exc = exc

    def result(self, timeout=None):
        if self._exc is not None:
            raise self._exc
        return self._value


class _FakeExecutor:
    """按模块级函数身份返回预置 Future（离线跑通 _analyze 全链路）。"""

    def __init__(self, quote, kline, finance, index):
        self._quote = quote
        self._kline = kline
        self._finance = finance
        self._index = index

    def submit(self, fn, *args, **kwargs):
        import business.stock_analysis as sa

        if fn is sa.get_quote:
            return _FakeFuture(self._index if args and args[0] == "sh000001" else self._quote)
        if fn is sa.get_kline:
            return _FakeFuture(self._kline)
        if fn is sa.get_finance:
            return _FakeFuture(self._finance)
        return _FakeFuture(None)


def _fake_quote():
    from data.types import Quote

    return Quote(
        code="sh600000",
        name="测试股票",
        price=10.0,
        change_pct=1.0,
        pe=15.0,
        pb=3.0,
        total_cap=100.0,
        source="fake",
        fetch_time="2026-11-28T15:00:00",
    )


def _fake_kline():
    from data.types import KlineBar

    return [
        KlineBar(
            day=f"2026-09-{i + 1:02d}",
            adjust="qfq",
            open=10.0 + i * 0.05,
            high=10.2 + i * 0.05,
            low=9.8 + i * 0.05,
            close=10.1 + i * 0.05,
            volume=1000,
            source="fake",
        )
        for i in range(30)
    ]


def _run_analyze(records, meta):
    """用假数据源跑 stock_analysis.analyze（无网络）。"""
    import business.stock_analysis as sa

    from business import finance_freshness

    fake_ex = _FakeExecutor(quote=_fake_quote(), kline=_fake_kline(), finance=(records, meta), index=_fake_quote())
    with (
        patch.object(
            finance_freshness,
            "check_finance_freshness",
            partial(finance_freshness.check_finance_freshness, today=date(2026, 11, 28)),
        ),
        patch("dev.clock.market_now", return_value=datetime(2026, 11, 28, 15)),
        patch.object(sa, "check_daily_kline", partial(sa.check_daily_kline, today=date(2026, 9, 30))),
        patch.object(sa, "get_shared_executor", return_value=fake_ex),
        patch.object(sa, "profile_stock", return_value={"type": "普通股", "industry": "化工"}),
        patch.object(sa, "_analyze_technical", return_value={"ma": "多头"}),
        patch.object(sa, "_analyze_chan", return_value={"valid": False}),
        patch.object(sa, "_calculate_composite_score", return_value={"score": 50.0, "grade": "中性"}),
    ):
        return sa.analyze("SH600000", finance_periods=meta.requested_periods)


class TestFinanceMetaFlowsToEnvelope:
    """P2：财务字段缺失/财报过期 → conclusions_allowed=False（旧实现恒 True）。"""

    @staticmethod
    def _records(report_date: str):
        from data.types import FinanceRecord

        return [FinanceRecord(report_date=report_date, eps=1.0, roe=10.0, source="fake")]

    def test_degraded_finance_meta_blocks_conclusions(self):
        from data.types import FinanceMeta

        meta = FinanceMeta(
            source="akshare_finance",
            requested_periods=1,
            actual_periods=1,
            is_degraded=True,
            degraded_fields=["gross_margin", "debt_ratio"],
        )
        result = _run_analyze(self._records("2026-09-30"), meta)

        assert result["finance_meta"]["is_degraded"] is True
        assert result["finance_meta"]["degraded_fields"] == ["gross_margin", "debt_ratio"]
        assert "财务" in result["data_degraded"]

        import stock

        enriched = stock._with_data_quality(result, "sh600000")
        assert enriched["data_quality"]["status"] == "degraded"
        assert "finance" in enriched["data_quality"]["degraded_domains"]
        assert enriched["data_quality"]["conclusions_allowed"] is False

    def test_stale_report_blocks_conclusions(self):
        from data.types import FinanceMeta

        meta = FinanceMeta(source="eastmoney", requested_periods=1, actual_periods=1)
        result = _run_analyze(self._records("2024-09-30"), meta)

        assert result["finance_meta"]["is_stale"] is True
        assert "过期" in result["finance_meta"]["stale_reason"]
        assert "财务" in result["data_degraded"]

        import stock

        enriched = stock._with_data_quality(result, "sh600000")
        assert enriched["data_quality"]["conclusions_allowed"] is False

    def test_clean_finance_keeps_conclusions(self):
        from data.types import FinanceMeta

        meta = FinanceMeta(source="eastmoney", requested_periods=1, actual_periods=1)
        result = _run_analyze(self._records("2026-09-30"), meta)

        assert result["finance_meta"]["is_degraded"] is False
        assert result["finance_meta"]["is_stale"] is False
        assert result["data_degraded"] == []

        import stock

        enriched = stock._with_data_quality(result, "sh600000")
        assert enriched["data_quality"]["conclusions_allowed"] is True


# ═══════════════════════════════════════════════════════════════
# 8. 组合 VaR/CVaR：z 值查表 + vol 真正参与聚合
# ═══════════════════════════════════════════════════════════════


class TestRiskMetricsZScoreAndVol:
    """P1：任意组合恒 2.08%/2.58% —— z 值查表 + vol 接线回归。"""

    def test_z_score_table(self):
        from business.risk_metrics import _z_score

        assert _z_score(0.90) == 1.28
        assert _z_score(0.95) == 1.65
        assert _z_score(0.99) == 2.33
        # 非查表档位按标准正态分位数，而不是统一 2.33
        assert _z_score(0.975) == pytest.approx(1.96, abs=0.01)

    def test_var_depends_on_vol(self):
        from business.risk_metrics import position_var_summary

        low = position_var_summary([{"code": "a", "weight": 1.0, "vol": 0.15}])
        high = position_var_summary([{"code": "a", "weight": 1.0, "vol": 0.45}])

        assert low["var_pct"] > 0
        assert high["var_pct"] == pytest.approx(low["var_pct"] * 3, rel=0.01)
        assert high["cvar_pct"] > low["cvar_pct"]

    def test_var_depends_on_composition(self):
        from business.risk_metrics import position_var_summary

        defensive = position_var_summary(
            [
                {"code": "a", "weight": 0.9, "vol": 0.10},
                {"code": "b", "weight": 0.1, "vol": 0.60},
            ]
        )
        aggressive = position_var_summary(
            [
                {"code": "a", "weight": 0.1, "vol": 0.10},
                {"code": "b", "weight": 0.9, "vol": 0.60},
            ]
        )

        # 旧实现不传 vol 时两组组合得到完全相同的 2.08%/2.58%
        assert aggressive["var_pct"] > defensive["var_pct"]

    def test_quotes_derive_weights_when_missing(self):
        """原实现完全忽略 quotes：无 weight 时所有持仓权重为 0 → VaR 恒 0。"""
        from business.risk_metrics import position_var_summary

        result = position_var_summary(
            [
                {"code": "a", "quantity": 100, "vol": 0.2},
                {"code": "b", "quantity": 100, "vol": 0.2},
            ],
            quotes={"a": 10.0, "b": 10.0},
        )

        assert result["var_pct"] > 0
        assert result["worst_scenarios"]

    def test_missing_vol_is_flagged_not_silent(self):
        from business.risk_metrics import position_var_summary

        result = position_var_summary([{"code": "a", "weight": 1.0}])

        assert result["vol_source"] == "default"
        assert result["vol_missing"] == ["a"]

    def test_confidence_changes_var(self):
        from business.risk_metrics import position_var_summary

        pos = [{"code": "a", "weight": 1.0, "vol": 0.2}]
        r90 = position_var_summary(pos, confidence=0.90)
        r99 = position_var_summary(pos, confidence=0.99)

        assert r90["z_score"] == 1.28
        assert r99["z_score"] == 2.33
        assert r99["var_pct"] > r90["var_pct"] * 1.5


class TestAnalyticsRiskSummaryWiring:
    """P1：analytics 必须按个股波动传 vol，并对无 K 线的标的显式标注降级。"""

    class _Manager:
        def __init__(self, positions):
            self._positions = positions

        def get_positions(self):
            return self._positions

    def test_risk_summary_passes_per_stock_vol(self, monkeypatch):
        import portfolio.analytics as analytics

        monkeypatch.setattr(
            analytics,
            "_annualized_volatility",
            lambda code, datalen=120: {"sh600000": 0.10, "sh600036": 0.55}.get(code),
        )
        manager = self._Manager(
            [
                {"code": "sh600000", "name": "浦发银行", "cost": 10.0, "quantity": 100},
                {"code": "sh600036", "name": "招商银行", "cost": 30.0, "quantity": 100},
            ]
        )

        text = analytics.risk_summary(manager, quotes={"sh600000": 10.0, "sh600036": 30.0})

        assert "波动率降级" not in text
        assert "组合 VaR" in text
        # 两只股票波动不同 → 组合 VaR 不应再是固定的 2.08%
        assert "-2.08%" not in text

    def test_risk_summary_marks_missing_vol(self, monkeypatch):
        import portfolio.analytics as analytics

        monkeypatch.setattr(analytics, "_annualized_volatility", lambda code, datalen=120: None)
        manager = self._Manager([{"code": "sh600000", "name": "浦发银行", "cost": 10.0, "quantity": 100}])

        text = analytics.risk_summary(manager)

        assert "波动率降级" in text
        assert "sh600000" in text


# ═══════════════════════════════════════════════════════════════
# 9. mine_risk 质押比例：显式最近交易日 + 多候选回退 + 陈旧降级
# ═══════════════════════════════════════════════════════════════


class TestPledgeRatioRecentDate:
    """P1：akshare 默认 20240906（两年前）——必须显式传最近候选交易日。"""

    @staticmethod
    def _pledge_df(trade_date: str, ratio: float = 65.0):
        import pandas as pd

        return pd.DataFrame([{"股票代码": "600989", "质押比例": ratio, "交易日期": trade_date}])

    def test_passes_explicit_recent_trade_date(self, monkeypatch):
        import business.mine_risk as mr

        calls: list = []
        today_iso = date.today().isoformat()

        class _AK:
            @staticmethod
            def stock_gpzy_pledge_ratio_em(date=None):
                calls.append(date)
                if date == "20261130":
                    return TestPledgeRatioRecentDate._pledge_df(today_iso)
                return None

        monkeypatch.setattr(mr, "_ak", lambda: _AK)
        monkeypatch.setattr(mr, "_recent_weekday_dates", lambda count=5, today=None: ["20261130", "20261127"])

        result = mr.fetch_pledge_ratio("sh600989")

        assert calls == ["20261130"]  # 第一个候选即命中，且显式带 date
        assert result["trade_date"] == today_iso
        assert result["degraded"] is False
        assert result["stale_days"] == 0

    def test_falls_back_to_earlier_candidate_and_flags_stale(self, monkeypatch):
        import business.mine_risk as mr

        calls: list = []

        class _AK:
            @staticmethod
            def stock_gpzy_pledge_ratio_em(date=None):
                calls.append(date)
                if date == "20261126":
                    # 命中一个约两年前的旧快照 → 时效降级
                    return TestPledgeRatioRecentDate._pledge_df("2024-09-06")
                raise RuntimeError("非交易日/接口空")

        monkeypatch.setattr(mr, "_ak", lambda: _AK)
        monkeypatch.setattr(
            mr,
            "_recent_weekday_dates",
            lambda count=5, today=None: ["20261130", "20261127", "20261126"],
        )

        result = mr.fetch_pledge_ratio("sh600989")

        assert calls == ["20261130", "20261127", "20261126"]
        assert result["degraded"] is True
        assert result["stale_days"] > mr._PLEDGE_STALE_DAYS

    def test_all_candidates_fail_returns_none(self, monkeypatch):
        import business.mine_risk as mr

        class _AK:
            @staticmethod
            def stock_gpzy_pledge_ratio_em(date=None):
                raise RuntimeError("接口超时")

        monkeypatch.setattr(mr, "_ak", lambda: _AK)
        monkeypatch.setattr(mr, "_recent_weekday_dates", lambda count=5, today=None: ["20261130", "20261127"])

        assert mr.fetch_pledge_ratio("sh600989") is None

    def test_get_mine_risk_marks_pledge_stale_degraded(self, monkeypatch):
        import business.mine_risk as mr

        monkeypatch.setattr(mr, "fetch_goodwill", lambda code: None)
        monkeypatch.setattr(mr, "fetch_receivables", lambda code: None)
        monkeypatch.setattr(
            mr,
            "fetch_pledge_ratio",
            lambda code: {
                "pledge_ratio_pct": 65.0,
                "trade_date": "2024-09-06",
                "stale_days": 365,
                "degraded": True,
                "source": "akshare stock_gpzy_pledge_ratio_em",
            },
        )

        out = mr.get_mine_risk("sh600989")

        # 数据仍在（陈旧 ≠ 缺失），但降级标记必须可被消费方看到
        assert out["pledge"]["pledge_ratio_pct"] == pytest.approx(65.0)
        assert "pledge_stale" in out["degraded"]
        assert "pledge" not in out["degraded"]
        assert any("质押比例 65.0%" in f for f in out["flags"])
