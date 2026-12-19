"""RSI P0 口径收敛测试：唯一实现、配置单一源、默认行为不变。

设计依据：docs/design/rsi-scheme-design.md §3.2/§4.4/§8.1（Q1–Q11 已拍板）。
"""

import random

import pytest

from backtest.engine import _calc_rsi
from config.rsi import RSI_CONFIG_DEFAULTS, get_rsi_config
from experts.scoring._utils import _score_technical
from strategies.factors.momentum import momentum_score
from technical.rsi import _rsi_wilder, rsi_features
from technical.scoring import _score_rsi
from technical.signals import _generate_signals


def _rsi_ratio_series(ratio, n=300):
    """交替锯齿波：奇数日涨 ratio、偶数日跌 1，使 RSI 收敛到目标区间。"""
    closes = [10.0]
    for i in range(1, n):
        closes.append(closes[-1] + (ratio if i % 2 == 1 else -1.0))
    return closes


class TestRsiConfigDefaults:
    """默认值必须与 v1.33.1 硬编码行为逐项一致。"""

    def test_defaults_snapshot(self):
        cfg = get_rsi_config()
        assert cfg["method"] == "wilder"
        assert cfg["periods"] == {"main": 14, "refs": [6, 12, 24]}
        assert cfg["zones"] == {
            "extreme_oversold": 20,
            "oversold": 30,
            "weak": 40,
            "neutral_high": 60,
            "strong": 70,
            "overbought": 80,
        }
        assert cfg["events"] == {
            "oversold_enter": 30,
            "oversold_exit": 35,
            "overbought_enter": 70,
            "overbought_exit": 65,
        }
        assert cfg["signal"] == {"buy_candidate": 35, "sell_candidate": 70}

    def test_defaults_constant_matches_loaded(self):
        """代码默认值与加载结果一致（YAML 未覆盖时）。"""
        assert get_rsi_config()["zones"] == RSI_CONFIG_DEFAULTS["zones"]

    def test_missing_yaml_override_merges(self, monkeypatch):
        """YAML 只覆盖部分键时，其余键回退默认值。"""
        monkeypatch.setattr("config.rsi.safe_get", lambda *a, **k: {"zones": {"oversold": 25}})
        cfg = get_rsi_config()
        assert cfg["zones"]["oversold"] == 25
        assert cfg["zones"]["extreme_oversold"] == 20
        assert cfg["signal"]["buy_candidate"] == 35


class TestRsiSingleImplementation:
    """technical.rsi 为唯一实现，backtest._calc_rsi 为薄封装。"""

    def test_flat_returns_neutral_50(self):
        """完全平坦 → 50（修复原 _calc_rsi 返回 100 的漂移）。"""
        assert _calc_rsi([10.0] * 30, 14) == 50.0
        assert _rsi_wilder([10.0] * 30, 14) == 50.0

    def test_insufficient_returns_50(self):
        assert _calc_rsi([1, 2, 3], 14) == 50.0
        assert _rsi_wilder([1, 2, 3], 14) is None

    def test_random_series_consistent(self):
        """两实现随机序列一致（同一算法，仅 None→50 的入口差异）。"""
        rng = random.Random(20261129)
        for _ in range(300):
            closes = [10 * rng.random() for _ in range(60)]
            expected = _rsi_wilder(closes, 14)
            if expected is None:
                continue
            assert _calc_rsi(closes, 14) == pytest.approx(expected)
            assert _calc_rsi(closes, 14) == pytest.approx(_rsi_wilder(closes, 14))

    def test_rsi_features_still_threshold_30_70(self):
        """状态阈值保持 30/70：ratio 0.35→超卖 signal=1；ratio 2.8→超买 signal=-1。"""
        oversold = rsi_features(_rsi_ratio_series(0.35))
        overbought = rsi_features(_rsi_ratio_series(2.8))
        assert oversold["signal"] == 1
        assert overbought["signal"] == -1
        assert oversold["zone_desc"] in ("超卖区", "极度超卖")
        assert overbought["zone_desc"] in ("超买区", "极度超买")


