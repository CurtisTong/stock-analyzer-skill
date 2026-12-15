"""RSI 2026-11-30 可用性审查整改的回归测试。

覆盖本轮修复的 8 个具体缺陷（每条对应审查报告一个条目）：
1. 板限阈值二次打折 → +9.1% 非涨停被误判（对照 astock.py v1.28.0 口径）
2. `distortion.extreme` 由 AND 改回设计 §5.1 的 OR
3. `divergence.cooldown` 真正生效（此前是死配置）
4. 评分门槛顺序：极端区归中性不再覆盖"低波/强势归零"；极端区不加背离/回调 bonus
5. signals 消费 distortion/quality（失真抑制反转、复权降级警示）
6. pipeline 回退 50 时输出 `rsi_ok: false`（D8）
7. `rsi_score_backtest.build_arms` 两臂显式置位（修复"关"臂实际仍开启）
8. 证据脚本 `rsi_event_study.detect_div` 改为委托上线实现（禁止本地副本）
9. golden fixture 锁死 RSI 公式（§8.2 防漂移）
"""

import json
from copy import deepcopy
from pathlib import Path

import pytest

import rsi_event_study as es
import technical.rsi as rsi_mod
from config.rsi import RSI_CONFIG_DEFAULTS
from data.types import KlineBar
from technical.pipeline import compute_indicators
from technical.report import _render_rsi_section
from technical.rsi import _distortion, detect_divergence, rsi_features, rsi_series
from technical.scoring import _score_rsi
from technical.signals import _generate_signals

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


# ────────────────────────── 1/2. 失真判定（板限阈值 + extreme 语义）──────────────────────────
class TestDistortion:
    def test_non_limit_9pct_not_flagged(self):
        """+9.1% 的普通阳线不是涨停，不得记为连板（旧实现 9.5*0.95=9.03% 会误判）。"""
        d = _distortion([10.0, 10.91, 11.90], rsi=100.0)
        assert d["limit_up_streak"] == 0
        assert d["persistent"] is False

    def test_real_limit_streak_flagged(self):
        """主板连续 +9.9% 才计入连板。"""
        d = _distortion([10.0, 10.99, 12.08], rsi=100.0)
        assert d["limit_up_streak"] == 2
        assert d["persistent"] is True

    def test_st_main_board_5pct(self):
        """ST 主板 ±5%（阈值 4.8%），+4.9% 计涨停。"""
        d = _distortion([10.0, 10.49, 11.00], rsi=100.0, code="sh600001", is_st=True)
        assert d["limit_up_streak"] == 2

    def test_extreme_is_or_semantics(self):
        """§5.1：RSI 触 100/0 与连续板是 OR，不是 AND。"""
        d = _distortion([10.0] * 30, rsi=100.0)
        assert d["persistent"] is False
        assert d["extreme"] is True
        d2 = _distortion([10.0] * 30, rsi=50.0)
        assert d2["extreme"] is False


# ────────────────────────── 3. 背离 cooldown ──────────────────────────
class TestDivergenceCooldown:
    @staticmethod
    def _closes(n=80):
        # 交替小涨跌，保证 RSI 有效
        return [10.0 + (0.1 if i % 2 else 0.0) + i * 0.001 for i in range(n)]

    @staticmethod
    def _fake_div(prefix, series, cfg):
        n = len(prefix)
        t = n - 1
        offset = max(0, n - 60)  # 与 _detect_divergence 的 lookback 裁剪对齐
        p1 = t - 5 - offset
        if p1 < 2:
            return None
        return {
            "type": "底背离(看涨)",
            "strength": 1.0,
            "lag": 5,
            "price_pivots": [p1 - 3, p1],
            "rsi_pivots": [p1 - 3, p1],
        }

    def _count(self, monkeypatch, cooldown):
        cfg = deepcopy(RSI_CONFIG_DEFAULTS)
        cfg["divergence"]["cooldown"] = cooldown
        monkeypatch.setattr(rsi_mod, "_detect_divergence", self._fake_div)
        events = rsi_mod.rsi_events(self._closes(), config=cfg)
        return [e for e in events if e["type"].startswith("divergence_bottom")]

    def test_cooldown_suppresses_adjacent(self, monkeypatch):
        """默认 cooldown=10：确认日间隔 <10 根的第二轮被抑制。"""
        fired = self._count(monkeypatch, cooldown=10)
        assert [e["index"] for e in fired] == list(range(14, 80, 10))
        assert all(b["index"] - a["index"] >= 10 for a, b in zip(fired, fired[1:]))

    def test_cooldown_disabled_keeps_all(self, monkeypatch):
        fired = self._count(monkeypatch, cooldown=1)
        assert len(fired) > 10


