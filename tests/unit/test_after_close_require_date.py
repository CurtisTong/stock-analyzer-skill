"""2026-11-30 审查第四轮：收盘后跑批 require_date 接线（§15.5-2 / audit-data P2-7）。

背景：日 K 缓存 TTL 1h，14:00 跑批写入的当日**半根** bar 在 15:05 仍命中，
收盘价/高低/成交量缺最后 60 分钟，却被当完整日 K 打分/回测。数据层
``get_kline(require_date=...)`` 已具备穿透重拉与 ``DataNotReadyError`` 语义，本轮把
该能力接到 screener 批量/单票取数入口与 backtest 引擎池化取数入口。覆盖：

1. 时钟边界：冻结北京 14:30（盘中）/ 15:05（收盘后）/ 周六 → require_date 有无；
   分钟级 K 线（scale != 240）不触发。
2. screener 批量/单票入口：收盘后传当日 require_date；盘中/非交易日不传（实参层面断言）。
3. DataNotReadyError：有界指数退避重试（第五轮起默认重试 2 次/总尝试 3 次，
   环境变量可配次数与退避、总等待 ≤10s）；仍失败 → 剔除该票 + 可读 data_warnings
   （含真实重试次数），不静默用旧 bar，也不让整批崩溃；重试后成功 → 保留该票。
4. 盘中路径完全不变：不传 require_date、不重试、不产生 data_warnings。
5. screening_pipeline 把 data_warnings 透传到 run_screening 结果，并剔除未就绪标的。
6. backtest 引擎：常规回测（评估末端=最新一日）收盘后传 require_date；walk-forward
   历史窗口（eval_end_date 早于当日）不传；未就绪剔除并写入 data_warnings。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.exceptions import DataNotReadyError  # noqa: E402
from data.types import FinanceRecord, KlineBar  # noqa: E402
from dev import clock  # noqa: E402

# 2026-12-01 周二（交易日）；2026-12-05 周六（非交易日）
TRADING_DAY = "2026-12-01"
NON_TRADING_DAY = "2026-12-05"


@pytest.fixture(autouse=True)
def _unfreeze_clock():
    """每个用例结束后还原市场时钟，避免污染其它测试。"""
    yield
    clock.unfreeze()


def _bars(day: str = TRADING_DAY) -> list[KlineBar]:
    return [
        KlineBar(day="2026-11-28", open=9.0, high=10.0, low=9.0, close=9.5, volume=1000),
        KlineBar(day=day, open=10.0, high=11.0, low=9.5, close=10.5, volume=1200),
    ]


def _series(n: int, end: datetime) -> list[KlineBar]:
    """构造 n 根价格平滑上涨的 K 线（末日 = end）。"""
    out = []
    for i in range(n):
        day = end - timedelta(days=n - 1 - i)
        price = 10.0 + i * 0.01
        out.append(
            KlineBar(
                day=day.strftime("%Y-%m-%d"),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=1000,
                amount=price * 1000,
            )
        )
    return out


def _not_ready(code: str, require_date: str = TRADING_DAY) -> DataNotReadyError:
    return DataNotReadyError(code=code, scale=240, require_date=require_date, actual_date="2026-11-28")


# ═══════════════════════════════════════════════════════════════
# 1. 时钟边界：是否要求"收盘后当日 bar"
# ═══════════════════════════════════════════════════════════════


class TestAfterCloseClockGate:
    def test_intraday_1430_returns_none(self):
        """14:30 盘中：不要求当日收盘 bar（保持旧行为）。"""
        clock.freeze(datetime(2026, 12, 1, 14, 30))
        import business.screening_service as ss

        assert ss.after_close_require_date(240) is None

    def test_after_close_1505_returns_today(self):
        """15:05 收盘后（交易日）：要求末根为当日。"""
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        import business.screening_service as ss

        assert ss.after_close_require_date(240) == TRADING_DAY

    def test_saturday_1505_returns_none(self):
        """周六 15:05：非交易日没有可要求的收盘 bar。"""
        clock.freeze(datetime(2026, 12, 5, 15, 5))
        import business.screening_service as ss

        assert ss.after_close_require_date(240) is None

    def test_non_daily_scale_returns_none(self):
        """分钟级 K 线（scale=60）不受理：半根语义只针对日 K。"""
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        import business.screening_service as ss

        assert ss.after_close_require_date(60) is None


# ═══════════════════════════════════════════════════════════════
# 2. screener 批量/单票取数入口：require_date 实参
# ═══════════════════════════════════════════════════════════════


def _record_getter(seen: list, bars: list[KlineBar]):
    """记录 require_date 实参的假取数器（支持生产签名）。"""

    def _getter(code, **kwargs):
        seen.append({"code": code, "require_date": kwargs.get("require_date")})
        return bars

    return _getter


class TestScreenerEntriesRequireDate:
    def test_batch_after_close_passes_today(self, monkeypatch):
        """收盘后批量取数：每只票都传当日 require_date。"""
        import business.screening_service as ss  # noqa: F401 - 确认接线模块可导入
        import data as _data

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        seen: list = []
        monkeypatch.setattr(_data, "get_kline", _record_getter(seen, _bars()))

        cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519", "sz000001"], datalen=240)

        assert set(cache) == {"sh600519", "sz000001"}
        assert warnings == [] and not_ready == []
        assert [item["require_date"] for item in seen] == [TRADING_DAY, TRADING_DAY]

    def test_batch_intraday_does_not_pass_require_date(self, monkeypatch):
        """14:30 盘中：不传 require_date（实参层面确认行为未变）。"""
        import business.screening_service as ss  # noqa: F401
        import data as _data

        clock.freeze(datetime(2026, 12, 1, 14, 30))
        seen: list = []
        monkeypatch.setattr(_data, "get_kline", _record_getter(seen, _bars("2026-11-28")))

        cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519"])

        assert cache and warnings == [] and not_ready == []
        assert seen and all(item["require_date"] is None for item in seen)

    def test_batch_non_trading_day_does_not_pass_require_date(self, monkeypatch):
        """周六 15:05：非交易日不传 require_date。"""
        import business.screening_service as ss  # noqa: F401
        import data as _data

        clock.freeze(datetime(2026, 12, 5, 15, 5))
        seen: list = []
        monkeypatch.setattr(_data, "get_kline", _record_getter(seen, _bars("2026-12-04")))

        ss.prefetch_kline_after_close(["sh600519"])

        assert seen and all(item["require_date"] is None for item in seen)

    def test_single_ticket_after_close_passes_require_date(self, monkeypatch):
        """单票入口 compute_features（未预拉 K 线）：收盘后传当日 require_date。"""
        import business.screening_service as ss  # noqa: F401 - 确认接线模块可导入
        import data as _data

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        seen: list = []
        monkeypatch.setattr(_data, "get_kline", _record_getter(seen, _bars()))

        ss.compute_features("sh600519")

        assert seen and seen[0]["require_date"] == TRADING_DAY

    def test_single_ticket_intraday_does_not_pass_require_date(self, monkeypatch):
        """单票入口盘中：不传 require_date。"""
        import business.screening_service as ss  # noqa: F401
        import data as _data

        clock.freeze(datetime(2026, 12, 1, 10, 30))
        seen: list = []
        monkeypatch.setattr(_data, "get_kline", _record_getter(seen, _bars("2026-11-28")))

        ss.compute_features("sh600519")

        assert seen and seen[0]["require_date"] is None


# ═══════════════════════════════════════════════════════════════
# 3. DataNotReadyError：重试 / 剔除 / 告警（不得静默用旧 bar）
# ═══════════════════════════════════════════════════════════════


class TestDataNotReadyHandling:
    def test_retry_then_succeeds_within_budget(self, monkeypatch):
        """首次未就绪 → 重试；第 2 次尝试成功即返回（不消耗剩余重试预算）。"""
        import business.screening_service as ss  # noqa: F401
        import data as _data

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        attempts = {"sh600519": 0}

        def _getter(code, **kwargs):
            if code == "sh600519":
                attempts["sh600519"] += 1
                if attempts["sh600519"] == 1:
                    raise _not_ready(code)
            return _bars()

        monkeypatch.setattr(_data, "get_kline", _getter)

        cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519"])

        assert attempts["sh600519"] == 2, "未就绪必须重试，且成功即停止"
        assert "sh600519" in cache
        assert warnings == [] and not_ready == []

    def test_still_not_ready_excluded_with_readable_warning(self, monkeypatch):
        """重试后仍未就绪 → 剔除该票 + 可读 data_warnings，不用旧 bar 顶替。"""
        import business.screening_service as ss  # noqa: F401
        import data as _data

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        calls: list = []

        def _getter(code, **kwargs):
            calls.append(code)
            if code == "sz000001":
                raise _not_ready(code)
            return _bars()

        monkeypatch.setattr(_data, "get_kline", _getter)

        cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519", "sz000001"])

        assert set(cache) == {"sh600519"}, "未就绪票必须被剔除，不得返回旧/盘中 bar"
        assert not_ready == ["sz000001"]
        assert len(warnings) == 1
        assert "1/2" in warnings[0] and TRADING_DAY in warnings[0], warnings
        # 第五轮：默认重试 2 次（总尝试 3 次），告警文案必须如实披露重试次数
        assert calls.count("sz000001") == 3, "默认重试 2 次（总尝试 3 次）"
        assert "已重试 2 次" in warnings[0], warnings

    def test_service_prefetch_records_warnings(self, monkeypatch):
        """ScreeningService._prefetch_kline 汇总告警到 last_data_warnings。"""
        import business.screening_service as ss
        import data as _data

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        monkeypatch.setattr(_data, "get_kline", lambda code, **kwargs: (_ for _ in ()).throw(_not_ready(code)))

        svc = ss.ScreeningService()
        cache = svc._prefetch_kline(["sh600519"])

        assert cache == {}
        assert svc.last_data_warnings and "1/1" in svc.last_data_warnings[0]

    def test_single_ticket_not_ready_degrades_without_crash(self, monkeypatch):
        """单票入口未就绪：技术指标按缺失处理（不抛异常），并留 warning 日志。"""
        import business.screening_service as ss
        import data as _data

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        monkeypatch.setattr(_data, "get_kline", lambda code, **kwargs: (_ for _ in ()).throw(_not_ready(code)))

        features = ss.compute_features("sh600519")

        assert features["ma10"] == 0
        assert features["volume_ratio"] == 1.0


# ═══════════════════════════════════════════════════════════════
# 3b. 第五轮：15:00–15:30 慢源重试预算（§16.5-5）
#     可配置重试次数/退避、总等待有界、告警含真实重试次数、可注入 0 延迟
# ═══════════════════════════════════════════════════════════════


def _always_not_ready_getter(calls: list):
    def _getter(code, **kwargs):
        calls.append(code)
        raise _not_ready(code)

    return _getter


class TestRequireDateRetryBudget:
    def _freeze_after_close(self):
        clock.freeze(datetime(2026, 12, 1, 15, 5))

    def test_default_budget_is_two_retries(self, monkeypatch):
        """默认：首次 + 2 次重试 = 3 次尝试；DataNotReadyError.details 回填真实次数。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        self._freeze_after_close()
        calls: list = []
        with pytest.raises(DataNotReadyError) as excinfo:
            ss.fetch_kline_after_close("sh600519", getter=_always_not_ready_getter(calls))

        assert len(calls) == 3, calls
        assert excinfo.value.details["attempts"] == 3
        assert excinfo.value.details["retries"] == 2

    def test_retries_env_override(self, monkeypatch):
        """STOCK_KLINE_REQUIRE_DATE_RETRIES 可配重试次数（4 次重试 → 5 次尝试）。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", "4")
        self._freeze_after_close()
        calls: list = []
        with pytest.raises(DataNotReadyError) as excinfo:
            ss.fetch_kline_after_close("sh600519", getter=_always_not_ready_getter(calls))

        assert len(calls) == 5, calls
        assert excinfo.value.details["retries"] == 4

    def test_retries_env_clamped(self, monkeypatch):
        """重试次数夹到 20：环境变量误配成极大值也不会无限重试。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", "100000")
        self._freeze_after_close()
        calls: list = []
        with pytest.raises(DataNotReadyError) as excinfo:
            ss.fetch_kline_after_close("sh600519", getter=_always_not_ready_getter(calls))

        assert len(calls) == ss._REQUIRE_DATE_RETRIES_MAX + 1, calls
        assert excinfo.value.details["retries"] == ss._REQUIRE_DATE_RETRIES_MAX

    def test_backoff_is_exponential(self, monkeypatch):
        """退避 ×2 递增：默认 base=1.0 → sleep 1.0s、2.0s（共 3s，低于 10s 上限）。"""
        import business.screening_service as ss

        sleeps: list = []
        monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))
        monkeypatch.delenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", raising=False)
        monkeypatch.delenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", raising=False)
        self._freeze_after_close()
        calls: list = []
        with pytest.raises(DataNotReadyError):
            ss.fetch_kline_after_close("sh600519", getter=_always_not_ready_getter(calls))

        assert sleeps == [pytest.approx(1.0), pytest.approx(2.0)], sleeps
        assert sum(sleeps) <= ss._REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP

    def test_zero_delay_never_sleeps(self, monkeypatch):
        """测试可注入 0 延迟：不产生真实 sleep，但仍完成全部重试。"""
        import business.screening_service as ss

        sleeps: list = []
        monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        self._freeze_after_close()
        calls: list = []
        with pytest.raises(DataNotReadyError):
            ss.fetch_kline_after_close("sh600519", getter=_always_not_ready_getter(calls))

        assert sleeps == [], "0 延迟不得调用 sleep"
        assert len(calls) == 3

    def test_total_wait_is_bounded(self, monkeypatch):
        """总等待硬上限 10s：base=5s、重试 6 次 → 实际只 sleep 5+5s 后提前放弃。"""
        import business.screening_service as ss

        sleeps: list = []
        monkeypatch.setattr("time.sleep", lambda seconds: sleeps.append(seconds))
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "5")
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", "6")
        self._freeze_after_close()
        calls: list = []
        with pytest.raises(DataNotReadyError) as excinfo:
            ss.fetch_kline_after_close("sh600519", getter=_always_not_ready_getter(calls))

        assert sum(sleeps) <= ss._REQUIRE_DATE_RETRY_TOTAL_WAIT_CAP, sleeps
        assert sleeps == [pytest.approx(5.0), pytest.approx(5.0)], sleeps
        assert len(calls) == 3, "预算耗尽后必须停止重试（不睡满配置的 6 次）"
        assert excinfo.value.details["retries"] == 2

    def test_warning_uses_actual_retries_after_cap(self, monkeypatch):
        """剔除告警的重试次数取真实尝试次数：预算提前耗尽时不得虚报配置值。"""
        import business.screening_service as ss
        import data as _data

        monkeypatch.setattr("time.sleep", lambda seconds: None)
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "5")
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", "6")
        self._freeze_after_close()
        monkeypatch.setattr(_data, "get_kline", _always_not_ready_getter([]))

        _cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519"])

        assert not_ready == ["sh600519"]
        assert len(warnings) == 1, warnings
        assert "已重试 2 次" in warnings[0], warnings
        assert "已重试 6 次" not in warnings[0], warnings
        assert "10s" in warnings[0], warnings


