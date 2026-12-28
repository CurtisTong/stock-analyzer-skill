"""2026-11-30 审查第三轮回归：§14.5 第 2/3 条（回测对齐 / walk-forward 数据不足 / JSON 免责）。

覆盖：

1. §14.5-3 ``_align_pool_dates`` 保守策略改正：旧实现取"最早末根"作公共末日，
   某票尾部停牌会把全池窗口缩短。新语义"多数末根 + 剔除离群"：
   - 尾根晚于主末根的票（盘中半根 bar）→ 截断，不剔除；
   - 尾根早于主末根的票（尾部停牌/数据滞后）→ 剔除并在 ``date_alignment``
     披露原因，且**不缩短**其余票的评估窗口；
   - 截断后历史不足最小根数 → 剔除并说明原因。
2. §14.5-3 walk-forward 数据不足窗口：每个跳过窗口都有机器可读 ``reason``、
   ``n_valid_windows`` 正确、OOS 汇总指标只基于有效窗口、日期段不重叠不越界；
   并覆盖"日期轴长度恰好在窗口边界"（len=161 全有效 / len=160 末窗口跳过）。
3. §13.5/§14.5-2 ``backtest/cli.py`` 的 ``-j`` 顶层接入
   ``common.cli_base.attach_disclaimer``（默认 / walk-forward 分支），
   且既有 ``-j`` 纯 JSON 契约不回退。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.types import FinanceRecord, KlineBar  # noqa: E402

D_MAIN = "2026-11-27"  # 池主末根（多数票已收盘的上一交易日）


# ═══════════════════════════════════════════════════════════════
# 公共构造/桩
# ═══════════════════════════════════════════════════════════════


def _series(n: int, *, end: datetime | None = None, start_price: float = 10.0) -> list[KlineBar]:
    """构造 n 根平滑上涨、日期连续的 K 线（末日 = end）。"""
    end = end or datetime(2026, 11, 27)
    out = []
    for i in range(n):
        day = end - timedelta(days=n - 1 - i)
        price = start_price + i * 0.01
        out.append(
            KlineBar(
                day=day.strftime("%Y-%m-%d"),
                close=price,
                open=price,
                high=price,
                low=price,
                volume=1000,
                amount=price * 1000,
            )
        )
    return out


def _patch_engine(monkeypatch, kline_map: dict, fin_records: list) -> None:
    """替换回测引擎全部网络依赖（K 线/财务/ST/筹码/情绪）。"""
    import backtest

    def _get_kline(code, scale=240, datalen=140):
        bars = kline_map.get(code, [])
        return bars[-datalen:] if bars else []

    monkeypatch.setattr(backtest.engine, "get_kline", _get_kline)
    monkeypatch.setattr(backtest.engine, "get_finance", lambda code: (list(fin_records), None))
    monkeypatch.setattr(backtest.engine, "_detect_st_codes", lambda codes: set())
    monkeypatch.setattr(backtest.engine, "_chip_score", lambda code, trade_day=None: 50.0)
    monkeypatch.setattr(backtest.engine, "_sentiment_score_at", lambda code, day: None)


def _fin() -> list[FinanceRecord]:
    return [FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)]


def _run_engine(codes: list[str], *, top_n: int = 5, eval_end_date: str | None = None) -> dict:
    import backtest

    return backtest.simulate_strategy(
        backtest.SimContext(
            strategy_name="balanced",
            codes=codes,
            top_n=top_n,
            holding_days=5,
            eval_end_date=eval_end_date,
        )
    )


# ═══════════════════════════════════════════════════════════════
# 1. §14.5-3 主末根选择 + 对齐语义
# ═══════════════════════════════════════════════════════════════


class TestPoolMainEnd:
    def test_strict_majority_wins(self):
        """4 票同末根 + 1 票早 3 天：主末根取众数（不取最早末根）。"""
        from backtest.engine import _pool_main_end

        last_days = {
            "a": D_MAIN,
            "b": D_MAIN,
            "c": D_MAIN,
            "d": D_MAIN,
            "e": "2026-11-24",
        }
        assert _pool_main_end(last_days) == (D_MAIN, "majority")

    def test_tie_uses_lower_median_not_latest(self):
        """平局（1:1）取较低中位数：偏向"截断半根"而不是"剔除已收盘票"。"""
        from backtest.engine import _pool_main_end

        assert _pool_main_end({"a": D_MAIN, "b": "2026-11-28"}) == (D_MAIN, "median")


class TestAmountCompatibility:
    """§14.5-1 data 层 amount 语义变更的兼容：缺失不伪造 0。"""

    def test_amount_missing_flag_yields_none(self):
        from backtest.engine import _build_hist_quote

        bar = KlineBar(close=10.0, volume=1000, amount=0.0, amount_missing=True)
        quote = _build_hist_quote([bar], 0, {}, "sh600519")
        assert quote["amount"] is None

    def test_absent_amount_attribute_does_not_raise(self):
        from types import SimpleNamespace

        from backtest.engine import _build_hist_quote

        # 未来 data 层可能改成 Optional/移除该属性——引擎必须用 getattr 兼容
        bar = SimpleNamespace(close=10.0, volume=1000)
        quote = _build_hist_quote([bar], 0, {}, "sh600519")
        assert quote["amount"] is None

    def test_real_zero_amount_still_passes_through(self):
        from backtest.engine import _build_hist_quote

        bar = KlineBar(close=10.0, volume=0, amount=0.0, amount_missing=False)
        quote = _build_hist_quote([bar], 0, {}, "sh600519")
        assert quote["amount"] == 0.0


class TestAlignPoolDates:
    def test_early_tail_outlier_dropped_with_reason(self):
        """1 票尾部停牌（末根早 3 天）→ 剔除并披露，其余 4 票保留完整末根。"""
        from backtest.engine import _align_pool_dates

        kline = {
            "a": _series(140, end=datetime(2026, 11, 27)),
            "b": _series(140, end=datetime(2026, 11, 27)),
            "c": _series(140, end=datetime(2026, 11, 27)),
            "d": _series(140, end=datetime(2026, 11, 27)),
            "e": _series(140, end=datetime(2026, 11, 24)),
        }
        aligned, disclosure = _align_pool_dates(kline, min_history=60)

        assert set(aligned) == {"a", "b", "c", "d"}
        assert all(bars[-1].day == D_MAIN for bars in aligned.values())
        assert disclosure["common_end"] == D_MAIN
        assert disclosure["main_end_basis"] == "majority"
        assert disclosure["dropped_count"] == 1
        assert disclosure["dropped_codes"] == ["e"]
        assert disclosure["dropped_details"]["e"]["reason"] == "tail_last_day_earlier"
        assert disclosure["dropped_details"]["e"]["last_day"] == "2026-11-24"
        assert disclosure["trimmed_count"] == 0
        assert disclosure["last_day_distribution"] == {
            "e": "2026-11-24",
            "a": D_MAIN,
            "b": D_MAIN,
            "c": D_MAIN,
            "d": D_MAIN,
        }

    def test_late_half_bar_truncated_not_dropped(self):
        """1 票末根晚 1 天（盘中半根）→ 截断尾根，不剔除。"""
        from backtest.engine import _align_pool_dates

        kline = {
            "a": _series(140, end=datetime(2026, 11, 27)),
            "b": _series(140, end=datetime(2026, 11, 27)),
            "c": _series(140, end=datetime(2026, 11, 27)),
            "d": _series(140, end=datetime(2026, 11, 27)),
            "e": _series(140, end=datetime(2026, 11, 28)),
        }
        aligned, disclosure = _align_pool_dates(kline, min_history=60)

        assert set(aligned) == {"a", "b", "c", "d", "e"}
        assert all(bars[-1].day == D_MAIN for bars in aligned.values())
        assert disclosure["trimmed_count"] == 1
        assert disclosure["trimmed_codes"]["e"] == {
            "before_last": "2026-11-28",
            "after_last": D_MAIN,
            "reason": "late_tail_truncated",
        }
        assert disclosure["dropped_count"] == 0

    def test_truncation_below_min_history_dropped_with_reason(self):
        """截断后历史不足 min_history → 剔除并给出 insufficient_history 原因。"""
        from backtest.engine import _align_pool_dates

        kline = {
            "a": _series(140, end=datetime(2026, 11, 27)),
            "b": _series(140, end=datetime(2026, 11, 27)),
            # 62 根但末根晚 5 天：截到主末根后只剩 57 根 < 60
            "late": _series(62, end=datetime(2026, 12, 2)),
        }
        aligned, disclosure = _align_pool_dates(kline, min_history=60)

        assert set(aligned) == {"a", "b"}
        assert disclosure["main_end_basis"] == "majority"
        assert disclosure["dropped_details"]["late"]["reason"] == "insufficient_history_after_alignment"
        assert "57" in disclosure["dropped_details"]["late"]["note"]


# ═══════════════════════════════════════════════════════════════
# 2. §14.5-3 引擎端到端：停牌离群票不再缩短全池窗口
# ═══════════════════════════════════════════════════════════════


class TestEngineWindowNotShortened:
    def test_stale_outlier_does_not_shorten_pool_window(self, monkeypatch):
        """5 票中 1 票尾部停牌 → 其余 4 票窗口与"只有 4 票"基线完全一致。"""
        fresh = {
            "sh600519": _series(140, end=datetime(2026, 11, 27)),
            "sz000001": _series(140, end=datetime(2026, 11, 27)),
            "sh601318": _series(140, end=datetime(2026, 11, 27)),
            "sh600989": _series(140, end=datetime(2026, 11, 27)),
        }
        suspended = {"sz000002": _series(140, end=datetime(2026, 11, 24))}

        _patch_engine(monkeypatch, {**fresh, **suspended}, _fin())
        # 固定评估截止日，避免真实时钟推进后 30 天陈旧过滤先于尾根对齐剔除停牌票
        result = _run_engine([*fresh, *suspended], top_n=5, eval_end_date=D_MAIN)
        assert "error" not in result, result.get("error")
        assert result["effective_universe_size"] == 4

        disclosure = result["survivorship_bias_disclosure"]["date_alignment"]
        assert disclosure["common_end"] == D_MAIN
        assert disclosure["dropped_codes"] == ["sz000002"]
        assert disclosure["dropped_details"]["sz000002"]["reason"] == "tail_last_day_earlier"
        assert disclosure["trimmed_count"] == 0

        # 与"池里本来就只有 4 只正常票"的结果逐期一致——窗口没有被停牌票缩短
        _patch_engine(monkeypatch, fresh, _fin())
        baseline = _run_engine(list(fresh), top_n=5, eval_end_date=D_MAIN)
        assert "error" not in baseline, baseline.get("error")
        assert result["period_dates"] == baseline["period_dates"]
        assert result["total_periods"] == baseline["total_periods"]
        assert result["returns"] == baseline["returns"]

    def test_late_half_bar_truncated_and_pool_fully_evaluated(self, monkeypatch):
        """1 票末根晚 1 天（盘中半根）→ 截断后 5 票仍全部参与评估。"""
        kline = {
            "sh600519": _series(140, end=datetime(2026, 11, 27)),
            "sz000001": _series(140, end=datetime(2026, 11, 27)),
            "sh601318": _series(140, end=datetime(2026, 11, 27)),
            "sh600989": _series(140, end=datetime(2026, 11, 27)),
            "sz000002": _series(140, end=datetime(2026, 11, 28)),
        }
        _patch_engine(monkeypatch, kline, _fin())
        result = _run_engine(list(kline), top_n=5, eval_end_date="2026-11-28")
        assert "error" not in result, result.get("error")
        assert result["effective_universe_size"] == 5

        disclosure = result["survivorship_bias_disclosure"]["date_alignment"]
        assert disclosure["dropped_count"] == 0
        assert disclosure["trimmed_codes"]["sz000002"]["reason"] == "late_tail_truncated"

        per_date: dict[str, set] = {}
        for sel in result["all_selections"]:
            per_date.setdefault(sel["date"], set()).add(sel["code"])
        assert per_date and all(len(codes) == 5 for codes in per_date.values())
        # 被截断的半根日期不得进入评估日期
        assert "2026-11-28" not in per_date


# ═══════════════════════════════════════════════════════════════
# 3. §14.5-3 walk-forward 数据不足窗口
# ═══════════════════════════════════════════════════════════════


def _wf_spy(monkeypatch):
    import backtest

    seen = []
    orig = backtest.walk_forward.simulate_strategy

    def _spy(ctx):
        result = orig(ctx)
        seen.append((ctx, result))
        return result

    monkeypatch.setattr(backtest.walk_forward, "simulate_strategy", _spy)
    return seen


def _run_wf(monkeypatch, *, bars_len: int, n_windows: int = 5):
    import backtest
    from backtest.walk_forward import WalkForwardConfig, run_walk_forward

    end = datetime(2026, 11, 27)
    _patch_engine(
        monkeypatch,
        {"sh600519": _series(bars_len, end=end), "sz000001": _series(bars_len, end=end)},
        _fin(),
    )
    cfg = WalkForwardConfig(
        strategy_name="balanced",
        codes=["sh600519", "sz000001"],
        top_n=2,
        holding_days=5,
        train_days=120,
        test_days=20,
        step_days=20,
        n_windows=n_windows,
    )
    return run_walk_forward(cfg)


class TestWalkForwardInsufficientData:
    def test_pool_date_axis_truncated_to_pool_main_end(self, monkeypatch):
        """日期轴末日与引擎主末根一致：盘中半根（末根晚 1 天）不得进入窗口边界。"""
        import backtest

        _patch_engine(
            monkeypatch,
            {
                "a": _series(140, end=datetime(2026, 11, 27)),
                "b": _series(140, end=datetime(2026, 11, 27)),
                "c": _series(140, end=datetime(2026, 11, 27)),
                "d": _series(141, end=datetime(2026, 11, 28)),
            },
            _fin(),
        )
        axis = backtest.walk_forward._pool_date_axis(["a", "b", "c", "d"], datalen=230)
        assert axis, "日期轴不应为空"
        assert axis[-1] == D_MAIN
        assert "2026-11-28" not in axis
        assert len(axis) == 140

    def test_skipped_windows_have_reason_and_metrics_use_valid_only(self, monkeypatch):
        """历史仅 200 根、需 5 窗口（末端到 220）→ 后 2 窗口跳过并说明原因。"""
        result = _run_wf(monkeypatch, bars_len=200, n_windows=5)
        assert result.n_valid_windows == 3, result.errors

        statuses = [w["status"] for w in result.windows]
        assert statuses == ["ok", "ok", "ok", "insufficient_data", "insufficient_data"]
        skipped = [w for w in result.windows if w["status"] == "insufficient_data"]
        assert len(skipped) == 2
        for w in skipped:
            assert w.get("reason"), f"跳过窗口 {w['window']} 缺少 reason: {w}"
            assert "可用历史不足" in w["reason"]
        assert len(result.errors) == 2
        assert all("window" in e and "跳过" in e for e in result.errors)

        # 有效窗口：日期段齐全、OOS 区间互不重叠、不越过日期轴末端
        ok_windows = [w for w in result.windows if w["status"] == "ok"]
        assert len(ok_windows) == result.n_valid_windows
        axis_last = "2026-11-27"
        for w in ok_windows:
            for key in ("is_start_date", "is_end_date", "oos_start_date", "oos_end_date"):
                assert w.get(key), f"窗口 {w['window']} 缺少 {key}"
            assert w["is_end_date"] == w["oos_start_date"]
            assert w["is_start_date"] < w["is_end_date"] < w["oos_end_date"] <= axis_last
            assert w["oos_date_range"] is not None
            assert w["oos_start_date"] <= w["oos_date_range"]["start"]
            assert w["oos_date_range"]["end"] < w["oos_end_date"]
        for prev, nxt in zip(ok_windows, ok_windows[1:]):
            assert prev["oos_end_date"] <= nxt["oos_start_date"]

        # 汇总 OOS 指标只基于有效窗口
        valid_returns = [r for w in ok_windows for r in w["oos_returns"]]
        assert result.oos_returns == valid_returns
        assert valid_returns, "有效窗口应产出 OOS 收益"
        expected_total = 1.0
        for r in valid_returns:
            expected_total *= 1 + r / 100
        assert result.oos_total_return == pytest.approx((expected_total - 1) * 100)
        assert result.oos_win_rate == pytest.approx(sum(1 for r in valid_returns if r > 0) / len(valid_returns) * 100)
        assert result.oos_avg_return == pytest.approx(sum(valid_returns) / len(valid_returns))

    def test_axis_length_exactly_at_window_boundary(self, monkeypatch):
        """日期轴长度恰在窗口末端边界：len=161 全有效；len=160 末窗口跳过。"""
        at_boundary = _run_wf(monkeypatch, bars_len=161, n_windows=2)
        # w0 test_end=140 < 161、w1 test_end=160 < 161 → 两窗口都有效
        assert at_boundary.n_valid_windows == 2, at_boundary.errors
        ok = [w for w in at_boundary.windows if w["status"] == "ok"]
        assert ok[-1]["oos_end_date"] == "2026-11-27"  # axis[160] 恰为日期轴末日
        # OOS 末端日期为独占上界：实际评估日期必须严格早于它
        assert ok[-1]["oos_date_range"]["end"] < ok[-1]["oos_end_date"]

        over_boundary = _run_wf(monkeypatch, bars_len=160, n_windows=2)
        # axis[160] 不存在（len=160）→ w1 必须跳过，而不是越界 IndexError
        assert over_boundary.n_valid_windows == 1
        statuses = [w["status"] for w in over_boundary.windows]
        assert statuses == ["ok", "insufficient_data"]
        assert "可用历史不足" in over_boundary.windows[1]["reason"]


# ═══════════════════════════════════════════════════════════════
# 4. §13.5/§14.5-2 backtest CLI JSON 免责 + 纯 JSON 契约
# ═══════════════════════════════════════════════════════════════


class TestBacktestJsonDisclaimer:
    def _run_cli(self, monkeypatch, capsys, argv: list[str]) -> dict:
        from common.cli_base import DISCLAIMER_TEXT

        import backtest.cli as cli

        monkeypatch.setattr(sys, "argv", ["backtest", *argv])
        cli.main()  # 失败时旧实现 sys.exit(1)
        payload = json.loads(capsys.readouterr().out)  # stdout 必须是纯 JSON
        assert payload.get("disclaimer") == DISCLAIMER_TEXT
        return payload

    def test_default_json_has_disclaimer(self, monkeypatch, capsys):
        from common.cli_base import DISCLAIMER_TEXT

        _patch_engine(monkeypatch, {"sh600519": _series(140)}, _fin())
        import backtest.engine as engine

        class _FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 11, 28, 15, 0)

        monkeypatch.setattr(engine, "datetime", _FrozenDateTime)
        payload = self._run_cli(
            monkeypatch,
            capsys,
            ["--codes", "sh600519", "--strategy", "balanced", "-j", "--days", "20", "--rounds", "2"],
        )
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["data_quality"]["status"] == "ok"
        assert payload["total_return_pct"] is not None
        assert payload.get("error") is None

    def test_walk_forward_json_has_disclaimer(self, monkeypatch, capsys):
        from common.cli_base import DISCLAIMER_TEXT

        _patch_engine(
            monkeypatch,
            {"sh600519": _series(200), "sz000001": _series(200)},
            _fin(),
        )
        payload = self._run_cli(
            monkeypatch,
            capsys,
            ["--codes", "sh600519,sz000001", "--strategy", "balanced", "--walk-forward", "-j", "--n-windows", "2"],
        )
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["n_valid_windows"] == 2
        assert payload["oos_total_return_pct"] is not None
        assert payload["data_quality"]["status"] == "ok"
