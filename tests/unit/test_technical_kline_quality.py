"""technical.py K 线域数据质量透出回归（2026-11-30 review §6.4 P1-17）。

修复前 JSON ``data_quality`` 用实时行情价伪造 K 线域（始终 ok），而同一次运行
RSI 已判 adjust=none / raw_adjust —— 降级信息在 JSON 层蒸发。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date, timedelta
from functools import partial
from pathlib import Path

import pytest

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
TECH = PKG_ROOT / "scripts" / "technical.py"


@pytest.fixture(scope="module")
def tech_mod():
    spec = importlib.util.spec_from_file_location("technical_cli", TECH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(autouse=True)
def _market_time(freeze_time):
    freeze_time("2026-12-15 15:30:00")


def _bars(adjust: str = "qfq", days: int = 60, last_day: str = "2026-12-15") -> list:
    """以固定检查日为基准构造连续日线。"""
    last = date.fromisoformat(last_day)
    bars = []
    for i in range(days):
        bars.append(
            {
                "day": (last - timedelta(days=days - 1 - i)).isoformat(),
                "open": 10.0,
                "high": 10.5,
                "low": 9.5,
                "close": 10.2,
                "volume": 1000,
                "source": "eastmoney" if adjust == "qfq" else "sina",
                "adjust": adjust,
            }
        )
    return bars


def test_build_kline_quality_qfq_fresh_is_clean(tech_mod):
    quality = tech_mod._build_kline_quality(_bars("qfq"))
    assert quality["adjust"] == "qfq"
    assert quality["degraded"] == []
    assert quality["count"] == 60


def test_build_kline_quality_raw_adjust_is_degraded(tech_mod):
    quality = tech_mod._build_kline_quality(_bars("none"))
    assert quality["adjust"] == "none"
    assert "raw_adjust" in quality["degraded"]


def test_build_kline_quality_unknown_adjust_is_degraded(tech_mod):
    quality = tech_mod._build_kline_quality(_bars(""))
    assert quality["adjust"] == "unknown"
    assert "unknown_adjust" in quality["degraded"]


def test_build_kline_quality_stale_uses_last_bar(tech_mod):
    """陈旧度必须看最后一根（最新）K 线，不能看最旧一根。"""
    quality = tech_mod._build_kline_quality(_bars("qfq", last_day="2026-12-09"))
    assert quality["stale_days"] > 3
    assert "stale" in quality["degraded"]


@pytest.mark.parametrize("problem", ["mixed_adjust", "date_order", "invalid_date", "invalid_ohlcv"])
def test_cli_rejects_bad_daily_series_before_scoring(tech_mod, monkeypatch, capsys, problem):
    bars = _bars(last_day="2026-12-15")
    if problem == "mixed_adjust":
        bars[-1].update(adjust="none", source="sina")
    elif problem == "date_order":
        bars[20]["day"] = bars[19]["day"]
    elif problem == "invalid_date":
        bars[-1]["day"] = "2026-02-31"
    else:
        bars[-1].update(adjust="none", volume=0)

    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(tech_mod, "fetch_kline", lambda *a: bars)
    monkeypatch.setattr(tech_mod, "fetch_batch", lambda *a: [{"price": 10}])
    monkeypatch.setattr(tech_mod, "_compute_all", lambda *a: pytest.fail("降级日线不应进入指标计算"))
    monkeypatch.setattr(tech_mod, "composite_score", lambda *a, **kw: pytest.fail("降级日线不应评分"))
    monkeypatch.setattr(sys, "argv", ["technical.py", "sh600000", "-j"])
    tech_mod.main()
    out = json.loads(capsys.readouterr().out)
    assert out["score"] is None and out["features"] == {}
    assert out["data_quality"]["degraded_domains"] == ["kline"]
    assert not out["data_quality"]["conclusions_allowed"]
    meta = out["meta"]
    assert problem in meta["kline_degraded"]
    if problem in ("mixed_adjust", "invalid_ohlcv"):
        assert meta["kline_adjust"] == "mixed" and "raw_adjust" in meta["kline_degraded"]
        assert meta["kline_quality"]["count"] == 60
        assert meta["kline_count"] == (59 if problem == "invalid_ohlcv" else 60)
    monkeypatch.setattr(sys, "argv", ["technical.py", "sh600000", "--quick"])
    tech_mod.main()
    text = capsys.readouterr().out
    assert meta["kline_quality"]["reason"] in text and "暂停技术判断" in text
    assert "None" not in text


def test_intraday_bars_may_repeat_a_calendar_date(tech_mod, monkeypatch):
    bars = _bars(days=2)
    bars[0]["day"] = "2026-12-15 10:30:00"
    bars[1]["day"] = "2026-12-15 11:30:00"
    monkeypatch.setattr(tech_mod, "stale_trading_days", partial(tech_mod.stale_trading_days, today=date(2026, 12, 15)))
    assert tech_mod._build_kline_quality(bars, scale=60)["degraded"] == []


def test_validated_fallback_kline_keeps_score(tech_mod, monkeypatch, capsys):
    """备用源 K 线通过复权/新鲜度校验时，只披露 fallback_domains，不拦截技术结论。"""
    bars = _bars(last_day="2026-12-15")
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(tech_mod, "fetch_kline", lambda *a: bars)
    monkeypatch.setattr(tech_mod, "fetch_batch", lambda *a: [{"price": 10.0, "source": "tencent"}])
    monkeypatch.setattr(
        "common.data_quality._chain_events",
        lambda domain, code=None: (
            [{"provider": "eastmoney", "name": "东财", "event": "error", "detail": "NetworkError"}]
            if domain == "kline"
            else []
        ),
    )
    monkeypatch.setattr(sys, "argv", ["technical.py", "sh600000", "-j"])
    tech_mod.main()
    out = json.loads(capsys.readouterr().out)
    assert out["data_quality"]["status"] == "ok"
    assert out["data_quality"]["fallback_domains"] == ["kline"]
    assert out["data_quality"]["degraded_domains"] == []
    assert out["data_quality"]["conclusions_allowed"] is True
    assert out["score"] is not None and out["features"]
