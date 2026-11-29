"""数据源打分模块单测（2026-11-29）。

覆盖：
- MetricsCollector 的 outcome 维度 / snapshot / reset，以及旧调用方兼容
- 五维评分：可靠性、性能、可用性、质量、合规
- 样本不足给中性分、不误报（``sampled`` / ``summarize`` 只统计有采样的源）
- 权重归一化、等级阈值
- 配置畸形容错
- score_all 的 provider 级聚合（跨域只算一次）
- CLI ``build_report`` 结构

不依赖真实网络：``_collect_fetchers`` 在测试中被替换。
"""

from __future__ import annotations

import pytest

from common import source_scoring as sc
from common.metrics import MetricsCollector


def _sample(**kwargs) -> dict:
    """构造一个 snapshot 形状的样本。"""
    base = {
        "total": 0,
        "success": 0,
        "failure": 0,
        "outcomes": {},
        "avg_ms": 0.0,
        "p95_ms": 0.0,
    }
    base.update(kwargs)
    return base


def _policy(**overrides) -> dict:
    policy = {
        "weights": dict(sc.DEFAULT_WEIGHTS),
        "latency_good_ms": 800.0,
        "latency_bad_ms": 5000.0,
        "min_samples": 5,
        "neutral_score": 70.0,
        "minimal_penalty": 25.0,
        "minimal_providers": ("ths",),
        "license_risk": {"eastmoney": "high", "baostock": "low"},
    }
    policy.update(overrides)
    return policy


# ═══════════════════════════════════════════════════════════════
# MetricsCollector
# ═══════════════════════════════════════════════════════════════


class TestMetricsCollector:
    def test_outcome_counters_and_snapshot(self):
        c = MetricsCollector()
        c.record_fetch("eastmoney", True, 120, outcome="ok")
        c.record_fetch("eastmoney", False, 300, outcome="timeout")
        c.record_fetch("eastmoney", False, 90, outcome="empty")
        snap = c.snapshot()["eastmoney"]
        assert snap["total"] == 3
        assert snap["success"] == 1
        assert snap["failure"] == 2
        assert snap["outcomes"] == {"ok": 1, "timeout": 1, "empty": 1}
        assert snap["avg_ms"] == pytest.approx(170.0)

    def test_backward_compatible_without_outcome(self):
        """旧调用方（只传 success/latency）行为不变。"""
        c = MetricsCollector()
        c.record_fetch("tencent", True, 10.0)
        snap = c.snapshot()["tencent"]
        assert snap["total"] == 1
        assert snap["outcomes"] == {}
        assert c.get_summary()["counters"]["fetch.tencent.success"] == 1

    def test_p95_uses_upper_tail(self):
        c = MetricsCollector()
        for ms in (100, 200, 300, 400, 500, 600, 700, 800, 900, 1000):
            c.record_fetch("x", True, ms, outcome="ok")
        assert c.snapshot()["x"]["p95_ms"] == 1000

    def test_reset(self):
        c = MetricsCollector()
        c.record_fetch("x", True, 1, outcome="ok")
        c.reset()
        assert c.snapshot() == {}


# ═══════════════════════════════════════════════════════════════
# 五维评分
# ═══════════════════════════════════════════════════════════════