# ═══════════════════════════════════════════════════════════════
# 4. screening_pipeline 透传 data_warnings + 剔除未就绪标的
# ═══════════════════════════════════════════════════════════════


def _pipeline_args() -> SimpleNamespace:
    return SimpleNamespace(
        full_market=False,
        two_stage=False,
        no_regime=True,
        no_macro=True,
        strategy="balanced",
        top=5,
        no_normalize=True,
        no_constraints=True,
        snapshot=False,
        exclude_sector_momentum=False,
        min_amount=0,
        min_cap=0,
        exclude_loss=False,
        no_chip=False,
    )


class TestPipelineWarnings:
    def _patch_pipeline(self, monkeypatch, quotes, prefetch_result, seen_codes):
        import business.screening_pipeline as sp

        monkeypatch.setattr(sp, "load_universe", lambda args: [q["code"] for q in quotes])
        monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: list(quotes))
        monkeypatch.setattr(sp, "prefetch_finance_all", lambda codes: {})
        monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kwargs: prefetch_result)

        def _analyze(q, *args, **kwargs):
            seen_codes.append(q["code"])
            return {"code": q["code"], "score": 100.0, "rejected": [], "warnings": []}

        monkeypatch.setattr(sp, "analyze_code", _analyze)
        monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows)

    def test_data_warnings_surfaced_and_not_ready_dropped(self, monkeypatch):
        """未就绪票从结果中剔除，data_warnings 随 run_screening 返回（可读原因）。"""
        quotes = [{"code": "sh600519", "amount": 1e8}, {"code": "sz000001", "amount": 1e8}]
        warning = f"K线未刷新到收盘数据（要求末根 {TRADING_DAY}）: 1/2 只被剔除" "（已重试 1 次；sz000001）"
        seen_codes: list = []
        self._patch_pipeline(
            monkeypatch,
            quotes,
            ({"sh600519": _bars()}, [warning], ["sz000001"]),
            seen_codes,
        )

        import business.screening_pipeline as sp

        result = sp.run_screening(_pipeline_args())

        assert result["data_warnings"] == [warning]
        assert seen_codes == ["sh600519"], "未就绪标的不得进入当批打分"
        assert [row["code"] for row in result["rows"]] == ["sh600519"]

    def test_intraday_no_warnings_and_all_analyzed(self, monkeypatch):
        """盘中/无未就绪：data_warnings 为空、全部标的照常分析（行为不变）。"""
        quotes = [{"code": "sh600519", "amount": 1e8}, {"code": "sz000001", "amount": 1e8}]
        seen_codes: list = []
        self._patch_pipeline(
            monkeypatch,
            quotes,
            ({"sh600519": [], "sz000001": []}, [], []),
            seen_codes,
        )

        import business.screening_pipeline as sp

        result = sp.run_screening(_pipeline_args())

        assert result["data_warnings"] == []
        assert set(seen_codes) == {"sh600519", "sz000001"}


