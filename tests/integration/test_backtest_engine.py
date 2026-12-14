"""
backtest.py 单元测试：覆盖回测框架核心逻辑。
"""

import pytest


from data.types import Quote, KlineBar, FinanceRecord


def _make_quote_obj(code="sh600519", name="贵州茅台", price=1800.0, **kwargs):
    """构造 Quote dataclass。"""
    defaults = dict(
        code=code,
        name=name,
        price=price,
        pe=25.6,
        pb=8.2,
        total_cap=22600,
        circulating_cap=22600,
        amount=2234567,
        turnover=0.15,
        change_pct=0.56,
    )
    defaults.update(kwargs)
    return Quote(**defaults)


def _make_kline_bars(prices):
    """从价格列表构造 KlineBar 列表（含 volume，满足 compute_indicators 五字段过滤）。"""
    return [
        KlineBar(day=f"2025-01-{i+1:02d}", close=p, open=p, high=p, low=p, volume=1000) for i, p in enumerate(prices)
    ]


def _make_finance_obj(**kwargs):
    """构造 FinanceRecord dataclass。"""
    defaults = dict(
        eps=50.0,
        roe=30.5,
        revenue_yoy=15.2,
        net_profit_yoy=18.3,
        gross_margin=91.5,
        debt_ratio=18.7,
        ocf_per_share=55.0,
    )
    defaults.update(kwargs)
    return FinanceRecord(**defaults)


class TestFetchHistoricalReturns:
    """历史收益率序列计算。"""

    def test_empty_records_returns_empty(self, monkeypatch):
        import backtest

        monkeypatch.setattr(backtest.engine, "get_kline", lambda code, scale=240, datalen=65: [])
        result = backtest.fetch_historical_returns("sh600519", 60)
        assert result == []

    def test_single_record_returns_empty(self, monkeypatch):
        import backtest

        bars = _make_kline_bars([100.0])
        monkeypatch.setattr(backtest.engine, "get_kline", lambda code, scale=240, datalen=65: bars)
        result = backtest.fetch_historical_returns("sh600519", 60)
        assert result == []

    def test_calculates_returns_correctly(self, monkeypatch):
        import backtest

        bars = _make_kline_bars([100.0, 110.0, 99.0, 108.9])
        monkeypatch.setattr(backtest.engine, "get_kline", lambda code, scale=240, datalen=65: bars)
        result = backtest.fetch_historical_returns("sh600519", 60)
        assert len(result) == 3
        assert result[0] == pytest.approx(0.1)  # +10%
        assert result[1] == pytest.approx(-0.1)  # -10%
        assert result[2] == pytest.approx(0.1)  # +10%

    def test_zero_prev_close_skipped(self, monkeypatch):
        import backtest

        bars = _make_kline_bars([0.0, 100.0, 110.0])
        monkeypatch.setattr(backtest.engine, "get_kline", lambda code, scale=240, datalen=65: bars)
        result = backtest.fetch_historical_returns("sh600519", 60)
        assert len(result) == 1
        assert result[0] == pytest.approx(0.1)


class TestVisibleFin:
    """前瞻偏差过滤--仅使用交易日已披露的财务数据。"""

    def test_fin_disclosed_before_trade_returns_full(self):
        """report_date + 90 天 < trade_day -> 返回完整 fin。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-03-31", "eps": 2.5, "roe": 18.0}
        # 2025-06-30 在 2025-03-31 + 90 天（2025-06-29）之后
        result = _visible_fin(fin, "2025-06-30")
        assert result == fin

    def test_fin_not_yet_disclosed_returns_empty(self):
        """report_date + 90 天 > trade_day -> 返回空 dict（消除前瞻）。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-06-30", "eps": 2.5, "roe": 18.0}
        # 2025-07-01 在 2025-06-30 + 90 天（2025-09-28）之前
        result = _visible_fin(fin, "2025-07-01")
        assert result == {}

    def test_fin_boundary_exactly_90_days(self):
        """report_date + 90 天 == trade_day -> 返回完整 fin（恰好披露）。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-04-01", "eps": 2.5}
        # 2025-04-01 + 90 天 = 2025-06-30
        result = _visible_fin(fin, "2025-06-30")
        assert result == fin

    def test_no_report_date_returns_fin(self):
        """无 report_date 时保守返回 fin（维持原行为）。"""
        from backtest.engine import _visible_fin

        fin = {"eps": 2.5, "roe": 18.0}
        result = _visible_fin(fin, "2025-06-30")
        assert result == fin

    def test_no_trade_day_returns_fin(self):
        """无 trade_day 时保守返回 fin。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-06-30", "eps": 2.5}
        result = _visible_fin(fin, "")
        assert result == fin

    def test_invalid_date_returns_fin(self):
        """日期解析失败时保守返回 fin。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "not-a-date", "eps": 2.5}
        result = _visible_fin(fin, "2025-06-30")
        assert result == fin


class TestVisibleFinPreciseDeadline:
    """P1-7 回归：披露日按法定截止日计算（三季报 10-31 而非 90 天后）。"""

    def test_q3_visible_after_oct31(self):
        """三季报 10-31 截止：11 月初即可见（修复前的 90 天窗口要等到 12-29）。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-09-30", "eps": 2.5}
        assert _visible_fin(fin, "2025-11-05") == fin

    def test_q3_hidden_before_oct31(self):
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-09-30", "eps": 2.5}
        assert _visible_fin(fin, "2025-10-25") == {}

    def test_annual_deadline_next_april30(self):
        """年报截止次年 4-30。"""
        from backtest.engine import _visible_fin

        fin = {"report_date": "2024-12-31", "eps": 2.5}
        assert _visible_fin(fin, "2025-04-30") == fin
        assert _visible_fin(fin, "2025-04-25") == {}

    def test_h1_deadline_aug31(self):
        from backtest.engine import _visible_fin

        fin = {"report_date": "2025-06-30", "eps": 2.5}
        assert _visible_fin(fin, "2025-08-31") == fin
        assert _visible_fin(fin, "2025-08-01") == {}