class TestScoreProvider:
    def test_perfect_provider_scores_a(self):
        sample = _sample(
            total=100,
            success=100,
            outcomes={"ok": 100},
            avg_ms=100.0,
            p95_ms=150.0,
        )
        result = sc.score_provider(
            "baostock", sample=sample, policy=_policy(), cb_state="closed"
        )
        assert result["total"] >= 85
        assert result["grade"] == "A"
        assert result["dimensions"]["reliability"] == 100.0
        assert result["dimensions"]["performance"] == 100.0
        assert result["sampled"] is True

    def test_error_heavy_provider_scores_low(self):
        sample = _sample(
            total=100,
            success=10,
            outcomes={"ok": 10, "timeout": 60, "network": 30},
            avg_ms=4000.0,
        )
        result = sc.score_provider("eastmoney", sample=sample, policy=_policy())
        assert result["grade"] in ("C", "D")
        assert result["dimensions"]["reliability"] < 30

    def test_no_samples_is_neutral_not_penalized(self):
        result = sc.score_provider("eastmoney", sample={}, policy=_policy())
        assert result["sampled"] is False
        assert result["dimensions"]["reliability"] == 70.0
        assert result["dimensions"]["performance"] == 70.0
        assert any("样本不足" in reason for reason in result["reasons"])

    def test_429_reduces_reliability(self):
        clean = _sample(total=20, outcomes={"ok": 20}, avg_ms=100.0)
        limited = _sample(total=20, outcomes={"ok": 10, "rate_limited": 10}, avg_ms=100.0)
        policy = _policy()
        assert (
            sc.score_provider("a", sample=limited, policy=policy)["dimensions"]["reliability"]
            < sc.score_provider("b", sample=clean, policy=policy)["dimensions"]["reliability"]
        )

    def test_latency_scales_between_good_and_bad(self):
        policy = _policy()
        fast = sc.score_provider(
            "a", sample=_sample(total=10, outcomes={"ok": 10}, avg_ms=800.0), policy=policy
        )
        slow = sc.score_provider(
            "b", sample=_sample(total=10, outcomes={"ok": 10}, avg_ms=5000.0), policy=policy
        )
        assert fast["dimensions"]["performance"] == 100.0
        assert slow["dimensions"]["performance"] == 0.0

    def test_availability_states(self):
        policy = _policy()
        assert (
            sc.score_provider("a", policy=policy, enabled=False)["dimensions"]["availability"]
            == 0.0
        )
        assert (
            sc.score_provider("a", policy=policy, cb_state="open")["dimensions"]["availability"]
            == 10.0
        )
        assert (
            sc.score_provider("a", policy=policy, cb_state="half_open")["dimensions"][
                "availability"
            ]
            == 60.0
        )
        cooling = sc.score_provider("a", policy=policy, cooling=True)
        assert cooling["dimensions"]["availability"] == 40.0
        assert any("冷却" in reason for reason in cooling["reasons"])

    def test_quality_penalties(self):
        policy = _policy()
        clean = sc.score_provider(
            "eastmoney", sample=_sample(total=10, outcomes={"ok": 10}), policy=policy
        )
        empty = sc.score_provider(
            "eastmoney", sample=_sample(total=10, outcomes={"ok": 5, "empty": 5}), policy=policy
        )
        minimal = sc.score_provider(
            "ths", sample=_sample(total=10, outcomes={"ok": 10}), policy=policy
        )
        assert clean["dimensions"]["quality"] == 100.0
        assert empty["dimensions"]["quality"] < clean["dimensions"]["quality"]
        assert minimal["dimensions"]["quality"] == 75.0  # 100 - 25 minimal_penalty

    def test_compliance_by_license_risk(self):
        policy = _policy()
        low = sc.score_provider("baostock", policy=policy)["dimensions"]["compliance"]
        high = sc.score_provider("eastmoney", policy=policy)["dimensions"]["compliance"]
        unknown = sc.score_provider("nobody", policy=policy)["dimensions"]["compliance"]
        assert low == 100.0
        assert high == 30.0
        assert unknown == sc.LICENSE_SCORE["unknown"]

    def test_custom_weights_are_normalized(self):
        """权重不必相加为 1：只关心合规时应趋近合规分。"""
        policy = _policy(
            weights={
                "reliability": 0.0,
                "performance": 0.0,
                "availability": 0.0,
                "quality": 0.0,
                "compliance": 1.0,
            }
        )
        result = sc.score_provider("eastmoney", policy=policy)
        assert result["total"] == 30.0

    def test_grade_thresholds(self):
        assert sc._grade(85.0) == "A"
        assert sc._grade(84.9) == "B"
        assert sc._grade(70.0) == "B"
        assert sc._grade(55.0) == "C"
        assert sc._grade(0.0) == "D"


# ═══════════════════════════════════════════════════════════════
# 配置容错
# ═══════════════════════════════════════════════════════════════