# ═══════════════════════════════════════════════════════════════
# 5. backtest 引擎池化入口：只对"跑批最新一日"生效
# ═══════════════════════════════════════════════════════════════


class _FrozenDatetime(datetime):
    """冻结引擎内部 ``datetime.now()``（stale_cutoff 口径），保证用例与真实日期解耦。"""

    @classmethod
    def now(cls, tz=None):  # noqa: D102 - 简化实现
        return datetime(2026, 12, 1, 15, 30)


def _patch_backtest_engine(monkeypatch, kline_map: dict, seen: list | None = None):
    """替换回测引擎全部网络依赖；K 线取数记录 require_date 实参。"""
    import backtest

    def _get_kline(code, scale=240, datalen=140, **kwargs):
        if seen is not None:
            seen.append({"code": code, "require_date": kwargs.get("require_date")})
        bars = kline_map.get(code, [])
        return bars[-datalen:] if bars else []

    monkeypatch.setattr(backtest.engine, "get_kline", _get_kline)
    monkeypatch.setattr(backtest.engine, "datetime", _FrozenDatetime)
    monkeypatch.setattr(
        backtest.engine,
        "get_finance",
        lambda code: ([FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)], None),
    )
    monkeypatch.setattr(backtest.engine, "_detect_st_codes", lambda codes: set())
    monkeypatch.setattr(backtest.engine, "_chip_score", lambda code, trade_day=None: 50.0)
    monkeypatch.setattr(backtest.engine, "_sentiment_score_at", lambda code, day: None)