class TestVisibleFinRecordsFallback:
    """P1-7 回归：最新期未披露时必须回退到上一期已披露财报。"""

    def _records(self):
        return [
            {"report_date": "2024-12-31", "eps": 2.5, "period": "FY2024"},
            {"report_date": "2025-09-30", "eps": 3.0, "period": "Q3-2025"},
        ]

    def test_latest_period_when_both_visible(self):
        from backtest.engine import _visible_fin_records

        # 2025-11-05：Q3 已披露 → 选最新期
        fin = _visible_fin_records(self._records(), "2025-11-05")
        assert fin.get("period") == "Q3-2025"

    def test_falls_back_to_prev_period(self):
        from backtest.engine import _visible_fin_records

        # 2025-10-25：Q3 未到 10-31 截止，回退到已披露的 FY2024
        fin = _visible_fin_records(self._records(), "2025-10-25")
        assert fin.get("period") == "FY2024"

    def test_no_visible_period_returns_empty(self):
        from backtest.engine import _visible_fin_records

        # 2025-01-05：两份财报都未披露 → {}
        assert _visible_fin_records(self._records(), "2025-01-05") == {}

    def test_accepts_finance_record_objects(self):
        """兼容 to_dict() 对象（get_finance 返回的 FinanceRecord）。"""
        from backtest.engine import _visible_fin_records

        class _Rec:
            def __init__(self, d):
                self._d = d

            def to_dict(self):
                return self._d

        records = [_Rec({"report_date": "2024-12-31", "eps": 2.5, "period": "FY2024"})]
        fin = _visible_fin_records(records, "2025-05-01")
        assert fin.get("period") == "FY2024"


class TestSimulateStrategy:
    """策略模拟测试。"""

    def _mock_all(self, monkeypatch, sample_finance_dict, kline_uptrend):
        """统一 mock 数据层和 screener 适配器。"""
        import backtest
        import screener
        from datetime import datetime, timedelta

        _make_quote_obj()
        finance_obj = _make_finance_obj()

        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        # 滚动窗口需要至少 60+holding_days 根 K 线，日期必须在 stale_cutoff 内
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        # v1.30.0：mock 筹码因子（股东户数）——此前该因子走真实网络
        # （data/chip 无缓存层），一次网格寻优实测发出 660 次 HTTP 请求，
        # 占 25 秒里的 20 秒，CI 上直接触发 60s 超时（flaky）。
        # 单元测试不应依赖网络：mock 成固定中性分即可。
        monkeypatch.setattr(backtest.engine, "_chip_score", lambda code, trade_day=None: 50.0)

    def test_returns_all_fields(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest

        self._mock_all(monkeypatch, sample_finance, kline_uptrend)

        result = backtest.simulate_strategy(
            backtest.SimContext(strategy_name="balanced", codes=["sh600519"], top_n=1, holding_days=5)
        )
        assert "strategy" in result
        assert "selections" in result
        assert "returns" in result
        assert "avg_return_pct" in result
        assert "total_periods" in result
        assert result["strategy"] == "balanced"

    def test_no_kline_returns_error(self, monkeypatch):
        """K 线数据不足时返回错误。"""
        import backtest

        monkeypatch.setattr(backtest.engine, "get_kline", lambda code, scale=240, datalen=70: [])
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [])

        result = backtest.simulate_strategy(backtest.SimContext(strategy_name="balanced", codes=["sh600519"]))
        assert "error" in result

    def test_rolling_window_generates_returns(self, monkeypatch, sample_finance, kline_uptrend):
        """验证滚动窗口生成多个收益周期。"""
        import backtest
        import screener

        finance_obj = _make_finance_obj()
        _make_quote_obj()
        from datetime import datetime, timedelta

        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.2,
                        open=10 + i * 0.2,
                        high=10 + i * 0.2,
                        low=10 + i * 0.2,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        result = backtest.simulate_strategy(
            backtest.SimContext(strategy_name="balanced", codes=["sh600519"], top_n=1, holding_days=10)
        )
        assert "error" not in result
        assert result["total_periods"] > 1  # 滚动窗口应产生多个周期
        assert len(result["returns"]) == result["total_periods"]

    def test_finance_data_fetched(self, monkeypatch, sample_finance, kline_uptrend):
        """验证回测时实际拉取财务数据。"""
        import backtest

        _make_quote_obj()
        finance_obj = _make_finance_obj()
        finance_called = {"count": 0}

        def mock_get_finance(code):
            finance_called["count"] += 1
            return [finance_obj]

        monkeypatch.setattr(backtest.engine, "get_finance", mock_get_finance)
        from datetime import datetime, timedelta

        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        backtest.simulate_strategy(
            backtest.SimContext(strategy_name="balanced", codes=["sh600519"], top_n=1, holding_days=5)
        )
        assert finance_called["count"] > 0


