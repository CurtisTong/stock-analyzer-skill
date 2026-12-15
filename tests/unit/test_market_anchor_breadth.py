"""市场锚定的宽度降级回归测试，保留真实的判定和渲染链路。"""

import pytest

import market_anchor as anchor


def _analyze(monkeypatch, breadth, *, strong=True):
    quote = {"price": 11 if strong else 9, "change_pct": 1 if strong else -1}
    volumes = [1000] * 5 + [2000] * 5
    kline = {"ma20": 10, "volumes": volumes if strong else volumes[::-1]}
    monkeypatch.setattr(anchor, "_fetch_index_snapshot", lambda code: quote)
    monkeypatch.setattr(anchor, "_fetch_index_kline", lambda code: kline)
    monkeypatch.setattr(anchor.market_breadth, "get_market_breadth", lambda: breadth)
    monkeypatch.setattr(anchor, "_compute_multi_timeframe", lambda code: None)
    monkeypatch.setattr(anchor, "_fetch_macro_anchor", lambda: None)
    monkeypatch.setattr(anchor, "_fetch_liquidity_volatility", lambda stock, code: None)
    monkeypatch.setattr(anchor, "_LAST_BREADTH_REASON", None)
    return anchor.analyze(fetch_sector=False, fetch_portfolio=False, fetch_rotation=False, fetch_northbound=False)


@pytest.mark.parametrize("strong", [True, False])
def test_missing_limits_keep_direction_and_lower_confidence(monkeypatch, strong):
    up, down = (4500, 500) if strong else (500, 4500)
    result = _analyze(
        monkeypatch,
        {
            "up_count": up,
            "down_count": down,
            "up_ratio": up / down,
            "limit_up_count": None,
            "limit_down_count": None,
            "_degraded": True,
            "_degraded_reason": "涨跌停接口超时",
        },
        strong=strong,
    )
    assert result["regime"] == ("bull" if strong else "bear")
    assert result["regime_confidence"] == "low"
    assert result["breadth"]["advance_ratio"] == (0.9 if strong else 0.1)
    assert result["breadth_degraded_reason"] == "涨跌停接口超时"
    assert result["data_quality"]["degraded_fields"] == ["breadth.limit_up_count", "breadth.limit_down_count"]
    assert result["emotion_phase"] == (
        anchor.market_breadth.STATE_BIAS_STRONG if strong else anchor.market_breadth.STATE_BIAS_WEAK
    )


@pytest.mark.parametrize(
    "limits, missing, expected, visible",
    [
        ({"limit_up_count": 12}, "limit_down_count", "bear", "涨停 12 家"),
        ({"limit_up_count": None, "limit_down_count": 80}, "limit_up_count", "panic", "跌停 80 家"),
    ],
)
def test_partial_limits_without_degradation_flag(monkeypatch, limits, missing, expected, visible):
    breadth = {"up_count": 500, "down_count": 4500, "up_ratio": 0.11, **limits}
    result = _analyze(monkeypatch, breadth, strong=False)
    assert result["regime"] == expected
    assert result["regime_confidence"] == "low"
    assert result["breadth"][missing] is None
    assert result["data_quality"]["degraded_fields"] == [f"breadth.{missing}"]
    markdown = anchor.to_markdown(result)
    assert visible in markdown
    assert "不可用" in markdown and "None" not in markdown and " 0 家" not in markdown


def test_weak_breadth_still_prevents_bull_when_limits_are_absent(monkeypatch):
    result = _analyze(monkeypatch, {"up_count": 500, "down_count": 4500, "up_ratio": 0.11})
    assert result["regime"] == "sideways"
    assert result["regime_confidence"] == "low"
    assert result["data_quality"]["breadth_ok"] is False
    assert result["emotion_phase"] == anchor.market_breadth.STATE_BIAS_WEAK


@pytest.mark.parametrize("up, down", [(70, 0), (0, 5)])
def test_observed_zero_is_valid(monkeypatch, up, down):
    result = _analyze(
        monkeypatch,
        {
            "up_count": 4000,
            "down_count": 1000,
            "up_ratio": 4,
            "limit_up_count": up,
            "limit_down_count": down,
        },
    )
    assert result["regime_confidence"] == "high"
    assert result["data_quality"]["degraded_fields"] == []
    assert f"涨停 {up} 家 / 跌停 {down} 家" in anchor.to_markdown(result)


def test_flagged_zero_placeholders_are_unavailable(monkeypatch):
    result = _analyze(
        monkeypatch,
        {
            "up_count": 4000,
            "down_count": 1000,
            "up_ratio": 4,
            "limit_up_count": 0,
            "limit_down_count": 0,
            "_degraded": True,
        },
    )
    assert result["regime"] == "bull" and result["regime_confidence"] == "low"
    assert result["breadth"]["limit_up_count"] is None
    assert result["breadth"]["limit_down_count"] is None
    assert " 0 家" not in anchor.to_markdown(result)


def test_unavailable_breadth_keeps_price_and_volume_fallback(monkeypatch):
    result = _analyze(monkeypatch, anchor.market_breadth._default_result(), strong=False)
    assert result["breadth"] is None and result["breadth_degraded_reason"]
    assert result["regime"] == "bear" and result["regime_confidence"] == "low"
    assert "MA20/量比退化判定" in result["regime_reason"]
    assert "宽度收窄" not in result["regime_reason"]
    assert "breadth" in result["data_quality"]["degraded_fields"]
    assert result["emotion_phase"] is None
