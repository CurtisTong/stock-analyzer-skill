"""`scripts/dev/oos_refresh.py` 的离线单测（2026-11-30 审查第七轮 §18.5-4）。

覆盖：
1. 前置门禁：盘中 / 非交易日拒绝（exit 2 + 提示 --force）、--force 放行并标注风险、
   收盘后交易日放行；
2. 串行两池：调用顺序、命令含 `--update-validation`、任一池失败即停；
3. stdout 纯 JSON 契约：解析失败 → 失败（不继续第二池）；
4. 写后校验：缺 validated_at / 空指纹 / 过期时间 / 缺池 / 非法状态 /
   oos_verified 与池明细不一致；
5. 末根抽样：不匹配默认不阻断、--strict 阻断、N=0 关闭；
6. dry-run 不执行子进程、不落盘报告；
7. 报告落盘（tmp_path）与 -j stdout 纯 JSON；
8. 复跑一致性：命令不带 --update-validation、容差警告、JSON 被改写检测。

全部 mock 子进程 / get_kline，不联网、不跑真实回测。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from dev import clock
from dev import oos_refresh as refresh

BEIJING = timezone(timedelta(hours=8))
STRATEGIES = ("balanced", "ma_volume_momentum")
POOLS = ("default", "large")
FINGERPRINTS = {"default": "83e73ccb", "large": "600558a3"}

# 2026-12-01 周二（交易日）；2026-12-05 周六（非交易日）
TRADING_DAY = datetime(2026, 12, 1, 16, 0, tzinfo=BEIJING)
INTRADAY = datetime(2026, 12, 1, 14, 30, tzinfo=BEIJING)
NON_TRADING_DAY = datetime(2026, 12, 5, 16, 0, tzinfo=BEIJING)


@pytest.fixture(autouse=True)
def _unfreeze_clock():
    """每个用例结束后还原市场时钟，避免污染其它测试。"""
    yield
    clock.unfreeze()


def _freeze(moment: datetime = TRADING_DAY) -> None:
    clock.freeze(moment)


def _now_iso() -> str:
    """当前（冻结后的）本机 naive 时间，保证写后校验落在运行窗口内。"""
    return refresh._now_naive().isoformat(timespec="seconds")


def _oos_payload(
    *,
    strategies: tuple[str, ...] = STRATEGIES,
    pools: tuple[str, ...] = POOLS,
    status: str = "in_sample",
    win_rate: float = 35.7,
    total_return: float = -9.35,
    n_stocks: int = 100,
    validated_at: str | None = None,
    fingerprints: dict[str, str] | None = None,
    include_pools: tuple[str, ...] | None = None,
) -> dict:
    """构造一份最小可校验的 strategy_oos_validation.json 结构。"""
    stamp = _now_iso() if validated_at is None else validated_at
    fps = FINGERPRINTS if fingerprints is None else fingerprints
    included = pools if include_pools is None else include_pools
    data: dict[str, dict] = {}
    for strategy in strategies:
        pool_details = {
            pool: {
                "win_rate_pct": win_rate,
                "n_stocks": n_stocks,
                "total_return_pct": total_return,
                "universe_fingerprint": fps.get(pool, ""),
                "validated_at": stamp,
            }
            for pool in included
        }
        data[strategy] = {
            "validation_status": status,
            "validation_note": "单测构造",
            "validated_at": stamp,
            "win_rate_pct": win_rate,
            "n_stocks": n_stocks,
            "total_return_pct": total_return,
            "pools": pool_details,
        }
    return data


def _write_oos(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _summary_json(*, pool: str = "default", total_return: float = -9.35, win_rate: float = 35.7) -> str:
    """模拟 multi_stock_backtest.py -j 的 stdout（纯 JSON）。"""
    return json.dumps(
        {
            "generated_at": "2026-12-01 16:00:00",
            "codes_count": 100,
            "total_days": 60,
            "holding_days": 5,
            "has_result": True,
            "strategies": [
                {
                    "strategy": strategy,
                    "codes_count": 100,
                    "effective_universe_size": 100,
                    "total_return_pct": total_return,
                    "avg_return_pct": -0.5,
                    "win_rate_pct": win_rate,
                    "sharpe_ratio": -2.0,
                    "max_drawdown_pct": 20.0,
                    "alpha": -1.0,
                }
                for strategy in STRATEGIES
            ],
            "benchmarks": [{"benchmark": "沪深300", "code": "sh000300", "total_return_pct": 1.0}],
            "pool_type": pool,
        },
        ensure_ascii=False,
    )


def _fake_proc(stdout: str, returncode: int = 0, stderr: str = "") -> SimpleNamespace:
    return SimpleNamespace(returncode=returncode, stdout=stdout, stderr=stderr)


def _fake_success(cmd, *, timeout_sec):  # noqa: ANN001 - 测试替身
    pool = cmd[cmd.index("--pool-type") + 1]
    return _fake_proc(_summary_json(pool=pool))


def _pool_arg(cmd: list[str]) -> str:
    return cmd[cmd.index("--pool-type") + 1]


# ═══════════════════════════════════════════════════════════════
# 1. 前置门禁
# ═══════════════════════════════════════════════════════════════


class TestGate:
    def test_after_close_trading_day_passes(self):
        _freeze(TRADING_DAY)
        gate = refresh.check_gate()
        assert gate.ok is True
        assert gate.forced is False
        assert gate.require_date == "2026-12-01"
        assert gate.expected_date == "2026-12-01"

    def test_intraday_rejected_with_force_hint(self, capsys):
        _freeze(INTRADAY)
        gate = refresh.check_gate()
        assert gate.ok is False
        assert "盘中" in gate.reason

        rc = refresh.main(["--dry-run"])
        assert rc == refresh.EXIT_GATE
        err = capsys.readouterr().err
        assert "--force" in err
        assert "盘中" in err

    def test_non_trading_day_rejected(self, capsys):
        _freeze(NON_TRADING_DAY)
        gate = refresh.check_gate()
        assert gate.ok is False
        assert "非交易日" in gate.reason

        rc = refresh.main(["--dry-run"])
        assert rc == refresh.EXIT_GATE
        assert "--force" in capsys.readouterr().err

    def test_force_bypasses_gate_and_flags_risk(self, capsys):
        _freeze(INTRADAY)
        gate = refresh.check_gate(force=True)
        assert gate.ok is True
        assert gate.forced is True
        assert gate.require_date is None
        assert "风险" in gate.warning or "--force" in gate.warning

        rc = refresh.main(["--force", "--dry-run"])
        assert rc == refresh.EXIT_OK
        out = capsys.readouterr().out
        assert "--force" in out
        assert "风险" in out

    def test_gate_failure_json_mode_is_parseable(self, capsys):
        _freeze(INTRADAY)
        rc = refresh.main(["--dry-run", "-j"])
        assert rc == refresh.EXIT_GATE
        payload = json.loads(capsys.readouterr().out)
        assert payload["error_code"] == "gate_not_ready"
        assert payload["gate"]["ok"] is False


# ═══════════════════════════════════════════════════════════════
# 2. 串行两池 / 3. stdout 纯 JSON
# ═══════════════════════════════════════════════════════════════


class TestSerialRuns:
    def test_commands_are_serial_with_update_validation(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        calls: list[list[str]] = []

        def fake_run(cmd, *, timeout_sec):  # noqa: ANN001
            calls.append(list(cmd))
            return _fake_success(cmd, timeout_sec=timeout_sec)

        monkeypatch.setattr(refresh, "_run_subprocess", fake_run)
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload())
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        assert [_pool_arg(cmd) for cmd in calls] == ["default", "large"]
        for cmd in calls:
            assert "--update-validation" in cmd
            assert "-j" in cmd
            assert cmd[cmd.index("--strategies") + 1] == ",".join(STRATEGIES)

    def test_first_pool_failure_stops_before_second(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        calls: list[list[str]] = []

        def fake_run(cmd, *, timeout_sec):  # noqa: ANN001
            calls.append(list(cmd))
            return _fake_proc("", returncode=1, stderr="boom")

        monkeypatch.setattr(refresh, "_run_subprocess", fake_run)
        monkeypatch.setattr(refresh, "OOS_FILE", tmp_path / "missing.json")

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_FAILED
        assert len(calls) == 1
        assert _pool_arg(calls[0]) == "default"
        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        assert [run["pool_type"] for run in report["runs"]] == ["default"]
        assert "已完成池：无" in report["notes"][0]

    def test_stdout_not_json_is_failure_and_stops(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        calls: list[list[str]] = []

        def fake_run(cmd, *, timeout_sec):  # noqa: ANN001
            calls.append(list(cmd))
            return _fake_proc("not a json at all", returncode=0)

        monkeypatch.setattr(refresh, "_run_subprocess", fake_run)
        monkeypatch.setattr(refresh, "OOS_FILE", tmp_path / "missing.json")

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_FAILED
        assert len(calls) == 1
        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        assert "不是纯 JSON" in report["runs"][0]["error"]


# ═══════════════════════════════════════════════════════════════
# 4. 写后校验
# ═══════════════════════════════════════════════════════════════


class TestWriteValidation:
    def _validate(self, tmp_path: Path, payload: dict, **kwargs):
        path = _write_oos(tmp_path / "oos.json", payload)
        window_start = refresh._now_naive()
        window_end = window_start + timedelta(seconds=1)
        return refresh.validate_oos_file(
            path,
            strategies=STRATEGIES,
            pool_types=POOLS,
            window_start=window_start,
            window_end=window_end,
            epsilon_sec=kwargs.get("epsilon_sec", 300.0),
        )

    def test_valid_payload_passes(self, tmp_path):
        report = self._validate(tmp_path, _oos_payload())
        assert report.ok is True
        assert len(report.rows) == 4
        assert report.statuses == {"balanced": "in_sample", "ma_volume_momentum": "in_sample"}

    def test_missing_validated_at_fails(self, tmp_path):
        payload = _oos_payload()
        for entry in payload.values():
            entry["pools"]["default"].pop("validated_at")
            entry.pop("validated_at")
        report = self._validate(tmp_path, payload)
        assert not report.ok
        joined = "\n".join(report.violations)
        assert "缺少可解析的 validated_at" in joined
        assert "顶层" in joined

    def test_empty_fingerprint_fails(self, tmp_path):
        report = self._validate(tmp_path, _oos_payload(fingerprints={"default": "", "large": ""}))
        assert not report.ok
        assert any("universe_fingerprint 为空" in item for item in report.violations)

    def test_stale_timestamp_fails(self, tmp_path):
        stale = (refresh._now_naive() - timedelta(hours=2)).isoformat(timespec="seconds")
        report = self._validate(tmp_path, _oos_payload(validated_at=stale), epsilon_sec=60.0)
        assert not report.ok
        assert any("早于本次运行开始" in item for item in report.violations)

    def test_future_timestamp_fails(self, tmp_path):
        future = (refresh._now_naive() + timedelta(hours=2)).isoformat(timespec="seconds")
        report = self._validate(tmp_path, _oos_payload(validated_at=future), epsilon_sec=60.0)
        assert not report.ok
        assert any("晚于本次运行结束" in item for item in report.violations)

    def test_missing_pool_record_fails(self, tmp_path):
        report = self._validate(tmp_path, _oos_payload(include_pools=("default",)))
        assert not report.ok
        assert any("缺少该池记录" in item for item in report.violations)

    def test_illegal_status_fails(self, tmp_path):
        report = self._validate(tmp_path, _oos_payload(status="verified"))
        assert not report.ok
        assert any("validation_status 非法" in item for item in report.violations)

    def test_oos_verified_not_supported_by_pool_metrics_fails(self, tmp_path):
        # 记录 oos_verified，但两池胜率/收益远未达标 → 必须报"池明细不支撑"
        report = self._validate(tmp_path, _oos_payload(status="oos_verified", win_rate=28.6, total_return=-13.3))
        assert not report.ok
        assert any("不支撑" in item for item in report.violations)

    def test_missing_file_fails(self, tmp_path):
        report = refresh.validate_oos_file(
            tmp_path / "absent.json",
            strategies=STRATEGIES,
            pool_types=POOLS,
            window_start=refresh._now_naive(),
            window_end=refresh._now_naive(),
        )
        assert not report.ok
        assert any("无法读取" in item for item in report.violations)

    def test_main_exits_1_on_validation_violation(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        # 缺指纹 → 写后校验违规
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload(fingerprints={"default": "", "large": ""}))
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_FAILED
        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        assert report["validation"]["ok"] is False
        assert any("universe_fingerprint 为空" in item for item in report["validation"]["violations"])


# ═══════════════════════════════════════════════════════════════
# 5. 末根抽样
# ═══════════════════════════════════════════════════════════════


class TestLastBarSampling:
    def test_sample_codes_is_deterministic_and_deduped(self):
        codes = [f"sh{600000 + i}" for i in range(20)] + ["sh600000"]
        first = refresh.sample_codes(codes, 5)
        second = refresh.sample_codes(list(reversed(codes)), 5)
        assert first == second
        assert len(first) == 5
        assert len(set(first)) == 5

    def test_disabled_by_zero(self, monkeypatch):
        def boom(*args, **kwargs):  # noqa: ANN001
            raise AssertionError("N=0 不应取 K 线")

        monkeypatch.setattr(refresh, "_get_kline", boom)
        report = refresh.verify_last_bars(pool_types=POOLS, n=0, expected_date="2026-12-01", require_date="2026-12-01")
        assert report.enabled is False
        assert report.checked == 0

    def test_mismatch_reported(self, monkeypatch):
        monkeypatch.setattr(
            refresh,
            "_get_kline",
            lambda code, scale, datalen, require_date: [SimpleNamespace(day="2026-11-28")],
        )
        report = refresh.verify_last_bars(pool_types=POOLS, n=2, expected_date="2026-12-01", require_date="2026-12-01")
        assert report.checked == 4
        assert len(report.mismatches) == 4

    def test_match_passes(self, monkeypatch):
        monkeypatch.setattr(
            refresh,
            "_get_kline",
            lambda code, scale, datalen, require_date: [SimpleNamespace(day="2026-12-01")],
        )
        report = refresh.verify_last_bars(pool_types=POOLS, n=2, expected_date="2026-12-01", require_date="2026-12-01")
        assert report.checked == 4
        assert report.mismatches == []

    def test_get_kline_exception_is_recorded(self, monkeypatch):
        def boom(code, scale, datalen, require_date):  # noqa: ANN001
            raise RuntimeError("upstream down")

        monkeypatch.setattr(refresh, "_get_kline", boom)
        report = refresh.verify_last_bars(
            pool_types=("default",), n=1, expected_date="2026-12-01", require_date="2026-12-01"
        )
        assert len(report.mismatches) == 1
        assert "upstream down" in report.mismatches[0].error

    def test_strict_mismatch_exits_1_but_default_does_not(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        monkeypatch.setattr(
            refresh,
            "_get_kline",
            lambda code, scale, datalen, require_date: [SimpleNamespace(day="2026-11-28")],
        )
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload())
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        rc_default = refresh.main(["-j", "--verify-last-bar", "1", "--report-dir", str(tmp_path)])
        assert rc_default == refresh.EXIT_OK

        rc_strict = refresh.main(["-j", "--verify-last-bar", "1", "--strict", "--report-dir", str(tmp_path)])
        assert rc_strict == refresh.EXIT_FAILED
        reports = sorted(tmp_path.glob("oos_refresh_*.json"))
        strict_report = json.loads(reports[-1].read_text(encoding="utf-8"))
        assert strict_report["last_bar"]["checked"] == 2
        assert strict_report["last_bar"]["matched"] == 0


# ═══════════════════════════════════════════════════════════════
# 6. dry-run
# ═══════════════════════════════════════════════════════════════


class TestDryRun:
    def test_dry_run_does_not_execute_or_write_report(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)

        def boom(cmd, *, timeout_sec):  # noqa: ANN001
            raise AssertionError("dry-run 不应执行子进程")

        monkeypatch.setattr(refresh, "_run_subprocess", boom)
        rc = refresh.main(["--dry-run", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        assert list(tmp_path.glob("*.json")) == []

    def test_dry_run_json_contains_planned_commands(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", lambda cmd, timeout_sec: None)  # noqa: ARG005
        rc = refresh.main(["--dry-run", "-j", "--reproduce", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["dry_run"] is True
        assert [run["pool_type"] for run in payload["runs"]] == ["default", "large"]
        assert all("--update-validation" in run["command"] for run in payload["runs"])


# ═══════════════════════════════════════════════════════════════
# 7. 报告落盘
# ═══════════════════════════════════════════════════════════════


class TestReport:
    def test_report_written_and_stdout_is_json(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload())
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK

        payload = json.loads(capsys.readouterr().out)
        assert payload["tool"] == "scripts/dev/oos_refresh.py"
        assert payload["exit_code"] == 0
        assert payload["validation"]["ok"] is True
        assert payload["report_path"].endswith(".json")

        report_path = tmp_path / Path(payload["report_path"]).name
        assert report_path.exists()
        report = json.loads(report_path.read_text(encoding="utf-8"))
        assert [run["pool_type"] for run in report["runs"]] == ["default", "large"]
        assert report["runs"][0]["returncode"] == 0
        assert report["window"]["start"] <= report["window"]["end"]

    def test_markdown_mode_prints_table(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))

        rc = refresh.main(["--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        out = capsys.readouterr().out
        assert "写后校验：✅" in out
        assert "| 策略 | 池 |" in out
        assert "balanced" in out


# ═══════════════════════════════════════════════════════════════
# 8. 复跑一致性
# ═══════════════════════════════════════════════════════════════


class TestReproduce:
    def test_command_has_no_update_validation(self):
        cmd = refresh.build_pool_command("default", STRATEGIES, update_validation=False)
        assert "--update-validation" not in cmd
        assert _pool_arg(cmd) == "default"

    def test_identical_metrics_pass(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        baseline = json.loads(_summary_json())
        result = refresh.run_reproduce(
            "default",
            STRATEGIES,
            baseline,
            oos_path=tmp_path / "absent.json",
        )
        assert result.ok is True
        assert result.error == ""
        assert result.warnings == []
        assert {diff["metric"] for diff in result.diffs} == {"total_return_pct", "win_rate_pct"}

    def test_metric_drift_beyond_tolerance_warns(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(
            refresh,
            "_run_subprocess",
            lambda cmd, *, timeout_sec: _fake_proc(_summary_json(total_return=-8.0, win_rate=35.7)),
        )
        baseline = json.loads(_summary_json(total_return=-9.35, win_rate=35.7))
        result = refresh.run_reproduce(
            "default",
            STRATEGIES,
            baseline,
            tolerance_pp=0.5,
            oos_path=tmp_path / "absent.json",
        )
        assert result.ok is True  # 超容差只警告，不阻断
        assert any("超出容差" in warning for warning in result.warnings)
        drift = [diff for diff in result.diffs if diff["metric"] == "total_return_pct"][0]
        assert drift["delta_pp"] == pytest.approx(1.35, abs=1e-6)

    def test_json_mutation_detected(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        oos_path = tmp_path / "oos.json"
        oos_path.write_text('{"balanced": {}}', encoding="utf-8")

        def mutating_run(cmd, *, timeout_sec):  # noqa: ANN001
            oos_path.write_text('{"balanced": {"changed": true}}', encoding="utf-8")
            return _fake_proc(_summary_json())

        monkeypatch.setattr(refresh, "_run_subprocess", mutating_run)
        baseline = json.loads(_summary_json())
        result = refresh.run_reproduce("default", STRATEGIES, baseline, oos_path=oos_path)
        assert result.ok is False
        assert result.json_changed is True
        assert "改写了 OOS JSON" in result.error

    def test_compare_metrics_missing_strategy_is_error(self):
        baseline = {"strategies": [{"strategy": "balanced", "total_return_pct": 1.0, "win_rate_pct": 50.0}]}
        diffs, warnings, error = refresh.compare_round_metrics(baseline, baseline, ("missing",), 0.5)
        assert diffs == []
        assert warnings == []
        assert "缺行" in error


# ═══════════════════════════════════════════════════════════════
# 9. 失败回滚（2026-12-01 第八轮真实首跑暴露）
# ═══════════════════════════════════════════════════════════════


class TestRollback:
    def test_snapshot_restore_roundtrip(self, tmp_path):
        path = tmp_path / "oos.json"
        path.write_text('{"balanced": 1}', encoding="utf-8")
        snapshot = refresh.snapshot_oos_file(path)
        assert snapshot.existed is True
        assert snapshot.sha256

        path.write_text('{"dirty": true}', encoding="utf-8")
        result = refresh.restore_oos_file(path, snapshot)
        assert result.ok is True
        assert path.read_text(encoding="utf-8") == '{"balanced": 1}'
        assert result.post_rollback_sha256 == snapshot.sha256

    def test_restore_deletes_file_absent_before_run(self, tmp_path):
        path = tmp_path / "oos.json"
        snapshot = refresh.snapshot_oos_file(path)
        assert snapshot.existed is False

        path.write_text('{"dirty": true}', encoding="utf-8")
        result = refresh.restore_oos_file(path, snapshot)
        assert result.ok is True
        assert not path.exists()

    def test_main_rolls_back_on_pool_failure(self, monkeypatch, tmp_path):
        """池失败时：写侧即使已落脏数据，也必须回滚到运行前快照。"""
        _freeze(TRADING_DAY)
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload())
        original = oos_path.read_text(encoding="utf-8")
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        def dirty_failing_run(cmd, *, timeout_sec):  # noqa: ANN001
            # 模拟 multi_stock_backtest 失败前已写入半套/0 值记录
            oos_path.write_text('{"balanced": {"pools": {"default": {"total_return_pct": 0.0}}}}', encoding="utf-8")
            return _fake_proc("", returncode=1, stderr="boom")

        monkeypatch.setattr(refresh, "_run_subprocess", dirty_failing_run)
        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])

        assert rc == refresh.EXIT_FAILED
        assert oos_path.read_text(encoding="utf-8") == original, "失败路径必须回滚运行前快照"
        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        assert report["rollback"]["performed"] is True
        assert report["rollback"]["ok"] is True
        assert any("回滚" in note for note in report["notes"])

    def test_main_rollback_deletes_file_created_by_failed_run(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        oos_path = tmp_path / "oos.json"
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        def dirty_failing_run(cmd, *, timeout_sec):  # noqa: ANN001
            oos_path.write_text('{"dirty": true}', encoding="utf-8")
            return _fake_proc("", returncode=1, stderr="boom")

        monkeypatch.setattr(refresh, "_run_subprocess", dirty_failing_run)
        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_FAILED
        assert not oos_path.exists(), "运行前不存在的文件，失败回滚后应删除"

    def test_success_run_has_no_rollback(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload())
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        assert report["rollback"] is None
        assert oos_path.read_text(encoding="utf-8") == json.dumps(_oos_payload(), ensure_ascii=False, indent=2)
