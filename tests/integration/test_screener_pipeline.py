"""
screener.py 单元测试：覆盖策略配置、因子评分、硬过滤、load_universe、技术指标。
"""

import argparse
import json
import math
import pytest

from screener import (
    STRATEGIES,
    hard_filter,
    latest_finance,
    load_universe,
    load_full_market_universe,
    pre_screen_quotes,
    liquidity_score,
    momentum_score,
    quality_score,
    valuation_score,
    volume_price_features,
    daily_features,
    analyze_code,
    get_industry_threshold,
    load_industry_thresholds,
)
from classifier import infer_industry
from technical.core import ema
from technical.macd import macd_full as macd_features
from technical.rsi import rsi_features


# 为方便测试 hard_filter 构造 args 对象
def _make_args(**kwargs):
    defaults = {
        "min_amount": 5000,
        "min_cap": 40,
        "exclude_loss": False,
        "exclude_board": "",
    }
    defaults.update(kwargs)
    return argparse.Namespace(**defaults)


# ====================================================================
# 1. STRATEGIES 配置
# ====================================================================
class TestStrategies:
    """验证 5 种策略的配置完整性。"""

    def test_all_strategies_exist(self):
        expected = {
            "balanced",
            "quality_value",
            "growth_momentum",
            "defensive",
            "turning_point",
            "ma_volume_momentum",
        }
        assert set(STRATEGIES.keys()) == expected

    @pytest.mark.parametrize("name", list(STRATEGIES.keys()))
    def test_weight_sum_to_one(self, name):
        cfg = STRATEGIES[name]
        keys = [
            "quality",
            "valuation",
            "momentum",
            "liquidity",
            "volatility",
            "dividend",
            "chip",
            "event",  # (#10) event 权重激活后纳入归一化校验
        ]
        total = sum(cfg.get(k, 0) for k in keys)
        assert abs(total - 1.0) < 1e-9, f"{name} 权重之和 {total} != 1.0"

    @pytest.mark.parametrize("name", list(STRATEGIES.keys()))
    def test_has_label(self, name):
        assert "label" in STRATEGIES[name]
        assert isinstance(STRATEGIES[name]["label"], str)
        assert len(STRATEGIES[name]["label"]) > 0

    @pytest.mark.parametrize("name", list(STRATEGIES.keys()))
    def test_weights_are_positive(self, name):
        cfg = STRATEGIES[name]
        for k in ["quality", "valuation", "momentum", "liquidity", "volatility"]:
            assert cfg.get(k, 0) > 0, f"{name}.{k} 应为正数"


# ====================================================================
# 2. ema 技术指标
# ====================================================================
class TestEma:
    """EMA 计算逻辑测试。"""

    def test_short_data_returns_mean(self):
        # 数据不足 period 时返回均值
        result = ema([10, 11, 12], 5)
        assert result == pytest.approx(11.0)

    def test_empty_returns_zero(self):
        assert ema([], 10) == 0

    def test_exact_period_returns_sma(self):
        prices = [10.0, 11.0, 12.0, 13.0, 14.0]
        assert ema(prices, 5) == pytest.approx(12.0)

    def test_ema_follows_price_direction(self):
        # 上升序列 EMA 应低于最新价（滞后性）
        prices = list(range(10, 30))
        result = ema(prices, 10)
        assert result < prices[-1]
        assert result > prices[0]


# ====================================================================
# 3. macd_features
# ====================================================================
class TestMacdFeatures:
    """MACD 特征计算。"""

    def test_short_data_returns_none(self):
        assert macd_features([1.0] * 20) is None

    def test_returns_all_fields(self):
        # 构造一个足够长的序列
        closes = [10 + i * 0.1 for i in range(50)]
        result = macd_features(closes)
        assert result is not None
        assert {"dif", "dea", "macd_bar", "signal"}.issubset(set(result.keys()))

    def test_signal_is_valid(self):
        closes = [10 + i * 0.1 for i in range(50)]
        result = macd_features(closes)
        assert result["signal"] in (-1, 0, 1)


