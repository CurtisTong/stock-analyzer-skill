"""持仓绩效归因单元测试。

只使用合成 K 线与显式传入的持仓/报价，通过 monkeypatch 切断真实数据源；
不读取真实持仓、校准数据，也不访问网络。
"""

from __future__ import annotations

import math
import re

import pytest

import data
from portfolio.attribution import (
    MIN_CONCLUSION_COVERAGE_PCT,
    format_attribution_report,
    portfolio_attribution,
)

DAYS = 4
BASE_SERIES = {
    "sh000300": [4000, 4010, 4050, 4100],
    "sh600001": [10, 11, 12, 13],
    "sz000002": [20, 20, 22, 24],
    "sz000003": [50, 48, 49, 45],
}


def _bars(closes):
    return [{"adjust": "qfq", "day": f"2026-01-{index + 5:02d}", "close": close} for index, close in enumerate(closes)]


def _install_klines(monkeypatch, series):
    calls = []

    def fake_get_kline(code, scale=240, datalen=30, use_cache=True, adjust=""):
        assert adjust == "qfq"
        calls.append({"code": code, "scale": scale, "datalen": datalen, "use_cache": use_cache})
        closes = series.get(code)
        return [] if closes is None else _bars(closes)

    monkeypatch.setattr(data, "get_kline", fake_get_kline)
    return calls


def _positions():
    return [
        {"code": "sh600001", "name": "甲公司", "cost": 9.0, "quantity": 100},
        {"code": "sz000002", "name": "乙公司", "cost": 18.0, "quantity": 100},
        {"code": "sz000003", "name": "丙公司", "cost": 55.0, "quantity": 100},
    ]


def _quotes():
    return {"sh600001": 13.0, "sz000002": 24.0, "sz000003": 45.0}


def _result(monkeypatch, series):
    _install_klines(monkeypatch, series)
    return portfolio_attribution(_positions(), _quotes(), benchmark="sh000300", period_days=DAYS)


class TestNormalAttribution:
    def test_three_holdings_structure_and_metrics(self, monkeypatch):
        calls = _install_klines(monkeypatch, BASE_SERIES)
        result = portfolio_attribution(_positions(), _quotes(), benchmark="sh000300", period_days=DAYS)

        assert list(result) == [
            "period_days",
            "start",
            "end",
            "benchmark",
            "portfolio",
            "holdings",
            "excess_return_pct",
            "missing",
            "conclusions_allowed",
            "note",
        ]
        assert list(result["benchmark"]) == ["code", "return_pct", "status"]
        assert list(result["portfolio"]) == ["return_pct", "value", "covered_value", "coverage_pct"]
        assert set(result["holdings"][0]) == {
            "code",
            "name",
            "weight",
            "return_pct",
            "contribution_pct",
            "status",
        }

        assert result["period_days"] == DAYS
        assert result["start"] == "2026-01-05"
        assert result["end"] == "2026-01-08"
        assert result["benchmark"] == {"code": "sh000300", "return_pct": 2.5, "status": "ok"}
        assert result["portfolio"]["value"] == pytest.approx(8200.0)
        assert result["portfolio"]["covered_value"] == pytest.approx(8200.0)
        assert result["portfolio"]["coverage_pct"] == pytest.approx(100.0)
        assert result["portfolio"]["return_pct"] == pytest.approx(5.12)
        assert result["excess_return_pct"] == pytest.approx(2.62)
        assert result["missing"] == []
        assert result["conclusions_allowed"] is True
        assert result["note"] == ""

        by_code = {item["code"]: item for item in result["holdings"]}
        assert by_code["sh600001"]["weight"] == pytest.approx(15.85, abs=0.01)
        assert by_code["sh600001"]["return_pct"] == pytest.approx(30.0)
        assert by_code["sh600001"]["contribution_pct"] == pytest.approx(4.76)
        assert by_code["sz000002"]["return_pct"] == pytest.approx(20.0)
        assert by_code["sz000003"]["return_pct"] == pytest.approx(-10.0)
        assert all(item["status"] == "ok" for item in result["holdings"])

        assert [call["code"] for call in calls] == ["sh000300", "sh600001", "sz000002", "sz000003"]
        assert all(call["scale"] == 240 for call in calls)
        assert all(call["datalen"] == DAYS for call in calls)
        assert all(call["use_cache"] is True for call in calls)

    def test_window_uses_first_and_last_close(self, monkeypatch):
        series = {
            "sh000300": [100, 500, 110],
            "sh600001": [10, 999, 12],
        }
        _install_klines(monkeypatch, series)
        result = portfolio_attribution(
            [{"code": "sh600001", "name": "边界股", "cost": 10.0, "quantity": 100}],
            {"sh600001": 12.0},
            period_days=3,
        )

        # 中间价不参与区间收益，仅首末收盘价生效。
        assert result["holdings"][0]["return_pct"] == pytest.approx(20.0)
        assert result["benchmark"]["return_pct"] == pytest.approx(10.0)
        assert result["excess_return_pct"] == pytest.approx(10.0)

    def test_two_day_window_and_invalid_period(self, monkeypatch):
        calls = _install_klines(
            monkeypatch,
            {"sh000300": [100, 105], "sh600001": [10, 12]},
        )
        result = portfolio_attribution(
            [{"code": "sh600001", "name": "边界股", "cost": 10.0, "quantity": 100}],
            {"sh600001": 12.0},
            period_days=2,
        )
        assert result["holdings"][0]["return_pct"] == pytest.approx(20.0)
        assert [call["datalen"] for call in calls] == [2, 2]

        with pytest.raises(ValueError, match="至少为 2"):
            portfolio_attribution([], {}, period_days=1)