class TestPolicyRobustness:
    @pytest.mark.parametrize(
        "raw",
        [
            None,
            [],
            "oops",
            {"weights": "bad"},
            {"weights": {"reliability": "x"}},
            {"latency_good_ms": 5000, "latency_bad_ms": 100},  # good >= bad
            {"min_samples": 0},
            {"minimal_providers": "ths"},
            {"license_risk": ["x"]},
        ],
    )
    def test_malformed_policy_falls_back(self, raw, monkeypatch):
        from config.loader import ConfigLoader

        monkeypatch.setattr(
            ConfigLoader, "load", staticmethod(lambda *a, **k: {"source_scoring": raw})
        )
        policy = sc.load_policy()
        assert set(policy["weights"]) == set(sc.DEFAULT_WEIGHTS)
        assert 0 < policy["latency_good_ms"] < policy["latency_bad_ms"]
        assert policy["min_samples"] >= 1
        assert isinstance(policy["license_risk"], dict)

    def test_real_config_policy(self):
        """仓库内真实配置应可解析出合法策略。"""
        policy = sc.load_policy()
        assert 0 < policy["latency_good_ms"] < policy["latency_bad_ms"]
        assert policy["license_risk"].get("eastmoney") == "high"


# ═══════════════════════════════════════════════════════════════
# score_all（provider 级聚合）
# ═══════════════════════════════════════════════════════════════


class _FakeCB:
    def __init__(self, state: str):
        self.state = type("S", (), {"value": state})()


class _FakeFetcher:
    def __init__(self, name: str, provider: str, enabled: bool = True, cb: str = "closed"):
        self.name = name
        self.provider = provider
        self.enabled = enabled
        self.circuit_breaker = _FakeCB(cb)


class TestScoreAll:
    def test_aggregates_provider_across_domains(self, monkeypatch):
        fetchers = {
            "quote": [
                _FakeFetcher("tencent_quote", "tencent"),
                _FakeFetcher("eastmoney_quote", "eastmoney"),
            ],
            "kline": [
                _FakeFetcher("eastmoney_kline", "eastmoney", cb="open"),
            ],
        }
        monkeypatch.setattr(sc, "_collect_fetchers", lambda domain: [
            (d, f) for d, fs in fetchers.items() for f in fs
        ])
        scores = sc.score_all()
        by_provider = {item["provider"]: item for item in scores}
        assert len(by_provider) == 2
        assert sorted(by_provider["eastmoney"]["domains"]) == ["kline", "quote"]
        # 熔断状态取最差（open）
        assert by_provider["eastmoney"]["dimensions"]["availability"] == 10.0
        assert by_provider["tencent"]["dimensions"]["availability"] == 100.0
        # 按总分降序
        assert scores[0]["total"] >= scores[-1]["total"]

    def test_summarize_ignores_unsampled_for_grades(self):
        unsampled = sc.score_provider("x", policy=_policy())
        bad = sc.score_provider(
            "y",
            sample=_sample(total=50, outcomes={"ok": 1, "timeout": 49}, avg_ms=4000.0),
            policy=_policy(),
        )
        summary = sc.summarize([unsampled, bad])
        assert summary["count"] == 2
        assert summary["sampled_count"] == 1
        assert summary["grades"]["A"] == 0
        assert summary["attention"] == ["y"]

    def test_collect_fetchers_failure_returns_empty(self, monkeypatch):
        """枚举 fetcher 失败时返回空列表，不向上抛。"""
        import builtins

        real_import = builtins.__import__

        def fake_import(name, *args, **kwargs):
            if name == "fetchers":
                raise ImportError("boom")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", fake_import)
        assert sc._collect_fetchers(None) == []


# ═══════════════════════════════════════════════════════════════
# CLI 报告结构
# ═══════════════════════════════════════════════════════════════


class TestCliReport:
    def test_build_report_structure(self, monkeypatch):
        import importlib

        cli = importlib.import_module("source_scores")
        monkeypatch.setattr(
            cli, "score_all", lambda domain=None: [
                sc.score_provider("baostock", policy=_policy(), domain=domain)
            ]
        )
        report = cli.build_report("kline")
        assert report["domain"] == "kline"
        assert report["summary"]["count"] == 1
        assert report["scores"][0]["provider"] == "baostock"

    def test_format_table_handles_empty(self):
        import importlib

        cli = importlib.import_module("source_scores")
        assert "无可评分" in cli.format_table([])

    def test_format_details_only_for_sampled_weak(self):
        import importlib

        cli = importlib.import_module("source_scores")
        good = sc.score_provider(
            "baostock",
            sample=_sample(total=20, outcomes={"ok": 20}, avg_ms=100.0),
            policy=_policy(),
        )
        assert cli.format_details([good]).strip() == ""