# ====================================================================
# 4. rsi_features
# ====================================================================
class TestRsiFeatures:
    """RSI 计算。"""

    def test_short_data_returns_default(self):
        result = rsi_features([50.0] * 10, period=14)
        assert result is None

    def test_all_gains_gives_100(self):
        # 全涨序列 -> RSI=100, 超买
        closes = [float(i) for i in range(30)]
        result = rsi_features(closes, period=14)
        assert result["rsi"] == pytest.approx(100.0)
        assert result["signal"] == -1  # 超买

    def test_all_losses_gives_0(self):
        # 全跌序列 -> RSI=0, 超卖
        closes = [float(30 - i) for i in range(30)]
        result = rsi_features(closes, period=14)
        assert result["rsi"] == pytest.approx(0.0)
        assert result["signal"] == 1  # 超卖

    def test_moderate_rsi_no_signal(self):
        # 交替涨跌小幅波动 -> RSI 应在 30-70 之间，无信号
        closes = [50.0]
        for i in range(30):
            closes.append(closes[-1] + (0.5 if i % 2 == 0 else -0.5))
        result = rsi_features(closes, period=14)
        assert result["signal"] == 0


# ====================================================================
# 5. volume_price_features
# ====================================================================
class TestVolumePriceFeatures:
    """量价关系分析。"""

    def test_short_data_returns_neutral(self):
        result = volume_price_features([1, 2, 3], [100, 200, 300])
        assert result["signal"] == 0
        assert "数据不足" in result["desc"]

    def test_price_up_volume_up_bullish(self):
        # 价格涨 + 放量 -> 正信号
        closes = [10.0] * 10 + [11.0] * 10
        volumes = [1000] * 10 + [2000] * 10
        result = volume_price_features(closes, volumes)
        assert result["signal"] == 1

    def test_price_down_volume_down_bullish(self):
        # 价格跌 + 缩量 -> 正信号（抛压减轻）
        closes = [11.0] * 10 + [10.0] * 10
        volumes = [2000] * 10 + [1000] * 10
        result = volume_price_features(closes, volumes)
        assert result["signal"] == 1


# ====================================================================
# 6. quality_score
# ====================================================================
class TestQualityScore:
    """质量因子评分。"""

    def test_sample_finance_score_range(self, sample_finance):
        score = quality_score(sample_finance)
        assert 0 <= score <= 100

    def test_empty_finance_neutral_score(self):
        # 空财务数据（抓取失败）→ 中性 50（原 12 分是负债率 0 被当最优的
        # 误导低分，缺失应中性而非惩罚）
        score = quality_score({})
        assert score == pytest.approx(50.0)

    def test_high_quality_scores_higher(self, sample_finance):
        high = quality_score(sample_finance)
        low = quality_score(
            {
                "ROEJQ": "2",
                "PARENTNETPROFITTZ": "-10",
                "TOTALOPERATEREVETZ": "-5",
                "XSMLL": "5",
                "ZCFZL": "90",
                "EPSJB": "0.1",
                "MGJYXJJE": "0.05",
            }
        )
        assert high > low

    def test_cashflow_bonus(self):
        # EPS > 0 且经营现金流 > 0 时有额外加分
        with_cf = quality_score(
            {
                "ROEJQ": "15",
                "PARENTNETPROFITTZ": "20",
                "TOTALOPERATEREVETZ": "10",
                "XSMLL": "30",
                "ZCFZL": "50",
                "EPSJB": "2.0",
                "MGJYXJJE": "3.0",
            }
        )
        without_cf = quality_score(
            {
                "ROEJQ": "15",
                "PARENTNETPROFITTZ": "20",
                "TOTALOPERATEREVETZ": "10",
                "XSMLL": "30",
                "ZCFZL": "50",
                "EPSJB": "2.0",
                "MGJYXJJE": "-1.0",
            }
        )
        assert with_cf > without_cf


