"""RSI P1/P2/P3 测试：事件、背离、趋势回调、质量标记、评分门槛、提醒。

设计依据：docs/design/rsi-scheme-design.md（Q1–Q11 已拍板）。
"""

import random

import pytest

from config.rsi import get_rsi_config
from monitor.rsi_alerts import build_rsi_alerts, format_rsi_alert, send_rsi_alerts
from technical.report import _render_rsi_section
from technical.rsi import (
    _detect_divergence,
    _distortion,
    _rsi_wilder,
    _trend_pullback,
    _volatility_bucket,
    rsi_adaptive_thresholds,
    rsi_events,
    rsi_features,
    rsi_series,
)
from technical.scoring import _score_rsi
from technical.signals import _generate_signals


def _random_closes(n=160, seed=7):
    rng = random.Random(seed)
    closes = [50.0]
    for _ in range(n - 1):
        closes.append(max(1.0, closes[-1] * (1 + rng.gauss(0, 0.02))))
    return closes


class TestRsiSeries:
    def test_series_matches_single_period(self):
        closes = _random_closes()
        series = rsi_series(closes, 14)
        assert series[-1] == pytest.approx(_rsi_wilder(closes, 14))
        assert series[:14] == [None] * 14

    def test_series_insufficient(self):
        assert rsi_series([1.0, 2.0], 14) == [None, None]

    def test_series_every_index_matches_single_period(self):
        """逐点校验 rsi_series 与 _rsi_wilder(closes[:i+1]) 一致（无前瞻/无漂移）。"""
        closes = _random_closes(80, seed=5)
        series = rsi_series(closes, 14)
        for i in range(len(closes)):
            expected = _rsi_wilder(closes[: i + 1], 14)
            if expected is None:
                assert series[i] is None
            else:
                assert series[i] == pytest.approx(expected)


class TestRsiFeaturesP1:
    def test_fields_present(self):
        out = rsi_features(_random_closes(), bars=[{"adjust": "qfq"}], code="sh600989")
        for key in (
            "rsi",
            "rsi6",
            "rsi12",
            "rsi24",
            "signal",
            "zone_desc",
            "zone",
            "divergence",
            "divergence_meta",
            "trend_pullback",
            "multi_period",
            "volatility_bucket",
            "distortion",
            "quality",
        ):
            assert key in out

    def test_quality_raw_adjust_degraded(self):
        out = rsi_features(_random_closes(), bars=[{"adjust": "none"}], code="sh600989")
        assert "raw_adjust" in out["quality"]["degraded"]
        assert out["quality"]["adjust"] == "none"

    def test_quality_warmup_insufficient(self):
        out = rsi_features(_random_closes(40), bars=[{"adjust": "qfq"}])
        assert out["quality"]["warmup"] == "insufficient"

    def test_trend_pullback(self):
        cfg = get_rsi_config()
        closes = [10.0] * 20 + [11.0, 12.0, 13.0, 14.0, 15.0]
        assert _trend_pullback(closes, 35.0, cfg) is True
        assert _trend_pullback(closes, 45.0, cfg) is False

    def test_volatility_bucket(self):
        cfg = get_rsi_config()
        low = [100.0]
        for _ in range(30):
            low.append(low[-1] * 1.0005)
        high = [100.0, 110.0, 95.0, 120.0, 90.0, 115.0, 85.0, 125.0, 80.0, 130.0, 75.0, 120.0]
        assert _volatility_bucket(low, cfg) == "low"
        assert _volatility_bucket(high * 3, cfg) == "high"

    def test_distortion_limit_streak(self):
        closes = [10.0, 11.0, 12.1]
        d = _distortion(closes, 100.0, code="sh600989")
        assert d["limit_up_streak"] == 2
        assert d["persistent"] is True
        assert d["extreme"] is True

    def test_distortion_st_main_board_5pct(self):
        """ST 主板 ±5%：两个 5% 涨停应被识别（不能按 10% 漏判）。"""
        closes = [10.0, 10.5, 11.03]
        d = _distortion(closes, 100.0, code="sh600989", is_st=True)
        assert d["limit_up_streak"] == 2
        assert d["persistent"] is True

    def test_divergence_bottom_and_top(self, monkeypatch):
        """用固定 swing 点验证背离判定（价格新低/新高而 RSI 反向）。"""
        import technical.core as core

        monkeypatch.setattr(core, "_find_swing_points", lambda values, window=5, confirm=True: ([], [20, 50]))
        cfg = get_rsi_config()
        closes = [50.0] * 60
        closes[20], closes[50] = 50.0, 40.0
        rsi_values = [50.0] * 60
        rsi_values[20], rsi_values[50] = 30.0, 35.0
        div = _detect_divergence(closes, rsi_values, cfg)
        assert div and div["type"] == "底背离(看涨)"

        monkeypatch.setattr(core, "_find_swing_points", lambda values, window=5, confirm=True: ([20, 50], []))
        closes = [50.0] * 60
        closes[20], closes[50] = 50.0, 60.0
        rsi_values = [50.0] * 60
        rsi_values[20], rsi_values[50] = 65.0, 62.0
        div = _detect_divergence(closes, rsi_values, cfg)
        assert div and div["type"] == "顶背离(风险提示)"