class TestRunBacktest:
    """多轮回测测试。"""

    def _mock_all(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest
        from datetime import datetime, timedelta

        finance_obj = _make_finance_obj()

        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

    def test_returns_statistical_fields(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest

        self._mock_all(monkeypatch, sample_finance, kline_uptrend)

        result = backtest.run_backtest("balanced", ["sh600519"], top_n=1, days=30, rounds=3)
        assert "total_return_pct" in result
        assert "avg_return_pct" in result
        assert "win_rate_pct" in result
        assert "sharpe_ratio" in result
        assert "sortino_ratio" in result
        assert "information_ratio" in result
        assert "max_drawdown_pct" in result
        assert "round_details" in result

    def test_win_rate_between_0_and_100(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest

        self._mock_all(monkeypatch, sample_finance, kline_uptrend)

        result = backtest.run_backtest("balanced", ["sh600519"], top_n=1, days=30, rounds=3)
        assert 0 <= result["win_rate_pct"] <= 100


class TestCalcSortino:
    """_calc_sortino 纯函数测试（不依赖数据源）。"""

    def test_insufficient_data_returns_zero(self):
        from backtest import _calc_sortino

        assert _calc_sortino([]) == 0
        assert _calc_sortino([0.01]) == 0

    def test_all_positive_returns_zero(self):
        """全正收益 → 无下行样本 → 返回 0（与 Sharpe 在无方差时一致）。"""
        from backtest import _calc_sortino

        returns = [0.01, 0.02, 0.015, 0.005, 0.01]
        assert _calc_sortino(returns) == 0

    def test_mixed_returns_calculates_sortino(self):
        """混合收益 → 应返回有限正数（年化后）。"""
        from backtest import _calc_sortino

        # 含下行样本的简单序列
        returns = [0.02, -0.01, 0.015, -0.005, 0.01, -0.02, 0.008]
        result = _calc_sortino(returns)
        assert isinstance(result, (int, float))
        assert result != 0  # 有正超额均值 + 正下行波动率

    def test_negative_only_returns_negative(self):
        """全负收益 → Sortino 应为负。"""
        from backtest import _calc_sortino

        returns = [-0.01, -0.02, -0.005, -0.015]
        result = _calc_sortino(returns)
        assert result < 0


class TestMultiBenchmark:
    """多 benchmark 对比测试。"""

    def test_benchmark_accepts_list(self, monkeypatch, sample_finance, kline_uptrend):
        """run_backtest benchmark 参数支持 list[str]，返回 information_ratios dict。"""
        import backtest

        # 重用 TestRunBacktest._mock_all 模式（简化版）
        from datetime import datetime, timedelta
        from data.types import KlineBar

        finance_obj = _make_finance_obj()
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        result = backtest.run_backtest(
            "balanced",
            ["sh600519"],
            top_n=1,
            days=30,
            rounds=3,
            benchmark=["sh000300", "sh000016"],  # 多基准
        )
        assert "error" not in result
        assert isinstance(result.get("information_ratios"), dict)
        # 兼容旧字段：取第一个基准的值
        assert "information_ratio" in result
        # v1.24.0 超额指标：alpha/beta/excess_sharpe（每期收益对齐口径）
        assert "alphas" in result and "betas" in result and "excess_sharpes" in result
        assert "alpha" in result and "beta" in result and "excess_sharpe" in result

    def test_excess_sharpe_differs_from_information_ratio(self, monkeypatch):
        """超额夏普 ≠ 信息比率。

        v1.24.0 实现里两者是同一公式（超额均值/跟踪误差），数值恒等，
        新增指标零信息量。修复后超额夏普 = 策略夏普 - 基准夏普。
        """
        import backtest
        from datetime import datetime, timedelta
        from data.types import KlineBar

        finance_obj = _make_finance_obj()
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        # 基准收益使用同一套合成日期：真实指数的交易日与日历日网格不一致，
        # 严格对齐会放弃该基准（相对指标为 None），测试也会依赖网络。
        import backtest.metrics as metrics

        mock_dates = [bar.day for bar in _mock_kline("sh600519")]
        # 最后一期要走到持有期末尾，基准序列需比策略 K 线多覆盖一个持有期。
        mock_dates += [(today + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(1, 11)]
        # 交替序列按 10 天切块后每期相同（方差为 0），改用非整周期的正弦扰动
        import math

        mock_returns = [0.003 * math.sin(i) for i in range(len(mock_dates))]
        monkeypatch.setattr(
            metrics,
            "_fetch_benchmark_returns",
            lambda code, days: (mock_dates, mock_returns),
        )

        result = backtest.run_backtest(
            "balanced",
            ["sh600519"],
            top_n=1,
            days=30,
            rounds=3,
            benchmark=["sh000300"],
        )
        assert "error" not in result
        ir = result["information_ratio"]
        excess = result["excess_sharpe"]
        assert isinstance(ir, (int, float))
        assert isinstance(excess, (int, float))
        # 两者口径不同，数值不应恒等
        assert ir != excess


class TestOptimizeWeights:
    """权重优化测试。"""

    def _mock_all(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest
        from datetime import datetime, timedelta

        finance_obj = _make_finance_obj()

        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

    def test_restores_original_weights(self, monkeypatch, sample_finance, kline_uptrend):
        """验证优化后原始权重被恢复。"""
        import backtest
        import screener

        self._mock_all(monkeypatch, sample_finance, kline_uptrend)

        original = {k: v for k, v in screener.STRATEGIES["balanced"].items()}
        backtest.optimize_weights(["sh600519"], "balanced", top_n=1, days=10)
        assert screener.STRATEGIES["balanced"] == original

    def test_restores_weights_on_exception(self, monkeypatch, sample_finance, kline_uptrend):
        """验证异常时也能恢复权重。"""
        import backtest
        import screener

        self._mock_all(monkeypatch, sample_finance, kline_uptrend)

        original = {k: v for k, v in screener.STRATEGIES["balanced"].items()}

        call_count = {"n": 0}
        original_run_backtest = backtest.run_backtest

        def failing_run_backtest(*args, **kwargs):
            call_count["n"] += 1
            if call_count["n"] > 3:
                raise RuntimeError("模拟异常")
            return original_run_backtest(*args, **kwargs)

        monkeypatch.setattr(backtest.cli, "run_backtest", failing_run_backtest)

        with pytest.raises(RuntimeError):
            backtest.optimize_weights(["sh600519"], "balanced", top_n=1, days=10)

        assert screener.STRATEGIES["balanced"] == original

    def test_returns_best_weights(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest

        self._mock_all(monkeypatch, sample_finance, kline_uptrend)

        result = backtest.optimize_weights(["sh600519"], "balanced", top_n=1, days=10)
        assert "best_weights" in result
        assert "best_sharpe" in result
        assert "baseline_sharpe" in result
        assert "improvement" in result
        assert "all_results" in result


class TestCompareStrategies:
    """策略比较测试。"""

    def test_compares_all_strategies(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest
        from datetime import datetime, timedelta

        finance_obj = _make_finance_obj()

        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        results = backtest.compare_strategies(["sh600519"], top_n=1, days=10, rounds=2)
        assert len(results) == 6
        assert "balanced" in results
        assert "quality_value" in results
        assert "growth_momentum" in results
        assert "defensive" in results
        assert "turning_point" in results
        assert "ma_volume_momentum" in results


# ═══════════════════════════════════════════════════════════════
# 6. 纯计算函数（无外部依赖）
# ═══════════════════════════════════════════════════════════════
class TestCalcRsi:
    """RSI（Wilder 平滑）纯计算。"""

    def test_insufficient_data_returns_50(self):
        """数据不足 period+1 时返回 50（中性）。"""
        import backtest

        assert backtest._calc_rsi([1, 2, 3], 14) == 50.0

    def test_all_up_returns_100(self):
        """连续上涨 → RSI = 100。"""
        import backtest

        closes = [10.0 + i for i in range(20)]
        assert backtest._calc_rsi(closes, 14) == 100.0

    def test_all_down_returns_zero(self):
        """连续下跌 → RSI 接近 0。"""
        import backtest

        closes = [30.0 - i for i in range(20)]
        rsi = backtest._calc_rsi(closes, 14)
        assert rsi < 1.0

    def test_flat_returns_neutral_50(self):
        """完全平坦 → 50（P0 修复：原实现返回 100 误判极度超买）。"""
        import backtest

        assert backtest._calc_rsi([10.0] * 30, 14) == 50.0

    def test_consistent_with_technical_rsi(self):
        """与 technical.rsi._rsi_wilder 同源（唯一实现，薄封装）。"""
        import backtest

        from technical.rsi import _rsi_wilder

        closes = [10.0, 10.5, 10.2, 10.8, 11.0, 10.7, 11.2, 11.5, 11.1, 11.6, 11.9, 11.7, 12.0, 12.3, 12.1, 12.5]
        assert backtest._calc_rsi(closes, 14) == _rsi_wilder(closes, 14)

    def test_mixed_range(self):
        """震荡行情 → RSI 在 20-80 之间。"""
        import backtest
        import math

        closes = [50.0 + 5 * math.sin(i * 0.3) for i in range(40)]
        rsi = backtest._calc_rsi(closes, 14)
        assert 20 <= rsi <= 80, f"Expected 20-80, got {rsi:.1f}"


class TestBuildHistQuote:
    """历史行情 dict 构造。"""

    def test_basic_construction(self):
        import backtest

        bars = _make_kline_bars([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
        # P1-13：PE 口径显式给年报，沿用 compute_pe 的直接除法语义
        fin = {"eps": 2.0, "bps": 8.0, "total_cap": 500, "period_type": "annual"}
        result = backtest._build_hist_quote(bars, 3, fin, "sh600989")
        assert result["code"] == "sh600989"
        assert result["price"] == 13.0
        assert result["pe"] == 6.5  # 13.0 / 2.0
        assert result["pb"] == pytest.approx(1.625)  # 13.0 / 8.0
        assert result["total_cap"] == 500

    def test_pe_none_when_no_eps(self):
        """eps = 0/缺失 → pe = None（缺失语义）。

        2026-11-30 第二轮审查 P1-5：修复前落 0，而 valuation_score 的 pe<=0
        是"亏损股"分支，导致累计期估值因子恒=5；现在保持 None，由估值因子按中性处理。
        """
        import backtest

        bars = _make_kline_bars([10.0, 11.0])
        result = backtest._build_hist_quote(bars, 0, {}, "sh600989")
        assert result["pe"] is None
        assert result["pb"] == 0

    def test_amount_volume_from_bar(self):
        """amount/volume 取自 K 线。"""
        import backtest

        bars = [KlineBar(day="d1", open=10, high=10, low=10, close=10, volume=5000, amount=50000)]
        result = backtest._build_hist_quote(bars, 0, {}, "sh600989")
        assert result["volume"] == 5000
        assert result["amount"] == 50000


class TestCalcDailyReturns:
    """持有期内日收益率序列。"""

    def test_length_matches_holding_days(self):
        import backtest

        bars = _make_kline_bars([10.0 + i * 0.1 for i in range(10)])
        result = backtest._calc_daily_returns(bars, 5, 3)
        assert len(result) == 3

    def test_returns_reflect_price_changes(self):
        """日收益 = (close[t] - close[t-1]) / close[t-1]。

        持仓从 bars[start].close 起算，第 1 天收益为 bars[start+1] 相对 bars[start]，
        不再混入信号日当日波动。
        """
        import backtest

        bars = _make_kline_bars([10.0, 11.0, 12.0, 13.0, 14.0, 15.0])
        result = backtest._calc_daily_returns(bars, 1, 3)
        assert abs(result[0] - 1 / 11) < 0.001  # (12-11)/11
        assert abs(result[1] - 1 / 12) < 0.001  # (13-12)/12
        assert abs(result[2] - 1 / 13) < 0.001  # (14-13)/13

    def test_empty_when_prev_close_zero(self):
        """前收为 0 时跳过。"""
        import backtest

        bars = _make_kline_bars([0.0, 10.0, 11.0])
        result = backtest._calc_daily_returns(bars, 1, 2)
        # start=1：result[0]=bars[2]相对bars[1]=(11-10)/10；bars[1].close=10 非零
        assert len(result) == 1
        assert abs(result[0] - 0.1) < 0.001


class TestIsLimitOrSuspended:
    """涨跌停/停牌检测测试。"""

    def _is_limit(self, bars, idx, code=""):
        from backtest.engine import _is_limit_or_suspended

        return _is_limit_or_suspended(bars, idx, code)

    def test_normal_10pct_limit_up_detected(self):
        """普通股 9.5%+ 涨幅判为涨停（limit=0.095）。"""

        bars = [
            KlineBar(
                day="2025-01-01",
                close=10.0,
                open=10.0,
                high=10.0,
                low=10.0,
                volume=1000,
            ),
            KlineBar(
                day="2025-01-02",
                close=11.0,
                open=10.5,
                high=11.0,
                low=10.5,
                volume=1000,
            ),
        ]
        # 涨幅 10% > 9.5% 阈值
        assert self._is_limit(bars, 1, "sh600001") is True

    def test_20cm_chuangye_board_detected(self):
        """创业板 sz300 涨幅 20% 应判涨停（20cm 板 limit=0.195）。"""
        import backtest

        bars = [
            KlineBar(
                day="2025-01-01",
                close=10.0,
                open=10.0,
                high=10.0,
                low=10.0,
                volume=1000,
            ),
            KlineBar(
                day="2025-01-02",
                close=12.0,
                open=10.5,
                high=12.0,
                low=10.5,
                volume=1000,
            ),
        ]
        # 涨幅 20% > 0.195 阈值
        assert self._is_limit(bars, 1, "sz300001") is True

    def test_20cm_chuangye_below_threshold_not_detected(self):
        """创业板涨幅 12%：20cm 板未达涨停(0.195)，但传普通股代码会误判。"""
        import backtest

        bars = [
            KlineBar(
                day="2025-01-01",
                close=10.0,
                open=10.0,
                high=10.0,
                low=10.0,
                volume=1000,
            ),
            KlineBar(
                day="2025-01-02",
                close=11.2,
                open=10.5,
                high=11.2,
                low=10.5,
                volume=1000,
            ),
        ]
        # 涨幅 12%：20cm 板未达 0.195 -> 不涨停
        assert self._is_limit(bars, 1, "sz300001") is False
        # 但 10cm 板 12% > 9.5% -> 涨停（验证 code 区分板别生效）
        assert self._is_limit(bars, 1, "sh600001") is True

    def test_20cm_kechuang_sh688_detected(self):
        """科创板 sh688 涨幅 20% 应判涨停（20cm 板）。"""
        import backtest

        bars = [
            KlineBar(
                day="2025-01-01",
                close=10.0,
                open=10.0,
                high=10.0,
                low=10.0,
                volume=1000,
            ),
            KlineBar(
                day="2025-01-02",
                close=12.0,
                open=10.5,
                high=12.0,
                low=10.5,
                volume=1000,
            ),
        ]
        # 涨幅 20% > 0.195
        assert self._is_limit(bars, 1, "sh688001") is True

    def test_no_code_defaults_to_10pct(self):
        """不传 code 时默认按 10cm 板判定。"""
        import backtest

        bars = [
            KlineBar(
                day="2025-01-01",
                close=10.0,
                open=10.0,
                high=10.0,
                low=10.0,
                volume=1000,
            ),
            KlineBar(
                day="2025-01-02",
                close=11.2,
                open=10.5,
                high=11.2,
                low=10.5,
                volume=1000,
            ),
        ]
        # 12% > 9.5% -> 涨停（默认 10cm）
        assert self._is_limit(bars, 1) is True

    def test_suspended_zero_volume(self):
        """成交量为 0 且价格不变判为停牌。"""
        import backtest

        bars = [
            KlineBar(
                day="2025-01-01",
                close=10.0,
                open=10.0,
                high=10.0,
                low=10.0,
                volume=1000,
            ),
            KlineBar(day="2025-01-02", close=10.0, open=10.0, high=10.0, low=10.0, volume=0),
        ]
        assert self._is_limit(bars, 1, "sh600001") is True


class TestRegimeIndexWiring:
    """指数级 regime 判定接线（修复前 _classify_regime_from_index 无调用方）。"""

    def test_simulate_uses_index_regime(self, monkeypatch):
        """simulate_strategy 应调用 _classify_regime_from_index（指数数据源）。"""
        import backtest
        from datetime import datetime, timedelta

        finance_obj = _make_finance_obj()
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()
        calls = []

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        # 记录 _classify_regime_from_index 调用（指数数据源接线验证）
        orig = backtest.engine._classify_regime_from_index

        def spy(index_bars, current_day):
            calls.append((len(index_bars), current_day))
            return orig(index_bars, current_day)

        calls = []
        monkeypatch.setattr(backtest.engine, "_classify_regime_from_index", spy)

        result = backtest.simulate_strategy(
            backtest.SimContext(strategy_name="balanced", codes=["sh600519"], top_n=1, holding_days=10)
        )
        assert "error" not in result
        # 修复前：主路径用 _classify_for_backtest（个股 bars），此函数零调用
        assert calls, "指数级 regime 判定应被主路径调用"
        # 每次调用传入指数 bars（>= 80 根 gate）与当前交易日
        assert all(n >= 80 for n, _ in calls)


class TestWinByPosition:
    """分位置胜率（v1.22.1 修复：按持有期分段统计）。"""

    def test_period_based_counting(self):
        """每个持有期的位置索引应重置，而非全局拼接。"""
        from backtest import _calc_win_by_position

        # 2 个持有期，每期 6 天（thirds=2）：early=day0-1 / mid=day2-3 / late=day4-5
        result = {
            "period_daily_returns": [
                [0.01, 0.02, -0.01, 0.01, -0.02, 0.01],  # 期1
                [-0.01, 0.02, 0.01, -0.02, 0.01, 0.02],  # 期2
            ]
        }
        wp = _calc_win_by_position([result], holding_days=6)
        # early: 2 期 × 2 天 = 4 样本，3 正（期1:2 + 期2:1）→ 75%
        assert wp["early"] == 75.0
        # mid: 4 样本，期1:1 正 + 期2:1 正 → 50%
        assert wp["mid"] == 50.0
        # late: 4 样本，期1:1 正 + 期2:2 正 → 75%
        assert wp["late"] == 75.0

    def test_legacy_flat_fallback(self):
        """无 period_daily_returns 时退化到扁平拼接（兼容旧结构）。"""
        from backtest import _calc_win_by_position

        result = {"daily_returns": [0.01, 0.02, -0.01, 0.01]}
        wp = _calc_win_by_position([result], holding_days=6)
        # 扁平：early=day0-1（2 正）、mid=day2-3（1 正）、late=空
        assert wp["early"] == 100.0
        assert wp["mid"] == 50.0
        assert wp["late"] == 0


class TestHoldingDaysPassthrough:
    """run_backtest holding_days 透传（v1.22.1 修复 multi_stock_backtest 参数被忽略）。"""

    def test_holding_days_reaches_simulate(self, monkeypatch, sample_finance, kline_uptrend):
        import backtest
        from datetime import datetime, timedelta
        from data.types import KlineBar

        finance_obj = _make_finance_obj()
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        captured = {}
        orig = backtest.metrics.simulate_strategy

        def spy(ctx):
            captured["holding_days"] = ctx.holding_days
            return orig(ctx)

        monkeypatch.setattr(backtest.metrics, "simulate_strategy", spy)

        backtest.run_backtest("balanced", ["sh600519"], top_n=1, days=30, rounds=3, holding_days=3)
        assert captured["holding_days"] == 3

    def test_default_derives_from_days_rounds(self, monkeypatch, sample_finance, kline_uptrend):
        """holding_days=None 时保持 days//rounds 推导（历史行为）。"""
        import backtest
        from datetime import datetime, timedelta
        from data.types import KlineBar

        finance_obj = _make_finance_obj()
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: [finance_obj])
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

        captured = {}
        orig = backtest.metrics.simulate_strategy

        def spy(ctx):
            captured["holding_days"] = ctx.holding_days
            return orig(ctx)

        monkeypatch.setattr(backtest.metrics, "simulate_strategy", spy)

        backtest.run_backtest("balanced", ["sh600519"], top_n=1, days=30, rounds=3)
        assert captured["holding_days"] == 10  # 30 // 3


class TestTwoStageBacktest:
    """two_stage 硬过滤接入回测引擎（v1.22.1 修复 turning_point 口径）。"""

    def _mock_all(self, monkeypatch):
        """mock 数据层（复用 holding_days 测试的 setup）。"""
        import backtest
        from datetime import datetime, timedelta
        from data.types import KlineBar

        finance_obj = _make_finance_obj()
        monkeypatch.setattr(backtest.engine, "get_finance", lambda code: ([finance_obj], None))
        today = datetime.now()

        def _mock_kline(code, scale=240, datalen=140):
            n = max(datalen, 140)
            bars = []
            for i in range(n):
                d = today - timedelta(days=n - i)
                bars.append(
                    KlineBar(
                        day=d.strftime("%Y-%m-%d"),
                        close=10 + i * 0.3,
                        open=10 + i * 0.3,
                        high=10 + i * 0.3,
                        low=10 + i * 0.3,
                        volume=1000,
                    )
                )
            return bars

        monkeypatch.setattr(backtest.engine, "get_kline", _mock_kline)

    def test_turning_point_applies_hard_filter(self, monkeypatch):
        """turning_point 策略应调用 turning_point_filter（修复前零调用）。"""
        import backtest
        from strategies.filters import turning_point as tp_mod

        self._mock_all(monkeypatch)
        calls = []

        def fake_filter(quote, fin, features, flow_data=None):
            calls.append(1)
            return (True, "")

        monkeypatch.setattr(tp_mod, "turning_point_filter", fake_filter)

        result = backtest.simulate_strategy(
            backtest.SimContext(
                strategy_name="turning_point",
                codes=["sh600519"],
                top_n=1,
                holding_days=5,
            )
        )
        assert "error" not in result
        assert calls, "turning_point 应应用 two_stage 硬过滤"

    def test_balanced_no_filter(self, monkeypatch):
        """balanced（无 two_stage）不应调用 turning_point_filter。"""
        import backtest
        from strategies.filters import turning_point as tp_mod

        self._mock_all(monkeypatch)
        calls = []

        def fake_filter(quote, fin, features, flow_data=None):
            calls.append(1)
            return (True, "")

        monkeypatch.setattr(tp_mod, "turning_point_filter", fake_filter)

        backtest.simulate_strategy(
            backtest.SimContext(
                strategy_name="balanced",
                codes=["sh600519"],
                top_n=1,
                holding_days=5,
            )
        )
        assert not calls, "balanced 不应应用 two_stage 过滤"

    def test_filter_rejection_skips_selection(self, monkeypatch):
        """过滤拒绝时该期不入选（模拟全拒绝 → 无有效数据）。"""
        import backtest
        from strategies.filters import turning_point as tp_mod

        self._mock_all(monkeypatch)

        def fake_filter(quote, fin, features, flow_data=None):
            return (False, "测试拒绝")

        monkeypatch.setattr(tp_mod, "turning_point_filter", fake_filter)

        result = backtest.simulate_strategy(
            backtest.SimContext(
                strategy_name="turning_point",
                codes=["sh600519"],
                top_n=1,
                holding_days=5,
            )
        )
        # 全部被硬过滤拒绝 → 无有效数据
        assert "error" in result
        assert "无法计算收益" in result["error"]


class TestTotalCostRate:
    """v1.24.0 最低佣金成本模型。"""

    def test_large_amount_uses_rate_commission(self):
        from backtest.engine import _total_cost_rate

        # 20000 元 × 0.025% = 5 元，恰好等于最低佣金，双向 = 比例口径
        rate = _total_cost_rate(20000, commission=0.00025, stamp_tax=0.001, slippage=0.001)
        assert rate == pytest.approx(0.00025 * 2 + 0.001 + 0.001 * 2)

    def test_small_amount_floor_at_min_commission(self):
        from backtest.engine import _total_cost_rate

        # 10000 元 × 0.025% = 2.5 元 < 5 元 → 提到 5 元
        rate = _total_cost_rate(10000, commission=0.00025, stamp_tax=0.001, slippage=0.001)
        expected = (5.0 / 10000) * 2 + 0.001 + 0.001 * 2
        assert rate == pytest.approx(expected)
        assert rate > 0.00025 * 2 + 0.001 + 0.001 * 2

    def test_zero_amount_returns_zero(self):
        from backtest.engine import _total_cost_rate

        assert _total_cost_rate(0, 0.00025, 0.001, 0.001) == 0.0

    def test_min_commission_zero_disables_floor(self):
        from backtest.engine import _total_cost_rate

        rate = _total_cost_rate(10000, commission=0.00025, stamp_tax=0.001, slippage=0.001, min_commission=0.0)
        assert rate == pytest.approx(0.00025 * 2 + 0.001 + 0.001 * 2)


class TestIsLimitExactPrice:
    """v1.24.0 涨跌停精确价判断（替换 ±9.5% 近似）。"""

    def _bar(self, day, close, volume=1000):
        return KlineBar(day=day, close=close, open=close, high=close, low=close, volume=volume)

    def _bars(self, prev_close, close):
        return [self._bar("2025-01-01", prev_close), self._bar("2025-01-02", close)]

    def _is_limit(self, bars, idx, code):
        from backtest.engine import _is_limit_or_suspended

        return _is_limit_or_suspended(bars, idx, code)

    def test_980_pct_not_limit_up(self):
        """+9.8% 大涨未触及涨停价（10.98 < 11.00）→ 可交易，不再误判。"""
        assert self._is_limit(self._bars(10.0, 10.98), 1, "sh600001") is False

    def test_exact_limit_up_price_detected(self):
        """收盘 = 理论涨停价 round(10×1.1, 2)=11.00 → 涨停。"""
        assert self._is_limit(self._bars(10.0, 11.0), 1, "sh600001") is True

    def test_exact_limit_down_detected(self):
        """收盘 = 跌停价 round(10×0.9, 2)=9.00 → 跌停。"""
        assert self._is_limit(self._bars(10.0, 9.0), 1, "sh600001") is True

    def test_bj_30cm_board(self):
        """北交所 bj 前缀 30cm：+15% 不涨停，+30% 涨停。"""
        assert self._is_limit(self._bars(10.0, 11.5), 1, "bj920001") is False
        assert self._is_limit(self._bars(10.0, 13.0), 1, "bj920001") is True

    def test_limit_ratio_helper(self):
        from backtest.engine import _limit_ratio

        assert _limit_ratio("sh600001") == 0.10
        assert _limit_ratio("sz300001") == 0.20
        assert _limit_ratio("sh688001") == 0.20
        assert _limit_ratio("bj920001") == 0.30

    def test_limit_ratio_normalizes_bare_code(self):
        """裸代码（无市场前缀）必须归一化后再判板，否则创业板按 10% 误判。"""
        from backtest.engine import _limit_ratio

        assert _limit_ratio("300750") == 0.20  # 创业板
        assert _limit_ratio("688981") == 0.20  # 科创板
        assert _limit_ratio("920765") == 0.30  # 北交所
        assert _limit_ratio("600519") == 0.10  # 主板

    def test_bare_code_limit_up_detected(self):
        """裸代码 300750 的 +20% 涨停必须被识别（修复前按 10% 会漏判）。"""
        assert self._is_limit(self._bars(10.0, 12.0), 1, "300750") is True
        assert self._is_limit(self._bars(10.0, 11.0), 1, "300750") is False

    def test_round_half_up_boundary(self):
        """交易所口径 ROUND_HALF_UP：78.85×1.1=86.735 → 86.74（不是 86.73）。"""
        from backtest.engine import _limit_price

        assert _limit_price(78.85, 0.10, up=True) == 86.74
        assert _limit_price(78.85, 0.10, up=False) == 70.97


class TestStLimitRatio:
    """v1.25 复审修复：ST 股涨跌停为 ±5%（主板）。"""

    def _bar(self, day, close, volume=1000):
        return KlineBar(day=day, close=close, open=close, high=close, low=close, volume=volume)

    def test_st_main_board_5pct(self):
        from backtest.engine import _limit_ratio

        assert _limit_ratio("sh600001", is_st=True) == 0.05
        assert _limit_ratio("sz000001", is_st=True) == 0.05

    def test_st_growth_board_keeps_20pct(self):
        """ST 创业板/科创板仍为 ±20%（同板块标准）。"""
        from backtest.engine import _limit_ratio

        assert _limit_ratio("sz300001", is_st=True) == 0.20
        assert _limit_ratio("sh688001", is_st=True) == 0.20

    def test_st_limit_up_detected(self):
        """ST 股 +5% 涨停必须被识别（修复前按 10% 判，会漏判）。"""
        from backtest.engine import _is_limit_or_suspended

        bars = [
            self._bar("2025-01-01", 10.0),
            self._bar("2025-01-02", 10.5),  # +5% = ST 涨停价
        ]
        assert _is_limit_or_suspended(bars, 1, "sh600001", is_st=True) is True
        # 同一价格对非 ST 股（10% 限幅）不构成涨停
        assert _is_limit_or_suspended(bars, 1, "sh600001", is_st=False) is False

    def test_st_limit_down_detected(self):
        from backtest.engine import _is_limit_down

        bars = [
            self._bar("2025-01-01", 10.0),
            self._bar("2025-01-02", 9.5),  # -5% = ST 跌停价
        ]
        assert _is_limit_down(bars, 1, "sh600001", is_st=True) is True
        assert _is_limit_down(bars, 1, "sh600001", is_st=False) is False


class TestLimitExitAsymmetry:
    """v1.24.0 复审修复：跌停出场必须与买入侧拒单对称。"""

    def _bar(self, day, close, volume=1000):
        return KlineBar(day=day, close=close, open=close, high=close, low=close, volume=volume)

    def test_limit_down_exit_defers_to_next_day(self):
        """持有期内跌停：无法卖出，出场顺延到下一个可交易日。"""
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            self._bar("2025-01-01", 10.0),
            self._bar("2025-01-02", 9.0),  # 跌停（前收 10 → 跌停价 9.00）
            self._bar("2025-01-03", 9.5),  # 可交易，未触及止损线 9.20
        ]
        ret, day, reason = _calc_return_with_stop_loss(bars, 0, 2, code="sh600001")
        # 跌停日不可卖，顺延到 01-03 收盘 9.5 → -5%
        assert ret == pytest.approx(-0.05)
        assert reason == "normal"
        assert day == 2

    def test_stop_loss_on_limit_down_deferred(self):
        """跌停日触及止损也不得按止损价成交（卖不出去）。"""
        from backtest.engine import _calc_return_with_stop_loss

        bars = [
            self._bar("2025-01-01", 10.0),
            self._bar("2025-01-02", 9.0),  # 跌停：low 9.0 <= 止损线 9.20，本会触发止损
            self._bar("2025-01-03", 9.5),  # 可交易，未触及止损线
        ]
        ret, day, reason = _calc_return_with_stop_loss(bars, 0, 2, code="sh600001")
        assert reason == "normal"  # 不是 stop_loss
        assert ret == pytest.approx(-0.05)
