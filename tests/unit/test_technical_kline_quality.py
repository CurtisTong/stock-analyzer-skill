"""technical.py K 线域数据质量透出回归（2026-11-30 review §6.4 P1-17）。

修复前 JSON ``data_quality`` 用实时行情价伪造 K 线域（始终 ok），而同一次运行
RSI 已判 adjust=none / raw_adjust —— 降级信息在 JSON 层蒸发。
"""

from __future__ import annotations

import importlib.util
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


def _bars(adjust: str = "qfq", days: int = 60, last_day: str = "2026-11-27") -> list:
    bars = []
    for i in range(days):
        bars.append(
            {
                "day": last_day if i == days - 1 else f"2026-10-{i % 28 + 1:02d}",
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
    quality = tech_mod._build_kline_quality(_bars("qfq", last_day="2026-07-01"))
    assert quality["stale_days"] > 3
    assert "stale" in quality["degraded"]
