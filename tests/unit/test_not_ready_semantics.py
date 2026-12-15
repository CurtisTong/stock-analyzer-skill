"""2026-11-30 审查 §18.5-4（第七轮）：收盘后 not_ready 标的语义分离。

背景：收盘后被 ``require_date`` 剔除的标的一直混着两类完全不同的原因——

- **stale（数据源未刷新）**：末根是最近的交易日（昨天/今天盘中半根），数据源
  刷盘/缓存还没跟上，重试或稍后重跑即可恢复；
- **invalid（标的无效/长期停牌/退市）**：末根为空或停在很久以前，再重试也不会
  出现当日收盘 bar，属于标的问题而非数据源问题。

第六轮只披露 ``not_ready_count`` 一个笼统数字，把"长期停牌/退市"混进"数据源
未刷新"，既误导数据源健康度判断，也解释不了剔除原因。本轮覆盖：

1. ``classify_not_ready`` 分类规则：``actual_date`` 空/非法 → invalid；末根距
   要求日期（``require_date``，缺省用北京时间今天）的**交易日**差 > 120 →
   invalid；其余（今天/昨天/120 个交易日以内）→ stale。交易日历复用
   ``data.config.is_trading_day``（同一 ``data/a_share_holidays.json`` 表）。
2. screener 批量告警分开写"未刷新 N 只 / 无效或长期停牌 M 只"，不再笼统
   "N 只被剔除"；``prefetch_kline_after_close`` 返回值形状（3 元组）保持不变。
3. backtest 引擎披露新增 ``not_ready_stale_*`` / ``not_ready_invalid_*``；
   兼容字段 ``not_ready_count`` / ``not_ready_codes`` / ``not_ready_attempts``
   仍在（新增字段和 == 旧总数，新旧消费方并存迁移）。
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_ROOT / "scripts"))
sys.path.insert(0, str(_ROOT))

from common.exceptions import DataNotReadyError  # noqa: E402
from data.types import FinanceRecord, KlineBar  # noqa: E402
from dev import clock  # noqa: E402

# 2026-12-01 周二（交易日，收盘后基准日）；2026-11-30 周一（上一交易日）
TRADING_DAY = "2026-12-01"
PREV_TRADING_DAY = "2026-11-30"
# 半年前：2026-06-01 → 到 2026-12-01 共 124 个交易日（> 120 阈值）
HALF_YEAR_AGO = "2026-06-01"
# 阈值边界：2026-06-05 恰好 120 个交易日（stale），2026-06-04 为 121 个（invalid）
BOUNDARY_STALE = "2026-06-05"
BOUNDARY_INVALID = "2026-06-04"


@pytest.fixture(autouse=True)
def _unfreeze_clock():
    """每个用例结束后还原市场时钟，避免污染其它测试。"""
    yield
    clock.unfreeze()


def _freeze_after_close() -> None:
    clock.freeze(datetime(2026, 12, 1, 15, 5))


def _not_ready(code: str, actual_date: str | None, require_date: str = TRADING_DAY) -> DataNotReadyError:
    return DataNotReadyError(code=code, scale=240, require_date=require_date, actual_date=actual_date)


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


# ═══════════════════════════════════════════════════════════════
# 1. 分类规则：stale vs invalid
# ═══════════════════════════════════════════════════════════════


class TestClassifyNotReady:
    def test_previous_trading_day_is_stale(self):
        """末根 = 昨天（1 个交易日）→ stale（数据源未刷新，重试可恢复）。"""
        import business.screening_service as ss

        _freeze_after_close()
        assert ss.classify_not_ready(PREV_TRADING_DAY, TRADING_DAY) == "stale"

    def test_today_is_stale(self):
        """末根 = 今天（盘中半根缓存）→ stale（不是标的问题）。"""
        import business.screening_service as ss

        _freeze_after_close()
        assert ss.classify_not_ready(TRADING_DAY, TRADING_DAY) == "stale"

    def test_half_year_ago_is_invalid(self):
        """末根 = 半年前（124 个交易日 > 120）→ invalid（长期停牌/退市）。"""
        import business.screening_service as ss

        _freeze_after_close()
        assert ss.classify_not_ready(HALF_YEAR_AGO, TRADING_DAY) == "invalid"

    @pytest.mark.parametrize("actual", [None, "", "  ", "unknown", "2026-13-40"])
    def test_empty_or_unparsable_actual_date_is_invalid(self, actual):
        """末根为空/非法 → invalid（连末根都没有，重试无意义）。"""
        import business.screening_service as ss

        _freeze_after_close()
        assert ss.classify_not_ready(actual, TRADING_DAY) == "invalid"

    def test_threshold_boundary_120_trading_days(self):
        """阈值取严格大于：恰好 120 个交易日仍 stale，第 121 个交易日才 invalid。"""
        import business.screening_service as ss
        from business.screening_service import _trading_days_between

        _freeze_after_close()
        ref = date.fromisoformat(TRADING_DAY)
        assert _trading_days_between(date.fromisoformat(BOUNDARY_STALE), ref) == 120
        assert _trading_days_between(date.fromisoformat(BOUNDARY_INVALID), ref) == 121
        assert ss.classify_not_ready(BOUNDARY_STALE, TRADING_DAY) == "stale"
        assert ss.classify_not_ready(BOUNDARY_INVALID, TRADING_DAY) == "invalid"

    def test_require_date_none_uses_market_today(self):
        """未给 require_date 时用北京时间今天作参考日（与跑批时钟同口径）。"""
        import business.screening_service as ss

        _freeze_after_close()
        assert ss.classify_not_ready(PREV_TRADING_DAY) == "stale"
        assert ss.classify_not_ready(HALF_YEAR_AGO) == "invalid"

    def test_holiday_calendar_reused(self):
        """交易日历复用 data.config：国庆长假（10-01~10-08 休市）只算 1 个交易日。"""
        from business.screening_service import _trading_days_between

        assert _trading_days_between(date(2026, 10, 1), date(2026, 10, 9)) == 1

    def test_not_ready_kind_from_error_reads_details(self):
        """分类直接消费 DataNotReadyError.details（actual_date/require_date）。"""
        import business.screening_service as ss

        _freeze_after_close()
        kind, actual = ss.not_ready_kind_from_error(_not_ready("sz000002", HALF_YEAR_AGO))
        assert (kind, actual) == ("invalid", HALF_YEAR_AGO)
        kind, actual = ss.not_ready_kind_from_error(_not_ready("sz000003", None))
        assert (kind, actual) == ("invalid", "")
        kind, actual = ss.not_ready_kind_from_error(_not_ready("sz000004", PREV_TRADING_DAY))
        assert (kind, actual) == ("stale", PREV_TRADING_DAY)

    def test_split_not_ready_kinds_sorted(self):
        """{code: kind} → (stale_codes, invalid_codes)，两段各自排序。"""
        import business.screening_service as ss

        stale, invalid = ss.split_not_ready_kinds(
            {"sz000003": "stale", "sz000001": "invalid", "sz000002": "stale", "sz000004": "invalid"}
        )
        assert stale == ["sz000002", "sz000003"]
        assert invalid == ["sz000001", "sz000004"]


# ═══════════════════════════════════════════════════════════════
# 2. screener 批量告警：分开写"未刷新 / 无效或长期停牌"
# ═══════════════════════════════════════════════════════════════


def _install_classified_getter(monkeypatch, actual_by_code: dict[str, str | None]):
    """注入假取数器：``actual_by_code`` 内的代码抛对应 DataNotReadyError。"""
    import data as _data

    def _getter(code, **kwargs):
        if code in actual_by_code:
            raise _not_ready(code, actual_by_code[code], kwargs.get("require_date") or TRADING_DAY)
        return _bars()

    monkeypatch.setattr(_data, "get_kline", _getter)


class TestScreenerWarningSemantics:
    def test_mixed_warning_splits_counts(self, monkeypatch):
        """stale + invalid 混合：一段写"未刷新 N/M 只"、一段写"无效或长期停牌 K/M 只"。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        _freeze_after_close()
        _install_classified_getter(
            monkeypatch,
            {"sz000001": PREV_TRADING_DAY, "sz000002": HALF_YEAR_AGO, "sz000003": None},
        )

        cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519", "sz000001", "sz000002", "sz000003"])

        assert set(cache) == {"sh600519"}, "未就绪票不得返回旧/盘中 bar"
        # 兼容字段：仍返回全量未就绪代码（调用方用它从当批剔除）
        assert not_ready == ["sz000001", "sz000002", "sz000003"]
        assert len(warnings) == 1, warnings
        warning = warnings[0]
        assert "未刷新 1/4 只" in warning, warning
        assert "无效或长期停牌 2/4 只" in warning, warning
        assert "已重试 2 次" in warning, warning
        assert "sz000001" in warning and "sz000002" in warning and "sz000003" in warning, warning
        assert TRADING_DAY in warning, warning
        assert "被剔除" not in warning, f"不得再笼统写被剔除: {warning}"

    def test_stale_only_warning(self, monkeypatch):
        """只有 stale：告警只出现"未刷新"，不出现"无效或长期停牌"。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        _freeze_after_close()
        _install_classified_getter(monkeypatch, {"sz000001": PREV_TRADING_DAY})

        _cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519", "sz000001"])

        assert not_ready == ["sz000001"]
        assert len(warnings) == 1, warnings
        assert "未刷新 1/2 只" in warnings[0], warnings
        assert "无效或长期停牌" not in warnings[0], warnings

    def test_invalid_only_warning(self, monkeypatch):
        """只有 invalid：告警只出现"无效或长期停牌"，不出现"未刷新 N/M 只"。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        _freeze_after_close()
        _install_classified_getter(monkeypatch, {"sz000001": HALF_YEAR_AGO})

        _cache, warnings, not_ready = ss.prefetch_kline_after_close(["sh600519", "sz000001"])

        assert not_ready == ["sz000001"]
        assert len(warnings) == 1, warnings
        assert "无效或长期停牌 1/2 只" in warnings[0], warnings
        assert "未刷新 1/2 只" not in warnings[0], warnings
        assert "120 个交易日" in warnings[0], warnings

    def test_service_surfaces_split_warning(self, monkeypatch):
        """ScreeningService._prefetch_kline 的 last_data_warnings 同样分段披露。"""
        import business.screening_service as ss

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        _freeze_after_close()
        _install_classified_getter(monkeypatch, {"sh600519": None})

        svc = ss.ScreeningService()
        assert set(svc._prefetch_kline(["sh600519", "sz000001"])) == {"sz000001"}

        assert svc.last_data_warnings, svc.last_data_warnings
        assert "无效或长期停牌 1/2 只（末根超 120 个交易日；sh600519）" in svc.last_data_warnings[0]

    def test_format_warning_empty_when_no_clause(self):
        """两类都为空 → 空串（调用方不应写入告警）。"""
        import business.screening_service as ss

        assert ss.format_not_ready_warning(TRADING_DAY, 10, [], [], {}) == ""