# ────────────────────────── 4. 评分门槛顺序 ──────────────────────────
class TestScoringGateOrder:
    _TYPE_W = {"rsi": 1.0}

    def _cfg(self, monkeypatch):
        cfg = deepcopy(RSI_CONFIG_DEFAULTS)
        cfg["scoring"]["enabled"] = True
        monkeypatch.setattr("technical.scoring.get_rsi_config", lambda: cfg)
        return cfg

    def test_low_vol_extreme_zero_not_neutral(self, monkeypatch):
        """低波 + RSI<20：先归中性再被低波归零覆盖，最终 0 分（旧实现是 7 分）。"""
        self._cfg(monkeypatch)
        assert _score_rsi({"rsi": 15, "volatility_bucket": "low"}, self._TYPE_W) == 0

    def test_strong_env_extreme_zero(self, monkeypatch):
        self._cfg(monkeypatch)
        score = _score_rsi({"rsi": 15, "volatility_bucket": "mid"}, self._TYPE_W, market_state="强势")
        assert score == 0

    def test_extreme_no_bonus(self, monkeypatch):
        """极端区不额外加减：底背离也不加分。"""
        self._cfg(monkeypatch)
        score = _score_rsi({"rsi": 15, "volatility_bucket": "mid", "divergence": "底背离(看涨)"}, self._TYPE_W)
        assert score == 7

    def test_non_extreme_oversold_keeps_bonus(self, monkeypatch):
        self._cfg(monkeypatch)
        score = _score_rsi({"rsi": 25, "volatility_bucket": "mid", "divergence": "底背离(看涨)"}, self._TYPE_W)
        assert score == 12  # base 10 + bonus 2

    def test_rollback_switch_still_legacy(self, monkeypatch):
        cfg = deepcopy(RSI_CONFIG_DEFAULTS)
        cfg["scoring"]["enabled"] = False
        monkeypatch.setattr("technical.scoring.get_rsi_config", lambda: cfg)
        assert _score_rsi({"rsi": 15, "volatility_bucket": "low"}, self._TYPE_W) == 12


# ────────────────────────── 5. signals 消费失真/质量 ──────────────────────────
class TestSignalsConsumeDistortion:
    def test_distorted_oversold_suppressed(self):
        features = {
            "rsi": {
                "rsi": 25,
                "distortion": {"persistent": True, "limit_down_streak": 2, "extreme": True},
                "quality": {"degraded": ["raw_adjust"]},
            }
        }
        buy, sell, structured = _generate_signals(features)
        assert not any("RSI超卖" in b for b in buy)
        assert any("连续涨跌停失真" in s for s in sell)
        assert any("复权数据降级" in s for s in sell)
        assert structured["rsi_oversold_suppressed"] is True
        assert structured["rsi_distortion_persistent"] is True
        assert structured["rsi_quality_degraded"] == ["raw_adjust"]

    def test_normal_oversold_keeps_candidate(self):
        features = {"rsi": {"rsi": 25, "distortion": {"persistent": False}, "quality": {}}}
        buy, _sell, structured = _generate_signals(features)
        assert any("RSI超卖" in b for b in buy)
        assert structured["rsi_oversold_suppressed"] is False


# ────────────────────────── 6. pipeline rsi_ok（D8）──────────────────────────
class TestPipelineRsiOk:
    @staticmethod
    def _bars(n, step=0.1):
        return [
            KlineBar(
                day=f"2026-01-{i + 1:02d}",
                open=10.0 + i * step,
                high=10.2 + i * step,
                low=9.8 + i * step,
                close=10.0 + i * step,
                volume=100000,
            )
            for i in range(n)
        ]

    def test_insufficient_bars_marks_false(self):
        result = compute_indicators(self._bars(5))
        assert result["rsi"] == 50
        assert result["rsi_ok"] is False

    def test_sufficient_bars_marks_true(self):
        result = compute_indicators(self._bars(40))
        assert result["rsi_ok"] is True