class TestRsiEvents:
    def test_oversold_edge_triggered(self):
        # 单调下跌 → RSI 进入超卖，只触发一次 enter
        closes = [100.0 - i for i in range(60)]
        events = rsi_events(closes)
        enters = [e for e in events if e["type"] == "oversold_enter"]
        assert len(enters) == 1
        assert enters[0]["confirmed_at"] == enters[0]["index"]

    def test_no_lookahead(self):
        closes = _random_closes(140)
        full = rsi_events(closes)
        for t in (60, 90, 120):
            prefix = rsi_events(closes[: t + 1])
            assert prefix == [e for e in full if e["confirmed_at"] <= t]

    def test_divergence_event_once(self):
        closes = _random_closes(160, seed=3)
        events = rsi_events(closes)
        div = [e for e in events if "divergence" in e["type"]]
        keys = [(e["type"], e["index"]) for e in div]
        assert len(keys) == len(set(keys))


class TestRsiScoringGatesP2:
    def _cfg_enabled(self):
        cfg = get_rsi_config()
        cfg["scoring"] = {**cfg["scoring"], "enabled": True}
        return cfg

    def test_gates(self, monkeypatch):
        cfg = self._cfg_enabled()
        monkeypatch.setattr("technical.scoring.get_rsi_config", lambda: cfg)
        type_w = {"rsi": 1.0}
        # 低波 + 超卖 → 归零
        assert _score_rsi({"rsi": 25, "volatility_bucket": "low"}, type_w) == 0
        # 强势环境 + 超卖 → 归零
        assert _score_rsi({"rsi": 25}, type_w, market_state="强势") == 0
        # 底背离加分：中性 7 + 2
        assert _score_rsi({"rsi": 50, "divergence": "底背离(看涨)"}, type_w) == 9
        # 与 MACD 同向背离时 RSI 侧不重复加分（合计封顶）
        assert _score_rsi({"rsi": 50, "divergence": "底背离(看涨)"}, type_w, macd_bottom_divergence=True) == 7
        # 趋势回调加分
        assert _score_rsi({"rsi": 35, "trend_pullback": True}, type_w) == 10  # 8 + 2
        # 震荡市超买不再给正向分
        assert _score_rsi({"rsi": 75}, type_w) == 0
        # 极端阈值归中性
        assert _score_rsi({"rsi": 15}, type_w) == 7

    def test_rollback_disabled_keeps_legacy(self, monkeypatch):
        """回滚开关关闭 = 旧行为（<20 → 12 分）。"""
        cfg = get_rsi_config()
        cfg["scoring"] = {**cfg["scoring"], "enabled": False}
        monkeypatch.setattr("technical.scoring.get_rsi_config", lambda: cfg)
        assert _score_rsi({"rsi": 15}, {"rsi": 1.0}) == 12

    def test_default_disabled_after_revalidation(self):
        """2026-11-30 整改后复跑未通过验收 → 默认关闭（opt-in），默认行为回到 v1.33.1。"""
        assert _score_rsi({"rsi": 15}, {"rsi": 1.0}) == 12
        assert _score_rsi({"rsi": 25, "volatility_bucket": "low"}, {"rsi": 1.0}) == 10