# ═══════════════════════════════════════════════════════════════
# 3. backtest 引擎：四个 mock 场景（昨天/今天/半年前/空）+ 兼容字段
# ═══════════════════════════════════════════════════════════════


class _FrozenDatetime(datetime):
    """冻结引擎内部 ``datetime.now()``（stale_cutoff 口径），与真实日期解耦。"""

    @classmethod
    def now(cls, tz=None):  # noqa: D102 - 简化实现
        return datetime(2026, 12, 1, 15, 30)


def _patch_backtest_engine(monkeypatch) -> None:
    """替换回测引擎全部网络依赖（K 线取数由用例单独 patch）。"""
    import backtest

    monkeypatch.setattr(backtest.engine, "datetime", _FrozenDatetime)
    monkeypatch.setattr(
        backtest.engine,
        "get_finance",
        lambda code: ([FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)], None),
    )
    monkeypatch.setattr(backtest.engine, "_detect_st_codes", lambda codes: set())
    monkeypatch.setattr(backtest.engine, "_chip_score", lambda code, trade_day=None: 50.0)
    monkeypatch.setattr(backtest.engine, "_sentiment_score_at", lambda code, day: None)


def _run_engine(codes: list[str]) -> dict:
    import backtest

    return backtest.simulate_strategy(
        backtest.SimContext(strategy_name="balanced", codes=codes, top_n=2, holding_days=5)
    )


