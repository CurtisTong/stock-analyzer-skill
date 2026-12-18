"""专家技术面维度统一消费 technical 原始特征子项的回归测试。

背景：
- 此前 experts_cli 只给专家传 trend/rsi/macd_signal 三个简化标量，且未传
  kline_data；动量派/赵老哥/索罗斯/作手新一/徐翔的技术面维度在真实 CLI 路径
  退化为固定分或近似档位。
- 现在 stock_data 携带 technical.py -j 的 features，专家按各自哲学消费同一份
  原始特征（ma_system/macd/rsi/volume/patterns/breakout/limit_analysis），
  无 technical_features 时仍走 legacy 路径保持向后兼容。
"""

from __future__ import annotations

from experts.scoring import (
    momentum_trader,
    risk_manager,
    soros,
    xu_xiang,
    zhao_laoge,
    zuoshou_xinyi,
)
from experts.scoring._technical import (
    has_technical_features,
    technical_dimension_score,
    technical_snapshot,
)
from experts.scoring.availability import SIGNAL_PRICE_VOLUME, available_signals


def _base_data(**extra):
    data = {
        "code": "SH600519",
        "quote": {
            "pe": 20.0,
            "pb": 3.0,
            "price": 13.0,
            "circulating_cap": 100.0,
            "name": "测试股票",
        },
        "finance": {"roe": 15.0, "net_profit_yoy": 20.0, "debt_ratio": 40.0, "eps": 1.0},
        "market_features": {
            "limit_up_count": 50,
            "limit_down_count": 5,
            "advance_ratio": 0.55,
            "break_rate": 0.2,
            "limit_up_30d_count": None,
            "sector_limit_up_count": None,
        },
    }
    data.update(extra)
    return data


def _bullish_tech_features() -> dict:
    return {
        "ma_system": {
            "ma5": 13.0,
            "ma10": 12.5,
            "ma20": 12.0,
            "ma60": 11.0,
            "ma120": 10.0,
            "alignment": "多头排列",
        },
        "macd": {
            "macd_bar": 0.5,
            "signal": 1,
            "bar_trend": "红柱放大",
            "divergence": "底背离(看涨)",
        },
        "rsi": {
            "rsi": 58.0,
            "signal": 0,
            "zone": "neutral",
            "divergence": None,
            "trend_pullback": False,
        },
        "kdj": {"k": 75, "d": 70, "j": 85, "signal": "金叉"},
        "bollinger": {"position": 0.8, "bandwidth_desc": "正常带宽"},
        "volume": {
            "volume_ratio": 1.6,
            "volume_price_signal": 1,
            "shrink_signal": 0,
            "volume_price": "放量上涨(资金介入)",
        },
        "patterns": [{"date": "2026-12-18", "type": "阳包阴(看涨吞没)", "position": "T-1~0"}],
        "local_patterns": {"patterns": [{"name": "老鸭头", "type": "看涨", "confidence": "高"}]},
        "breakout": {"status": "突破确认(放量)", "resistance": 12.5, "volume_ratio": 1.6},
        "limit_analysis": {
            "board_status": "正常交易",
            "limit_streak": 0,
            "limit_up_30d_count": 2,
            "streak_type": "无连板",
        },
        "support_resistance": {"nearest_support": 11.5, "nearest_resistance": 14.0},
        "breakdown": False,
        "wave": "上升浪(高点抬高+低点抬高)",
    }


def _bearish_tech_features() -> dict:
    return {
        "ma_system": {
            "ma5": 9.0,
            "ma10": 9.5,
            "ma20": 10.0,
            "ma60": 11.0,
            "ma120": 12.0,
            "alignment": "空头排列",
        },
        "macd": {"macd_bar": -0.5, "signal": -1, "bar_trend": "绿柱放大", "divergence": None},
        "rsi": {"rsi": 25.0, "signal": 1, "zone": "oversold", "divergence": None, "trend_pullback": False},
        "kdj": {"k": 20, "d": 30, "j": 0, "signal": "死叉+超卖"},
        "bollinger": {"position": 0.1, "bandwidth_desc": "正常带宽"},
        "volume": {
            "volume_ratio": 1.8,
            "volume_price_signal": -1,
            "shrink_signal": 0,
            "volume_price": "放量下跌(主力出货)",
        },
        "patterns": [{"date": "2026-12-18", "type": "阴包阳(看跌吞没)", "position": "T-1~0"}],
        "local_patterns": {"patterns": [{"name": "断头铡刀", "type": "看跌", "confidence": "高"}]},
        "breakout": {"status": "未突破", "resistance": 14.0},
        "limit_analysis": {
            "board_status": "正常交易",
            "limit_streak": 0,
            "limit_up_30d_count": 0,
            "streak_type": "无连板",
        },
        "support_resistance": {"nearest_support": 9.5, "nearest_resistance": 14.0},
        "breakdown": True,
        "wave": "下跌浪(高点降低+低点降低)",
    }


