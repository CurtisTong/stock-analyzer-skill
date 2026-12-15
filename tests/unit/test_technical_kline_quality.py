"""technical.py K 线域数据质量透出回归（2026-11-30 review §6.4 P1-17）。

修复前 JSON ``data_quality`` 用实时行情价伪造 K 线域（始终 ok），而同一次运行
RSI 已判 adjust=none / raw_adjust —— 降级信息在 JSON 层蒸发。
"""

from __future__ import annotations

import importlib.util
from datetime import date, timedelta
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


def _bars(adjust: str = "qfq", days: int = 60, last_day: str | None = None) -> list:
    """构造一段连续日线的 K 线序列，最后一根落在 ``last_day``（默认今天）。

    陈旧度由 ``stale_trading_days`` 对照**当天**计算，所以这里不能用写死的日期：
    写死会让「fresh 用例」随时间推移必然失败（2026-11-27 版本在 11-30 之后即失效）。
    默认取今天，等价于「数据是最新的」；需要陈旧场景时由调用方显式传入更早的日期。
    """
    last = date.fromisoformat(last_day) if last_day else date.today()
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
    stale_day = (date.today() - timedelta(days=90)).isoformat()
    quality = tech_mod._build_kline_quality(_bars("qfq", last_day=stale_day))
    assert quality["stale_days"] > 3
    assert "stale" in quality["degraded"]
