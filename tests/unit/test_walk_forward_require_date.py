"""2026-11-30 审查第五轮：walk-forward 日期轴接管 require_date（§16.5-5）。

背景：``walk_forward._pool_date_axis`` 此前直接 ``engine.get_kline(...)`` 不传
``require_date``——收盘后（15:00 之后、数据源尚未刷新到当日收盘）可能把盘中
半根/旧 bar 纳入日期轴与 ``engine._pool_main_end`` 的主末根判定。本轮按第四轮
单源口径接线：

1. **时钟/口径**：复用 ``business.screening_service.after_close_require_date``
   （交易日且 >= 15:00 且日 K → 当日；盘中/非交易日 → 不传）；
2. **历史窗口不传**：``eval_end_date`` 早于当日（walk-forward 各历史评估段）
   不传 require_date，历史回测口径不变；
3. **DataNotReadyError**：日期轴是辅助数据 → 单次取数、不占跑批重试预算，未
   就绪票直接剔除出日期轴候选，并在 ``WalkForwardResult.errors`` /
   ``date_axis`` 披露留痕（不得用旧/半根 bar 顶替）；
4. **主末根行为不回退**：仍由 ``engine._pool_main_end`` 截断（第三轮语义）。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.exceptions import DataNotReadyError  # noqa: E402
from data.types import FinanceRecord, KlineBar  # noqa: E402
from dev import clock  # noqa: E402

TRADING_DAY = "2026-12-01"  # 周二（交易日）
PREV_TRADING_DAY = "2026-11-27"  # 上一交易日（周五）
NON_TRADING_DAY = "2026-12-05"  # 周六


@pytest.fixture(autouse=True)
def _unfreeze_clock():
    """每个用例结束后还原市场时钟，避免污染其它测试。"""
    yield
    clock.unfreeze()


def _series(n: int, end: datetime) -> list[KlineBar]:
    """构造 n 根价格平滑上涨、日期连续的 K 线（末日 = end）。"""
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


def _kline_map(n: int = 140, end: datetime = datetime(2026, 12, 1)) -> dict:
    return {code: _series(n, end) for code in ("sh600519", "sz000001")}


def _record_getter(seen: list, kline_map: dict):
    """记录 require_date 实参的假取数器（支持生产签名）。"""

    def _getter(code, scale=240, datalen=140, **kwargs):
        seen.append({"code": code, "require_date": kwargs.get("require_date")})
        bars = kline_map.get(code, [])
        return bars[-datalen:] if bars else []

    return _getter


# ═══════════════════════════════════════════════════════════════
# 1. 时钟边界：日期轴取数是否要求"收盘后当日 bar"
# ═══════════════════════════════════════════════════════════════


class TestAxisClockGate:
    def test_after_close_passes_today(self, monkeypatch):
        """15:05（交易日）：日期轴取数传当日 require_date（实参层面断言）。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        seen: list = []
        monkeypatch.setattr(backtest.engine, "get_kline", _record_getter(seen, _kline_map()))

        axis = backtest.walk_forward._pool_date_axis(["sh600519", "sz000001"], datalen=140)

        assert axis and axis[-1] == TRADING_DAY
        assert len(seen) == 2
        assert all(item["require_date"] == TRADING_DAY for item in seen), seen

    def test_intraday_does_not_pass(self, monkeypatch):
        """14:30 盘中：不传 require_date（行为与修复前一致）。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 14, 30))
        seen: list = []
        monkeypatch.setattr(backtest.engine, "get_kline", _record_getter(seen, _kline_map()))

        axis = backtest.walk_forward._pool_date_axis(["sh600519", "sz000001"], datalen=140)

        assert axis and axis[-1] == TRADING_DAY
        assert seen and all(item["require_date"] is None for item in seen), seen

    def test_saturday_does_not_pass(self, monkeypatch):
        """周六 15:05（非交易日）：不传 require_date。"""
        import backtest

        clock.freeze(datetime(2026, 12, 5, 15, 5))
        seen: list = []
        monkeypatch.setattr(
            backtest.engine,
            "get_kline",
            _record_getter(seen, _kline_map(end=datetime(2026, 12, 4))),
        )

        axis = backtest.walk_forward._pool_date_axis(["sh600519", "sz000001"], datalen=140)

        assert axis and axis[-1] == "2026-12-04"
        assert seen and all(item["require_date"] is None for item in seen), seen


# ═══════════════════════════════════════════════════════════════
# 2. 历史窗口不传（与引擎同一 gate；历史回测口径不变）
# ═══════════════════════════════════════════════════════════════


class TestAxisHistoricalWindowGate:
    def test_historical_eval_end_does_not_pass(self, monkeypatch):
        """eval_end_date 早于当日（历史窗口）：即使 15:05 也不传 require_date。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        seen: list = []
        monkeypatch.setattr(backtest.engine, "get_kline", _record_getter(seen, _kline_map()))

        axis = backtest.walk_forward._pool_date_axis(
            ["sh600519", "sz000001"], datalen=140, eval_end_date=PREV_TRADING_DAY
        )

        assert axis and seen
        assert all(item["require_date"] is None for item in seen), seen

    def test_latest_eval_end_passes(self, monkeypatch):
        """eval_end_date = 今日（最新一日场景）：15:05 传 require_date。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        seen: list = []
        monkeypatch.setattr(backtest.engine, "get_kline", _record_getter(seen, _kline_map()))

        backtest.walk_forward._pool_date_axis(["sh600519"], datalen=140, eval_end_date=TRADING_DAY)

        assert seen and all(item["require_date"] == TRADING_DAY for item in seen), seen

    def test_history_insufficient_filters_kept(self, monkeypatch):
        """历史不足 MIN_HISTORY 的取数结果仍不参与主末根投票（第三轮口径保留）。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 14, 30))  # 盘中：路径与修复前一致
        short = _series(30, datetime(2026, 12, 2))  # 短历史且末根更晚，不得当选主末根
        monkeypatch.setattr(
            backtest.engine,
            "get_kline",
            _record_getter([], {**_kline_map(), "sz000002": short}),
        )

        axis = backtest.walk_forward._pool_date_axis(["sh600519", "sz000001", "sz000002"], datalen=140)

        assert axis and axis[-1] == TRADING_DAY
        assert "2026-12-02" not in axis