class TestRsiConsumerThresholds:
    """五个消费方默认行为与历史硬编码一致。"""

    def test_score_rsi_bands(self, monkeypatch):
        """_score_rsi 回滚开关关闭时分段与历史一致（20/30/40/60/70 边界）。"""
        cfg = get_rsi_config()
        cfg["scoring"] = {**cfg["scoring"], "enabled": False}
        monkeypatch.setattr("technical.scoring.get_rsi_config", lambda: cfg)
        type_w = {"rsi": 1.0}
        assert _score_rsi({"rsi": 19.9}, type_w) == 12
        assert _score_rsi({"rsi": 20.0}, type_w) == 10
        assert _score_rsi({"rsi": 29.9}, type_w) == 10
        assert _score_rsi({"rsi": 30.0}, type_w) == 8
        assert _score_rsi({"rsi": 40.0}, type_w) == 8
        assert _score_rsi({"rsi": 40.1}, type_w) == 7
        assert _score_rsi({"rsi": 60.0}, type_w) == 7
        assert _score_rsi({"rsi": 60.1}, type_w) == 5
        assert _score_rsi({"rsi": 70.0}, type_w) == 5
        assert _score_rsi({"rsi": 70.1}, type_w) == 3

    def test_signals_buy_35_overbought_state(self):
        """signals.py 保持 <35 买入候选；P1 起 >70 只作状态/提示，不进卖出列表。"""
        buy_34, sell_34, structured_34 = _generate_signals({"rsi": {"rsi": 34}})
        assert any("RSI超卖" in s for s in buy_34)
        assert structured_34["rsi_oversold"] is True
        buy_36, _, structured_36 = _generate_signals({"rsi": {"rsi": 36}})
        assert not any("RSI超卖" in s for s in buy_36)
        assert structured_36["rsi_oversold"] is False

        _, sell_71, structured_71 = _generate_signals({"rsi": {"rsi": 71}})
        assert not any("RSI超买" in s for s in sell_71)
        assert structured_71["rsi_overbought"] is True
        _, sell_69, structured_69 = _generate_signals({"rsi": {"rsi": 69}})
        assert not any("RSI超买" in s for s in sell_69)
        assert structured_69["rsi_overbought"] is False

    def test_momentum_factor_bands(self):
        """动量因子保持 30–70 加分、>80 扣分、<20 扣分。"""
        base = {"ret20": 0, "volume_ratio": 1.0, "trend": 0, "rsi": 75}
        in_range = momentum_score({**base, "rsi": 65}, {}) - momentum_score(base, {})
        overbought = momentum_score({**base, "rsi": 85}, {}) - momentum_score(base, {})
        extreme_oversold = momentum_score({**base, "rsi": 15}, {}) - momentum_score(base, {})
        # 无行情时 quant_normal 不再无条件衰减（decay=1.0），RSI 原始加减分 5/-6/-4 原样生效
        assert in_range == pytest.approx(5.0)
        assert overbought == pytest.approx(-6.0)
        assert extreme_oversold == pytest.approx(-4.0)

    def test_expert_technical_bands(self):
        """专家技术分保持 30–70 +5、>80 −15、<20 −5。"""
        base = {"trend": 0, "rsi": 75, "macd_signal": 0}
        in_range = _score_technical({**base, "rsi": 65}) - _score_technical(base)
        overbought = _score_technical({**base, "rsi": 85}) - _score_technical(base)
        extreme_oversold = _score_technical({**base, "rsi": 15}) - _score_technical(base)
        assert in_range == pytest.approx(5)
        assert overbought == pytest.approx(-15)
        assert extreme_oversold == pytest.approx(-5)

    def test_consumers_reread_config(self, monkeypatch):
        """消费方每次读取配置（而非模块级冻结）：YAML 覆盖后行为随动。

        通过 patch config.rsi.safe_get（get_rsi_config 的数据入口）验证：
        即使消费方在模块级绑定了 get_rsi_config，函数内部每次仍会重新读配置。
        """
        monkeypatch.setattr(
            "config.rsi.safe_get",
            lambda *a, **k: {"zones": {"extreme_oversold": 10, "oversold": 25, "strong": 75}},
        )
        # rsi=15 在默认配置是 12 分档（<20）；覆盖后 15 不 <10 → 进 oversold 档（10 分）
        assert _score_rsi({"rsi": 15}, {"rsi": 1.0}) == 10
        # 65 在默认 60–70 是 5 分；覆盖后 65 <= strong(75) 仍是 5 分
        assert _score_rsi({"rsi": 65}, {"rsi": 1.0}) == 5