class TestBacktestDisclosureSemantics:
    def test_four_scenarios_classified_with_legacy_fields_kept(self, monkeypatch):
        """四类 actual_date（昨天/今天/半年前/空）分类、聚合计数、兼容字段、告警文案。"""
        import backtest

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRIES", "0")  # 单次尝试，用例提速
        _freeze_after_close()

        kline = {
            "sh600519": _series(140, datetime(2026, 12, 1)),
            "sz000001": _series(140, datetime(2026, 12, 1)),
            "sh601318": _series(140, datetime(2026, 12, 1)),
        }
        # 四个 mock 场景：昨天 / 今天 / 半年前 / 空
        not_ready_actual: dict[str, str | None] = {
            "sz000002": PREV_TRADING_DAY,  # stale
            "sz000003": TRADING_DAY,  # stale（盘中半根缓存）
            "sz000004": HALF_YEAR_AGO,  # invalid
            "sz000005": None,  # invalid
        }

        def _get_kline(code, scale=240, datalen=140, **kwargs):
            if code in not_ready_actual:
                raise _not_ready(code, not_ready_actual[code], kwargs.get("require_date") or TRADING_DAY)
            bars = kline.get(code, [])
            return bars[-datalen:] if bars else []

        _patch_backtest_engine(monkeypatch)
        monkeypatch.setattr(backtest.engine, "get_kline", _get_kline)

        result = _run_engine([*kline, *not_ready_actual])

        assert "error" not in result, result.get("error")
        assert result["effective_universe_size"] == len(kline)

        disclosure = result["survivorship_bias_disclosure"]["after_close_require_date"]
        # 既有字段（向后兼容：第六轮及以前的消费方继续可用）
        assert disclosure["enabled"] is True
        assert disclosure["require_date"] == TRADING_DAY
        assert disclosure["not_ready_count"] == 4
        assert disclosure["not_ready_codes"] == ["sz000002", "sz000003", "sz000004", "sz000005"]
        assert disclosure["not_ready_attempts"] == {
            "sz000002": 1,
            "sz000003": 1,
            "sz000004": 1,
            "sz000005": 1,
        }
        # 新增语义字段
        assert disclosure["not_ready_stale_count"] == 2
        assert disclosure["not_ready_stale_codes"] == ["sz000002", "sz000003"]
        assert disclosure["not_ready_invalid_count"] == 2
        assert disclosure["not_ready_invalid_codes"] == ["sz000004", "sz000005"]
        assert disclosure["not_ready_stale_max_trading_days"] == 120
        # 聚合守恒：stale + invalid == 旧 not_ready_count
        assert (
            disclosure["not_ready_stale_count"] + disclosure["not_ready_invalid_count"] == disclosure["not_ready_count"]
        )

        warnings = result["data_warnings"]
        assert len(warnings) == 1, warnings
        warning = warnings[0]
        assert f"要求末根 {TRADING_DAY}" in warning, warning
        assert "未刷新 2/7 只" in warning, warning
        assert "无效或长期停牌 2/7 只" in warning, warning
        assert "已重试 0 次" in warning, warning
        assert "sz000002" in warning and "sz000005" in warning, warning
        assert "被剔除" not in warning, f"不得再笼统写被剔除: {warning}"