# ────────────────────────── 7. 评分回测两臂配置 ──────────────────────────
class TestScoreBacktestArms:
    def test_arms_explicit_and_differ(self):
        from rsi_score_backtest import build_arms

        off, on = build_arms()
        assert off["scoring"]["enabled"] is False
        assert on["scoring"]["enabled"] is True
        assert off != on

    def test_arms_ignore_yaml_default(self):
        """即使 yaml 默认 enabled=true，关臂也必须显式 false。"""
        from rsi_score_backtest import build_arms

        base = {"scoring": {"enabled": True}}
        off, on = build_arms(base)
        assert off["scoring"]["enabled"] is False
        assert on["scoring"]["enabled"] is True
        assert base["scoring"]["enabled"] is True  # 不修改入参


# ────────────────────────── 8. 证据脚本与上线实现同源 ──────────────────────────
class TestEventStudyDetector:
    def test_delegates_to_production(self, monkeypatch):
        calls = {}

        def fake(closes, series, config=None):
            calls["n"] = len(closes)
            return {"type": "底背离(看涨)", "strength": 1.0, "lag": 5, "price_pivots": [0, 1]}

        monkeypatch.setattr(es, "_project_detect_divergence", fake)
        assert es.detect_div([10.0] * 30, [50.0] * 30, 29) == "bottom"
        assert calls["n"] == 30

    def test_fails_loudly_without_production_impl(self, monkeypatch):
        monkeypatch.setattr(es, "_project_detect_divergence", None)
        with pytest.raises(RuntimeError, match="detect_divergence"):
            es.detect_div([10.0] * 30, [50.0] * 30, 29)


# ────────────────────────── 9. golden fixture（公式漂移）──────────────────────────
class TestGoldenFixture:
    def test_rsi_series_matches_fixture(self):
        data = json.loads((FIXTURES / "rsi_golden.json").read_text(encoding="utf-8"))
        assert data["series"], "golden fixture 为空"
        for item in data["series"]:
            closes = item["closes"]
            series = rsi_series(closes, 14)
            assert len(series) == len(item["rsi_series"])
            for idx, (got, want) in enumerate(zip(series, item["rsi_series"])):
                if want is None:
                    assert got is None, f"{item['name']}[{idx}] 应为 None"
                else:
                    assert got == pytest.approx(want, abs=1e-9), f"{item['name']}[{idx}] 漂移"
            feats = rsi_features(closes)
            assert feats["rsi"] == pytest.approx(item["rsi14"], abs=0.05)
            assert feats["zone"] == item["zone"]
            assert feats["divergence"] == item["divergence"]
            if "distortion" in item:
                assert feats["distortion"] == item["distortion"]

    def test_golden_contains_real_divergence_cases(self):
        """防止 divergence 断言退化成 None == None 永真（2026-11-30 审查 P2）。"""
        data = json.loads((FIXTURES / "rsi_golden.json").read_text(encoding="utf-8"))
        divergences = [item.get("divergence") for item in data["series"]]
        assert "底背离(看涨)" in divergences
        assert "顶背离(风险提示)" in divergences


# ────────────────────────── 10. 报告渲染失真 ──────────────────────────
class TestReportDistortion:
    def test_render_distortion_line(self):
        lines = _render_rsi_section(
            {
                "rsi": 95.0,
                "zone_desc": "极度超买",
                "distortion": {"persistent": True, "limit_up_streak": 3, "limit_down_streak": 0},
            }
        )
        text = "\n".join(lines)
        assert "连续涨停 3 根" in text

    def test_render_pullback_without_hardcoded_threshold(self):
        lines = _render_rsi_section({"rsi": 35.0, "zone_desc": "偏弱", "trend_pullback": True})
        text = "\n".join(lines)
        assert "趋势回调" in text
        assert "RSI14<40" not in text  # 文案不再硬编码配置值


# ────────────────────────── 附：公开入口契约 ──────────────────────────
class TestDetectDivergencePublicAPI:
    def test_none_on_flat_series(self):
        assert detect_divergence([10.0] * 80) is None

    def test_disabled_returns_none(self):
        cfg = deepcopy(RSI_CONFIG_DEFAULTS)
        cfg["divergence"] = {}
        assert detect_divergence([10.0 + i for i in range(80)], config=cfg) is None
