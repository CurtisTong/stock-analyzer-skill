"""数据获取风控增强测试（2026-11-29 调研落地）。

覆盖：
- RateLimiter 最小请求间隔（批量逐股限速 / 并发原子预留 / 不泄漏 permit）
- 配置畸形容错（畸形 YAML 不得让取数链路在启动阶段崩溃）
- 风控面冷却的强弱信号语义（403 立即冷却；NetworkError 达阈值才冷却；成功清零）
- 三条 failover 路径接入（DataFetcherManager / fetch_with_breaker / fetch_with_fallback）
- 冷却到期后恢复取数
- YAML 配置契约（键存在、类型正确、东财与 efinance 同组）

不依赖真实网络。风控面全局状态由 tests/conftest.py 的 autouse fixture 统一清理。
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from common.exceptions import HTTPStatusError, NetworkError, RateLimitError
from common.fetcher_base import BaseFetcher, DataFetcherManager, fetch_with_fallback
from common.rate_limiter import RateLimiter, get_rate_limiter, reset_rate_limiter
import common.risk_group as rg


class FakeClock:
    """可控时钟：sleep 只推进逻辑时间，不真的等待。"""

    def __init__(self, now: float = 1000.0):
        self.now = now
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


@pytest.fixture(autouse=True)
def _isolate_rate_limiter():
    """重置 RateLimiter 单例（风控面状态由 tests/conftest.py 统一清理）。"""
    reset_rate_limiter()
    yield
    reset_rate_limiter()


@pytest.fixture
def clock(monkeypatch) -> FakeClock:
    """把两个模块的时钟都替换成可控假时钟（monotonic 为节流/冷却基准）。"""
    fake = FakeClock()
    monkeypatch.setattr("common.rate_limiter.time", SimpleNamespace(
        monotonic=fake.time, time=fake.time, sleep=fake.sleep
    ))
    monkeypatch.setattr("common.risk_group.time", SimpleNamespace(monotonic=fake.time))
    return fake


class _Fetcher(BaseFetcher):
    """可控 fetcher：按 actions 序列依次抛异常或返回数据（用尽后返回数据）。"""

    def __init__(self, name, priority, actions=None, payload=None, raise_exc=None):
        super().__init__(name, priority=priority)
        self.actions = list(actions or [])
        self.raise_exc = raise_exc
        self.payload = payload if payload is not None else {"src": name}
        self.call_count = 0

    def fetch(self, code: str = "", **kwargs):
        self.call_count += 1
        action = self.actions.pop(0) if self.actions else None
        if isinstance(action, Exception):
            raise action
        if self.raise_exc is not None:
            raise self.raise_exc
        return self.payload


# ═══════════════════════════════════════════════════════════════
# 最小请求间隔
# ═══════════════════════════════════════════════════════════════


class TestRequestPacing:
    def test_default_no_pacing(self, clock):
        """默认 min_interval=0 时不引入任何等待（向后兼容）。"""
        rl = RateLimiter()
        for _ in range(3):
            rl.acquire("eastmoney")
            rl.release("eastmoney")
        assert clock.sleeps == []

    def test_min_interval_spaces_requests(self, clock):
        """同 provider 第二次 acquire 应等待 min_interval。"""
        rl = RateLimiter(min_interval=0.05)
        rl.acquire("eastmoney")
        rl.release("eastmoney")
        rl.acquire("eastmoney")
        rl.release("eastmoney")
        assert clock.sleeps == [pytest.approx(0.05)]

    def test_per_provider_override(self, clock):
        """provider_min_interval 覆盖全局值，未配置 provider 用全局值。"""
        rl = RateLimiter(min_interval=0.01, provider_min_interval={"eastmoney": 0.2})
        assert rl._min_interval_for("eastmoney") == 0.2
        assert rl._min_interval_for("tencent") == 0.01
        rl.acquire("eastmoney")
        rl.release("eastmoney")
        rl.acquire("eastmoney")
        rl.release("eastmoney")
        assert clock.sleeps == [pytest.approx(0.2)]

    def test_concurrent_reservations_are_distinct(self, clock):
        """并发预留的时隙互不相同，避免同时醒来后间隔失效。"""
        rl = RateLimiter(min_interval=0.1)
        results: list[float] = []
        lock = threading.Lock()
        barrier = threading.Barrier(3)

        def worker():
            barrier.wait()
            delay = rl._pace_delay("eastmoney")
            with lock:
                results.append(delay)

        threads = [threading.Thread(target=worker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(results) == pytest.approx([0.0, 0.1, 0.2])

    def test_pacing_sleep_before_holding_permit(self, clock):
        """限速 sleep 在拿槽之前，不压低并发、不泄漏 permit。"""
        observed: list[int] = []
        rl = RateLimiter(max_concurrent=2, min_interval=0.05)
        original_sleep = clock.sleep

        def recording_sleep(seconds):
            observed.append(rl._get_semaphore("eastmoney")._value)
            original_sleep(seconds)

        import common.rate_limiter as rl_mod

        rl_mod.time.sleep = recording_sleep
        rl.acquire("eastmoney")
        rl.release("eastmoney")
        rl.acquire("eastmoney")
        rl.release("eastmoney")
        assert observed == [2]  # sleep 时两个 permit 都还在池里

    def test_reset_clears_pacing_state(self, clock):
        rl = RateLimiter(min_interval=1.0)
        rl._pace_delay("eastmoney")
        assert "eastmoney" in rl.stats()["next_allowed"]
        rl.reset("eastmoney")
        assert "eastmoney" not in rl.stats()["next_allowed"]


# ═══════════════════════════════════════════════════════════════
# 配置畸形容错（P1-1）
# ═══════════════════════════════════════════════════════════════


MALFORMED_CONFIGS = {
    "rate_limit=null": {"rate_limit": None},
    "rate_limit=list": {"rate_limit": [1, 2]},
    "min_interval=null": {"rate_limit": {"min_interval": None}},
    "min_interval=str": {"rate_limit": {"min_interval": "abc"}},
    "provider_min_interval=list": {"rate_limit": {"provider_min_interval": [0.1]}},
    "provider_min_interval=str": {"rate_limit": {"provider_min_interval": "eastmoney"}},
    "provider value=null": {"rate_limit": {"provider_min_interval": {"eastmoney": None}}},
    "default_max_concurrent=0": {"rate_limit": {"default_max_concurrent": 0}},
    "risk_groups=list": {"risk_groups": ["eastmoney"]},
    "risk_group_cooldown=str": {"rate_limit": {"risk_group_cooldown": "abc"}},
    "network_threshold=abc": {"rate_limit": {"risk_group_network_failure_threshold": "abc"}},
}


@pytest.mark.parametrize("name,cfg", list(MALFORMED_CONFIGS.items()))
def test_malformed_config_does_not_crash(name, cfg, monkeypatch):
    """畸形配置必须退回默认值，而不是让取数链路在启动阶段抛异常。"""
    from config.loader import ConfigLoader

    monkeypatch.setattr(ConfigLoader, "load", staticmethod(lambda *a, **k: cfg))
    reset_rate_limiter()
    try:
        limiter = get_rate_limiter()
        assert limiter.max_concurrent >= 1
        assert limiter.min_interval >= 0.0
        # 冷却策略读取同样不得抛异常
        assert rg.is_cooling_down("eastmoney") in (True, False)
        policy = rg.stats()
        assert policy["cooldown"] > 0
        assert policy["network_failure_threshold"] >= 1
    finally:
        reset_rate_limiter()
        rg.reset()


def test_provider_min_interval_non_dict_ignored(monkeypatch):
    """provider_min_interval 写成列表时应被忽略而非崩溃。"""
    from config.loader import ConfigLoader

    monkeypatch.setattr(
        ConfigLoader,
        "load",
        staticmethod(lambda *a, **k: {"rate_limit": {"provider_min_interval": [0.1, 0.2]}}),
    )
    reset_rate_limiter()
    try:
        assert get_rate_limiter().provider_min_interval == {}
    finally:
        reset_rate_limiter()


# ═══════════════════════════════════════════════════════════════
# 风控面强弱信号语义（P1-2）
# ═══════════════════════════════════════════════════════════════


class TestRiskGroupSignals:
    def test_403_cools_whole_group_immediately(self, clock):
        """403 是强信号：立即冷却整组，且清零弱信号计数。"""
        rg.note_failure("eastmoney")
        rg.mark_blocked("eastmoney")
        assert rg.is_cooling_down("eastmoney") is True
        assert rg.is_cooling_down("efinance") is True  # 同风控面
        assert rg.is_cooling_down("tencent") is False  # 不同风控面
        assert rg.remaining_cooldown("efinance") == pytest.approx(30.0)
        assert rg.stats()["consecutive_failures"] == {}

    def test_single_network_error_does_not_cool(self, clock):
        """单次 NetworkError 是弱信号，不应冷却整面（否则误伤同组健康源）。"""
        assert rg.note_failure("eastmoney") is False
        assert rg.is_cooling_down("eastmoney") is False
        assert rg.stats()["consecutive_failures"]["eastmoney"] == 1

    def test_threshold_network_errors_cool(self, clock):
        """连续网络失败达阈值（默认 3）后冷却整面。"""
        assert rg.note_failure("eastmoney") is False
        assert rg.note_failure("efinance") is False  # 同组累计
        assert rg.note_failure("eastmoney") is True  # 第 3 次触发
        assert rg.is_cooling_down("efinance") is True
        assert rg.stats()["consecutive_failures"] == {}

    def test_success_resets_failure_counter(self, clock):
        """组内成功请求清零计数（证明风控面健康）。"""
        rg.note_failure("eastmoney")
        rg.note_failure("eastmoney")
        rg.note_success("efinance")  # 同组成功
        assert rg.stats()["consecutive_failures"] == {}

    def test_cooldown_expires(self, clock):
        rg.mark_blocked("eastmoney")
        assert rg.is_cooling_down("eastmoney") is True
        clock.now += 31.0
        assert rg.is_cooling_down("efinance") is False
        assert rg.remaining_cooldown("eastmoney") == 0.0

    def test_unconfigured_provider_is_its_own_group(self):
        assert rg.get_risk_group("unknown_provider") == "unknown_provider"
        rg.mark_blocked("unknown_provider")
        assert rg.is_cooling_down("unknown_provider") is True
        assert rg.is_cooling_down("eastmoney") is False


# ═══════════════════════════════════════════════════════════════
# Manager 编排集成
# ═══════════════════════════════════════════════════════════════


class TestManagerRiskCooldown:
    def test_403_skips_same_group_and_uses_other_plane(self, clock):
        """403 后同组（efinance）被跳过，跨风控面（tencent）仍可用。"""
        a = _Fetcher("a_eastmoney", 10, raise_exc=HTTPStatusError("u", 403))
        b = _Fetcher("b_efinance", 8)
        c = _Fetcher("c_tencent", 5)
        mgr = DataFetcherManager([a, b, c])

        assert mgr.fetch("600519") == {"src": "c_tencent"}
        assert a.call_count == 1
        assert b.call_count == 0, "同风控面应被跳过"
        assert c.call_count == 1
        events = [e["event"] for e in mgr.fallback_chain("600519")]
        assert "http_error" in events
        assert "risk_group_cooldown" in events

    def test_single_timeout_does_not_skip_healthy_same_group(self, clock):
        """关键回归：单次超时不得让同组健康源被跳过（P1-2 修复点）。"""
        a = _Fetcher("a_eastmoney", 10, actions=[NetworkError("u", "timeout")])
        b = _Fetcher("b_efinance", 8)
        mgr = DataFetcherManager([a, b])
        assert mgr.fetch("600519") == {"src": "b_efinance"}
        assert b.call_count == 1, "同组健康源应被正常尝试"

    def test_repeated_timeouts_eventually_cool_group(self, clock):
        """同组连续网络失败达阈值后，整组被跳过（不再逐个烧源）。"""
        a = _Fetcher("a_eastmoney", 10, raise_exc=NetworkError("u", "timeout"))
        b = _Fetcher("b_efinance", 8, raise_exc=NetworkError("u", "timeout"))
        c = _Fetcher("c_tencent", 5)
        mgr = DataFetcherManager([a, b, c])

        mgr.fetch("600519")  # a=1, b=2 -> 未达阈值，c 兜底
        assert rg.is_cooling_down("eastmoney") is False
        b_calls_after_first = b.call_count

        mgr.fetch("600520")  # a=3 -> 触发冷却，b 被跳过
        assert rg.is_cooling_down("eastmoney") is True
        assert b.call_count == b_calls_after_first, "冷却后同组源不应继续被调用"

    def test_404_does_not_trigger_cooldown(self, clock):
        """404 是业务错误，不应把同组源一起冷却。"""
        a = _Fetcher("a_eastmoney", 10, raise_exc=HTTPStatusError("u", 404))
        b = _Fetcher("b_efinance", 8)
        mgr = DataFetcherManager([a, b])
        assert mgr.fetch("600519") == {"src": "b_efinance"}
        assert b.call_count == 1
        assert rg.is_cooling_down("eastmoney") is False

    def test_429_does_not_trigger_group_cooldown(self, clock):
        """429 由 RateLimiter 单独退避，不应冷却整面。"""
        a = _Fetcher("a_eastmoney", 10, actions=[RateLimitError("u"), RateLimitError("u")])
        b = _Fetcher("b_efinance", 8)
        mgr = DataFetcherManager([a, b])
        assert mgr.fetch("600519") == {"src": "b_efinance"}
        assert b.call_count == 1
        assert rg.is_cooling_down("eastmoney") is False

    def test_cooldown_expiry_restores_fetch(self, clock):
        """冷却到期后 manager 恢复取数（不永久跳过）。"""
        a = _Fetcher("a_eastmoney", 10, actions=[HTTPStatusError("u", 403)])
        b = _Fetcher("b_efinance", 8)
        mgr = DataFetcherManager([a, b])

        # 第一次：a 403 -> 整面冷却，b 同组被跳过 -> 全部失败
        assert mgr.fetch("600519") is None
        assert rg.is_cooling_down("eastmoney") is True
        assert b.call_count == 0, "冷却期内同组源不应被调用"

        clock.now += 31.0
        # 冷却解除：a 的 actions 已用尽，本次返回数据
        assert mgr.fetch("600520") == {"src": "a_eastmoney"}
        assert rg.is_cooling_down("eastmoney") is False

    def test_fetch_with_fallback_respects_cooldown(self, clock):
        """chip/event 等走 fetch_with_fallback 的域同样生效。"""
        a = _Fetcher("a_eastmoney", 10, raise_exc=HTTPStatusError("u", 403))
        b = _Fetcher("b_efinance", 8)
        c = _Fetcher("c_tencent", 5)
        assert fetch_with_fallback([a, b, c], "600519") == {"src": "c_tencent"}
        assert b.call_count == 0


# ═══════════════════════════════════════════════════════════════
# YAML 配置契约（值无关，避免改配置即挂测试）
# ═══════════════════════════════════════════════════════════════


class TestConfigContract:
    def test_risk_groups_mapping(self):
        """efinance 与 eastmoney 必须同组；各 provider 映射为字符串。"""
        assert rg.get_risk_group("efinance") == rg.get_risk_group("eastmoney")
        assert isinstance(rg.get_risk_group("tencent"), str)

    def test_rate_limit_keys_and_types(self):
        cfg = __import__("config.loader", fromlist=["ConfigLoader"]).ConfigLoader.load(
            "data_source.yaml"
        )
        rate = cfg["rate_limit"]
        assert isinstance(rate["min_interval"], (int, float))
        assert isinstance(rate["provider_min_interval"], dict)
        assert isinstance(rate["risk_group_cooldown"], (int, float))
        assert int(rate["risk_group_network_failure_threshold"]) >= 1

    def test_pacing_default_is_bounded_for_bulk(self):
        """默认 eastmoney 节流不应超过 0.1s：更高会让批量财务超过 480s 窗口。"""
        limiter = get_rate_limiter()
        assert limiter._min_interval_for("eastmoney") <= 0.1
