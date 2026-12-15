"""RSI quality 停牌/缺失交易日标记测试。"""

from technical.rsi import _quality
from config.rsi import get_rsi_config


def _bars(days):
    return [{"day": d, "close": 10.0, "adjust": "qfq"} for d in days]


def test_suspension_gap_detected():
    cfg = get_rsi_config()
    # 2025-08-29(周五) → 2025-09-08(周一)，中间 09-01~09-05 共 5 个交易日
    quality = _quality([10.0, 11.0], _bars(["2025-08-29", "2025-09-08"]), cfg)
    assert quality["gap_days"] == 5
    assert quality["max_gap_days"] == 5
    assert quality["suspended"] is True
    assert "suspension_gap" in quality["degraded"]


def test_long_holiday_without_new_year_table_not_false_positive():
    cfg = get_rsi_config()
    # 2024 年节假日表未覆盖：2024-09-30 → 2024-10-08 不能判为停牌缺口
    quality = _quality([10.0, 11.0], _bars(["2024-09-30", "2024-10-08"]), cfg)
    assert quality["gap_days"] == 0
    assert quality["suspended"] is False
    assert "suspension_gap" not in quality["degraded"]


def test_single_day_gap_not_degraded():
    cfg = get_rsi_config()
    # 2025-09-01(周一) → 2025-09-03(周三)，缺 09-02 一个交易日
    quality = _quality([10.0, 11.0], _bars(["2025-09-01", "2025-09-03"]), cfg)
    assert quality["gap_days"] == 1
    assert quality["suspended"] is True
    assert "suspension_gap" not in quality["degraded"]


def test_no_bars_keeps_zero_gap():
    quality = _quality([10.0, 11.0], None, get_rsi_config())
    assert quality["gap_days"] == 0
    assert quality["suspended"] is False