class TestTechnicalSnapshot:
    def test_snapshot_extracts_canonical_subitems(self):
        data = _base_data(technical_features=_bullish_tech_features())
        snap = technical_snapshot(data)
        assert snap["available"] is True
        assert snap["trend"] == 1
        assert snap["ma_alignment"] == "多头排列"
        assert snap["ma"]["ma20"] == 12.0
        assert snap["macd_signal"] == 1
        assert snap["macd_cross"] == 1
        assert snap["volume_signal"] == 1
        assert snap["volume_ratio"] == 1.6
        assert snap["has_bullish_reversal_pattern"] is True
        assert snap["limit_up_30d_count"] == 2
        assert "突破确认" in snap["breakout_status"]

    def test_no_technical_features_falls_back(self):
        data = _base_data(kline_features={"trend": 1})
        assert has_technical_features(data) is False
        assert technical_snapshot(data)["available"] is False

    def test_availability_accepts_technical_features_only(self):
        data = _base_data(technical_features=_bullish_tech_features())
        assert SIGNAL_PRICE_VOLUME in available_signals(data)


class TestCanonicalTechnicalDimension:
    def test_generic_score_prefers_technical_features_over_legacy_scalars(self):
        """technical_features 与旧 kline_features 方向相反时以 technical 为准。"""
        data = _base_data(
            technical_features=_bullish_tech_features(),
            # 旧标量故意给极端看空：若被误用会得 50-20-15-10=5
            kline_features={"trend": -1, "rsi": 90, "macd_signal": -1},
        )
        # 50 + 20(趋势) + 5(RSI 30~70) + 10(MACD>0) = 85
        assert technical_dimension_score(data) == 85.0

    def test_risk_manager_uses_canonical_technical(self):
        data = _base_data(
            technical_features=_bullish_tech_features(),
            kline_features={"trend": -1, "rsi": 90, "macd_signal": -1},
        )
        dims = risk_manager.score(data)
        assert dims["技术面"] == 85.0

    def test_legacy_fallback_still_works(self):
        data = _base_data(kline_features={"trend": -1, "rsi": 90, "macd_signal": -1})
        assert technical_dimension_score(data) == 5.0


class TestMomentumTraderCanonical:
    def test_bullish_versus_bearish_uses_ma_and_volume(self):
        bull = momentum_trader.score(
            _base_data(technical_features=_bullish_tech_features(), quote={"price": 13.0, "name": "测试"})
        )["技术面"]
        bear = momentum_trader.score(
            _base_data(
                technical_features=_bearish_tech_features(),
                quote={"price": 8.0, "name": "测试"},
            )
        )["技术面"]
        assert bull == 100
        assert bear == 0

    def test_production_path_no_longer_blind_without_kline_data(self):
        """旧 CLI 无 kline_data 时动量派技术面恒约 50/55；canonical 路径应能区分多空。"""
        bull = momentum_trader.score(_base_data(technical_features=_bullish_tech_features()))["技术面"]
        bear = momentum_trader.score(
            _base_data(
                technical_features=_bearish_tech_features(),
                quote={"price": 8.0, "name": "测试"},
            )
        )["技术面"]
        assert bull - bear >= 50


class TestZhaoLaogeCanonical:
    def test_ma_order_from_technical_features(self):
        bull = zhao_laoge.score(_base_data(technical_features=_bullish_tech_features()))["技术面"]
        bear = zhao_laoge.score(
            _base_data(technical_features=_bearish_tech_features(), quote={"price": 8.0})
        )["技术面"]
        assert bull == 100
        assert bear == 0

    def test_legacy_kline_data_path_unchanged(self):
        closes = [100 + i for i in range(20)]
        data = _base_data(
            quote={"circulating_cap": 100},
            kline_data={"closes": closes, "volumes": [1000] * 20},
            kline_features={"trend": 1},
        )
        assert zhao_laoge.score(data)["技术面"] == 100


class TestSorosCanonical:
    def test_canonical_trend_macd_volume(self):
        bull = soros.score(_base_data(technical_features=_bullish_tech_features()))["技术面"]
        bear = soros.score(
            _base_data(technical_features=_bearish_tech_features(), quote={"price": 8.0})
        )["技术面"]
        assert bull == 100
        assert bear == 0