def _run_engine(codes: list[str], **ctx_kwargs) -> dict:
    import backtest

    return backtest.simulate_strategy(
        backtest.SimContext(strategy_name="balanced", codes=codes, top_n=2, holding_days=5, **ctx_kwargs)
    )


class TestBacktestPoolRequireDate:
    def _kline_map(self) -> dict:
        return {
            "sh600519": _series(140, datetime(2026, 12, 1)),
            "sz000001": _series(140, datetime(2026, 12, 1)),
            "sh601318": _series(140, datetime(2026, 12, 1)),
        }

    def test_after_close_passes_require_date(self, monkeypatch):
        """常规回测（评估末端=最新一日）收盘后：池化取数传当日 require_date。"""
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        seen: list = []
        _patch_backtest_engine(monkeypatch, self._kline_map(), seen)

        result = _run_engine(list(self._kline_map()))

        assert "error" not in result, result.get("error")
        pool_seen = [item for item in seen if item["code"] in self._kline_map()]
        assert pool_seen and all(item["require_date"] == TRADING_DAY for item in pool_seen)
        assert result["data_warnings"] == []
        assert result["survivorship_bias_disclosure"]["after_close_require_date"]["enabled"] is True

    def test_intraday_does_not_pass_require_date(self, monkeypatch):
        """14:30 盘中：引擎不传 require_date（行为与修复前一致）。"""
        clock.freeze(datetime(2026, 12, 1, 14, 30))
        seen: list = []
        _patch_backtest_engine(monkeypatch, self._kline_map(), seen)

        result = _run_engine(list(self._kline_map()))

        assert "error" not in result, result.get("error")
        pool_seen = [item for item in seen if item["code"] in self._kline_map()]
        assert pool_seen and all(item["require_date"] is None for item in pool_seen)
        assert result["data_warnings"] == []

    def test_historical_window_does_not_pass_require_date(self, monkeypatch):
        """walk-forward 历史窗口（eval_end_date 早于当日）：不传 require_date。"""
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline = {
            "sh600519": _series(140, datetime(2026, 11, 27)),
            "sz000001": _series(140, datetime(2026, 11, 27)),
        }
        seen: list = []
        _patch_backtest_engine(monkeypatch, kline, seen)

        result = _run_engine(
            list(kline),
            eval_start_date="2026-10-01",
            eval_end_date="2026-11-27",
        )

        assert "error" not in result, result.get("error")
        pool_seen = [item for item in seen if item["code"] in kline]
        assert pool_seen and all(item["require_date"] is None for item in pool_seen), "历史窗口不得要求当日 bar"

    def test_not_ready_excluded_with_warning(self, monkeypatch):
        """未就绪票重试后剔除，其余票继续回测，并在结果披露可读原因。

        第五轮起默认重试 2 次（总尝试 3 次）；引擎复用 screening 侧的重试 helper，
        因此这里按 3 次尝试断言。引擎自身告警文案（backtest/engine.py）仍写
        "已重试 1 次" 属清单外文件，未在本轮改动（见最终遗留风险）。
        """
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline = self._kline_map()
        attempts = {"sz000002": 0}
        import backtest

        def _get_kline(code, scale=240, datalen=140, **kwargs):
            if code == "sz000002":
                attempts["sz000002"] += 1
                raise _not_ready(code)
            bars = kline.get(code, [])
            return bars[-datalen:] if bars else []

        _patch_backtest_engine(monkeypatch, kline, None)
        monkeypatch.setattr(backtest.engine, "get_kline", _get_kline)

        result = _run_engine([*kline, "sz000002"])

        assert "error" not in result, result.get("error")
        assert attempts["sz000002"] == 3, "引擎复用 screening 重试预算：默认总尝试 3 次"
        assert result["effective_universe_size"] == len(kline)
        warnings = result["data_warnings"]
        assert len(warnings) == 1 and "1/4" in warnings[0] and TRADING_DAY in warnings[0], warnings
        disclosure = result["survivorship_bias_disclosure"]["after_close_require_date"]
        assert disclosure["not_ready_codes"] == ["sz000002"]
        assert disclosure["not_ready_count"] == 1