# ====================================================================
# 7. valuation_score
# ====================================================================
class TestValuationScore:
    """估值因子评分。"""

    def test_sample_data_score_range(self, sample_quote, sample_finance):
        score = valuation_score(sample_quote, sample_finance)
        assert 0 <= score <= 100

    def test_low_pe_beats_high_pe(self, sample_finance):
        low_pe = {"pe": "8", "pb": "2"}
        high_pe = {"pe": "80", "pb": "10"}
        assert valuation_score(low_pe, sample_finance) > valuation_score(high_pe, sample_finance)

    def test_peg_bonus(self, sample_finance):
        # 低 PEG 应得到额外加分
        q_low_peg = {"pe": "10", "pb": "2"}
        q_no_peg = {"pe": "10", "pb": "2"}
        fin_high_growth = {**sample_finance, "PARENTNETPROFITTZ": "50"}
        fin_no_growth = {**sample_finance, "PARENTNETPROFITTZ": "0"}
        assert valuation_score(q_low_peg, fin_high_growth) > valuation_score(q_no_peg, fin_no_growth)


# ====================================================================
# 8. momentum_score
# ====================================================================
class TestMomentumScore:
    """动量因子评分。"""

    def _make_features(self, **kwargs):
        defaults = {
            "trend": 1,
            "ret20": 5.0,
            "volume_ratio": 1.2,
            "macd_signal": 0,
            "rsi": 50,
            "vol_price_signal": 0,
        }
        defaults.update(kwargs)
        return defaults

    def test_sample_data_score_range(self, sample_quote):
        features = self._make_features()
        score = momentum_score(features, sample_quote)
        assert 0 <= score <= 100

    def test_uptrend_scores_higher(self, sample_quote):
        up = momentum_score(self._make_features(trend=1), sample_quote)
        down = momentum_score(self._make_features(trend=-1), sample_quote)
        assert up > down

    def test_macd_golden_cross_bonus(self, sample_quote):
        golden = momentum_score(self._make_features(macd_signal=1), sample_quote)
        neutral = momentum_score(self._make_features(macd_signal=0), sample_quote)
        death = momentum_score(self._make_features(macd_signal=-1), sample_quote)
        assert golden > neutral > death

    def test_limit_up_no_penalty_in_momentum(self, sample_quote):
        """涨跌停扣分已移至 hard_filter，momentum_score 不再重复扣分"""
        normal = momentum_score(self._make_features(), sample_quote)
        limit_up = momentum_score(self._make_features(), {**sample_quote, "change_pct": "9.8"})
        # momentum_score 不再对涨跌停扣分，两者应相等
        assert normal == limit_up

    def test_rsi_extreme_penalty(self, sample_quote):
        normal = momentum_score(self._make_features(rsi=50), sample_quote)
        overbought = momentum_score(self._make_features(rsi=85), sample_quote)
        assert normal > overbought

    def test_volume_price_divergence_penalty(self, sample_quote):
        good = momentum_score(self._make_features(vol_price_signal=1), sample_quote)
        bad = momentum_score(self._make_features(vol_price_signal=-1), sample_quote)
        assert good > bad


# ====================================================================
# 9. liquidity_score
# ====================================================================
class TestLiquidityScore:
    """流动性因子评分。"""

    def test_sample_data_score_range(self, sample_quote):
        score = liquidity_score(sample_quote)
        assert 0 <= score <= 100

    def test_higher_amount_scores_higher(self):
        high = liquidity_score({"amount": "200000", "total_cap": "500", "turnover": "2"})
        low = liquidity_score({"amount": "1000", "total_cap": "10", "turnover": "0.1"})
        assert high > low

    def test_ideal_turnover_gets_max_turnover_score(self):
        # 使用较小的 amount/cap 避免 clamp 到 100（amount 单位为元）
        ideal = liquidity_score({"amount": "300000000", "total_cap": "80", "turnover": "3"})
        extreme = liquidity_score({"amount": "300000000", "total_cap": "80", "turnover": "20"})
        assert ideal > extreme


