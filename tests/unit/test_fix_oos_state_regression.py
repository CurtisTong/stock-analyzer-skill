"""code-review-2026-11-21 修复回归：P1-15（真实入池数）/ P1-16（池指纹校验）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import multi_stock_backtest as msb  # noqa: E402
from strategies import get_validation, oos_validation  # noqa: E402
from strategies.oos_validation import evaluate_multi_pool, load_oos_overrides  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_oos_file(tmp_path: Path):
    """隔离 OOS JSON，避免污染 data/strategy_oos_validation.json。"""
    backup = oos_validation.OOS_FILE
    oos_validation.OOS_FILE = tmp_path / "strategy_oos_validation.json"
    yield oos_validation.OOS_FILE
    oos_validation.OOS_FILE = backup


def _result(**overrides):
    """构造一个达标的 run_backtest 结果。"""
    base = {
        "win_rate_pct": 60.0,
        "total_return_pct": 5.0,
        "sharpe_ratio": 0.5,
        "max_drawdown_pct": 8.0,
    }
    base.update(overrides)
    return base


# ═══════════════════════════════════════════════════════════════
# review 条目 P1-15：n_stocks 必须用真实入池数，不能用请求数
# ═══════════════════════════════════════════════════════════════


class TestP15EffectiveUniverseSize:
    def test_engine_key_in_result_is_used_for_n_stocks(self):
        # review P1-15：请求 280 只，引擎只入池 20 只 → n_stocks 必须是 20
        results = [{"strategy": "balanced", "effective_universe_size": 20, "result": _result()}]
        msb._update_validation(results, n_codes=280, pool_type="default")

        pool = load_oos_overrides()["balanced"]["pools"]["default"]
        assert pool["n_stocks"] == 20
        assert load_oos_overrides()["balanced"]["n_stocks"] == 20

    def test_effective_size_below_30_forces_in_sample(self, capsys):
        # review P1-15：真实入池 20 只 < 30 闸门 → 即便胜率/收益达标也不升级
        results = [{"strategy": "balanced", "effective_universe_size": 20, "result": _result()}]
        msb._update_validation(results, n_codes=280, pool_type="default")
        ov = load_oos_overrides()["balanced"]
        assert ov["validation_status"] == "in_sample"
        assert ov["pools"]["default"]["n_stocks"] == 20
        assert "真实入池 20 只" in capsys.readouterr().out

    def test_effective_size_from_round_details_bridge(self):
        # review P1-15：metrics.run_backtest 把引擎结果放在 round_details[0]
        engine_result = _result(effective_universe_size=25)
        results = [{"strategy": "balanced", "result": _result(round_details=[engine_result])}]
        msb._update_validation(results, n_codes=300, pool_type="default")
        assert load_oos_overrides()["balanced"]["pools"]["default"]["n_stocks"] == 25

    def test_missing_key_never_uses_requested_count(self):
        # 旧引擎没有实际入池证据时保留指标，入池数为未知。
        results = [{"strategy": "balanced", "result": _result()}]
        msb._update_validation(results, n_codes=50, pool_type="default")
        assert load_oos_overrides()["balanced"]["pools"]["default"]["n_stocks"] is None

    def test_run_one_strategy_propagates_effective_size(self, monkeypatch):
        # review P1-15：run_one_strategy 必须把真实入池数带给 _update_validation
        engine_result = _result(effective_universe_size=12)
        monkeypatch.setattr("backtest.metrics.run_backtest", lambda **kw: engine_result)
        out = msb.run_one_strategy("balanced", [f"sh6000{i:02d}" for i in range(30)])
        assert out["effective_universe_size"] == 12

    def test_read_helper_precedence(self):
        result = {"effective_universe_size": 7, "round_details": [{"effective_universe_size": 9}]}
        assert msb._effective_universe({"result": result}) == (7, [])
        assert msb._effective_universe({"result": {}}) == (None, [])


def _codes(start=0, size=30):
    return [f"sh{600000 + i}" for i in range(start, start + size)]


class TestActualPoolValidation:
    PASSING = {"default": (60.0, 30, 5.0), "large": (55.0, 30, 3.0)}

    @pytest.mark.parametrize(
        "fingerprints",
        [
            None,
            {},
            {"default": "abcd1234"},
            {"default": "abcd1234", "large": "abcd1234"},
            {"default": "abcd1234", "large": "abcd1235"},
            {"default": "abcd1234", "large": "5678efab"},
        ],
    )
    def test_hashes_never_prove_independence(self, fingerprints):
        status, note = evaluate_multi_pool(self.PASSING, fingerprints)
        assert status == "in_sample"
        assert "实际入池名单" in note

    def test_identical_fingerprints_force_in_sample(self):
        status, note = evaluate_multi_pool(self.PASSING, {"default": "abcd1234", "large": "abcd1234"})
        assert status == "in_sample"
        assert "指纹" in note and "相同" in note

    def test_highly_overlapping_code_fingerprints_force_in_sample(self):
        fingerprints = {"default": ",".join(_codes()), "large": ",".join(_codes(1))}
        status, note = evaluate_multi_pool(self.PASSING, fingerprints)
        assert status == "in_sample"
        assert "高度重合" in note

    @pytest.mark.parametrize("offset", [0, 30])
    def test_requested_fingerprints_without_actual_members_cannot_upgrade(self, offset):
        results = [{"strategy": "balanced", "result": _result()}]
        for pool, start in (("default", 0), ("large", offset)):
            msb._update_validation(
                results, n_codes=30, pool_type=pool, universe_fingerprint=msb._universe_fingerprint(_codes(start))
            )
        entry = load_oos_overrides()["balanced"]
        assert entry["validation_status"] == "in_sample"
        assert not entry["cross_pool_verified"] and not entry["time_oos_verified"]
        assert set(entry["pools"]) == {"default", "large"}
        assert "指纹" in entry["validation_note"]

    @pytest.mark.parametrize(
        "bad_codes",
        [None, [], _codes(50, 29), _codes(50, 29) + ["SH600050"], _codes(50, 29) + ["无效"], _codes(50, 29) + [None]],
    )
    def test_incomplete_or_inconsistent_members_cannot_pass(self, bad_codes):
        status, _ = evaluate_multi_pool(self.PASSING, pool_codes={"default": _codes(), "large": bad_codes})
        assert status == "in_sample"

    def test_overlap_threshold_is_inclusive_for_every_pair(self):
        results = {**self.PASSING, "third": (60.0, 34, 5.0)}
        # 后两个池交集 32、并集 40，恰好达到 80%。
        results["large"] = (60.0, 38, 5.0)
        status, note = evaluate_multi_pool(
            results, pool_codes={"default": _codes(100), "large": _codes(0, 38), "third": _codes(6, 34)}
        )
        assert status == "in_sample"
        assert "80.0%" in note

    @pytest.mark.parametrize("offset, passed", [(0, False), (1, False), (30, True)])
    def test_end_to_end_uses_actual_pool_members(self, monkeypatch, offset, passed):
        # 请求名单相同，实际名单由引擎筛选；第二池分别验证同池、29/30 重合、完全独立。
        requested = _codes(0, 60)
        first = {"effective_universe_size": 30, "effective_universe_codes": _codes()}
        second = {"effective_universe_size": 30, "effective_universe_codes": [c.upper() for c in _codes(offset)]}
        responses = iter([_result(**first), _result(round_details=[second])])
        monkeypatch.setattr("backtest.metrics.run_backtest", lambda **kw: next(responses))
        for pool in ("default", "large"):
            row = msb.run_one_strategy("balanced", requested)
            assert row["effective_universe_size"] == 30
            msb._update_validation(
                [row], n_codes=60, pool_type=pool, universe_fingerprint=msb._universe_fingerprint(requested)
            )
        raw = json.loads(oos_validation.OOS_FILE.read_text(encoding="utf-8"))["balanced"]
        assert raw == get_validation("balanced")
        assert raw["validation_status"] == "in_sample"
        assert raw["cross_pool_verified"] is passed
        assert raw["time_oos_verified"] is False
        assert raw["pools"]["large"]["effective_universe_codes"] == _codes(offset)
        assert raw["pools"]["large"]["universe_fingerprint"] == msb._universe_fingerprint(_codes(offset))
        if offset == 1:
            assert "高度重合" in raw["validation_note"]
            assert "93.5%" in raw["validation_note"]

    @pytest.mark.parametrize(
        "invalid",
        [
            {"error": "缺失数据"},
            {"universe_fingerprint": "badc0de0"},
            {"n_stocks": 31},
            {"total_return_pct": 10**400},
        ],
    )
    def test_invalid_pool_invalidates_stored_cross_pool_success(self, invalid):
        for name, offset in (("default", 0), ("large", 30)):
            row = {"strategy": "balanced", "result": _result(effective_universe_codes=_codes(offset))}
            msb._update_validation([row], n_codes=30, pool_type=name)
        records = load_oos_overrides()
        assert records["balanced"]["cross_pool_verified"]
        records["balanced"]["pools"]["large"].update(invalid)
        oos_validation.OOS_FILE.write_text(json.dumps(records), encoding="utf-8")
        assert not get_validation("balanced")["cross_pool_verified"]

    def test_old_verified_status_without_members_is_rechecked_in_memory(self):
        pools = {
            key: {"win_rate_pct": 60, "total_return_pct": 5, "n_stocks": 30, "universe_fingerprint": fp}
            for key, fp in [("default", "abcd1234"), ("large", "5678efab")]
        }
        record = {
            "validation_status": "oos_verified",
            "validation_note": "OOS 验证通过",
            "pools": pools,
            "cross_pool_verified": True,
            "time_oos_verified": True,
        }
        old_json = json.dumps({"balanced": record})
        oos_validation.OOS_FILE.write_text(old_json, encoding="utf-8")
        checked = get_validation("balanced")
        assert checked["pools"] == pools
        assert checked["validation_status"] == "in_sample"
        assert not checked["cross_pool_verified"] and not checked["time_oos_verified"]
        assert "OOS 验证通过" not in checked["validation_note"]
        assert oos_validation.OOS_FILE.read_text(encoding="utf-8") == old_json

        # 只重跑一个池仍不足以补齐另一旧池的证据。
        row = {"strategy": "balanced", "result": _result(effective_universe_codes=_codes())}
        msb._update_validation([row], n_codes=30)
        assert not get_validation("balanced")["cross_pool_verified"]


def test_compare_only_matched_periods_without_claiming_alpha():
    periods = [{"start": "2026-08-03", "end": "2026-08-05", "holding_days": 2}]
    sr = {"strategy": "balanced", "result": _result(total_return_pct=5, round_details=[{"period_dates": periods}])}
    br = {"benchmark": "沪深300", "code": "sh000300", "result": _result(total_return_pct=2, period_dates=periods)}
    report = msb.format_report([sr], [br], _codes())
    assert "+3.00 个百分点" in report and "alpha =" not in report
    br["result"]["period_dates"] = [{**periods[0], "end": "2026-08-06"}]
    report = msb.format_report([sr], [br], _codes())
    assert "未计算收益差" in report and "+3.00 个百分点" not in report


class TestEmbeddedBacktestError:
    @pytest.mark.parametrize(
        "failure",
        [{"error": "缺少行情"}, _result(error="缺少行情"), _result(round_details=[{}, {"error": "缺少行情"}])],
    )
    def test_failed_strategy_and_benchmark_are_not_scores(self, monkeypatch, failure):
        monkeypatch.setattr("backtest.metrics.run_backtest", lambda **kw: failure)
        strategy = msb.run_one_strategy("balanced", _codes())
        benchmark = msb.run_benchmark("sh000300", "沪深300")
        assert strategy["error"] == benchmark["error"] == "缺少行情"
        for rows in [
            ([strategy], [benchmark]),
            ([{"strategy": "balanced", "result": failure}], [{"benchmark": "沪深300", "result": failure}]),
        ]:
            report = msb.format_report(*rows, _codes())
            assert report.count("缺少行情") == 2
            assert "0.00" not in report and "alpha =" not in report
            assert "未做时间样本外验证" in report
            msb._update_validation(rows[0], n_codes=30)
            assert not oos_validation.OOS_FILE.exists()

    @pytest.mark.parametrize(
        "failure",
        [
            {"error": "无数据"},
            {},
            None,
            _result(win_rate_pct=float("nan")),
            _result(total_return_pct=float("inf")),
            _result(win_rate_pct=101),
        ],
    )
    def test_invalid_result_never_overwrites_history(self, failure):
        row = {"strategy": "balanced", "result": _result(effective_universe_codes=_codes())}
        msb._update_validation([row], n_codes=30)
        before = oos_validation.OOS_FILE.read_bytes()
        msb._update_validation([{"strategy": "balanced", "result": failure}], n_codes=30)
        assert oos_validation.OOS_FILE.read_bytes() == before


class TestInvalidResultNotPersisted:
    """策略回测失败（result.error / total_return_pct=None）时写侧不得按 0 落盘。

    真实首跑实测：balanced 回测失败后，原实现 float(None or 0)=0 仍把
    default 池写成"胜率 0 / 收益 0 / n=227"，把无效结果伪装成真实统计量。
    """

    def test_failed_strategy_result_is_skipped(self, capsys):
        results = [
            {"strategy": "balanced", "result": {"total_return_pct": None, "error": "回测无有效结果（K 线不足）"}},
            {"strategy": "ma_volume_momentum", "result": _result()},
        ]
        msb._update_validation(results, n_codes=227, pool_type="default", universe_fingerprint="fp123456")

        overrides = load_oos_overrides()
        assert "balanced" not in overrides, "失败策略不得写入 OOS JSON"
        assert "ma_volume_momentum" in overrides, "成功策略应正常写入"
        out = capsys.readouterr().out
        assert "回测无有效结果" in out
        assert "跳过落盘" in out

    def test_missing_total_return_is_skipped(self, capsys):
        results = [{"strategy": "balanced", "result": {"win_rate_pct": 0.0, "total_return_pct": None}}]
        msb._update_validation(results, n_codes=100, pool_type="default")
        assert "balanced" not in load_oos_overrides()
        assert "跳过落盘" in capsys.readouterr().out

    def test_valid_result_still_persisted(self):
        results = [{"strategy": "balanced", "result": _result()}]
        msb._update_validation(results, n_codes=100, pool_type="default", universe_fingerprint="fp123456")
        pool = load_oos_overrides()["balanced"]["pools"]["default"]
        assert pool["total_return_pct"] == 5.0
        assert pool["win_rate_pct"] == 60.0