class TestCoverageAndMissing:
    def test_partial_missing_normalizes_by_covered_weight(self, monkeypatch):
        series = dict(BASE_SERIES)
        series.pop("sz000003")
        calls = _install_klines(monkeypatch, series)
        result = portfolio_attribution(_positions(), _quotes(), benchmark="sh000300", period_days=DAYS)

        assert result["portfolio"]["value"] == pytest.approx(8200.0)
        assert result["portfolio"]["covered_value"] == pytest.approx(3700.0)
        assert result["portfolio"]["coverage_pct"] == pytest.approx(45.12)
        assert result["portfolio"]["return_pct"] == pytest.approx(23.51)
        assert result["excess_return_pct"] == pytest.approx(21.01)
        assert result["conclusions_allowed"] is False
        assert f"{MIN_CONCLUSION_COVERAGE_PCT:.2f}%" in result["note"]

        by_code = {item["code"]: item for item in result["holdings"]}
        assert by_code["sz000003"]["status"] == "missing_kline"
        assert by_code["sz000003"]["weight"] == pytest.approx(54.88, abs=0.01)
        assert by_code["sz000003"]["return_pct"] is None
        assert by_code["sz000003"]["contribution_pct"] is None
        assert result["missing"] == [{"code": "sz000003", "name": "丙公司", "reason": "缺少K线数据"}]
        assert [call["code"] for call in calls] == ["sh000300", "sh600001", "sz000002", "sz000003"]

    def test_all_holdings_missing_keeps_value_but_no_return(self, monkeypatch):
        series = {"sh000300": BASE_SERIES["sh000300"]}
        _install_klines(monkeypatch, series)
        result = portfolio_attribution(_positions(), _quotes(), benchmark="sh000300", period_days=DAYS)

        assert result["portfolio"] == {
            "return_pct": None,
            "value": pytest.approx(8200.0),
            "covered_value": 0.0,
            "coverage_pct": 0.0,
        }
        assert result["excess_return_pct"] is None
        assert result["conclusions_allowed"] is False
        assert "没有可计算区间收益的持仓" in result["note"]
        assert len(result["missing"]) == 3
        assert all(item["status"] == "missing_kline" for item in result["holdings"])

    def test_benchmark_missing_sets_return_and_excess_none(self, monkeypatch):
        series = dict(BASE_SERIES)
        series.pop("sh000300")
        _install_klines(monkeypatch, series)
        result = portfolio_attribution(_positions(), _quotes(), benchmark="sh000300", period_days=DAYS)

        assert result["benchmark"] == {"code": "sh000300", "return_pct": None, "status": "missing"}
        assert result["portfolio"]["return_pct"] == pytest.approx(5.12)
        assert result["excess_return_pct"] is None
        assert result["conclusions_allowed"] is False
        assert "基准 sh000300" in result["note"]
        # 基准缺失不影响持仓窗口与覆盖率的真实计算。
        assert result["start"] == "2026-01-05"
        assert result["end"] == "2026-01-08"
        assert result["portfolio"]["coverage_pct"] == pytest.approx(100.0)

    def test_short_and_invalid_windows_are_excluded(self, monkeypatch):
        series = {
            "sh000300": [100, 105],
            "sh600001": [10],  # 单根 K 线，无法构成区间
            "sz000002": [20, 22],
            "sz000003": [0, 45],  # 首根收盘价无效
        }
        _install_klines(monkeypatch, series)
        result = portfolio_attribution(_positions(), _quotes(), benchmark="sh000300", period_days=2)

        by_code = {item["code"]: item for item in result["holdings"]}
        assert by_code["sh600001"]["status"] == "insufficient_data"
        assert by_code["sz000002"]["status"] == "ok"
        assert by_code["sz000003"]["status"] == "invalid_price"
        assert result["portfolio"]["coverage_pct"] == pytest.approx(29.27)
        assert result["portfolio"]["covered_value"] == pytest.approx(2400.0)
        assert len(result["missing"]) == 2
        assert result["conclusions_allowed"] is False


