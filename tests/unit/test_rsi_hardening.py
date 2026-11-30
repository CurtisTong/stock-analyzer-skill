"""RSI 审查整改回归测试（2026-11-30）。

覆盖本轮定位到的实质缺口：
- extreme 失真字段必须参与反转信号抑制（不再只消费 persistent）
- 评分门槛默认 opt-in，顺序修复在默认路径不生效（文档与实现一致）
- 背离事件统一入口（cooldown 不再双实现）+ config={} 边界 + sh689 板限
- 提醒入口携带失真/质量警示，与报告同源
"""

from __future__ import annotations

from copy import deepcopy

import pytest

import monitor.rsi_alerts as alerts_mod
import rsi_event_study as study
import technical.rsi as rsi_mod
from config.rsi import RSI_CONFIG_DEFAULTS, get_rsi_config
from monitor.rsi_alerts import build_rsi_alerts, format_rsi_alert
from technical.rsi import (
    _board_limit_ratio,
    detect_divergence,
    rsi_divergence_events,
    rsi_events,
)
from technical.scoring import _score_rsi
from technical.signals import _generate_signals


class TestExtremeDistortionSuppressesReversal:
    """§5.1：连续板(persistent) 或 RSI 触 100/0(extreme) 都要抑制反转。"""

    def test_extreme_only_suppresses_buy(self):
        features = {
            "rsi": {
                "rsi": 25,
                "distortion": {"persistent": False, "extreme": True, "limit_up_streak": 0, "limit_down_streak": 0},
                "quality": {},
            }
        }
        buy, sell, structured = _generate_signals(features)
        assert not any("RSI超卖" in b for b in buy), "extreme-only 必须抑制超卖反转信号"
        assert any("RSI 极端值失真" in s for s in sell)
        assert structured["rsi_distortion_extreme"] is True
        assert structured["rsi_distortion_persistent"] is False

    def test_persistent_only_still_reports_streak(self):
        features = {
            "rsi": {
                "rsi": 25,
                "distortion": {"persistent": True, "extreme": True, "limit_up_streak": 2, "limit_down_streak": 0},
                "quality": {},
            }
        }
        buy, sell, structured = _generate_signals(features)
        assert not any("RSI超卖" in b for b in buy)
        assert any("连续涨跌停失真(2连板)" in s for s in sell)
        assert structured["rsi_oversold_suppressed"] is True


class TestScoringDefaultIsOptIn:
    """评分门槛修复只在显式开启时生效；默认配置保持旧行为。"""

    def test_default_config_is_off(self):
        assert get_rsi_config()["scoring"]["enabled"] is False

    def test_default_path_keeps_legacy_score(self):
        # 不 monkeypatch：走真实默认配置，验证顺序修复不是默认路径上的死代码声明
        assert _score_rsi({"rsi": 15, "volatility_bucket": "low"}, {"rsi": 1.0}) == 12


class TestDivergenceBoundaries:
    def test_board_limit_sh689_is_star_market(self):
        assert _board_limit_ratio("sh689009") == 19.8
        assert _board_limit_ratio("sh689009", is_st=True) == 19.8

    def test_explicit_empty_config_disables_divergence(self, monkeypatch):
        called = []

        def fake(*args, **kwargs):
            called.append(1)
            return {"type": "底背离(看涨)"}

        monkeypatch.setattr(rsi_mod, "_detect_divergence", fake)
        closes = [100.0] * 30
        series = [50.0] * 30
        assert detect_divergence(closes, series, config={}) is None
        assert not called, "config={} 不应回退到默认配置"
        assert detect_divergence(closes, series) is not None
        assert called

    def test_unified_entry_cooldown_and_rsi_events_delegation(self, monkeypatch):
        """rsi_events 与公开入口的背离事件必须逐项一致（含 cooldown）。"""

        def fake(closes, rsi_values, cfg):
            n = len(closes)
            if n == 26:
                return {"type": "底背离(看涨)", "strength": 4.0, "lag": 5, "price_pivots": [5, 20]}
            if n == 36:
                return {"type": "底背离(看涨)", "strength": 3.0, "lag": 5, "price_pivots": [15, 30]}
            return None

        monkeypatch.setattr(rsi_mod, "_detect_divergence", fake)
        cfg = deepcopy(RSI_CONFIG_DEFAULTS)
        cfg["divergence"]["cooldown"] = 20  # 第二轮间隔 10 根，必须被抑制
        closes = [100.0 + 0.1 * i for i in range(60)]

        direct = rsi_divergence_events(closes, config=cfg)
        assert [e["index"] for e in direct] == [25], "cooldown 应抑制第二轮确认"
        from_events = [e for e in rsi_events(closes, config=cfg) if e["type"].startswith("divergence")]
        assert from_events == direct, "rsi_events 必须复用统一入口，不得本地复制"

    def test_study_consumes_unified_entry(self):
        assert study._project_divergence_events is rsi_divergence_events


class TestAlertDistortionProtection:
    def test_distorted_event_gets_warning(self):
        events = [
            {
                "type": "oversold_enter",
                "index": 5,
                "value": 25.0,
                "confirmed_at": 5,
                "lag": 0,
                "distorted": True,
                "degraded": ["raw_adjust"],
            }
        ]
        result = build_rsi_alerts("sh600989", [10.0] * 40, events=events)
        assert result[0]["distorted"] is True
        assert "失真警示" in result[0]["title"]
        assert "数据降级" in result[0]["title"]
        title, content = format_rsi_alert(result)
        assert "RSI 事件提醒" in title
        assert "失真警示" in content
        assert "数据降级" in content

    def test_build_alerts_passes_board_and_st(self, monkeypatch):
        seen = {}

        def fake(closes, **kwargs):
            seen.update(kwargs)
            return []

        monkeypatch.setattr(alerts_mod, "rsi_events", fake)
        build_rsi_alerts("sh688981", [10.0] * 40, board="科创板", is_st=True, bars=[{"adjust": "qfq"}])
        assert seen["code"] == "sh688981"
        assert seen["board"] == "科创板"
        assert seen["is_st"] is True
        assert seen["bars"] == [{"adjust": "qfq"}]

    def test_rsi_events_attaches_distortion_when_code_given(self):
        closes = [100.0] * 30 + [100.0 * (1 - 0.02 * i) for i in range(1, 31)]
        events = rsi_events(closes, code="sh600989", board="主板", bars=[{"adjust": "raw"}])
        assert events, "持续下跌应触发超卖事件"
        assert all("distorted" in e and "degraded" in e for e in events)
        assert any(e["distorted"] for e in events), "RSI 触 0 属 extreme，应标记失真"
        assert all("raw_adjust" in e["degraded"] for e in events)