# ═══════════════════════════════════════════════════════════════
# 6. 输出层：data_warnings 进入 data_quality 信封 / 回测输出顶层
# ═══════════════════════════════════════════════════════════════


class TestOutputEnvelope:
    def test_screener_envelope_carries_data_warnings(self):
        """--json-envelope：可读原因随信封顶层透出（默认裸数组模式保持向后兼容）。"""
        import screener

        payload = screener._json_payload_for_rows(
            [{"code": "sh600519", "price": 10.0}],
            "balanced",
            data_warnings=["K线未刷新到收盘数据（要求末根 2026-12-01）: 1/2 只被剔除"],
        )
        assert payload["data_warnings"] == ["K线未刷新到收盘数据（要求末根 2026-12-01）: 1/2 只被剔除"]
        assert "data_quality" in payload

    def test_backtest_envelope_lifts_nested_warnings(self):
        """回测结果（metrics 只透传 error/round_details）的告警提升到输出顶层。"""
        from backtest import cli

        engine_result = {
            "total_return_pct": 1.0,
            "data_warnings": ["K线未刷新到收盘数据（要求末根 2026-12-01）: 1/4 只被剔除"],
        }
        report = {"total_return_pct": 1.0, "round_details": [engine_result]}
        payload = cli._with_data_quality(report)
        assert payload["data_warnings"] == engine_result["data_warnings"]
        assert payload["data_quality"]["status"] == "ok"