# ====================================================================
# 10. hard_filter
# ====================================================================
class TestHardFilter:
    """硬过滤逻辑。"""

    def test_normal_stock_passes(self, sample_quote, sample_finance):
        args = _make_args()
        reasons, _ = hard_filter(sample_quote, sample_finance, args)
        assert reasons == []

    def test_st_stock_filtered(self, sample_finance):
        args = _make_args()
        quote = {
            "name": "ST某某",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert any("ST" in r for r in reasons)

    def test_star_st_filtered(self, sample_finance):
        args = _make_args()
        quote = {
            "name": "*ST退市",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert any("ST" in r for r in reasons)

    def test_low_amount_filtered(self, sample_finance):
        args = _make_args(min_amount=5000)
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert any("成交额" in r for r in reasons)

    def test_low_cap_filtered(self, sample_finance):
        args = _make_args(min_cap=40)
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "5",
            "change_pct": "1.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert any("市值" in r for r in reasons)

    def test_limit_up_filtered(self, sample_finance):
        args = _make_args()
        # 主板涨跌停精确阈值 >= 10.0%（9.8% 仍可交易，不被过滤）
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "10.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert any("涨跌停" in r for r in reasons)

    def test_gem_limit_threshold(self, sample_finance):
        """创业板涨跌停阈值为 19.5%"""
        args = _make_args()
        # 300xxx 是创业板
        quote = {
            "name": "测试",
            "code": "sz300001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "15.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert not any("涨跌停" in r for r in reasons)

        quote_limit = {
            "name": "测试",
            "code": "sz300001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "20.0",
        }
        reasons2, _ = hard_filter(quote_limit, sample_finance, args)
        assert any("涨跌停" in r for r in reasons2)

    def test_exclude_loss_filters_negative_eps(self):
        args = _make_args(exclude_loss=True)
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        fin = {"EPSJB": "-0.5"}
        reasons, _ = hard_filter(quote, fin, args)
        assert any("EPS" in r for r in reasons)

    def test_exclude_loss_passes_positive_eps(self, sample_finance):
        args = _make_args(exclude_loss=True)
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert not any("EPS" in r for r in reasons)


# ====================================================================
# 11. load_universe
# ====================================================================
class TestLoadUniverse:
    """股票池加载。"""

    def _make_args(self, **kwargs):
        """创建 load_universe 所需的 args namespace。"""
        defaults = dict(codes=None, sector=None, full_market=False, board_limit=0, exclude_board="")
        defaults.update(kwargs)
        return argparse.Namespace(**defaults)

    def test_from_codes(self):
        result = load_universe(self._make_args(codes="sh600519,sz000858"))
        assert isinstance(result, list)
        assert len(result) == 2
        # 应该已归一化
        for c in result:
            assert c.startswith(("sh", "sz"))

    def test_codes_deduplicated(self):
        result = load_universe(self._make_args(codes="600519,sh600519"))
        assert len(result) == 1

    def test_codes_sorted(self):
        result = load_universe(self._make_args(codes="sz000858,sh600519"))
        assert result == sorted(result)

    def test_from_sector_with_mock(self, monkeypatch, tmp_path):
        """从板块文件加载，mock 文件读取。"""
        sector_data = {
            "白酒": ["sh600519", "sz000858"],
            "银行": ["sh601398", "sh600036"],
        }
        fake_file = tmp_path / "sector_stocks.json"
        fake_file.write_text(json.dumps(sector_data), encoding="utf-8")

        import business.universe_loader as ul

        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        result = load_universe(self._make_args(sector="白酒"))
        assert len(result) == 2

    def test_from_sector_all(self, monkeypatch, tmp_path):
        """不指定板块时加载全部。"""
        sector_data = {
            "白酒": ["sh600519", "sz000858"],
            "银行": ["sh601398", "sh600036"],
        }
        fake_file = tmp_path / "sector_stocks.json"
        fake_file.write_text(json.dumps(sector_data), encoding="utf-8")

        import business.universe_loader as ul

        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        result = load_universe(self._make_args())
        assert len(result) == 4

    def test_sector_not_found_raises(self, monkeypatch, tmp_path):
        """找不到板块应抛出 SystemExit。"""
        sector_data = {"白酒": ["sh600519"]}
        fake_file = tmp_path / "sector_stocks.json"
        fake_file.write_text(json.dumps(sector_data), encoding="utf-8")

        import business.universe_loader as ul

        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)
        # mock _try_fetch_from_mapping 返回空
        monkeypatch.setattr(ul, "_try_fetch_from_mapping", lambda s: [])

        with pytest.raises(SystemExit):
            load_universe(self._make_args(sector="不存在的板块"))

    def test_full_market_loads_all_boards(self, monkeypatch, tmp_path):
        """全市场模式加载所有板块。"""
        all_stocks = {
            "_meta": {"total_stocks": 4},
            "主板沪": ["sh600519"],
            "主板深": ["sz000858"],
            "创业板": ["sz300750"],
            "科创板": ["sh688981"],
            "北交所": ["bj430047"],
        }
        fake_file = tmp_path / "all_stocks.json"
        fake_file.write_text(json.dumps(all_stocks), encoding="utf-8")

        import business.universe_loader as ul

        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        result = load_universe(self._make_args(full_market=True))
        assert len(result) == 5

    def test_full_market_with_board_filter(self, monkeypatch, tmp_path):
        """全市场模式 + 板块过滤。"""
        all_stocks = {
            "_meta": {"total_stocks": 3},
            "主板沪": ["sh600519"],
            "创业板": ["sz300750"],
            "科创板": ["sh688981"],
        }
        fake_file = tmp_path / "all_stocks.json"
        fake_file.write_text(json.dumps(all_stocks), encoding="utf-8")

        import business.universe_loader as ul

        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        # "主板" 应匹配 "主板沪"
        result = load_universe(self._make_args(full_market=True, sector="主板"))
        assert len(result) == 1
        assert result[0] == "sh600519"

    def test_full_market_missing_file_raises(self, monkeypatch, tmp_path):
        """全市场模式文件不存在应抛出 SystemExit。"""
        import business.universe_loader as ul

        monkeypatch.setattr(ul, "DATA_DIR", tmp_path)

        with pytest.raises(SystemExit):
            load_universe(self._make_args(full_market=True))


# ====================================================================
# 12. pre_screen_quotes
# ====================================================================
class TestPreScreenQuotes:
    """全市场预筛选测试。"""

    def setup_method(self, method):
        """(#1) 每个测试前 mock market_snapshot 返回空水位，回退绝对值阈值。"""
        import data.market_snapshot as ms

        self._orig_snapshot = ms.get_market_snapshot
        ms.get_market_snapshot = lambda: {
            "avg_amount_yuan": 0.0,
            "median_cap": 0.0,
            "updated": "",
            "source": "test_mock",
        }

    def teardown_method(self, method):
        import data.market_snapshot as ms

        ms.get_market_snapshot = self._orig_snapshot

    def _make_args(self, **kwargs):
        defaults = dict(board_limit=0)
        defaults.update(kwargs)
        return argparse.Namespace(**defaults)

    def _make_quote(self, code="sh600519", name="贵州茅台", amount=5000000000, total_cap=2000):
        """创建测试用行情 dict。"""
        return {
            "code": code,
            "name": name,
            "amount": str(amount),
            "total_cap": str(total_cap),
        }

    def test_filters_st(self):
        """排除 ST 股。"""
        quotes = [
            self._make_quote(name="*ST某某"),
            self._make_quote(name="ST某某"),
            self._make_quote(name="正常股票"),
        ]
        result = pre_screen_quotes(quotes, self._make_args())
        assert len(result) == 1
        assert result[0]["name"] == "正常股票"

    def test_filters_zero_amount(self):
        """排除停牌/无成交。"""
        quotes = [
            self._make_quote(amount=0),
            self._make_quote(amount=100000000),
        ]
        result = pre_screen_quotes(quotes, self._make_args())
        assert len(result) == 1

    def test_filters_low_amount_by_board(self):
        """按板块差异化过滤成交额。"""
        # 主板成交额阈值 5000 万
        quotes = [
            self._make_quote(code="sh600519", amount=40000000),  # 4000万 < 5000万
            self._make_quote(code="sh600520", amount=60000000),  # 6000万 > 5000万
        ]
        result = pre_screen_quotes(quotes, self._make_args())
        assert len(result) == 1
        assert result[0]["code"] == "sh600520"

    def test_filters_low_cap(self):
        """按板块差异化过滤市值。"""
        # 主板市值阈值 40 亿
        quotes = [
            self._make_quote(code="sh600519", total_cap=30),  # 30亿 < 40亿
            self._make_quote(code="sh600520", total_cap=50),  # 50亿 > 40亿
        ]
        result = pre_screen_quotes(quotes, self._make_args())
        assert len(result) == 1
        assert result[0]["code"] == "sh600520"

    def test_board_limit_truncates(self):
        """board_limit 按板块截取。"""
        quotes = [
            self._make_quote(code="sh600519", amount=100000000),
            self._make_quote(code="sh600520", amount=90000000),
            self._make_quote(code="sh600521", amount=80000000),
        ]
        result = pre_screen_quotes(quotes, self._make_args(board_limit=2))
        assert len(result) == 2

    def test_empty_input(self):
        """空输入返回空列表。"""
        result = pre_screen_quotes([], self._make_args())
        assert result == []


# ====================================================================
# 13. daily_features（需要 mock kline.fetch）
# ====================================================================
class TestDailyFeatures:
    """日线特征提取（mock K 线数据）。"""

    def test_short_data_returns_defaults(self, monkeypatch):
        """v1.7: daily_features 委托给 business.screening_service.compute_features，
        后者内部调用 data.get_kline。"""
        from data import KlineBar
        import screener

        # 构造空的 KlineBar 列表 mock get_kline
        empty_bars = []
        monkeypatch.setattr(
            "data.get_kline",
            lambda code, scale=240, datalen=240, use_cache=True: empty_bars,
        )

        result = daily_features("sh600519")
        assert result["trend"] == 0
        assert result["rsi"] == 50
        assert result["macd_signal"] == 0

    def test_with_uptrend_data(self, monkeypatch, kline_uptrend):
        """v1.7: 同上，mock get_kline 返回真实数据。"""
        from data import KlineBar
        import screener

        # kline_uptrend fixture 是 dict 列表，需转换为 KlineBar
        bars = [
            KlineBar(
                day=r.get("day", ""),
                open=r.get("open", 0),
                high=r.get("high", 0),
                low=r.get("low", 0),
                close=r.get("close", 0),
                volume=r.get("volume", 0),
                amount=r.get("amount", 0),
                pct_chg=r.get("pct_chg", 0),
            )
            for r in kline_uptrend
        ]
        monkeypatch.setattr("data.get_kline", lambda code, scale=240, datalen=240, use_cache=True: bars)

        result = daily_features("sh600519")
        assert "trend" in result
        assert "ret20" in result
        assert "rsi" in result
        assert result["trend"] in (-1, 0, 1)


# ====================================================================
# 13. analyze_code（完整评分流程）
# ====================================================================
class TestAnalyzeCode:
    """综合评分逻辑，mock K 线和财务数据。"""

    @pytest.fixture(autouse=True)
    def _factor_data(self, monkeypatch, sample_finance):
        monkeypatch.setattr("business.screening_pipeline.fetch_finance_first", lambda code: sample_finance)
        monkeypatch.setattr("strategies.factors.chip._get_cached_holders", lambda *args, **kwargs: [])
        monkeypatch.setattr("data.event.get_events", lambda *args, **kwargs: {})

    def test_returns_all_fields(self, sample_quote, sample_finance, monkeypatch):
        # mock kline 和 finance 避免网络请求（下沉后 analyze_code 走 compute_features/fetch_finance_first）
        import business.screening_service as ss

        monkeypatch.setattr(
            ss,
            "compute_features",
            lambda code, bars=None: {
                "trend": 0,
                "ret20": 0,
                "ma10": 0,
                "ma20": 0,
                "volume_ratio": 1.0,
                "rsi": 50,
                "rsi_signal": 0,
                "macd_signal": 0,
                "vol_price_signal": 0,
                "closes": [],
            },
        )

        args = _make_args()
        result = analyze_code(sample_quote, "balanced", args)

        expected_keys = {
            "code",
            "name",
            "board",
            "score",
            "quality",
            "valuation",
            "momentum",
            "liquidity",
            "price",
            "change_pct",
            "pe",
            "pb",
            "roe",
            "profit_growth",
            "ret20",
            "trend",
            "rsi",
            "macd_signal",
            "vol_price",
            "rejected",
        }
        assert expected_keys.issubset(set(result.keys()))

    def test_score_is_weighted_combination(self, sample_quote, sample_finance, monkeypatch):
        import business.screening_service as ss

        monkeypatch.setattr(
            ss,
            "compute_features",
            lambda code, bars=None: {
                "trend": 0,
                "ret20": 0,
                "ma10": 0,
                "ma20": 0,
                "volume_ratio": 1.0,
                "rsi": 50,
                "rsi_signal": 0,
                "macd_signal": 0,
                "vol_price_signal": 0,
                "closes": [],
            },
        )

        args = _make_args()
        result = analyze_code(sample_quote, "balanced", args)

        # 总分应为各维度加权和（含波动率+红利+筹码+事件因子）
        w = STRATEGIES["balanced"]
        div = result["dividend"] if result["dividend"] is not None else 50
        expected = (
            result["quality"] * w["quality"]
            + result["valuation"] * w["valuation"]
            + result["momentum"] * w["momentum"]
            + result["liquidity"] * w["liquidity"]
            + result["volatility"] * w.get("volatility", 0)
            + div * w.get("dividend", 0)
            + result["chip"] * w.get("chip", 0)
            + 50 * w.get("event", 0)  # (#10) event 因子中性值 50
        )
        assert result["score"] == pytest.approx(expected, abs=0.5)

    def test_rejected_stock_has_reasons(self, sample_finance, monkeypatch):
        import business.screening_service as ss

        monkeypatch.setattr(
            ss,
            "compute_features",
            lambda code, bars=None: {
                "trend": 0,
                "ret20": 0,
                "ma10": 0,
                "ma20": 0,
                "volume_ratio": 1.0,
                "rsi": 50,
                "rsi_signal": 0,
                "macd_signal": 0,
                "vol_price_signal": 0,
                "closes": [],
            },
        )

        st_quote = {
            "code": "sh600001",
            "name": "ST测试",
            "price": "10",
            "change_pct": "1.0",
            "pe": "15",
            "pb": "2",
            "amount": "1000000000",
            "total_cap": "100",
            "turnover": "1",
        }
        args = _make_args()
        result = analyze_code(st_quote, "balanced", args)
        assert len(result["rejected"]) > 0

    def test_finance_cache_used(self, sample_quote, sample_finance, monkeypatch):
        """传入 finance_cache 时不应调用 fetch_finance。"""
        import business.screening_service as ss

        call_count = {"n": 0}

        def _should_not_be_called(code):
            call_count["n"] += 1
            return {}

        monkeypatch.setattr(
            ss,
            "compute_features",
            lambda code, bars=None: {
                "trend": 0,
                "ret20": 0,
                "ma10": 0,
                "ma20": 0,
                "volume_ratio": 1.0,
                "rsi": 50,
                "rsi_signal": 0,
                "macd_signal": 0,
                "vol_price_signal": 0,
                "closes": [],
            },
        )
        monkeypatch.setattr("business.screening_pipeline.fetch_finance_first", _should_not_be_called)

        args = _make_args()
        cache = {"sh600519": [sample_finance]}
        analyze_code(sample_quote, "balanced", args, finance_cache=cache)
        assert call_count["n"] == 0


# ====================================================================
# 14. infer_industry 行业推断
# ====================================================================
class TestInferIndustry:
    """行业推断逻辑。"""

    def test_bank_industry(self):
        assert infer_industry("招商银行") == "银行"

    def test_broker_industry(self):
        assert infer_industry("中信证券") == "券商"

    def test_pharma_industry(self):
        assert infer_industry("恒瑞医药") == "医药"

    def test_tech_industry(self):
        assert infer_industry("中芯国际科技") == "科技"

    def test_semiconductor_industry(self):
        assert infer_industry("中芯国际半导体") == "半导体"

    def test_software_industry(self):
        assert infer_industry("用友软件") == "软件"

    def test_consumer_industry(self):
        assert infer_industry("贵州茅台白酒") == "消费"

    def test_energy_industry(self):
        assert infer_industry("中国石油能源") == "能源"

    def test_real_estate_industry(self):
        assert infer_industry("万科地产") == "地产"

    def test_cycle_industry(self):
        # 周期细分子类：钢企归"钢铁"桶（v2.5.x 起 infer_industry 对周期股细分铝/铜/钢/化工）
        assert infer_industry("宝钢钢铁") == "钢铁"

    def test_manufacturing_industry(self):
        assert infer_industry("比亚迪汽车制造") == "制造"

    def test_airline_classified_as_transport(self):
        """航空公司应归入交运，而非军工（"航空"关键词碰撞修复）。"""
        assert infer_industry("南方航空") == "交运"
        assert infer_industry("中国国航") == "交运"
        assert infer_industry("东方航空") == "交运"

    def test_defense_aerospace_still_military(self):
        """军工航天/航发企业仍归入军工（不与交运"航空"碰撞）。"""
        assert infer_industry("中国航天" + "工业") == "军工"
        assert infer_industry("中航沈飞") == "军工"

    def test_unknown_defaults(self):
        assert infer_industry("某某未知公司") == "默认"


# ====================================================================
# 15. 行业差异化阈值
# ====================================================================
class TestIndustryThresholds:
    """行业阈值配置。"""

    def test_thresholds_load(self):
        thresholds = load_industry_thresholds()
        assert isinstance(thresholds, dict)
        assert "金融" in thresholds
        assert "默认" in thresholds

    def test_finance_has_lower_roe(self):
        finance_roe = get_industry_threshold("金融", "roe_min", 12)
        default_roe = get_industry_threshold("默认", "roe_min", 12)
        assert finance_roe < default_roe

    def test_tech_has_higher_pe(self):
        tech_pe = get_industry_threshold("科技", "pe_reasonable", 25)
        default_pe = get_industry_threshold("默认", "pe_reasonable", 25)
        assert tech_pe > default_pe

    def test_quality_score_uses_industry(self, sample_finance):
        # 金融行业 ROE 阈值较低，相同 ROE 应得更高分
        score_default = quality_score(sample_finance, "默认")
        score_finance = quality_score(sample_finance, "金融")
        # 金融行业的 roe_excellent 更低，相同 ROE 得分更高
        assert score_finance >= score_default

    def test_valuation_score_uses_industry(self, sample_quote, sample_finance):
        # 科技行业 PE 阈值较高，相同 PE 应得更高分
        score_default = valuation_score(sample_quote, sample_finance, "默认")
        score_tech = valuation_score(sample_quote, sample_finance, "科技")
        # sample_quote PE=25.6，科技行业 pe_reasonable=40，得分更高
        assert score_tech >= score_default


# ====================================================================
# 16. 流动性板块差异化
# ====================================================================
class TestLiquidityBoardDiff:
    """流动性评分板块差异化。"""

    def test_gem_scores_higher_than_main_for_same_amount(self):
        # 创业板满分阈值更低，相同成交额得分更高
        gem_quote = {
            "code": "sz300001",
            "amount": "20000",
            "total_cap": "50",
            "turnover": "3",
        }
        main_quote = {
            "code": "sh600001",
            "amount": "20000",
            "total_cap": "50",
            "turnover": "3",
        }
        gem_score = liquidity_score(gem_quote)
        main_score = liquidity_score(main_quote)
        assert gem_score >= main_score


# ====================================================================
# 17. 硬过滤新增规则
# ====================================================================
class TestHardFilterExtended:
    """硬过滤新增规则。"""

    def test_micro_cap_filtered(self, sample_finance):
        args = _make_args()
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "2",
            "change_pct": "1.0",
        }
        reasons, _ = hard_filter(quote, sample_finance, args)
        assert any("退市风险" in r for r in reasons)

    def test_negative_eps_filtered(self):
        args = _make_args(exclude_loss=True)
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        fin = {"EPSJB": "-0.5"}
        reasons, _ = hard_filter(quote, fin, args)
        assert any("EPS<=0" in r for r in reasons)

    def test_goodwill_ratio_filtered(self):
        args = _make_args()
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        fin = {"EPSJB": "1.0", "GOODWILL_RATIO": "40"}
        reasons, _ = hard_filter(quote, fin, args)
        assert any("商誉" in r for r in reasons)

    def test_pledge_ratio_filtered(self):
        args = _make_args()
        quote = {
            "name": "测试",
            "code": "sh600001",
            "amount": "1000000000",
            "total_cap": "100",
            "change_pct": "1.0",
        }
        fin = {"EPSJB": "1.0", "PLEDGE_RATIO": "80"}
        reasons, _ = hard_filter(quote, fin, args)
        assert any("质押" in r for r in reasons)