class TestWeights:
    def test_quote_preferred_and_cost_fallback_sum_to_100(self, monkeypatch):
        series = {
            "sh000300": [100, 105],
            "sh600001": [10, 12],
            "sz000002": [20, 24],
        }
        _install_klines(monkeypatch, series)
        positions = [
            {"code": "sh600001", "name": "甲公司", "cost": 10.0, "quantity": 100},
            {"code": "sz000002", "name": "乙公司", "cost": 30.0, "quantity": 100},
        ]
        # 甲用实时价 20（而非成本 10），乙无报价退回成本 30。
        result = portfolio_attribution(
            positions,
            {"sh600001": {"price": 20.0}},
            benchmark="sh000300",
            period_days=2,
        )

        assert result["portfolio"]["value"] == pytest.approx(5000.0)
        weights = [item["weight"] for item in result["holdings"]]
        assert weights == [pytest.approx(40.0), pytest.approx(60.0)]
        assert sum(weights) == pytest.approx(100.0)

    def test_invalid_price_position_has_no_weight(self, monkeypatch):
        series = {
            "sh000300": [100, 105],
            "sh600001": [10, 12],
        }
        _install_klines(monkeypatch, series)
        positions = [
            {"code": "sh600001", "name": "甲公司", "cost": 10.0, "quantity": 100},
            {"code": "sz000002", "name": "乙公司", "cost": 0.0, "quantity": 100},
            {"code": "sz000003", "name": "丙公司", "cost": 10.0, "quantity": 0},
        ]
        result = portfolio_attribution(positions, {}, benchmark="sh000300", period_days=2)

        by_code = {item["code"]: item for item in result["holdings"]}
        assert by_code["sz000002"]["weight"] is None
        assert by_code["sz000002"]["status"] == "invalid_price"
        assert by_code["sz000003"]["weight"] is None
        assert by_code["sz000003"]["status"] == "invalid_price"
        assert result["portfolio"]["value"] == pytest.approx(1000.0)
        # 成本仅作基数，三只都没有可用报价。
        assert result["portfolio"]["coverage_pct"] == 0.0
        assert result["portfolio"]["return_pct"] is None
        assert not result["conclusions_allowed"]
        assert sum(item["weight"] for item in result["holdings"] if item["weight"] is not None) == (
            pytest.approx(100.0)
        )


class TestFormatter:
    def test_report_discloses_coverage_before_contributions(self, monkeypatch):
        result = _result(monkeypatch, BASE_SERIES)
        text = format_attribution_report(result)

        assert text.index("覆盖率") < text.index("| 代码 |")
        assert "覆盖率 100.00%" in text
        assert "缺口：无" in text
        assert "组合收益 +5.12%" in text
        assert "超额 +2.62%" in text
        assert text.splitlines()[-1] == "历史区间测算，不构成投资建议"
        _assert_two_decimal_percentages(text)

    def test_limited_report_lists_facts_and_pending_checks(self, monkeypatch):
        series = dict(BASE_SERIES)
        series.pop("sz000003")
        result = _result(monkeypatch, series)
        text = format_attribution_report(result)

        assert "覆盖率 45.12%" in text
        assert "缺口：" in text
        assert "sz000003 丙公司：缺少K线数据" in text
        assert "结论受限：" in text
        assert "事实：" in text
        assert "待核：" in text
        assert "贡献最大" not in text
        assert text.splitlines()[-1] == "历史区间测算，不构成投资建议"
        _assert_two_decimal_percentages(text)

    def test_limited_report_when_benchmark_missing(self, monkeypatch):
        series = dict(BASE_SERIES)
        series.pop("sh000300")
        result = _result(monkeypatch, series)
        text = format_attribution_report(result)

        assert "基准 sh000300 N/A（缺失）" in text
        assert "超额 N/A" in text
        assert "基准 sh000300 区间收益不可得" in text
        assert "待核：" in text


def _assert_two_decimal_percentages(text):
    tokens = re.findall(r"[+-]?\d+(?:\.\d+)?%", text)
    assert tokens
    assert all(re.fullmatch(r"[+-]?\d+\.\d{2}%", token) for token in tokens)
    assert all(math.isfinite(float(token.rstrip("%"))) for token in tokens)
