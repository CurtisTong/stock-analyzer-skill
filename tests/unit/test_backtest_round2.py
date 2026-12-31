"""2026-11-30 审查第二轮回归：P1-5 / P1-6 / P1-3 / P1-4。

覆盖 docs/code-review-2026-11-30.md §6.2 与 §13.5 第 3 条的四个策略/回测 P1：

1. P1-5 回测 PE 未知被当亏损股：``_build_hist_quote`` 保持 ``pe=None``，
   ``valuation_score`` 对未知 PE 返回中性 50 分，只有真实亏损（eps<0）才走
   亏损股分支。
2. P1-6 OOS 90 天池 TTL 只在读侧：写侧 ``_update_validation`` 透传池时间戳，
   旧池（>90 天）不升级、新池可升级，旧格式顶层时间戳迁移到池明细。
3. P1-3 walk-forward 绝对 bar 下标：窗口改日期口径，异构历史长度股票池的
   IS/OOS 日期段一致且不重叠。
4. P1-4 多票尾根不一致整批失败：按公共末日对齐 + 池级日期网格，3 票不同
   末根仍能正常出结果，并在 survivorship_bias_disclosure 披露对齐信息。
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
from strategies.oos_validation import universe_fingerprint  # noqa: E402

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


# ═══════════════════════════════════════════════════════════════
# 1. P1-5：PE 未知 ≠ 亏损
# ═══════════════════════════════════════════════════════════════


class TestPeUnknownIsNotLoss:
    def test_build_hist_quote_keeps_none_for_cumulative(self):
        """累计期 compute_pe=None 时 pe 必须保持 None，不得 or 0.0。"""
        from backtest.engine import _build_hist_quote

        bars = _series(1, end=datetime(2026, 10, 26))
        quote = _build_hist_quote(bars, 0, {"eps": 2.0, "period_type": "cumulative"}, "sh600519")
        assert quote["pe"] is None

    def test_valuation_unknown_pe_returns_neutral(self):
        """未知 PE（None）→ 中性 50 分，而不是亏损股分支的个位数。"""
        from strategies.factors.valuation import VALUATION_NEUTRAL_SCORE, valuation_score

        # 累计期：PE 未知，但 EPS 为正（非亏损）
        assert valuation_score({"pe": None, "pb": 2.0}, {"eps": 2.0}, "默认") == VALUATION_NEUTRAL_SCORE
        # 数据异常 pe=0 且 EPS 非负：同样按未知处理
        assert valuation_score({"pe": 0.0, "pb": 2.0}, {"eps": 2.0}, "默认") == VALUATION_NEUTRAL_SCORE
        assert VALUATION_NEUTRAL_SCORE == 50.0

    def test_valuation_real_loss_uses_loss_branch(self):
        """真实亏损（eps<0）仍走亏损分支：亏损收窄 12 + 高营收增速 20 = 32。"""
        from strategies.factors.valuation import VALUATION_NEUTRAL_SCORE, valuation_score

        fin = {"eps": -0.5, "net_profit_yoy": 20.0, "revenue_yoy": 35.0}
        score = valuation_score({"pe": None, "pb": 0.0, "total_cap": 50}, fin, "默认")
        assert score == pytest.approx(32.0)
        assert score != VALUATION_NEUTRAL_SCORE

    def test_engine_cumulative_period_valuation_not_5(self, monkeypatch):
        """sh600519 累计期场景：valuation 分不再 = 5（旧亏损分支），而是中性 50。"""
        import backtest

        fin = [FinanceRecord(eps=2.0, period_type="cumulative", roe=15.0, net_profit_yoy=10.0)]
        _patch_engine(monkeypatch, {"sh600519": _series(140)}, fin)

        result = backtest.simulate_strategy(
            backtest.SimContext(
                strategy_name="balanced",
                codes=["sh600519"],
                top_n=1,
                holding_days=5,
                eval_end_date="2026-11-27",
            )
        )
        assert "error" not in result, result.get("error")
        valuations = [s["parts"]["valuation"] for s in result["selections"]]
        assert valuations, "应有选股明细"
        assert all(v == pytest.approx(50.0) for v in valuations), valuations
        assert all(v != pytest.approx(5.0) for v in valuations)

    def test_engine_real_loss_still_uses_loss_branch(self, monkeypatch):
        """真实亏损股回测仍走亏损分支（32 分），不被中性 50 覆盖。"""
        import backtest

        fin = [FinanceRecord(eps=-0.5, period_type="annual", roe=-5.0, net_profit_yoy=20.0, revenue_yoy=35.0)]
        _patch_engine(monkeypatch, {"sh600519": _series(140)}, fin)

        result = backtest.simulate_strategy(
            backtest.SimContext(
                strategy_name="balanced",
                codes=["sh600519"],
                top_n=1,
                holding_days=5,
                eval_end_date="2026-11-27",
            )
        )
        assert "error" not in result, result.get("error")
        valuations = [s["parts"]["valuation"] for s in result["selections"]]
        assert valuations
        assert all(v == pytest.approx(32.0) for v in valuations), valuations


# ═══════════════════════════════════════════════════════════════
# 2. P1-6：OOS 写侧 90 天池 TTL
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def oos_file(tmp_path, monkeypatch):
    """隔离 OOS JSON，避免污染 data/strategy_oos_validation.json。"""
    from strategies import oos_validation

    path = tmp_path / "strategy_oos_validation.json"
    monkeypatch.setattr(oos_validation, "OOS_FILE", path)
    return path


def _iso_days_ago(days: float) -> str:
    return (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")


def _assert_validation(entry: dict, *, cross_pool: bool) -> None:
    assert entry["validation_status"] == "in_sample"
    assert entry["cross_pool_verified"] is cross_pool
    assert entry["time_oos_verified"] is False


def _pool(win=60.0, n=60, ret=5.0, validated_at=None) -> dict:
    codes = [f"sz{i:06d}" for i in range(1, n + 1)]
    pool = {
        "win_rate_pct": win,
        "n_stocks": n,
        "total_return_pct": ret,
        "universe_fingerprint": universe_fingerprint(codes),
        "effective_universe_codes": codes,
    }
    if validated_at is not None:
        pool["validated_at"] = validated_at
    return pool


def _write_oos(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload), encoding="utf-8")


def _strategy_results(win=60.0, n=60, ret=5.0) -> list[dict]:
    return [
        {
            "strategy": "balanced",
            "effective_universe_size": n,
            "effective_universe_codes": [f"sh{600000 + i}" for i in range(n)],
            "result": {
                "win_rate_pct": win,
                "total_return_pct": ret,
                "sharpe_ratio": 1.0,
                "max_drawdown_pct": 10.0,
            },
        }
    ]


def _run_update(pool_type="default", fp="aaaa1111", n_codes=60):
    from multi_stock_backtest import _update_validation

    _update_validation(
        _strategy_results(),
        n_codes=n_codes,
        pool_type=pool_type,
        universe_fingerprint=fp,
    )


class TestOosWriteSideTtl:
    def test_stale_pool_not_upgraded_on_write(self, oos_file):
        """122 天前的旧池：写侧必须与读侧一致判 in_sample（旧实现写 oos_verified）。"""
        _write_oos(
            oos_file,
            {
                "balanced": {
                    "validation_status": "in_sample",
                    "validated_at": _iso_days_ago(122),
                    "pools": {"large": _pool(validated_at=_iso_days_ago(122))},
                }
            },
        )
        _run_update()
        data = json.loads(oos_file.read_text(encoding="utf-8"))
        entry = data["balanced"]
        _assert_validation(entry, cross_pool=False)
        assert "结果已过期" in entry["validation_note"]
        assert "large" in entry["validation_note"]

        # 读写两侧口径一致：读侧重算同样 in_sample
        from strategies.registry import get_validation

        _assert_validation(get_validation("balanced"), cross_pool=False)

    def test_fresh_pools_upgraded_on_write(self, oos_file):
        """两池都新鲜且达标，写侧跨池通过，仍属时间样本内。"""
        now = _iso_days_ago(0)
        _write_oos(
            oos_file,
            {
                "balanced": {
                    "validation_status": "in_sample",
                    "validated_at": now,
                    "pools": {"large": _pool(validated_at=now)},
                }
            },
        )
        _run_update()
        data = json.loads(oos_file.read_text(encoding="utf-8"))
        entry = data["balanced"]
        _assert_validation(entry, cross_pool=True)
        # 池级时间戳都在，且没有"新鲜度未校验"的旧提示
        assert "新鲜度未校验" not in entry["validation_note"]
        assert set(entry["pools"]) == {"default", "large"}
        assert entry["pools"]["large"]["validated_at"] == now
        default = entry["pools"]["default"]
        assert datetime.fromisoformat(default["validated_at"])
        assert default["effective_universe_codes"] == _strategy_results()[0]["effective_universe_codes"]
        assert default["universe_fingerprint"] == universe_fingerprint(default["effective_universe_codes"])

        from strategies.registry import get_validation

        _assert_validation(get_validation("balanced"), cross_pool=True)

    def test_legacy_top_level_timestamp_migrated_to_pools(self, oos_file):
        """旧格式只有顶层 validated_at：写入前迁移到池明细，过期则判 in_sample。"""
        old = _iso_days_ago(122)
        _write_oos(
            oos_file,
            {
                "balanced": {
                    "validation_status": "in_sample",
                    "validated_at": old,
                    # 旧格式：池明细没有 validated_at
                    "pools": {"large": _pool()},
                }
            },
        )
        _run_update()
        data = json.loads(oos_file.read_text(encoding="utf-8"))
        entry = data["balanced"]
        assert entry["pools"]["large"]["validated_at"] == old, "旧顶层时间戳必须迁移到池明细"
        _assert_validation(entry, cross_pool=False)
        assert "结果已过期" in entry["validation_note"]

    def test_missing_timestamp_keeps_in_sample(self, oos_file):
        """池时间戳完全缺失（无池级、无顶层）→ in_sample 并注明，不得放行。"""
        _write_oos(
            oos_file,
            {
                "balanced": {
                    "validation_status": "in_sample",
                    "pools": {"large": _pool()},
                }
            },
        )
        _run_update()
        data = json.loads(oos_file.read_text(encoding="utf-8"))
        entry = data["balanced"]
        _assert_validation(entry, cross_pool=False)
        assert "validated_at" in entry["validation_note"]


# ═══════════════════════════════════════════════════════════════
# 3. P1-3：walk-forward 日期口径窗口（异构历史长度）
# ═══════════════════════════════════════════════════════════════


def _wf_spy(monkeypatch):
    """spy walk_forward.simulate_strategy，记录每次调用的 ctx 与结果。"""
    import backtest

    seen = []
    orig = backtest.walk_forward.simulate_strategy

    def _spy(ctx):
        result = orig(ctx)
        seen.append((ctx, result))
        return result

    monkeypatch.setattr(backtest.walk_forward, "simulate_strategy", _spy)
    return seen


class TestWalkForwardDateWindows:
    def _run(self, monkeypatch):
        import backtest
        from backtest.walk_forward import run_walk_forward, WalkForwardConfig

        end = datetime(2026, 11, 27)
        # 两只票历史长度差 140 根，末根同日（旧实现同一 index 对应不同日期）
        _patch_engine(
            monkeypatch,
            {"sh600519": _series(280, end=end), "sz000001": _series(140, end=end)},
            [FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)],
        )
        seen = _wf_spy(monkeypatch)
        cfg = WalkForwardConfig(
            strategy_name="balanced",
            codes=["sh600519", "sz000001"],
            top_n=2,
            holding_days=5,
            train_days=120,
            test_days=20,
            step_days=20,
            n_windows=2,
        )
        return run_walk_forward(cfg), seen

    def test_windows_have_consistent_disjoint_dates(self, monkeypatch):
        result, _seen = self._run(monkeypatch)
        assert result.n_valid_windows == 2, result.errors

        windows = [w for w in result.windows if w.get("status") == "ok"]
        assert len(windows) == 2
        for w in windows:
            for key in ("is_start_date", "is_end_date", "oos_start_date", "oos_end_date"):
                assert w.get(key), f"窗口 {w['window']} 缺少 {key}"
            # IS 与 OOS 首尾相接且不重叠
            assert w["is_end_date"] == w["oos_start_date"]
            assert w["is_start_date"] < w["is_end_date"] < w["oos_end_date"]
            # 实际评估日期必须落在声明的日期段内
            if w.get("is_date_range"):
                assert w["is_start_date"] <= w["is_date_range"]["start"]
                assert w["is_date_range"]["end"] < w["is_end_date"]
            if w.get("oos_date_range"):
                assert w["oos_start_date"] <= w["oos_date_range"]["start"]
                assert w["oos_date_range"]["end"] < w["oos_end_date"]

        # 跨窗口 OOS 日期段互不重叠、按时间递进
        assert windows[0]["oos_end_date"] <= windows[1]["oos_start_date"]

    def test_both_history_lengths_share_same_oos_window(self, monkeypatch):
        """长短历史两只票在 OOS 窗口内评估日期一致（不再因下标错位漂移）。"""
        result, seen = self._run(monkeypatch)
        windows = [w for w in result.windows if w.get("status") == "ok"]
        assert len(seen) == 4  # 2 窗口 × (IS + OOS)

        # 第二个窗口 OOS：两只票都应有足够的评估数据
        last_oos_ctx, last_oos_result = seen[-1]
        start, end = last_oos_ctx.eval_start_date, last_oos_ctx.eval_end_date
        assert start and end
        selections = last_oos_result.get("all_selections") or []
        by_code: dict[str, list[str]] = {}
        for sel in selections:
            by_code.setdefault(sel["code"], []).append(sel["date"])
        assert set(by_code) == {"sh600519", "sz000001"}, f"两只票都应参与 OOS：{set(by_code)}"
        for code, dates in by_code.items():
            assert min(dates) >= start, f"{code} 的 OOS 选股日早于窗口起点：{min(dates)} < {start}"
            assert max(dates) < end, f"{code} 的 OOS 选股日晚于窗口终点：{max(dates)} >= {end}"

        # 声明窗口与实际一致
        declared = windows[-1]
        assert declared["oos_start_date"] == start
        assert declared["oos_end_date"] == end

    def test_is_dates_precede_oos_dates(self, monkeypatch):
        result, seen = self._run(monkeypatch)
        windows = [w for w in result.windows if w.get("status") == "ok"]
        for idx, w in enumerate(windows):
            is_ctx, is_result = seen[2 * idx]
            oos_ctx, oos_result = seen[2 * idx + 1]
            is_dates = [s["date"] for s in (is_result.get("all_selections") or [])]
            oos_dates = [s["date"] for s in (oos_result.get("all_selections") or [])]
            assert is_dates and oos_dates
            assert max(is_dates) < min(oos_dates), f"窗口 {idx} IS 覆盖了 OOS"
            assert max(is_dates) < is_ctx.eval_end_date
            assert min(oos_dates) >= oos_ctx.eval_start_date


# ═══════════════════════════════════════════════════════════════
# 4. P1-4：多票尾根不一致不再整批失败
# ═══════════════════════════════════════════════════════════════


class TestTailDateMismatch:
    def _three_codes(self):
        base = _series(140, end=datetime(2026, 11, 27))
        # sh601318 末根晚 1 天（模拟盘中半根 bar），另两只为上一交易日收盘
        return {
            "sh600519": base,
            "sz000001": base,
            "sh601318": _series(140, end=datetime(2026, 11, 28)),
        }

    def test_three_codes_with_different_last_bars_still_produce_result(self, monkeypatch):
        import backtest

        _patch_engine(
            monkeypatch,
            self._three_codes(),
            [FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)],
        )
        result = backtest.simulate_strategy(
            backtest.SimContext(
                strategy_name="balanced",
                codes=["sh600519", "sz000001", "sh601318"],
                top_n=3,
                holding_days=5,
                eval_end_date="2026-11-28",
            )
        )
        assert "error" not in result, result.get("error")
        assert result["total_periods"] > 0
        assert result["effective_universe_size"] == 3

        disclosure = result["survivorship_bias_disclosure"]["date_alignment"]
        assert disclosure["common_end"] == "2026-11-27"
        assert disclosure["trimmed_count"] == 1
        assert "sh601318" in disclosure["trimmed_codes"]
        assert disclosure["dropped_count"] == 0

        # 每期都能凑齐 3 只（min_stocks 不再被错位网格架空）
        dates = [p["start"] for p in result["period_dates"]]
        assert dates == sorted(dates) and len(dates) > 1
        per_date = {}
        for sel in result["all_selections"]:
            per_date.setdefault(sel["date"], set()).add(sel["code"])
        assert all(len(codes) == 3 for codes in per_date.values())

    def test_cli_json_still_succeeds_on_mismatched_tails(self, monkeypatch, capsys):
        """CLI 层：3 票不同末根时 -j 必须 rc=0 且 stdout 纯 JSON（旧实现 rc=1）。"""
        import backtest.cli as cli
        import dev.clock as clock_mod

        # 冻结评估时点在 2026-11-29（非交易日），避免 _three_codes() 固定历史末根随真实时钟超过 30 天过期
        frozen = datetime(2026, 11, 29, 10, 0)
        monkeypatch.setattr(clock_mod, "now", lambda: frozen)
        monkeypatch.setattr(clock_mod, "market_now", lambda: frozen)

        _patch_engine(
            monkeypatch,
            self._three_codes(),
            [FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)],
        )
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "backtest",
                "--codes",
                "sh600519,sz000001,sh601318",
                "--strategy",
                "balanced",
                "-j",
            ],
        )
        cli.main()  # 失败时旧实现 sys.exit(1)
        captured = capsys.readouterr()
        payload = json.loads(captured.out)  # stdout 必须是纯 JSON
        assert payload.get("total_return_pct") is not None
        assert payload.get("error") is None
        assert payload["data_quality"]["status"] == "ok"
