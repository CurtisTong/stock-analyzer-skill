"""RSI 研究/验证稳健性增强回归（社区实践：聚类 bootstrap、块 bootstrap、可配置成本/预热）。

锁定：
1. 事件研究主假设增加按交易日聚类的 bootstrap 诊断（确定性、不改验收判定）；
2. walk-forward 判定必须同时跑赢两个静态基线（收益与回撤分别取两基线较优者）；
3. step < test 时显式标记验证段重叠，避免高估显著性；
4. 回测成本与预热根数可配置且默认值保持 0.2% / 70 根（不改变 canonical 记录）。
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

import json

import rsi_event_study as es
import rsi_score_backtest as sb
import rsi_walk_forward as wf

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "synthetic_bars.json.gz"
EXPANDED = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "baostock_expanded.json.gz"
POOLS_CONFIG = Path(__file__).resolve().parents[2] / "scripts" / "config" / "rsi_pools.json"


class TestClusteredBootstrap:
    @staticmethod
    def _events():
        # 10 个信号日，每天 3 只股票；收益方向可控
        evs = []
        for d in range(10):
            day = (date(2024, 1, 1) + timedelta(days=d)).isoformat()
            for i in range(3):
                evs.append({"day": day, "rets_t1": {10: 1.0 if (d + i) % 2 == 0 else -1.0}})
        return evs

    def test_returns_deterministic_diagnostics(self):
        evs = self._events()
        baseline = [1.0, -1.0, 1.0, -1.0, -1.0] * 20
        first = es.clustered_bootstrap(evs, "div_bot", 10, "rets_t1", baseline, n_boot=200)
        second = es.clustered_bootstrap(evs, "div_bot", 10, "rets_t1", baseline, n_boot=200)
        assert first == second
        assert first["n_clusters"] == 10
        assert 0.0 <= first["win_ci_low"] <= first["win_ci_high"] <= 1.0
        assert first["cluster_se"] is not None

    def test_empty_input_returns_none(self):
        assert es.clustered_bootstrap([], "div_bot", 10, "rets_t1", [1.0]) is None
        assert es.clustered_bootstrap(self._events(), "div_bot", 10, "rets_t1", []) is None

    def test_primary_hypotheses_carry_cluster_fields(self):
        bars = es.load_bars_offline(FIXTURE)
        env, _ = es.replay_environment(bars[es.INDEX_CODE]["rows"])
        study = es.build_study(bars, env)
        es._CTX["base"] = study["base"]
        result = es.analyze(study, (1, 3, 5, 10, 20), "2025-08-01")
        assert result["primary"]
        for row in result["primary"]:
            assert "q_cluster" in row
            if row["t1"]:
                assert "n_clusters" in row["t1"]
                assert row["t1"]["win_ci_low"] <= row["t1"]["win_ci_high"]


class TestWalkForwardEnhancements:
    def test_verdict_requires_beating_both_baselines(self):
        summary = {
            "n_windows": 5,
            "walk_forward": {"rounds": 50, "total_return": 11.0, "max_drawdown": -4.0},
            # 关臂收益高但回撤差；开臂回撤好但收益低
            "always_off": {"total_return": 10.0, "max_drawdown": -5.0},
            "always_on": {"total_return": 5.0, "max_drawdown": -2.0},
        }
        # 旧逻辑只对比收益最高的关臂会误判 pass；新逻辑要求回撤也不劣于回撤较好的开臂
        assert wf._verdict(summary) == ("fail", "wf_not_better_than_best_static")

    def test_block_bootstrap_diff(self):
        days = [(date(2024, 1, 1) + timedelta(days=i * 10)).isoformat() for i in range(30)]
        base = [{"day": d, "ret": 0.001} for d in days]
        better = [{"day": d, "ret": 0.010} for d in days]
        diag = wf._block_bootstrap_diff(better, base, n_boot=200)
        assert diag is not None
        assert diag["n_pairs"] == 30
        assert diag["mean_diff_pp"] == pytest.approx(0.9, abs=1e-6)
        assert diag["significant"] is True
        again = wf._block_bootstrap_diff(better, base, n_boot=200)
        assert diag == again
        # 数据不足返回 None
        assert wf._block_bootstrap_diff(better[:5], base[:5]) is None

    def test_overlapping_validation_windows_are_flagged(self, monkeypatch):
        days = [(date(2024, 1, 1) + timedelta(days=i * 10)).isoformat() for i in range(12)]
        off = [{"day": d, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.01} for d in days]
        on = [{"day": d, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.02} for d in days]
        monkeypatch.setattr(
            wf, "_round_returns", lambda bars, env, hold, top, enabled=False: off if not enabled else on
        )
        result = wf.evaluate_pool({}, {}, train_rounds=4, test_rounds=4, step_rounds=2)
        assert result["summary"]["windows_overlap"] is True
        assert result["summary"]["wf_vs_best_static"]["baseline"] in {"always_off", "always_on"}
        ok = wf.evaluate_pool({}, {}, train_rounds=4, test_rounds=4, step_rounds=4)
        assert ok["summary"]["windows_overlap"] is False


class TestDataSnoopingCorrections:
    @staticmethod
    def _rounds(n=40, rets=None):
        start = date(2024, 1, 1)
        return [
            {
                "day": (start + timedelta(days=i * 10)).isoformat(),
                "ret": rets[i] if rets else 0.0,
            }
            for i in range(n)
        ]

    def test_spa_reality_check_flags_clear_winner(self):
        bench = self._rounds(rets=[(0.001 if i % 2 == 0 else -0.001) for i in range(40)])
        good = self._rounds(rets=[(0.010 if i % 2 == 0 else 0.006) for i in range(40)])
        weak = self._rounds(rets=[(0.002 if i % 2 == 0 else -0.001) for i in range(40)])
        diag = wf.spa_test({"good": good, "weak": weak}, bench, n_boot=300)
        assert diag is not None
        assert diag["n_rounds"] == 40
        assert diag["candidates"] == ["good", "weak"]
        assert diag["best_candidate"] == "good"
        assert diag["rc_p"] < 0.05
        assert diag["spa_p"] < 0.05
        # 确定性
        assert diag == wf.spa_test({"good": good, "weak": weak}, bench, n_boot=300)

    def test_spa_identical_candidate_not_significant(self):
        bench = self._rounds(rets=[(0.003 if i % 2 == 0 else -0.002) for i in range(40)])
        same = self._rounds(rets=[r["ret"] for r in bench])
        diag = wf.spa_test({"same": same}, bench, n_boot=200)
        assert diag is not None
        assert diag["rc_p"] > 0.5
        assert diag["spa_p"] > 0.5

    def test_spa_too_short_returns_none(self):
        few = self._rounds(5)
        assert wf.spa_test({"a": few}, few) is None

    def test_deflated_sharpe_penalizes_more_trials(self):
        rets = [0.020 if i % 2 == 0 else -0.010 for i in range(40)]
        one = wf.deflated_sharpe_ratio(rets, n_trials=1, periods_per_year=25.2)
        many = wf.deflated_sharpe_ratio(rets, n_trials=100000, periods_per_year=25.2)
        assert one is not None and many is not None
        assert one["psr_prob"] > 0.95
        assert many["dsr_prob"] < one["dsr_prob"]
        assert many["dsr_prob"] < 0.5
        assert one["n_obs"] == 40 and one["n_trials"] == 1
        assert one["sharpe_annualized"] > one["sharpe_per_round"]
        assert wf.deflated_sharpe_ratio([0.0] * 20, n_trials=1) is None
        assert wf.deflated_sharpe_ratio(rets, n_trials=0) is None

    def test_evaluate_pool_includes_data_snooping_diagnostics(self, monkeypatch):
        days = [(date(2024, 1, 1) + timedelta(days=i * 10)).isoformat() for i in range(40)]
        off = [
            {"day": d, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.0008 + (i % 3) * 0.0002}
            for i, d in enumerate(days)
        ]
        on = [
            {"day": d, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.0035 + (i % 4) * 0.0005}
            for i, d in enumerate(days)
        ]
        monkeypatch.setattr(
            wf, "_round_returns", lambda bars, env, hold, top, enabled=False: off if not enabled else on
        )
        result = wf.evaluate_pool({}, {}, train_rounds=10, test_rounds=8, step_rounds=8, n_trials=5)
        snoop = result["summary"]["data_snooping"]
        assert snoop["n_trials"] == 5
        assert snoop["spa"] is not None
        assert snoop["deflated_sharpe"]["walk_forward"] is not None

    def test_cli_rejects_invalid_n_trials(self, tmp_path, capsys):
        rc = wf.main(
            ["--fixture", "--n-trials", "0", "--out-md", str(tmp_path / "w.md"), "--out-json", str(tmp_path / "w.json")]
        )
        assert rc == 2
        assert "n_trials" in capsys.readouterr().err


class TestPboCscv:
    @staticmethod
    def _candidate(fn, n=40):
        start = date(2024, 1, 1)
        return [{"day": (start + timedelta(days=i * 10)).isoformat(), "ret": fn(i)} for i in range(n)]

    def test_stable_winner_has_zero_pbo(self):
        strong = self._candidate(lambda i: 0.02 if i % 2 == 0 else 0.015)
        mid = self._candidate(lambda i: 0.005 if i % 2 == 0 else 0.002)
        weak = self._candidate(lambda i: -0.002 if i % 2 == 0 else -0.004)
        diag = wf.pbo_cscv({"strong": strong, "mid": mid, "weak": weak})
        assert diag is not None
        assert diag["n_strategies"] == 3
        assert diag["n_splits"] == 10
        assert diag["n_combos"] == 252
        assert diag["pbo"] == 0.0
        assert diag["mean_logit"] > 0

    def test_pbo_range_and_insufficient_input(self):
        # 前半段强的策略后半段反转：样本内选出的最优在样本外往往落到中位数以下
        early = self._candidate(lambda i: 0.03 if (i // 5) % 8 < 4 else -0.03)
        late = self._candidate(lambda i: -0.03 if (i // 5) % 8 < 4 else 0.03)
        diag = wf.pbo_cscv({"early": early, "late": late}, n_splits=8)
        assert diag is not None
        assert 0.0 <= diag["pbo"] <= 1.0
        assert diag["n_strategies"] == 2
        # 样本不足 / 单策略返回 None
        assert wf.pbo_cscv({"only": self._candidate(lambda i: 0.01, n=5)}) is None
        assert wf.pbo_cscv({}) is None

    def test_evaluate_pool_includes_pbo(self, monkeypatch):
        days = [(date(2024, 1, 1) + timedelta(days=i * 10)).isoformat() for i in range(40)]
        off = [
            {"day": d, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.0008 + (i % 3) * 0.0002}
            for i, d in enumerate(days)
        ]
        on = [
            {"day": d, "picks": [{"code": "sh600000", "score": 1.0}], "ret": 0.0035 + (i % 4) * 0.0005}
            for i, d in enumerate(days)
        ]
        monkeypatch.setattr(
            wf, "_round_returns", lambda bars, env, hold, top, enabled=False: off if not enabled else on
        )
        result = wf.evaluate_pool({}, {}, train_rounds=10, test_rounds=8, step_rounds=8)
        pbo = result["summary"]["pbo"]
        assert pbo is not None
        assert pbo["n_strategies"] == 3
        assert 0.0 <= pbo["pbo"] <= 1.0


class TestClusterGateInAcceptance:
    @staticmethod
    def _result():
        bars = es.load_bars_offline(FIXTURE)
        env, _ = es.replay_environment(bars[es.INDEX_CODE]["rows"])
        study = es.build_study(bars, env)
        es._CTX["base"] = study["base"]
        return es.analyze(study, (1, 3, 5, 10, 20), "2025-08-01")

    def _force_div_row(self, result, q, q_cluster):
        row = next(r for r in result["primary"] if r["key"] == "div_bot" and r["nd"] == 10)
        row["q"] = q
        row["q_cluster"] = q_cluster
        cell = next(r for r in result["primary"] if r["key"] == "div_bot" and r["nd"] == 10)["t1"]
        cell.update({"n": 100, "excess": 20.0, "p_cluster": 0.001})
        cell["t1_H1"] = {"excess": 5.0}
        cell["t1_H2"] = {"excess": 5.0}
        # analyze 里 primary.t1 与 signals 共享引用；同时保证 signals cell 同引用
        sig_cell = result["signals"]["div_bot"]["by_hold"]["10"]
        sig_cell["t1"] = cell
        sig_cell["t1_H1"] = {"excess": 5.0}
        sig_cell["t1_H2"] = {"excess": 5.0}

    def test_primary_requires_cluster_q_below_0_1(self):
        result = self._result()
        self._force_div_row(result, q=0.01, q_cluster=0.5)
        rows = {r["key"]: r for r in es.judge_acceptance(result)}
        assert rows["div_bot"]["status"] == "fail"
        assert rows["div_bot"]["reason"] == "below_threshold"
        assert rows["div_bot"]["q_cluster"] == 0.5

        result2 = self._result()
        self._force_div_row(result2, q=0.01, q_cluster=0.05)
        rows2 = {r["key"]: r for r in es.judge_acceptance(result2)}
        assert rows2["div_bot"]["status"] == "pass"

    def test_missing_cluster_q_is_insufficient(self):
        result = self._result()
        self._force_div_row(result, q=0.01, q_cluster=None)
        rows = {r["key"]: r for r in es.judge_acceptance(result)}
        assert rows["div_bot"]["status"] == "insufficient"
        assert rows["div_bot"]["reason"] == "missing_q_cluster"


class TestExpandedPool:
    def test_expanded_snapshot_has_delisted_stocks_and_long_window(self):
        assert EXPANDED.is_file()
        payload = wf.load_snapshot(EXPANDED)
        meta = wf._pool_meta(EXPANDED)
        config = json.loads(POOLS_CONFIG.read_text(encoding="utf-8"))
        pool = config["pools"]["expanded"]
        assert meta["n_stocks"] == 32
        assert meta["delisted_count"] == 8
        assert set(meta["delisted_codes"]) == set(pool["delisted"])
        assert set(pool["stocks"]) <= set(payload)
        # 更长窗口（2016→2026，远长于 canonical 双池 2023→2026 的 799 根）
        assert meta["date_range"][0] <= "2016-01-05"
        assert meta["date_range"][1] >= "2026-12-01"
        assert meta["n_bars"] > 70000
        for code in pool["delisted"]:
            assert payload[code].get("delisted") is True
            rows = payload[code]["rows"]
            assert len(rows) >= 800
            # 退市股最后一根早于当前池末根（数据确实截止于退市前）
            assert rows[-1]["day"] < "2026-01-01"
        # 快照元数据要求 qfq + baostock，可直接作为证据
        for code, entry in payload.items():
            assert entry.get("adjust") == "qfq"
            assert entry.get("source") == "baostock"


class TestEventStudyTradabilityFilter:
    @staticmethod
    def _bars(mode: str, bad_index: int = 15, n: int = 50):
        start = date(2024, 1, 1)
        rows = []
        for i in range(n):
            close = 100.0 - i * 0.5
            row = {
                "day": (start + timedelta(days=i)).isoformat(),
                "open": close,
                "high": close + 0.2,
                "low": close - 0.2,
                "close": close,
                "volume": 1000.0,
            }
            if i == bad_index:
                if mode == "suspended":
                    row["volume"] = 0.0
                elif mode == "one_word_limit":
                    row["high"] = row["low"] = row["open"] = row["close"]
            rows.append(row)
        return {"sh600000": {"name": "测试", "ind": "测试", "rows": rows}}

    @pytest.mark.parametrize(
        ("mode", "reason"),
        [("suspended", "suspended"), ("one_word_limit", "one_word_limit")],
    )
    def test_untradable_t1_excluded_but_close_upper_bound_kept(self, mode, reason):
        study = es.build_study(self._bars(mode), {}, warmup=5, hold=(1,), split_day="2025-01-01")
        evs_at_signal = [ev for evs in study["events"].values() for ev in evs if ev["t"] == 14]
        assert evs_at_signal, "持续下跌应在首个可计算 RSI 日触发超卖事件"
        for ev in evs_at_signal:
            assert ev["tradable_t1"] is False
            assert ev["untradable_reason"] == reason
            assert ev["rets_t1"] == {}
            assert 1 in ev["rets_close"], "t 收盘口径仍保留作为上界对照"
        # 基准：有效交易日为 t=14..48（35 个），t+1 可成交过滤掉 1 个；close 口径完整保留
        assert len(study["base"]["t1"][1]) == 34
        assert len(study["base"]["close"][1]) == 35
        trad = study["tradability"]
        assert trad["baseline_days_skipped"] >= 1
        assert trad["reasons"][reason] == 1
        assert trad["event_edges_untradable"] >= 1
        assert trad["event_edges_untradable"] == trad["event_edges_total"] - trad["event_edges_tradable"]

    def test_tradable_day_keeps_t1_returns(self):
        study = es.build_study(self._bars("normal"), {}, warmup=5, hold=(1,), split_day="2025-01-01")
        evs = [ev for evs in study["events"].values() for ev in evs if ev["t"] == 14]
        assert evs
        assert all(ev["tradable_t1"] is True for ev in evs)
        assert all(1 in ev["rets_t1"] for ev in evs)
        assert study["tradability"]["event_edges_untradable"] == 0


class TestConfigurableCostAndWarmup:
    @staticmethod
    def _bars(n=140):
        start = date(2024, 1, 1)

        def _row(i):
            day = (start + timedelta(days=i)).isoformat()
            if i <= 70:
                return {"day": day, "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1000}
            return {"day": day, "open": 15.0, "high": 15.5, "low": 14.5, "close": 15.0, "volume": 1000}

        base = [_row(i) for i in range(n)]
        return {"sh000001": {"rows": [dict(r) for r in base]}, "sh600000": {"rows": [dict(r) for r in base]}}

    def test_cost_parameter_changes_round_return(self, monkeypatch):
        bars = self._bars()
        monkeypatch.setattr(sb, "_features", lambda *a, **k: {})
        monkeypatch.setattr(sb, "composite_score", lambda *a, **k: {"score": 1.0})
        zero_cost = sb._round_returns(bars, {}, 10, 1, enabled=False, cost=0.0)
        default_cost = sb._round_returns(bars, {}, 10, 1, enabled=False)
        assert zero_cost and default_cost
        assert zero_cost[0]["ret"] == pytest.approx(0.0, abs=1e-9)
        assert default_cost[0]["ret"] == pytest.approx(-sb.DEFAULT_COST, abs=1e-9)

    def test_warmup_parameter_delays_first_round(self, monkeypatch):
        bars = self._bars()
        monkeypatch.setattr(sb, "_features", lambda *a, **k: {})
        monkeypatch.setattr(sb, "composite_score", lambda *a, **k: {"score": 1.0})
        early = sb._round_returns(bars, {}, 10, 1, enabled=False, warmup=70)
        late = sb._round_returns(bars, {}, 10, 1, enabled=False, warmup=90)
        assert early and late
        assert late[0]["day"] > early[0]["day"]

    def test_cli_rejects_negative_cost(self, tmp_path, capsys):
        out_md = tmp_path / "x.md"
        rc = sb.main(["--bars-json", str(FIXTURE), "--cost", "-0.1", "--out-md", str(out_md)])
        assert rc == 2
        assert "cost" in capsys.readouterr().err

    def test_cli_rejects_bad_cost_grid(self, tmp_path, capsys):
        rc = sb.main(["--bars-json", str(FIXTURE), "--cost-grid", "0,-1"])
        assert rc == 2
        assert "cost-grid" in capsys.readouterr().err


class TestCostSensitivityMatrix:
    def test_summarize_cost_sensitivity_finds_turning_points(self):
        rows = [
            {
                "cost": c,
                "off": {"total_return": 1.0, "max_drawdown": -5.0, "win_rate": 50.0},
                "on": {"total_return": 5.0 - c * 2000, "max_drawdown": -5.0, "win_rate": 50.0},
            }
            for c in (0.0, 0.001, 0.002, 0.003)
        ]
        out = sb.summarize_cost_sensitivity(rows, [0.0, 0.001, 0.002, 0.003])
        # on 总收益在 0.003 转负；相对 off 优势在 0.002（持平）起失效
        assert out["on_breakeven_cost"] == 0.003
        assert out["advantage_lost_cost"] == 0.002
        assert out["grid"] == [0.0, 0.001, 0.002, 0.003]

    def test_summarize_no_turning_point(self):
        rows = [
            {
                "cost": 0.0,
                "off": {"total_return": 1.0, "max_drawdown": -5.0},
                "on": {"total_return": 3.0, "max_drawdown": -4.0},
            },
            {
                "cost": 0.001,
                "off": {"total_return": 0.5, "max_drawdown": -5.0},
                "on": {"total_return": 2.0, "max_drawdown": -4.0},
            },
        ]
        out = sb.summarize_cost_sensitivity(rows, [0.0, 0.001])
        assert out["on_breakeven_cost"] is None
        assert out["advantage_lost_cost"] is None
        assert out["turning_point_note"] == "网格内未见拐点"

    def test_build_cost_sensitivity_runs_grid(self, monkeypatch):
        calls = []

        def fake_rounds(bars, env, hold, top, enabled=False, cfg_on=None, *, cost=0.002, warmup=70):
            calls.append((enabled, cost))
            return [
                {
                    "day": "2024-01-01",
                    "picks": [],
                    "ret": (0.004 if enabled else 0.001) - (2 if enabled else 1) * cost,
                }
            ]

        monkeypatch.setattr(sb, "_round_returns", fake_rounds)
        out = sb.build_cost_sensitivity({}, {}, 10, 5, [0.0, 0.003], warmup=80)
        assert len(out["rows"]) == 2
        assert out["rows"][0]["cost"] == 0.0
        assert out["advantage_lost_cost"] == 0.003
        assert sorted(c[1] for c in calls) == [0.0, 0.0, 0.003, 0.003]
        assert sorted(c[0] for c in calls) == [False, False, True, True]

    def test_cli_writes_cost_sensitivity_section(self, tmp_path):
        out_md = tmp_path / "sb.md"
        out_json = tmp_path / "sb.json"
        rc = sb.main(
            [
                "--bars-json",
                str(FIXTURE),
                "--hold",
                "10",
                "--top",
                "5",
                "--cost-grid",
                "0,0.001",
                "--out-md",
                str(out_md),
                "--out-json",
                str(out_json),
            ]
        )
        assert rc == 0
        text = out_md.read_text(encoding="utf-8")
        assert "成本敏感性（自动网格）" in text
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["cost_sensitivity"]["grid"] == [0.0, 0.001]
        assert len(payload["cost_sensitivity"]["rows"]) == 2
        assert payload["meta"]["cost_grid"] == [0.0, 0.001]
