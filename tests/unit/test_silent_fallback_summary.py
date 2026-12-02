"""log_silent_fallback 的跑批统计与汇总（v1.34.0）。

背景：去重/限速让一次全市场筛选的 warning 从 3323 条收缩到个位数（好），
但收缩之后"这次到底降级了几次"反而不可见（坏）——跑批结束只剩零散几行，
没人知道被抑制了多少。本用例锁死四条性质：

1. 统计是只读快照，取数不改变去重状态；
2. ``suppressed`` = 被永久去重（可选依赖）或 60s 时间窗拦下的调用次数；
3. ``warnings_emitted`` 只统计真正落到 WARNING 的记录；
4. ``reset_dedupe`` 同时清空统计（测试隔离依赖这一点）。
"""

from __future__ import annotations

import logging

import pytest

from common.exceptions import silent_fallback as sf


@pytest.fixture(autouse=True)
def _reset():
    sf.reset_dedupe()
    yield
    sf.reset_dedupe()


def _optional_dep_exc() -> ModuleNotFoundError:
    return ModuleNotFoundError("No module named 'akshare'", name="akshare")


class TestStats:
    def test_clean_state_has_zero_stats_and_no_summary(self):
        assert sf.silent_fallback_stats() == {
            "optional_dep_kinds": 0,
            "real_failure_sites": 0,
            "warnings_emitted": 0,
            "suppressed": 0,
        }
        assert sf.format_silent_fallback_summary() is None

    def test_optional_dep_dedupe_counts_suppressed(self, caplog):
        caplog.set_level(logging.DEBUG)
        exc = _optional_dep_exc()
        for _ in range(100):
            sf.log_silent_fallback("akshare_industry.fetch_industry", exc, fallback_reason="可选依赖")

        stats = sf.silent_fallback_stats()
        assert stats["optional_dep_kinds"] == 1
        assert stats["warnings_emitted"] == 0  # 可选依赖只走 debug，不产生 warning
        assert stats["suppressed"] == 99  # 100 次里 99 次被永久去重拦下

    def test_real_failure_window_counts(self, caplog):
        caplog.set_level(logging.WARNING)
        exc = ConnectionError("upstream reset")
        for _ in range(5):
            sf.log_silent_fallback("fetchers.quote.eastmoney", exc)

        stats = sf.silent_fallback_stats()
        assert stats["real_failure_sites"] == 1
        assert stats["warnings_emitted"] == 1
        assert stats["suppressed"] == 4

    def test_distinct_locations_are_distinct_sites(self, caplog):
        caplog.set_level(logging.WARNING)
        exc = ConnectionError("upstream reset")
        for loc in ("fetchers.quote.eastmoney", "fetchers.kline.sina", "data.event.fetch"):
            sf.log_silent_fallback(loc, exc)

        stats = sf.silent_fallback_stats()
        assert stats["real_failure_sites"] == 3
        assert stats["warnings_emitted"] == 3
        assert stats["suppressed"] == 0

    def test_stats_snapshot_does_not_mutate_state(self, caplog):
        caplog.set_level(logging.WARNING)
        sf.log_silent_fallback("fetchers.quote.eastmoney", ConnectionError("x"))

        first = sf.silent_fallback_stats()
        second = sf.silent_fallback_stats()
        assert first == second


class TestSummary:
    def test_summary_renders_every_dimension(self, caplog):
        caplog.set_level(logging.WARNING)
        optional = _optional_dep_exc()
        for _ in range(3):
            sf.log_silent_fallback("akshare_industry.fetch_industry", optional)
        real = ConnectionError("upstream reset")
        for _ in range(3):
            sf.log_silent_fallback("fetchers.quote.eastmoney", real)

        message = sf.format_silent_fallback_summary()
        assert message is not None
        assert message.startswith("⚠️ 降级汇总（本进程）:")
        assert "已告警 1 条" in message
        assert "涉及 1 处真实故障" in message
        assert "可选依赖缺失 1 类" in message
        # 可选依赖 3 次里抑制 2 次 + 真实故障 3 次里抑制 2 次
        assert "抑制重复 4 次" in message

    def test_summary_omits_zero_dimensions(self):
        assert (
            sf.format_silent_fallback_summary(
                {
                    "optional_dep_kinds": 0,
                    "real_failure_sites": 1,
                    "warnings_emitted": 2,
                    "suppressed": 0,
                }
            )
            == "⚠️ 降级汇总（本进程）: 已告警 2 条 / 涉及 1 处真实故障"
        )

    def test_reset_clears_stats(self, caplog):
        caplog.set_level(logging.WARNING)
        sf.log_silent_fallback("fetchers.quote.eastmoney", ConnectionError("x"))
        assert sf.silent_fallback_stats()["real_failure_sites"] == 1

        sf.reset_dedupe()
        assert sf.silent_fallback_stats() == {
            "optional_dep_kinds": 0,
            "real_failure_sites": 0,
            "warnings_emitted": 0,
            "suppressed": 0,
        }