# ═══════════════════════════════════════════════════════════════
# 3. DataNotReadyError：剔除候选 + errors/披露留痕（不重试、不用旧 bar）
# ═══════════════════════════════════════════════════════════════


def _not_ready(code: str, require_date: str = TRADING_DAY, actual_date: str = PREV_TRADING_DAY) -> DataNotReadyError:
    return DataNotReadyError(code=code, scale=240, require_date=require_date, actual_date=actual_date)


class TestAxisDataNotReady:
    def test_not_ready_excluded_with_reason_and_single_attempt(self, monkeypatch):
        """未就绪票剔除日期轴候选：不重试、错误留痕、旧/半根 bar 不进入日期轴。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = {
            "sh600519": _series(140, datetime(2026, 12, 1)),
            "sz000001": _series(140, datetime(2026, 12, 1)),
            # 未刷新/半根场景：末日更晚，若不剔除会污染主末根
            "sz000002": _series(141, datetime(2026, 12, 2)),
        }
        calls: list = []

        def _getter(code, scale=240, datalen=140, require_date=None):
            calls.append({"code": code, "require_date": require_date})
            if code == "sz000002":
                raise _not_ready(code, require_date or TRADING_DAY, actual_date="2026-12-02")
            bars = kline_map.get(code, [])
            return bars[-datalen:] if bars else []

        monkeypatch.setattr(backtest.engine, "get_kline", _getter)
        errors: list = []

        axis, disclosure = backtest.walk_forward._build_pool_date_axis(
            ["sh600519", "sz000001", "sz000002"], datalen=140, errors=errors
        )

        # 未就绪票不参与日期轴/主末根：不得出现它更晚的 2026-12-02
        assert "2026-12-02" not in axis
        assert axis[-1] == TRADING_DAY
        assert len(axis) == 140
        # 单次取数、不重试（不占用跑批/引擎的重试预算）
        assert len([c for c in calls if c["code"] == "sz000002"]) == 1
        assert all(c["require_date"] == TRADING_DAY for c in calls)
        # errors 有可读原因（含代码/要求末根）
        assert errors, "未就绪剔除必须在 errors 留痕"
        assert "sz000002" in errors[0] and TRADING_DAY in errors[0]
        # 结构化披露
        after_close = disclosure["after_close_require_date"]
        assert after_close["enabled"] is True
        assert after_close["require_date"] == TRADING_DAY
        assert after_close["not_ready_codes"] == ["sz000002"]
        assert after_close["not_ready_count"] == 1
        assert disclosure["mode"] == "date"
        assert disclosure["main_end"] == TRADING_DAY
        assert disclosure["candidate_count"] == 2

    def test_historical_gate_never_triggers_not_ready(self, monkeypatch):
        """历史窗口（eval_end_date 早于当日）：不传 require_date → 不产生未就绪剔除。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = _kline_map(end=datetime(2026, 11, 27))
        errors: list = []

        def _getter(code, scale=240, datalen=140, require_date=None):
            if require_date is not None:  # 历史窗口不应走到这里
                raise AssertionError(f"历史窗口不得传 require_date: {code} {require_date}")
            bars = kline_map.get(code, [])
            return bars[-datalen:] if bars else []

        monkeypatch.setattr(backtest.engine, "get_kline", _getter)

        axis, disclosure = backtest.walk_forward._build_pool_date_axis(
            ["sh600519", "sz000001"], datalen=140, eval_end_date=PREV_TRADING_DAY, errors=errors
        )

        assert axis and axis[-1] == PREV_TRADING_DAY
        assert errors == []
        assert disclosure["after_close_require_date"]["enabled"] is False
        assert disclosure["after_close_require_date"]["not_ready_codes"] == []

    def test_main_end_truncation_still_applies_on_require_path(self, monkeypatch):
        """主末根仍按 engine._pool_main_end 截断（第三轮行为不回退）。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = {
            "a": _series(140, datetime(2026, 12, 1)),
            "b": _series(140, datetime(2026, 12, 1)),
            "c": _series(140, datetime(2026, 12, 1)),
            "d": _series(141, datetime(2026, 12, 2)),  # 盘中半根/未收线尾根
        }
        monkeypatch.setattr(backtest.engine, "get_kline", _record_getter([], kline_map))

        axis = backtest.walk_forward._pool_date_axis(list(kline_map), datalen=200)

        assert axis and axis[-1] == TRADING_DAY
        assert "2026-12-02" not in axis
        assert len(axis) == 140


# ═══════════════════════════════════════════════════════════════
# 4. run_walk_forward 集成：轴接管 require_date、历史窗口不传、剔除透传 errors
# ═══════════════════════════════════════════════════════════════


class _FrozenDatetime(datetime):
    """冻结引擎内部 ``datetime.now()``（stale_cutoff 口径），与真实日期解耦。"""

    @classmethod
    def now(cls, tz=None):  # noqa: D102 - 简化实现
        return datetime(2026, 12, 1, 15, 30)


def _patch_engine_offline(monkeypatch, kline_map: dict, seen: list, not_ready_code: str | None = None) -> None:
    """替换引擎全部网络依赖；K 线取数记录 require_date，可指定"未就绪"票。"""
    import backtest

    def _get_kline(code, scale=240, datalen=140, require_date=None):
        seen.append({"code": code, "require_date": require_date})
        if not_ready_code and code == not_ready_code and require_date is not None:
            raise _not_ready(code, require_date)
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


def _wf_config(codes: list):
    from backtest.walk_forward import WalkForwardConfig

    return WalkForwardConfig(
        strategy_name="balanced",
        codes=codes,
        top_n=2,
        holding_days=5,
        train_days=120,
        test_days=20,
        step_days=20,
        n_windows=2,
    )


class TestRunWalkForwardAxisRequireDate:
    def test_after_close_axis_requires_today_but_historical_windows_do_not(self, monkeypatch):
        """15:05：日期轴传当日 require_date 并剔除未就绪票；历史窗口取数不传。"""
        import backtest

        from backtest.walk_forward import run_walk_forward

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = {
            "sh600519": _series(230, datetime(2026, 12, 1)),
            "sz000001": _series(230, datetime(2026, 12, 1)),
        }
        seen: list = []
        _patch_engine_offline(monkeypatch, kline_map, seen, not_ready_code="sz000002")

        result = run_walk_forward(_wf_config(["sh600519", "sz000001", "sz000002"]))

        assert result.n_valid_windows == 2, result.errors
        # 日期轴阶段（前 3 次取数）传当日 require_date；未就绪票被剔除候选
        axis_calls = [item for item in seen if item["require_date"] is not None]
        assert len(axis_calls) == 3, seen
        assert all(item["require_date"] == TRADING_DAY for item in axis_calls)
        assert {item["code"] for item in axis_calls} == {"sh600519", "sz000001", "sz000002"}
        # 历史窗口（引擎评估段 eval_end_date < 当日）不得传 require_date，口径不变
        engine_calls = seen[len(axis_calls) :]
        assert engine_calls and all(item["require_date"] is None for item in engine_calls), engine_calls
        # 未就绪剔除在 errors 与结构化披露中都留痕
        axis_errors = [e for e in result.errors if "日期轴" in e]
        assert axis_errors and "sz000002" in axis_errors[0] and TRADING_DAY in axis_errors[0]
        after_close = result.date_axis["after_close_require_date"]
        assert after_close["enabled"] is True
        assert after_close["require_date"] == TRADING_DAY
        assert after_close["not_ready_codes"] == ["sz000002"]
        # JSON 输出（to_dict）透传披露
        payload = result.to_dict()
        assert payload["date_axis"]["after_close_require_date"]["not_ready_codes"] == ["sz000002"]

    def test_intraday_all_fetches_without_require_date(self, monkeypatch):
        """14:30 盘中：日期轴与历史窗口都不传 require_date，无剔除告警。"""
        import backtest

        from backtest.walk_forward import run_walk_forward

        clock.freeze(datetime(2026, 12, 1, 14, 30))
        kline_map = {
            "sh600519": _series(230, datetime(2026, 12, 1)),
            "sz000001": _series(230, datetime(2026, 12, 1)),
        }
        seen: list = []
        _patch_engine_offline(monkeypatch, kline_map, seen)

        result = run_walk_forward(_wf_config(["sh600519", "sz000001"]))

        assert result.n_valid_windows == 2, result.errors
        assert seen and all(item["require_date"] is None for item in seen), seen
        assert [e for e in result.errors if "日期轴" in e] == []
        assert result.date_axis["after_close_require_date"]["enabled"] is False


# ═══════════════════════════════════════════════════════════════
# 5. 引擎告警文案按真实 attempts（第五轮 screening 侧重试预算可配）
# ═══════════════════════════════════════════════════════════════


class TestEngineRetryLabelUsesActualAttempts:
    def test_warning_reports_budget_attempts(self, monkeypatch):
        """默认重试 2 次（总尝试 3 次）→ 引擎告警如实显示"已重试 2 次"+披露 attempts。"""
        import backtest

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = {
            "sh600519": _series(140, datetime(2026, 12, 1)),
            "sz000001": _series(140, datetime(2026, 12, 1)),
        }
        attempts = {"sz000002": 0}

        def _get_kline(code, scale=240, datalen=140, require_date=None):
            if code == "sz000002":
                attempts["sz000002"] += 1
                raise _not_ready(code, require_date or TRADING_DAY)
            bars = kline_map.get(code, [])
            return bars[-datalen:] if bars else []

        _patch_engine_offline(monkeypatch, kline_map, [], not_ready_code=None)
        monkeypatch.setattr(backtest.engine, "get_kline", _get_kline)

        result = backtest.simulate_strategy(
            backtest.SimContext(strategy_name="balanced", codes=[*kline_map, "sz000002"], top_n=2, holding_days=5)
        )

        assert "error" not in result, result.get("error")
        assert attempts["sz000002"] == 3, "引擎复用 screening 重试预算：默认总尝试 3 次"
        warnings = result["data_warnings"]
        assert len(warnings) == 1 and "1/3" in warnings[0], warnings
        assert "已重试 2 次" in warnings[0], warnings
        assert "已重试 1 次" not in warnings[0], warnings
        disclosure = result["survivorship_bias_disclosure"]["after_close_require_date"]
        assert disclosure["not_ready_codes"] == ["sz000002"]
        assert disclosure["not_ready_attempts"] == {"sz000002": 3}