class TestRsiSignalsP1:
    def test_bottom_divergence_and_pullback(self):
        buy, _, struct = _generate_signals({"rsi": {"rsi": 50, "divergence": "底背离(看涨)"}})
        assert any("RSI底背离" in s for s in buy)
        assert struct["rsi_bottom_divergence"] is True

        buy, _, struct = _generate_signals({"rsi": {"rsi": 35, "trend_pullback": True}})
        assert any("RSI趋势回调" in s for s in buy)
        assert struct["rsi_trend_pullback"] is True

    def test_overbought_not_sell(self):
        _, sell, struct = _generate_signals({"rsi": {"rsi": 75}})
        assert not any("RSI超买" in s for s in sell)
        assert struct["rsi_overbought"] is True

    def test_low_vol_oversold_not_confirmed(self):
        buy, _, struct = _generate_signals({"rsi": {"rsi": 25, "volatility_bucket": "low"}})
        assert any("低波不适用反转" in s for s in buy)
        assert struct["rsi_oversold_confirmed"] is False

    def test_oversold_with_divergence_confirmed(self):
        _, _, struct = _generate_signals({"rsi": {"rsi": 25, "divergence": "底背离(看涨)"}})
        assert struct["rsi_oversold_confirmed"] is True


class TestRsiReport:
    def test_render_new_fields(self):
        lines = _render_rsi_section(
            {
                "rsi": 28.0,
                "zone_desc": "超卖区",
                "divergence": "底背离(看涨)",
                "divergence_meta": {"lag": 5},
                "trend_pullback": True,
                "multi_period": "multi_oversold",
                "quality": {"degraded": ["raw_adjust"]},
            }
        )
        text = "\n".join(lines)
        assert "底背离" in text
        assert "趋势回调" in text
        assert "raw_adjust" in text


class TestRsiAlertsP3:
    def test_build_and_format(self):
        events = [
            {"index": 10, "type": "oversold_enter", "value": 28.0, "confirmed_at": 10, "lag": 0},
            {"index": 20, "type": "divergence_bottom_confirmed", "value": 35.0, "confirmed_at": 20, "lag": 5},
            {"index": 30, "type": "overbought_exit", "value": 60.0, "confirmed_at": 30, "lag": 0},
        ]
        alerts = build_rsi_alerts("sh600989", [], events=events)
        assert len(alerts) == 3
        title, content = format_rsi_alert(alerts, name="宝丰能源")
        assert "宝丰能源" in title
        assert "底背离" in content

    def test_send(self):
        class _Manager:
            def __init__(self):
                self.sent = []

            def send(self, title, content):
                self.sent.append((title, content))

        manager = _Manager()
        events = [{"index": 10, "type": "oversold_enter", "value": 28.0, "confirmed_at": 10, "lag": 0}]
        count = send_rsi_alerts(manager, "sh600989", [], config=None, name="测试", events=events)
        assert count == 1
        assert manager.sent


class TestRsiAdaptiveThresholdsP2:
    def test_disabled_returns_fixed(self):
        cfg = get_rsi_config()
        cfg["adaptive"] = {**cfg["adaptive"], "enabled": False}
        assert rsi_adaptive_thresholds(_random_closes(300), cfg) == (30.0, 70.0)

    def test_enabled_clamped_to_ranges(self):
        cfg = get_rsi_config()
        cfg["adaptive"] = {**cfg["adaptive"], "enabled": True}
        lower, upper = rsi_adaptive_thresholds(_random_closes(300, seed=11), cfg)
        assert 15.0 <= lower <= 35.0
        assert 65.0 <= upper <= 85.0
        assert lower < upper
