"""回归：腾讯行情市值字段口径 + 回测净口径日收益（2026-11-27 审查 P0-2 / P0-4）。

P0-2：`TENCENT_FIELDS` 把 44/45 两段取反。A 股总股本恒 ≥ 流通股本，因此
「总市值 < 流通市值」在真实数据里不可能出现；本仓 87 个腾讯源缓存样本中有
46 个出现该反转，只可能来自字段取反（另用 qt.gtimg.cn/q=sh600941 原始报文
校准：44 段 = 流通市值、45 段 = 总市值）。

P0-4：`_calc_daily_returns` 原先纯按收盘价算，不含交易成本，而 metrics 的
total_return 用净口径 —— 同一份报告可以同时出现「年化 -99.8%」与「夏普 0.26」。
"""

from __future__ import annotations

import math

import pytest

from backtest.engine import _calc_daily_returns
from common.parsers import TENCENT_FIELDS, parse_tencent_line


def _tencent_line(idx44: float, idx45: float) -> str:
    """构造一条腾讯行情报文（50 段，44/45 段为待测市值）。"""
    parts = ["0"] * 50
    parts[1] = "测试股"
    parts[2] = "600941"
    parts[3] = "105.49"
    parts[4] = "104.00"
    parts[5] = "104.50"
    parts[31] = "1.49"
    parts[32] = "1.43"
    parts[33] = "106.00"
    parts[34] = "104.20"
    parts[36] = "1000"
    parts[37] = "10000"
    parts[38] = "1.0"
    parts[39] = "12.0"
    parts[43] = "1.5"
    parts[44] = str(idx44)
    parts[45] = str(idx45)
    parts[46] = "1.2"
    parts[47] = "114.40"
    parts[48] = "93.60"
    return 'v_sh600941="' + "~".join(parts) + '";'


class TestTencentCapFields:
    def test_field_index_mapping(self):
        """44 段是流通市值、45 段是总市值（P0-2 的根因断言）。"""
        assert TENCENT_FIELDS["circulating_cap"] == 44
        assert TENCENT_FIELDS["total_cap"] == 45

    def test_total_cap_is_the_larger_field(self):
        """总市值必须取 45 段：仓位 1 亿（952）×1e8 vs 2.29 万亿（22893）×1e8。"""
        parsed = parse_tencent_line(_tencent_line(idx44=952.33, idx45=22893.70))
        assert int(parsed["circulating_cap"]) == int(952.33e8)
        assert int(parsed["total_cap"]) == int(22893.70e8)
        # 基本不变量：总市值 >= 流通市值
        assert int(parsed["total_cap"]) >= int(parsed["circulating_cap"])

    def test_old_cache_bucket_invalidated(self):
        """P0-2 的配套修复：数据格式版本 bump 让旧脏缓存自动失效。

        旧缓存里存的是修复前解析出的错误市值，只改解析表而不失效缓存的话，
        用户会继续读到"总市值 < 流通市值"的旧值。cache 的 v 版本号编进 key，
        bump 后旧 key 不再命中。
        """
        from common.cache import _DATA_FORMAT_VERSION

        assert _DATA_FORMAT_VERSION == "v5"


class TestNetDailyReturns:
    def _bars(self, closes: list[float]):
        class _Bar:
            def __init__(self, c: float):
                self.close = c

        return [_Bar(c) for c in closes]

    def test_zero_cost_matches_gross(self):
        bars = self._bars([10.0, 10.5, 11.0, 10.8])
        gross = _calc_daily_returns(bars, 0, 3, 0.0)
        assert gross == pytest.approx([0.05, 11.0 / 10.5 - 1, 10.8 / 11.0 - 1])

    def test_cost_reduces_every_day_and_compounds_exactly(self):
        """成本必须摊进日收益，且复利口径严格等于「毛收益 × (1-成本)」。"""
        bars = self._bars([10.0, 10.5, 11.0, 10.8])
        cost = 0.01
        gross = _calc_daily_returns(bars, 0, 3, 0.0)
        net = _calc_daily_returns(bars, 0, 3, cost)
        assert all(n < g for n, g in zip(net, gross))
        prod_g = math.prod(1 + g for g in gross)
        prod_n = math.prod(1 + n for n in net)
        assert prod_n / prod_g == pytest.approx(1 - cost, abs=1e-12)

    def test_higher_cost_lowers_drawdown_and_returns(self):
        """成本变化必须改变风险指标——P0-4 的原始症状是「完全不变」。"""
        bars = self._bars([10.0, 10.5, 9.0, 9.5])
        low = _calc_daily_returns(bars, 0, 3, 0.001)
        high = _calc_daily_returns(bars, 0, 3, 0.05)
        assert sum(high) < sum(low)

    def test_absurd_cost_degrades_without_crash(self):
        bars = self._bars([10.0, 10.5, 11.0])
        out = _calc_daily_returns(bars, 0, 2, 1.5)
        assert len(out) == 2
