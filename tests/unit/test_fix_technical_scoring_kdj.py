"""2026-11-27 审查 P1 回归测试：技术评分接线（/stock 与 /stock-technical 一致性）。

覆盖：
6. ``/stock`` 丢弃已算出的缠论/涨跌停/本土战法结果 → features 缺
   ``chan_theory``/``limit_analysis``/``local_patterns``/``chip``，scoring 归中性 50，
   与 /stock-technical 完整路径评分相差 13.8 分且跨档。
7. KDJ 高位金叉（``金叉+超买``）落进普通金叉分支拿 0.8，与 kdj.py 声明的 *0.3 不符。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

CHAN = {
    "valid": True,
    "maidian": {"buy_points": [{"type": "一买"}]},
    "beichi": {"trend_beichi": "底背驰(看涨)", "range_beichi": []},
}
LIMIT = {"streak_type": "二板(连板确认)", "board_status": "封涨停", "streak_volume": "缩量加速"}
LOCAL = {"patterns": [{"name": "老鸭头", "type": "看涨", "confidence": "高", "metrics": {}}], "count": 1}


def _technical_features() -> dict:
    return {
        "ma": "多头排列",
        "macd_signal": 1,
        "macd_bar_trend": "放大",
        "macd_divergence": "",
        "kdj": "金叉",
        "boll_position": 0.6,
        "rsi": 55,
        "volume_signal": 1,
        "patterns": [],
        "bamboo": {},
        "ma_stop_buy": {},
        "limit_analysis": LIMIT,
        "local_patterns": LOCAL,
    }


def _result() -> dict:
    return {
        "technical": _technical_features(),
        "chan": CHAN,
        "profile": {"type": "普通股", "industry": "化工"},
        "finance": {"net_profit_yoy": 20.0, "eps": 1.0, "roe": 10.0},
    }


def _quote_dict() -> dict:
    return {"price": 10.0, "pe": 15.0, "pb": 2.0}


class TestStockPathFeatureWiring:
    """P1：/stock 的 features 必须带上已算出的 chan/limit/local。"""

    @pytest.fixture()
    def capture(self, monkeypatch):
        import technical
        from technical.scoring import composite_score as real_score

        box: dict = {}

        def fake_composite(features, **kwargs):
            box["features"] = features
            return real_score(features, **kwargs)

        # _calculate_composite_score 内部 `from technical import composite_score`，
        # 因此 patch 包属性即可截获真实传入 scoring 的 features。
        monkeypatch.setattr(technical, "composite_score", fake_composite)
        monkeypatch.setattr(
            "technical.scoring.detect_market_environment",
            lambda *args, **kwargs: {"state": "震荡", "confidence": "中"},
        )
        return box, real_score

    def test_features_contain_chan_limit_and_local(self, capture):
        import business.stock_analysis as sa

        box, _real_score = capture
        index_quote = SimpleNamespace(to_dict=lambda: {"price": 3000.0, "change_pct": 0.5})

        sa._calculate_composite_score(_result(), _quote_dict(), index_quote=index_quote)

        features = box["features"]
        # 旧实现：没有 chan_theory/limit_analysis/local_patterns 三个键
        assert features["chan_theory"] is CHAN
        assert features["limit_analysis"] is LIMIT
        assert features["local_patterns"] is LOCAL
        # chip 需要额外网络数据，/stock 显式省略（_score_chip({}) → 中性 50）
        assert "chip" not in features

    def test_complete_path_score_not_degraded_to_neutral(self, capture):
        """完整信号集与"旧稀疏路径"的分差必须真实存在；新路径应贴近完整路径。"""
        import business.stock_analysis as sa

        box, real_score = capture
        index_quote = SimpleNamespace(to_dict=lambda: {"price": 3000.0, "change_pct": 0.5})

        score = sa._calculate_composite_score(_result(), _quote_dict(), index_quote=index_quote)
        features = box["features"]

        complete = real_score(features, stock_type="普通股", market_state="震荡")
        # 模拟修复前的 /stock：缺 chan/limit/local → scoring 归一成中性 50
        sparse_features = {
            key: value
            for key, value in features.items()
            if key not in ("chan_theory", "limit_analysis", "local_patterns")
        }
        sparse = real_score(sparse_features, stock_type="普通股", market_state="震荡")

        # 新路径 ≈ 完整路径（容差 0.05 分）
        assert score["score"] == pytest.approx(complete["score"], abs=0.05)
        # 旧路径与完整路径显著分差（实测约 11 分），证明补齐不是无操作
        assert abs(complete["score"] - sparse["score"]) > 5.0
        assert score["score"] > sparse["score"]

    def test_analyze_technical_emits_limit_and_local(self):
        """/stock 的技术面计算阶段就要产出 limit_analysis / local_patterns。"""
        from data.types import KlineBar

        import business.stock_analysis as sa

        bars = [
            KlineBar(
                day=f"2026-09-{i + 1:02d}" if i < 30 else f"2026-10-{i - 29:02d}",
                open=10.0 + i * 0.05,
                high=10.3 + i * 0.05,
                low=9.8 + i * 0.05,
                close=10.2 + i * 0.05,
                volume=10000,
                source="fake",
            )
            for i in range(60)
        ]
        quote = {
            "code": "sh600519",
            "name": "贵州茅台",
            "day": "2026-10-30",
            "limit_up": 0.0,
            "limit_down": 0.0,
        }

        tech = sa._analyze_technical(bars, quote_dict=quote, code="sh600519")

        assert "_technical_error" not in tech
        assert "limit_analysis" in tech
        assert isinstance(tech["limit_analysis"], dict)
        assert "local_patterns" in tech
        assert "patterns" in tech["local_patterns"]


class TestKdjGoldenCrossOverbought:
    """P1：KDJ 高位金叉（K>80）必须按超买档位降权，而不是普通金叉 0.8。"""

    @staticmethod
    def _features(signal: str) -> dict:
        return {
            "ma_system": {"alignment": "多头排列"},
            "macd": {"signal": 1},
            "kdj": {"signal": signal},
            "bollinger": {"position": 0.5},
            "rsi": {"rsi": 50},
            "volume": {"volume_price_signal": 0},
            "patterns": [],
        }

    def test_overbought_golden_cross_is_penalized(self):
        from technical.scoring import _score_kdj

        type_w = {"kdj": 1.0}
        adj = {"trend_following": 1.0}

        normal = _score_kdj({"signal": "金叉", "钝化": False}, type_w, adj)
        high = _score_kdj({"signal": "金叉+超买", "钝化": False}, type_w, adj)

        # 旧实现 high == normal == 8.00；新实现按 0.3/0.8 = 0.375 倍
        assert high < normal * 0.5
        assert high == pytest.approx(normal * 0.375, rel=1e-6)

    def test_overbought_golden_cross_with_dunhua_halved(self):
        from technical.scoring import _score_kdj

        type_w = {"kdj": 1.0}
        adj = {"trend_following": 1.0}

        plain = _score_kdj({"signal": "金叉+超买", "钝化": False}, type_w, adj)
        dunhua = _score_kdj(
            {"signal": "金叉+超买 [KDJ高位钝化-趋势延续]", "钝化": True},
            type_w,
            adj,
        )

        assert dunhua == pytest.approx(plain * 0.5, rel=1e-6)

    def test_composite_score_distinguishes_high_level_golden_cross(self):
        from technical.scoring import composite_score

        normal = composite_score(self._features("金叉"))
        high = composite_score(self._features("金叉+超买"))

        # 旧实现两者综合分完全相同（KDJ 子项都走 0.8 分支）
        assert high["score"] < normal["score"]