class TestZuoshouXinyiCanonical:
    def test_shrink_plus_reversal_pattern(self):
        data = _base_data(technical_features=_bullish_tech_features())
        data["technical_features"]["volume"]["volume_ratio"] = 0.4
        data["technical_features"]["volume"]["shrink_signal"] = 1
        assert zuoshou_xinyi.score(data)["技术面"] == 100

    def test_shrink_without_reversal(self):
        feat = _bullish_tech_features()
        feat["patterns"] = []
        feat["local_patterns"] = {"patterns": []}
        feat["volume"]["volume_ratio"] = 0.4
        feat["volume"]["shrink_signal"] = 1
        assert zuoshou_xinyi.score(_base_data(technical_features=feat))["技术面"] == 60

    def test_missing_technical_data_neutral_legacy(self):
        data = _base_data()
        assert zuoshou_xinyi.score(data)["技术面"] == 40

    def test_missing_volume_data_neutral_even_with_patterns(self):
        feat = _bullish_tech_features()
        feat["volume"] = {}
        assert zuoshou_xinyi.score(_base_data(technical_features=feat))["技术面"] == 40


class TestXuXiangCanonical:
    def test_limit_up_count_from_technical_limit_analysis(self):
        data = _base_data(
            technical_features=_bullish_tech_features(),
            market_features={"limit_up_30d_count": None},
        )
        assert xu_xiang.score(data)["技术面"] == 100

    def test_zero_limit_up_marks_weak(self):
        data = _base_data(
            technical_features=_bearish_tech_features(),
            market_features={"limit_up_30d_count": None},
        )
        assert xu_xiang.score(data)["技术面"] == 0


class TestGenericFallbackCanonical:
    def test_score_expert_fallback_uses_canonical_technical(self):
        from experts.scoring import score_expert
        from experts.types import ExpertProfile

        profile = ExpertProfile(
            name="test",
            display_name="测试",
            group="long_term",
            style="test",
            horizon="年",
            core_signal="技术面",
            weights={"技术面": 100.0},
        )
        data = _base_data(
            technical_features=_bullish_tech_features(),
            kline_features={"trend": -1, "rsi": 90, "macd_signal": -1},
        )
        assert score_expert(profile, data)["score"] == 85.0


class TestLimitAnalysisCount:
    def test_limit_up_30d_count_exposed_for_experts(self):
        from technical.astock import limit_analysis

        records = []
        close = 10.0
        for i in range(10):
            records.append(
                {
                    "day": f"2026-12-{i + 1:02d}",
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "volume": 1000,
                }
            )
        # 最后两根连续涨停（主板 +10%），应计入 limit_up_30d_count=2 且连板 2
        for i in range(2):
            prev = close
            close = round(prev * 1.10, 2)
            records.append(
                {
                    "day": f"2026-12-{11 + i:02d}",
                    "open": prev,
                    "high": close,
                    "low": prev,
                    "close": close,
                    "volume": 2000,
                }
            )

        result = limit_analysis(records, "主板", {"limit_up": 0, "limit_down": 0})
        assert result is not None
        assert result["limit_up_30d_count"] == 2
        assert result["limit_streak"] == 2


class TestExpertsCliWiring:
    def test_build_stock_data_passes_full_technical_features(self, monkeypatch):
        import importlib

        cli = importlib.import_module("scripts.dev.experts_cli")
        features = _bullish_tech_features()

        def fake_fetch(cmd, timeout=60):
            name = cmd[1].split("/")[-1]
            if name == "quote.py":
                return [{"pe": 20.0, "pb": 3.0, "price": 13.0, "name": "测试", "circulating_cap": 100}]
            if name == "finance.py":
                return {"SH600519": [{"roe": 15.0, "net_profit_yoy": 20.0, "debt_ratio": 40.0}]}
            if name == "technical.py":
                return {"features": features, "score": {"score": 80.0, "grade": "偏多(强)"}}
            if name == "market_anchor.py":
                return {"breadth": {"limit_up_count": 50, "advance_ratio": 0.55}}
            return {}

        monkeypatch.setattr(cli, "fetch_json", fake_fetch)
        stock_data, _raw_meta = cli.build_stock_data("sh600519")

        assert stock_data["technical_features"] == features
        # 旧字段保留（向后兼容）
        assert stock_data["kline_features"]["trend"] == 1
        assert stock_data["kline_features"]["rsi"] == 58.0
        assert stock_data["kline_features"]["macd_signal"] == 1
        # 专家评分可直接消费
        assert momentum_trader.score(stock_data)["技术面"] == 100
