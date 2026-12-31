"""A2 板块多周期主题强度（启动/主升/退潮）离线单元测试。"""

from __future__ import annotations

import json
import sys
from datetime import date

import pytest

from business.theme_strength import (
    analyze_theme_strength,
    calc_period_return,
    classify_theme_stage,
    render_theme_strength_markdown,
)


def _linear_series(start: float, end: float, n: int = 25) -> tuple[list[str], list[float]]:
    dates = [f"2026-12-{i + 1:02d}" for i in range(n)]
    step = (end - start) / max(n - 1, 1)
    closes = [round(start + step * i, 4) for i in range(n)]
    return dates, closes


def test_classify_theme_stage_all_branches():
    assert classify_theme_stage(4.2, 12.0, 5.5) == "主升"
    assert classify_theme_stage(2.0, 4.0, 1.2) == "启动/延续"
    assert classify_theme_stage(-4.5, -8.0, -6.0) == "退潮"
    assert classify_theme_stage(1.5, -5.0, -4.0) == "超跌反弹"
    assert classify_theme_stage(0.3, 1.0, -0.5) == "震荡"
    assert classify_theme_stage(None, 5.0, 1.0) == "数据不足"


def test_calc_period_return_handles_edge_cases():
    assert calc_period_return([100.0, 110.0], 1) == pytest.approx(10.0)
    assert calc_period_return([100.0], 1) is None
    assert calc_period_return([0.0, 10.0], 1) is None


def test_analyze_theme_strength_with_etf_proxy_fallback():
    # 基准沪深 300 20 日平盘（0%）
    b_dates, b_closes = _linear_series(100.0, 100.0, 25)
    # 半导体：同花顺成功，近 20 日大涨 15%、5 日大涨 → 主升
    semi_dates, semi_closes = _linear_series(100.0, 120.0, 25)
    # 银行：同花顺失败 → 自动降级到代理 ETF sh512800，近 20 日下跌且 5 日下跌 → 退潮
    bank_dates, bank_closes = _linear_series(100.0, 80.0, 25)

    def _fake_ths(sec: str, _s: str, _e: str):
        if sec == "半导体":
            return semi_dates, semi_closes
        raise RuntimeError("ths timeout")

    def _fake_kline(code: str, _n: int):
        if code == "sh000300":
            return b_dates, b_closes, "sina"
        if code == "sh512800":
            return bank_dates, bank_closes, "tencent"
        return [], [], ""

    report = analyze_theme_strength(
        ["半导体", "银行", "不存在的冷门概念"],
        as_of=date(2026, 12, 30),
        ths_fetcher=_fake_ths,
        kline_fetcher=_fake_kline,
    )
    dq = report["data_quality"]
    assert dq["status"] == "partial"
    assert dq["coverage"] == "2/3"
    assert dq["benchmark_ok"] is True
    assert dq["degraded_sectors"] == ["银行"]
    assert dq["missing_sectors"] == ["不存在的冷门概念"]
    assert dq["conclusions_allowed"] is False

    by_sec = {r["sector"]: r for r in report["rows"]}
    assert by_sec["半导体"]["stage"] == "主升"
    assert by_sec["半导体"]["source"] == "ths_industry"
    assert by_sec["银行"]["stage"] == "退潮"
    assert by_sec["银行"]["fallback_used"] is True
    assert by_sec["银行"]["proxy_etf"] == "sh512800"
    assert by_sec["不存在的冷门概念"]["stage"] == "数据不足"

    rendered = render_theme_strength_markdown(report)
    assert "[数据完整性]" in rendered
    assert "半导体" in rendered
    assert "不构成投资建议" in rendered
    assert "ETF代理降级: 银行" in rendered


def test_analyze_theme_strength_etf_proxy_only_blocks_conclusions():
    """全部板块都走 ETF 代理降级（无缺失、基准正常）时仍不给方向性结论。"""
    b_dates, b_closes = _linear_series(100.0, 100.0, 25)
    bank_dates, bank_closes = _linear_series(100.0, 80.0, 25)

    def _fake_ths(_sec: str, _s: str, _e: str):
        raise RuntimeError("ths timeout")

    def _fake_kline(code: str, _n: int):
        if code == "sh000300":
            return b_dates, b_closes, "sina"
        if code == "sh512800":
            return bank_dates, bank_closes, "tencent"
        return [], [], ""

    report = analyze_theme_strength(
        ["银行"],
        as_of=date(2026, 12, 30),
        ths_fetcher=_fake_ths,
        kline_fetcher=_fake_kline,
    )
    dq = report["data_quality"]
    assert dq["status"] == "degraded"
    assert dq["coverage"] == "1/1"
    assert dq["benchmark_ok"] is True
    assert dq["degraded_sectors"] == ["银行"]
    assert dq["conclusions_allowed"] is False
    assert report["rows"][0]["stage"] == "退潮"
    assert report["rows"][0]["fallback_used"] is True


def test_analyze_theme_strength_all_ths_ok_allows_conclusions():
    """主源全部成功、基准正常时才允许方向性结论。"""
    dates, closes = _linear_series(100.0, 120.0, 25)
    report = analyze_theme_strength(
        ["半导体"],
        as_of=date(2026, 12, 30),
        ths_fetcher=lambda _sec, _s, _e: (dates, closes),
        kline_fetcher=lambda _code, _n: (dates, closes, "sina"),
    )
    dq = report["data_quality"]
    assert dq["status"] == "ok"
    assert dq["conclusions_allowed"] is True


def test_sector_summary_cli_multi_horizon_json(monkeypatch, capsys):
    import sector_summary
    import business.theme_strength as ts_mod

    b_dates, b_closes = _linear_series(100.0, 100.0, 25)
    s_dates, s_closes = _linear_series(100.0, 118.0, 25)
    real_analyze = ts_mod.analyze_theme_strength

    def _fake_analyze(sectors=None, days=45):
        return real_analyze(
            sectors,
            days=days,
            as_of=date(2026, 12, 30),
            ths_fetcher=lambda sec, _s, _e: (s_dates, s_closes),
            kline_fetcher=lambda code, _n: (b_dates, b_closes, "sina"),
        )

    monkeypatch.setattr(ts_mod, "analyze_theme_strength", _fake_analyze)
    monkeypatch.setattr(sys, "argv", ["sector_summary.py", "--multi-horizon", "--sectors", "半导体", "-j"])
    sector_summary.main()
    out = json.loads(capsys.readouterr().out)
    assert out["data_quality"]["status"] == "ok"
    assert out["rows"][0]["sector"] == "半导体"
    assert out["rows"][0]["stage"] == "主升"
