"""`scripts/dev/oos_refresh.py` 的离线单测（2026-11-30 审查第七轮 §18.5-4）。

覆盖：
1. 前置门禁：盘中 / 非交易日拒绝（exit 2 + 提示 --force）、--force 放行并标注风险、
   收盘后交易日放行；
2. 串行两池：调用顺序、命令含 `--update-validation`、任一池失败即停；
3. stdout 纯 JSON 契约：解析失败 → 失败（不继续第二池）；
4. 写后校验：缺 validated_at / 空指纹 / 过期时间 / 缺池 / 非法状态 /
   跨池标志与池明细不一致或误报时间样本外验证；
5. 末根抽样：不匹配默认不阻断、--strict 阻断、N=0 关闭；
6. dry-run 不执行子进程、不落盘报告；
7. 报告落盘（tmp_path）与 -j stdout 纯 JSON；
8. 复跑一致性：命令不带 --update-validation、容差警告、JSON 被改写检测；
9. 失败回滚（第八轮）；
10. K 线预热（第九轮）：datalen 与回测引擎同口径、require_date 透传、
    requested/ok/not_ready/failed 统计、末根日期分布、失败只 warning 不阻断；
11. 严格复跑（第九轮）：超差 exit 1 vs 非 strict 只 warning、run_reproduce 语义；
12. --official 预设（第九轮）：flag 解析/覆盖规则/冲突报错/dry-run 计划；
13. 数据快照指纹（第九轮）：确定性、数据变化即变、与上一份报告对比 warning、
    成功才采集、失败只留痕；
14. 报告字段 schema（第九轮稳定性证据）；
15. 财务预热（第十轮）：取数入口与 ``engine._fetch_finance`` 同参（归一化代码、
    **不传 periods/use_cache**）、dry-run 只计划不取数、ok/degraded/failed 分类与
    统计、失败只 warning 不阻断、执行顺序（K 线预热 → 财务预热 → 跑池）、
    报告 ``warmup.finance`` 字段、``--warmup`` 旧语义不回归、``--official`` 默认
    开启与显式关闭冲突报错、两开关可独立使用。

全部 mock 子进程 / get_kline / get_finance / parallel_fetch_dict，不联网、不跑真实回测。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from common.exceptions import DataNotReadyError
from dev import clock
from dev import oos_refresh as refresh
from strategies.oos_validation import universe_fingerprint

BEIJING = timezone(timedelta(hours=8))
STRATEGIES = ("balanced", "ma_volume_momentum")
POOLS = ("default", "large")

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
    cross_pool_verified: bool = False,
    win_rate: float = 35.7,
    total_return: float = -9.35,
    n_stocks: int = 100,
    validated_at: str | None = None,
    fingerprints: dict[str, str] | None = None,
    include_pools: tuple[str, ...] | None = None,
) -> dict:
    """构造一份最小可校验的 strategy_oos_validation.json 结构。"""
    stamp = _now_iso() if validated_at is None else validated_at
    included = pools if include_pools is None else include_pools
    codes = {pool: [f"sh{600000 + i * 1000 + j}" for j in range(n_stocks)] for i, pool in enumerate(included)}
    fps = fingerprints if fingerprints is not None else {p: universe_fingerprint(codes[p]) for p in included}
    data: dict[str, dict] = {}
    for strategy in strategies:
        pool_details = {
            pool: {
                "win_rate_pct": win_rate,
                "n_stocks": n_stocks,
                "total_return_pct": total_return,
                "universe_fingerprint": fps.get(pool, ""),
                "effective_universe_codes": codes[pool],
                "validated_at": stamp,
            }
            for pool in included
        }
        data[strategy] = {
            "validation_status": status,
            "cross_pool_verified": cross_pool_verified,
            "time_oos_verified": False,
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


def _bars(
    *,
    day: str = "2026-12-01",
    close: float = 10.0,
    source: str = "tencent",
    adjust: str = "qfq",
) -> list[SimpleNamespace]:
    """模拟 get_kline 返回的末根 bar（只含预热/快照/末根抽样用到的字段）。"""
    return [SimpleNamespace(day=day, close=close, source=source, adjust=adjust)]


def _fake_parallel(items, fetch_fn, *, label="", timeout=60.0):  # noqa: ANN001 - 测试替身
    """串行替身：替代 common.parallel_fetch_dict（不建线程池、不联网）。"""
    return {item: fetch_fn(item) for item in items}


def _patch_pool_codes(monkeypatch, mapping: dict[str, list[str]]) -> None:
    """固定池代码来源，避免测试依赖真实 sector/csi300 文件内容。"""

    def fake_load(pool_type: str):  # noqa: ANN001 - 测试替身
        codes = list(mapping.get(pool_type, []))
        if not codes:
            return [], f"mock:{pool_type} 为空"
        return codes, f"mock:{pool_type}"

    monkeypatch.setattr(refresh, "load_pool_codes", fake_load)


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

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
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

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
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

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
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
            pool_types=kwargs.get("pool_types", POOLS),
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

    @pytest.mark.parametrize("status", ["verified", "oos_verified", "cross_pool_verified"])
    def test_illegal_status_fails(self, tmp_path, status):
        report = self._validate(tmp_path, _oos_payload(status=status))
        assert not report.ok
        assert any("validation_status 非法" in item for item in report.violations)

    def test_cross_pool_verified_not_supported_by_pool_metrics_fails(self, tmp_path):
        payload = _oos_payload(cross_pool_verified=True, win_rate=28.6, total_return=-13.3)
        report = self._validate(tmp_path, payload)
        assert not report.ok
        assert any("不支撑" in item for item in report.violations)

    def test_cross_pool_verified_keeps_in_sample(self, tmp_path):
        payload = _oos_payload(cross_pool_verified=True, win_rate=60.0, total_return=5.0)
        report = self._validate(tmp_path, payload)
        assert report.ok, report.violations
        assert len(report.rows) == 4
        for row in report.rows:
            assert row.status == "in_sample"
            assert row.cross_pool_verified is True
            assert row.time_oos_verified is False

    def test_single_pool_refresh_rechecks_retained_pool_ttl(self, tmp_path):
        payload = _oos_payload(cross_pool_verified=True, win_rate=60.0, total_return=5.0)
        large = payload["balanced"]["pools"]["large"]
        large["validated_at"] = (datetime.now() - timedelta(days=2)).isoformat()
        assert self._validate(tmp_path, payload, pool_types=("default",)).ok
        large["validated_at"] = (datetime.now() - timedelta(days=100)).isoformat()
        report = self._validate(tmp_path, payload, pool_types=("default",))
        assert not report.ok
        assert any("large" in item and "过期" in item for item in report.violations)

    def test_missing_cross_pool_upgrade_fails(self, tmp_path):
        report = self._validate(tmp_path, _oos_payload(win_rate=60.0, total_return=5.0))
        assert not report.ok
        assert any("写侧状态不一致" in item for item in report.violations)

    @pytest.mark.parametrize(
        "field,value", [("time_oos_verified", True), ("time_oos_verified", 0), ("cross_pool_verified", 0)]
    )
    def test_invalid_verification_flags_fail(self, tmp_path, field, value):
        payload = _oos_payload()
        payload["balanced"][field] = value
        report = self._validate(tmp_path, payload)
        assert not report.ok
        assert any(field in item for item in report.violations)

    @pytest.mark.parametrize("field", ["effective_universe_codes", "universe_fingerprint", "n_stocks"])
    def test_in_sample_still_requires_valid_pool_evidence(self, tmp_path, field):
        payload = _oos_payload()
        detail = payload["balanced"]["pools"]["default"]
        if field == "effective_universe_codes":
            detail.pop(field)
        elif field == "universe_fingerprint":
            detail[field] = "ffffffff"
        else:
            detail[field] = 100.5
        report = self._validate(tmp_path, payload)
        assert not report.ok
        assert any("实际入池名单" in item for item in report.violations)

    def test_overlapping_members_cannot_support_cross_pool_claim(self, tmp_path):
        payload = _oos_payload(cross_pool_verified=True, win_rate=60.0, total_return=5.0)
        pools = payload["balanced"]["pools"]
        members = pools["default"]["effective_universe_codes"][:-1] + ["sh600519"]
        pools["large"].update(effective_universe_codes=members, universe_fingerprint=universe_fingerprint(members))
        report = self._validate(tmp_path, payload)
        assert not report.ok
        assert any("重合" in item for item in report.violations)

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

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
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

        rc_default = refresh.main(
            ["-j", "--verify-last-bar", "1", "--snapshot-sample", "0", "--report-dir", str(tmp_path)]
        )
        assert rc_default == refresh.EXIT_OK

        rc_strict = refresh.main(
            ["-j", "--verify-last-bar", "1", "--strict", "--snapshot-sample", "0", "--report-dir", str(tmp_path)]
        )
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

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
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

        rc = refresh.main(["--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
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
        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])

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
        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_FAILED
        assert not oos_path.exists(), "运行前不存在的文件，失败回滚后应删除"

    def test_success_run_has_no_rollback(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        oos_path = _write_oos(tmp_path / "oos.json", _oos_payload())
        monkeypatch.setattr(refresh, "OOS_FILE", oos_path)

        rc = refresh.main(["-j", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        assert report["rollback"] is None
        assert oos_path.read_text(encoding="utf-8") == json.dumps(_oos_payload(), ensure_ascii=False, indent=2)


# ═══════════════════════════════════════════════════════════════
# 10. K 线预热（第九轮：--warmup / --official）
# ═══════════════════════════════════════════════════════════════


class TestWarmup:
    def test_datalen_matches_backtest_engine(self):
        """预热 datalen 必须与回测引擎同口径（缓存键含 datalen，口径漂移=预热失效）。"""
        from backtest.engine import MIN_HISTORY

        assert refresh.backtest_kline_datalen() == MIN_HISTORY + 60 + 10 == 130

    def test_plan_counts_dedup_across_pools(self, monkeypatch):
        _patch_pool_codes(
            monkeypatch,
            {"default": ["sh600000", "sh600001", "sh600002"], "large": ["sh600001", "sh600003"]},
        )
        plan = refresh.plan_warmup(("default", "large"), require_date="2026-12-01")
        assert plan.enabled is True
        assert plan.executed is False  # dry-run 只计划
        assert plan.requested == 4  # 跨池按代码去重
        assert plan.per_pool_requested == {"default": 3, "large": 2}
        assert plan.datalen == 130
        assert plan.require_date == "2026-12-01"

    def test_run_warmup_passes_backtest_params_and_stats(self, monkeypatch):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"], "large": ["sh600002"]})
        calls: list[tuple] = []

        def fake_get(code, scale, datalen, require_date):  # noqa: ANN001 - 测试替身
            calls.append((code, scale, datalen, require_date))
            return _bars(close=10.0 + len(calls))

        monkeypatch.setattr(refresh, "_get_kline", fake_get)
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)

        report = refresh.run_warmup(("default", "large"), require_date="2026-12-01")
        assert report.executed is True
        assert (report.requested, report.ok, report.not_ready, report.failed) == (3, 3, 0, 0)
        assert report.duration_sec >= 0
        assert report.last_day_distribution == {"2026-12-01": 3}
        assert len(calls) == 3
        assert all(call[1:] == (240, 130, "2026-12-01") for call in calls)

    def test_run_warmup_forced_require_date_none(self, monkeypatch):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"]})
        seen: list = []

        def fake_get(code, scale, datalen, require_date):  # noqa: ANN001 - 测试替身
            seen.append(require_date)
            return _bars()

        monkeypatch.setattr(refresh, "_get_kline", fake_get)
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        report = refresh.run_warmup(("default",), require_date=None)
        assert report.ok == 1
        assert seen == [None]

    def test_not_ready_and_failed_are_counted_without_raising(self, monkeypatch):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001", "sh600002"]})

        def fake_get(code, scale, datalen, require_date):  # noqa: ANN001 - 测试替身
            if code == "sh600000":
                raise DataNotReadyError(code, 240, "2026-12-01", "2026-11-28")
            if code == "sh600001":
                raise RuntimeError("upstream down")
            return _bars()

        monkeypatch.setattr(refresh, "_get_kline", fake_get)
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        report = refresh.run_warmup(("default",), require_date="2026-12-01")
        assert (report.requested, report.ok, report.not_ready, report.failed) == (3, 1, 1, 1)
        assert {problem.status for problem in report.problems} == {"not_ready", "failed"}
        warnings = refresh.warmup_warnings(report)
        assert any("预热未完全成功" in warning for warning in warnings)

    def test_empty_bars_counts_as_failed(self, monkeypatch):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"]})
        monkeypatch.setattr(refresh, "_get_kline", lambda code, scale, datalen, require_date: [])
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        report = refresh.run_warmup(("default",), require_date="2026-12-01")
        assert report.failed == 1
        assert "K 线为空" in report.problems[0].error

    def test_mixed_last_day_distribution_warns(self):
        report = refresh.WarmupReport(enabled=True, executed=True, requested=3, ok=3)
        report.last_day_distribution = {"2026-11-28": 1, "2026-12-01": 2}
        warnings = refresh.warmup_warnings(report)
        assert any("末根日期分布不一致" in warning for warning in warnings)

    def test_main_warmup_report_fields(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"], "large": ["sh600002"]})
        calls: list[tuple] = []

        def fake_get(code, scale, datalen, require_date):  # noqa: ANN001 - 测试替身
            calls.append((code, scale, datalen, require_date))
            return _bars()

        monkeypatch.setattr(refresh, "_get_kline", fake_get)
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))

        rc = refresh.main(
            ["-j", "--warmup", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)]
        )
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["options"]["warmup"] is True
        assert payload["warmup"]["enabled"] is True
        assert payload["warmup"]["executed"] is True
        assert payload["warmup"]["requested"] == 3
        assert payload["warmup"]["ok"] == 3
        assert payload["warmup"]["last_day_distribution"] == {"2026-12-01": 3}
        assert len(calls) == 3
        assert all(call[1:] == (240, 130, "2026-12-01") for call in calls)

    def test_main_warmup_failure_only_warns(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"], "large": ["sh600002"]})
        monkeypatch.setattr(refresh, "_get_kline", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("down")))
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))

        rc = refresh.main(
            ["-j", "--warmup", "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)]
        )
        assert rc == refresh.EXIT_OK  # 预热失败不阻断
        payload = json.loads(capsys.readouterr().out)
        assert payload["warmup"]["failed"] == 3
        assert any("预热未完全成功" in warning for warning in payload["warnings"])


# ═══════════════════════════════════════════════════════════════
# 11. 严格复跑（第九轮：--strict-reproduce）
# ═══════════════════════════════════════════════════════════════


class TestStrictReproduce:
    def _fake_drift_run(self):
        def fake_run(cmd, *, timeout_sec):  # noqa: ANN001 - 测试替身
            if "--update-validation" in cmd:
                return _fake_success(cmd, timeout_sec=timeout_sec)
            return _fake_proc(_summary_json(total_return=-8.0, win_rate=35.7))

        return fake_run

    def _run_main(self, monkeypatch, tmp_path, extra: list[str]) -> int:
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", self._fake_drift_run())
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        return refresh.main(
            [
                "-j",
                "--reproduce",
                *extra,
                "--verify-last-bar",
                "0",
                "--snapshot-sample",
                "0",
                "--report-dir",
                str(tmp_path),
            ]
        )

    def test_non_strict_drift_only_warns(self, monkeypatch, capsys, tmp_path):
        rc = self._run_main(monkeypatch, tmp_path, [])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        reproduce = payload["reproduce"]
        assert reproduce["strict"] is False
        assert reproduce["within_tolerance"] is False
        assert reproduce["ok"] is True  # 非严格：超差只警告
        assert any("超出容差" in warning for warning in reproduce["warnings"])

    def test_strict_drift_exits_1(self, monkeypatch, capsys, tmp_path):
        rc = self._run_main(monkeypatch, tmp_path, ["--strict-reproduce"])
        assert rc == refresh.EXIT_FAILED
        payload = json.loads(capsys.readouterr().out)
        reproduce = payload["reproduce"]
        assert reproduce["strict"] is True
        assert reproduce["within_tolerance"] is False
        assert reproduce["structural_ok"] is True
        assert reproduce["ok"] is False
        assert any("--strict-reproduce" in note for note in payload["notes"])

    def test_strict_identical_metrics_pass(self, monkeypatch, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        rc = refresh.main(
            [
                "-j",
                "--reproduce",
                "--strict-reproduce",
                "--verify-last-bar",
                "0",
                "--snapshot-sample",
                "0",
                "--report-dir",
                str(tmp_path),
            ]
        )
        assert rc == refresh.EXIT_OK

    def test_run_reproduce_strict_semantics(self, monkeypatch, tmp_path):
        monkeypatch.setattr(
            refresh,
            "_run_subprocess",
            lambda cmd, *, timeout_sec: _fake_proc(_summary_json(total_return=-8.0)),
        )
        baseline = json.loads(_summary_json(total_return=-9.35))
        assert (
            refresh.run_reproduce(
                "default", STRATEGIES, baseline, tolerance_pp=0.5, oos_path=tmp_path / "absent.json", strict=False
            ).ok
            is True
        )
        strict = refresh.run_reproduce(
            "default", STRATEGIES, baseline, tolerance_pp=0.5, oos_path=tmp_path / "absent.json", strict=True
        )
        assert strict.ok is False
        assert strict.within_tolerance is False
        assert strict.error == ""

    def test_strict_reproduce_requires_reproduce(self, capsys):
        rc = refresh.main(["--strict-reproduce", "--dry-run"])
        assert rc == refresh.EXIT_GATE
        assert "--reproduce" in capsys.readouterr().err


# ═══════════════════════════════════════════════════════════════
# 12. --official 预设（第九轮）
# ═══════════════════════════════════════════════════════════════


class TestOfficialPreset:
    def test_official_resolves_flags(self):
        args, _pools, _strategies = refresh._parse_cli_args(["--official"])
        assert args.official is True
        assert args.warmup is True
        assert args.reproduce is True
        assert args.strict_reproduce is True
        assert args.verify_last_bar == 5
        assert args.snapshot_sample == 10

    def test_explicit_params_still_override(self):
        args, _pools, _strategies = refresh._parse_cli_args(
            ["--official", "--verify-last-bar", "3", "--reproduce-pool", "large", "--snapshot-sample", "4"]
        )
        assert args.verify_last_bar == 3
        assert args.reproduce_pool == "large"
        assert args.snapshot_sample == 4
        # 预设的三态 flag 仍为开启
        assert (args.warmup, args.reproduce, args.strict_reproduce) == (True, True, True)

    def test_without_official_flags_default_off(self):
        args, _pools, _strategies = refresh._parse_cli_args([])
        assert (args.official, args.warmup, args.reproduce, args.strict_reproduce) == (False, False, False, False)

    @pytest.mark.parametrize("conflict", ["--no-warmup", "--no-reproduce", "--no-strict-reproduce"])
    def test_official_conflict_is_explicit_error(self, conflict, capsys):
        rc = refresh.main(["--official", conflict, "--dry-run"])
        assert rc == refresh.EXIT_GATE
        err = capsys.readouterr().err
        assert "冲突" in err and conflict in err

    def test_official_force_forbidden_outside_dry_run(self, capsys):
        rc = refresh.main(["--official", "--force"])
        assert rc == refresh.EXIT_GATE
        assert "--force" in capsys.readouterr().err

    def test_official_force_allowed_for_dry_run_preview(self, monkeypatch, capsys):
        _freeze(INTRADAY)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"], "large": ["sh600001"]})
        rc = refresh.main(["--official", "--dry-run", "--force", "-j"])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["official"] is True
        assert payload["gate"]["forced"] is True
        assert payload["warmup"]["enabled"] is True
        assert payload["warmup"]["require_date"] is None  # --force 时无 require_date

    def test_official_dry_run_plan(self, monkeypatch, capsys):
        _freeze(TRADING_DAY)
        _patch_pool_codes(
            monkeypatch,
            {"default": ["sh600000", "sh600001", "sh600002"], "large": ["sh600002", "sh600003"]},
        )

        def boom_subprocess(cmd, *, timeout_sec):  # noqa: ANN001 - 不应被调用
            raise AssertionError("dry-run 不应执行子进程")

        def boom_kline(*args, **kwargs):  # noqa: ANN001 - 不应被调用
            raise AssertionError("dry-run 不应真实取 K 线")

        monkeypatch.setattr(refresh, "_run_subprocess", boom_subprocess)
        monkeypatch.setattr(refresh, "_get_kline", boom_kline)

        rc = refresh.main(["--official", "--dry-run", "-j"])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["official"] is True
        assert payload["options"]["warmup"] is True
        assert payload["options"]["reproduce"] is True
        assert payload["options"]["strict_reproduce"] is True
        assert payload["options"]["snapshot_sample"] == 10
        assert payload["warmup"]["enabled"] is True
        assert payload["warmup"]["executed"] is False
        assert payload["warmup"]["requested"] == 4  # 跨池去重
        assert payload["warmup"]["datalen"] == 130
        assert payload["warmup"]["require_date"] == "2026-12-01"
        assert payload["snapshot"]["enabled"] is True
        assert payload["snapshot"]["executed"] is False
        planned = payload["options"]["planned_reproduce_command"]
        assert planned and "--update-validation" not in planned
        assert [run["pool_type"] for run in payload["runs"]] == ["default", "large"]


# ═══════════════════════════════════════════════════════════════
# 13. 数据快照指纹（第九轮：--snapshot-sample）
# ═══════════════════════════════════════════════════════════════


def _snapshot_samples() -> list[refresh.SnapshotSample]:
    return [
        refresh.SnapshotSample(
            pool_type="default",
            code="sh600000",
            last_day="2026-12-01",
            close=10.5,
            source="tencent",
            adjust="qfq",
            ok=True,
        ),
        refresh.SnapshotSample(
            pool_type="large",
            code="sh600519",
            last_day="2026-12-01",
            close=1500.0,
            source="eastmoney",
            adjust="qfq",
            ok=True,
        ),
    ]


class TestSnapshotFingerprint:
    def test_deterministic_and_order_independent(self):
        samples = _snapshot_samples()
        first = refresh.compute_snapshot_fingerprint(samples)
        assert len(first) == refresh.SNAPSHOT_FINGERPRINT_LEN
        assert first == refresh.compute_snapshot_fingerprint(list(reversed(samples)))
        assert refresh.compute_snapshot_fingerprint([]) == ""

    def test_changes_when_data_changes(self):
        first = refresh.compute_snapshot_fingerprint(_snapshot_samples())
        changed = _snapshot_samples()
        changed[0].close = 10.6
        assert refresh.compute_snapshot_fingerprint(changed) != first

    def test_failed_samples_excluded(self):
        samples = _snapshot_samples()
        samples.append(refresh.SnapshotSample(pool_type="default", code="sh600001", ok=False, error="down"))
        assert refresh.compute_snapshot_fingerprint(samples) == refresh.compute_snapshot_fingerprint(
            _snapshot_samples()
        )

    def test_compare_previous_report_change(self, tmp_path):
        previous = tmp_path / "oos_refresh_20261201_160000.json"
        previous.write_text(json.dumps({"snapshot_fingerprint": "oldfingerprint"}), encoding="utf-8")
        comparison = refresh.compare_snapshot_with_previous(
            tmp_path,
            current_report_path=tmp_path / "oos_refresh_20261202_160000.json",
            fingerprint="newfingerprint",
        )
        assert comparison["checked"] is True
        assert comparison["changed"] is True
        assert comparison["previous_report"].endswith(previous.name)
        assert comparison["previous_fingerprint"] == "oldfingerprint"

    def test_compare_without_previous_is_skipped(self, tmp_path):
        comparison = refresh.compare_snapshot_with_previous(
            tmp_path, current_report_path=tmp_path / "current.json", fingerprint="abc"
        )
        assert comparison["checked"] is False
        assert comparison["changed"] is False
        assert "没有上一份" in comparison["reason"]

    def test_main_snapshot_warns_when_previous_differs(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"], "large": ["sh600002"]})
        monkeypatch.setattr(
            refresh,
            "_get_kline",
            lambda code, scale, datalen, require_date: _bars(day="2026-12-01", close=10.0),
        )
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        (tmp_path / "oos_refresh_20261201_120000.json").write_text(
            json.dumps({"snapshot_fingerprint": "oldfingerprint"}), encoding="utf-8"
        )

        rc = refresh.main(["-j", "--snapshot-sample", "1", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["snapshot_fingerprint"]
        assert payload["snapshot"]["complete"] is True
        assert payload["snapshot"]["requested"] == 2  # 每池抽 1 只，跨池去重
        assert payload["snapshot"]["previous"]["checked"] is True
        assert payload["snapshot"]["previous"]["changed"] is True
        assert any("数据快照与上次刷新不同" in warning for warning in payload["warnings"])

    def test_two_consecutive_runs_same_fingerprint(self, monkeypatch, capsys, tmp_path):
        """同一份数据连跑两次：第二份报告与第一份指纹一致 → 不产生"快照不同"警告。"""
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"], "large": ["sh600002"]})
        monkeypatch.setattr(
            refresh,
            "_get_kline",
            lambda code, scale, datalen, require_date: _bars(day="2026-12-01", close=10.0),
        )
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        argv = ["-j", "--snapshot-sample", "1", "--verify-last-bar", "0", "--report-dir", str(tmp_path)]

        assert refresh.main(argv) == refresh.EXIT_OK
        first = json.loads(capsys.readouterr().out)
        assert refresh.main(argv) == refresh.EXIT_OK
        second = json.loads(capsys.readouterr().out)

        assert first["snapshot_fingerprint"] == second["snapshot_fingerprint"]
        assert second["snapshot"]["previous"]["checked"] is True
        assert second["snapshot"]["previous"]["changed"] is False
        assert not any("数据快照与上次刷新不同" in warning for warning in second["warnings"])

    def test_snapshot_disabled_by_zero(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        monkeypatch.setattr(
            refresh, "_get_kline", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("0=关闭"))
        )
        rc = refresh.main(["-j", "--snapshot-sample", "0", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["snapshot_fingerprint"] is None
        assert payload["snapshot"]["enabled"] is False
        assert payload["snapshot"]["executed"] is False

    def test_snapshot_not_collected_on_failed_run(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(
            refresh, "_run_subprocess", lambda cmd, *, timeout_sec: _fake_proc("", returncode=1, stderr="boom")
        )
        monkeypatch.setattr(refresh, "OOS_FILE", tmp_path / "missing.json")
        rc = refresh.main(["-j", "--snapshot-sample", "2", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_FAILED
        payload = json.loads(capsys.readouterr().out)
        assert payload["snapshot_fingerprint"] is None
        assert payload["snapshot"]["executed"] is False
        assert any("跳过数据快照" in note for note in payload["notes"])


# ═══════════════════════════════════════════════════════════════
# 14. 报告字段（第九轮稳定性证据 schema）
# ═══════════════════════════════════════════════════════════════


class TestStabilityReportFields:
    def test_default_report_has_stability_schema(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        rc = refresh.main(["-j", "--snapshot-sample", "0", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["official"] is False
        assert payload["snapshot_fingerprint"] is None
        assert payload["warmup"]["enabled"] is False
        assert payload["warmup"]["executed"] is False
        assert payload["snapshot"]["enabled"] is False
        assert payload["options"]["warmup"] is False
        assert payload["options"]["strict_reproduce"] is False
        assert payload["reproduce"] is None


# ═══════════════════════════════════════════════════════════════
# 15. 财务数据预热（第十轮：--warmup-finance）
# ═══════════════════════════════════════════════════════════════


def _finance_meta(
    *,
    is_degraded: bool = False,
    source: str = "eastmoney",
    actual_periods: int = 4,
    degraded_fields: tuple[str, ...] = (),
) -> SimpleNamespace:
    """模拟 FinanceMeta（只含预热统计用到的字段）。"""
    return SimpleNamespace(
        source=source,
        is_degraded=is_degraded,
        actual_periods=actual_periods,
        degraded_fields=list(degraded_fields),
    )


def _finance_records(n: int = 4) -> list[SimpleNamespace]:
    """模拟非空 FinanceRecord 列表（预热只判空，不读字段）。"""
    return [SimpleNamespace(eps=1.0, roe=10.0) for _ in range(n)]


class TestFinanceWarmupEntry:
    """取数入口必须与 engine._fetch_finance 完全同参，否则预热落在另一个缓存桶。"""

    def test_uses_normalized_code_and_no_keyword_args(self, monkeypatch):
        captured: dict = {}

        def fake_get_finance(*args, **kwargs):  # noqa: ANN001 - 测试替身
            captured["args"] = args
            captured["kwargs"] = kwargs
            return _finance_records(), _finance_meta()

        import data as data_pkg

        monkeypatch.setattr(data_pkg, "get_finance", fake_get_finance)
        records, _meta = refresh._get_finance("sh600000")
        # 引擎调用形态：get_finance(normalize_finance_code(code))
        # → 只传归一化后的大写代码；不传 periods/use_cache（用默认值 = 引擎同参）
        assert captured["args"] == ("SH600000",)
        assert captured["kwargs"] == {}
        assert len(records) == 4

    def test_normalizes_lowercase_twelve_digit_codes(self, monkeypatch):
        """normalize_finance_code 会补交易所前缀并大写（与引擎同源 helper）。"""
        captured: dict = {}

        def fake_get_finance(*args, **kwargs):  # noqa: ANN001 - 测试替身
            captured["args"] = args
            return _finance_records(), _finance_meta()

        import data as data_pkg

        monkeypatch.setattr(data_pkg, "get_finance", fake_get_finance)
        refresh._get_finance("600000")
        assert captured["args"] == ("SH600000",)


class TestFinanceWarmupPlan:
    def test_plan_counts_dedup_across_pools_without_fetching(self, monkeypatch):
        _patch_pool_codes(
            monkeypatch,
            {"default": ["sh600000", "sh600001", "sh600002"], "large": ["sh600001", "sh600003"]},
        )

        def boom(*args, **kwargs):  # noqa: ANN001 - dry-run 不应取数
            raise AssertionError("plan_finance_warmup 不应调用 get_finance")

        monkeypatch.setattr(refresh, "_get_finance", boom)
        plan = refresh.plan_finance_warmup(("default", "large"))
        assert plan.enabled is True
        assert plan.executed is False
        assert plan.requested == 4  # 跨池按代码去重
        assert plan.per_pool_requested == {"default": 3, "large": 2}
        assert plan.codes_source == {"default": "mock:default", "large": "mock:large"}


class TestFinanceWarmupExecution:
    def test_ok_degraded_failed_classification_and_stats(self, monkeypatch):
        _patch_pool_codes(
            monkeypatch,
            {"default": ["sh600000", "sh600001", "sh600002"], "large": ["sh600003"]},
        )

        def fake_get_finance(code):  # noqa: ANN001 - 测试替身
            if code == "sh600000":
                return _finance_records(4), _finance_meta()
            if code == "sh600001":
                return _finance_records(2), _finance_meta(is_degraded=True, degraded_fields=("roe",))
            if code == "sh600002":
                return [], _finance_meta(actual_periods=0)  # 空 records 无异常 → 降级
            raise RuntimeError("upstream down")

        monkeypatch.setattr(refresh, "_get_finance", fake_get_finance)
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)

        report = refresh.run_finance_warmup(
            {"default": ["sh600000", "sh600001", "sh600002"], "large": ["sh600003"]},
            timeout_sec=30,
        )
        assert report.enabled is True
        assert report.executed is True
        # 三分互斥：requested = ok + degraded + failed
        assert (report.requested, report.ok, report.degraded, report.failed) == (4, 1, 2, 1)
        assert report.duration_sec >= 0
        assert report.per_pool_requested == {"default": 3, "large": 1}
        assert len(report.problems) == 3
        assert {problem.status for problem in report.problems} == {"degraded", "failed"}
        degraded = [problem for problem in report.problems if problem.status == "degraded"]
        assert {problem.code for problem in degraded} == {"sh600001", "sh600002"}
        failed = [problem for problem in report.problems if problem.status == "failed"]
        assert failed[0].code == "sh600003"
        assert "upstream down" in failed[0].error
        assert failed[0].pools == ["large"]

    def test_missing_parallel_result_counts_as_failed(self, monkeypatch):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"]})
        monkeypatch.setattr(refresh, "_get_finance", lambda code: (_finance_records(), _finance_meta()))
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", lambda items, fetch_fn, *, label="", timeout=60.0: {})
        report = refresh.run_finance_warmup({"default": ["sh600000", "sh600001"]})
        assert report.failed == 2
        assert all("未返回结果" in problem.error for problem in report.problems)

    def test_empty_codes_is_executed_noop(self, monkeypatch):
        monkeypatch.setattr(refresh, "_get_finance", lambda code: (_finance_records(), _finance_meta()))
        report = refresh.run_finance_warmup({})
        assert report.requested == 0
        assert report.executed is True
        assert report.duration_sec == 0.0

    def test_warning_only_on_degraded_or_failed(self):
        clean = refresh.FinanceWarmupReport(enabled=True, executed=True, requested=2, ok=2)
        assert refresh.finance_warmup_warnings(clean) == []
        assert refresh.finance_warmup_warnings(None) == []
        assert refresh.finance_warmup_warnings(refresh.FinanceWarmupReport(enabled=False)) == []

        degraded = refresh.FinanceWarmupReport(enabled=True, executed=True, requested=2, ok=1, degraded=1, failed=0)
        warnings = refresh.finance_warmup_warnings(degraded)
        assert len(warnings) == 1
        assert "财务预热未完全成功" in warnings[0]
        assert "requested 2 / ok 1 / 降级 1 / 失败 0" in warnings[0]
        assert "可能跨运行漂移" in warnings[0]


class TestFinanceWarmupCLI:
    def test_default_off_without_official(self):
        args, _pools, _strategies = refresh._parse_cli_args([])
        assert args.warmup_finance is False

    def test_official_enables_finance_by_default(self):
        args, _pools, _strategies = refresh._parse_cli_args(["--official"])
        assert args.warmup_finance is True

    def test_explicit_finance_flag_without_official(self):
        args, _pools, _strategies = refresh._parse_cli_args(["--warmup-finance"])
        assert args.warmup_finance is True
        assert args.warmup is False  # 两开关独立：K 线预热不被连带开启

    def test_explicit_no_finance_keeps_kline_warmup(self):
        args, _pools, _strategies = refresh._parse_cli_args(["--warmup", "--no-warmup-finance"])
        assert args.warmup is True
        assert args.warmup_finance is False

    def test_official_conflict_with_no_warmup_finance_is_error(self, capsys):
        rc = refresh.main(["--official", "--no-warmup-finance", "--dry-run"])
        assert rc == refresh.EXIT_GATE
        err = capsys.readouterr().err
        assert "冲突" in err and "--no-warmup-finance" in err


class TestFinanceWarmupMainFlow:
    def _run_main(self, monkeypatch, tmp_path, extra: list[str], run=None) -> int:
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success if run is None else run)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        return refresh.main(
            ["-j", *extra, "--verify-last-bar", "0", "--snapshot-sample", "0", "--report-dir", str(tmp_path)]
        )

    def test_official_order_kline_then_finance_then_pools(self, monkeypatch, capsys, tmp_path):
        _patch_pool_codes(
            monkeypatch,
            {"default": ["sh600000", "sh600001"], "large": ["sh600001", "sh600002"]},
        )
        events: list[tuple[str, str]] = []

        def fake_kline(code, scale, datalen, require_date):  # noqa: ANN001 - 测试替身
            events.append(("kline", code))
            return _bars()

        def fake_finance(code):  # noqa: ANN001 - 测试替身
            events.append(("finance", code))
            return _finance_records(), _finance_meta()

        def fake_run(cmd, *, timeout_sec):  # noqa: ANN001 - 测试替身
            events.append(("pools", _pool_arg(cmd)))
            return _fake_success(cmd, timeout_sec=timeout_sec)

        monkeypatch.setattr(refresh, "_get_kline", fake_kline)
        monkeypatch.setattr(refresh, "_get_finance", fake_finance)
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        monkeypatch.setattr(refresh, "_run_subprocess", fake_run)

        rc = self._run_main(monkeypatch, tmp_path, ["--official"], run=fake_run)
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)

        kinds = [kind for kind, _ in events]
        first_pool = kinds.index("pools")
        # 顺序：K 线预热 → 财务预热 → 正式跑池（财务预热必须在 K 线之后）
        assert kinds[:first_pool] == ["kline"] * 3 + ["finance"] * 3
        # 正式两池 + 复跑第 3 次（--official 含 --reproduce，不写 JSON）都在预热之后
        assert kinds[first_pool:] == ["pools", "pools", "pools"]

        finance = payload["warmup"]["finance"]
        assert payload["options"]["warmup_finance"] is True
        assert finance["enabled"] is True
        assert finance["executed"] is True
        assert finance["phase"] == "after_kline_before_pools"
        assert (finance["requested"], finance["ok"], finance["degraded"], finance["failed"]) == (3, 3, 0, 0)
        assert set(finance["per_pool_requested"]) == {"default", "large"}
        assert [code for kind, code in events if kind == "finance"] == ["sh600000", "sh600001", "sh600002"]

    def test_finance_failure_warns_but_does_not_block(self, monkeypatch, capsys, tmp_path):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000", "sh600001"], "large": ["sh600002"]})
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)

        def boom(code):  # noqa: ANN001 - 全失败
            raise RuntimeError("finance upstream down")

        monkeypatch.setattr(refresh, "_get_finance", boom)
        rc = self._run_main(monkeypatch, tmp_path, ["--warmup-finance"])
        assert rc == refresh.EXIT_OK  # 财务预热失败不阻断主流程
        payload = json.loads(capsys.readouterr().out)
        finance = payload["warmup"]["finance"]
        assert finance["enabled"] is True
        assert (finance["requested"], finance["ok"], finance["degraded"], finance["failed"]) == (3, 0, 0, 3)
        assert any("财务预热未完全成功" in warning for warning in payload["warnings"])
        assert any("缺失财务数据的策略（如 balanced）可能跨运行漂移" in warning for warning in payload["warnings"])

    def test_warmup_alone_does_not_touch_finance(self, monkeypatch, capsys, tmp_path):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"], "large": ["sh600001"]})
        monkeypatch.setattr(refresh, "_get_kline", lambda *args, **kwargs: _bars())
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)

        def boom(code):  # noqa: ANN001 - 旧的 --warmup 不应触发财务预热
            raise AssertionError("--warmup 语义不变：仍只预热 K 线")

        monkeypatch.setattr(refresh, "_get_finance", boom)
        rc = self._run_main(monkeypatch, tmp_path, ["--warmup"])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["options"]["warmup"] is True
        assert payload["options"]["warmup_finance"] is False
        assert payload["warmup"]["finance"]["enabled"] is False
        assert payload["warmup"]["ok"] == 2

    def test_finance_warmup_independent_of_kline(self, monkeypatch, capsys, tmp_path):
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"], "large": ["sh600001"]})
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)

        def boom_kline(*args, **kwargs):  # noqa: ANN001 - 未开 --warmup 不应取 K 线
            raise AssertionError("未开 --warmup 不应预热 K 线")

        monkeypatch.setattr(refresh, "_get_kline", boom_kline)
        monkeypatch.setattr(refresh, "_get_finance", lambda code: (_finance_records(), _finance_meta()))
        rc = self._run_main(monkeypatch, tmp_path, ["--warmup-finance"])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["options"]["warmup"] is False
        assert payload["warmup"]["enabled"] is False
        assert payload["warmup"]["finance"]["enabled"] is True
        assert payload["warmup"]["finance"]["executed"] is True
        assert payload["warmup"]["finance"]["ok"] == 2

    def test_finance_markdown_line_and_report_file(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"], "large": ["sh600001"]})
        monkeypatch.setattr(refresh, "_get_finance", lambda code: (_finance_records(), _finance_meta()))
        monkeypatch.setattr(refresh, "_parallel_fetch_dict", _fake_parallel)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))

        rc = refresh.main(
            [
                "--warmup-finance",
                "--verify-last-bar",
                "0",
                "--snapshot-sample",
                "0",
                "--report-dir",
                str(tmp_path),
            ]
        )
        assert rc == refresh.EXIT_OK
        out = capsys.readouterr().out
        assert "财务预热：requested 2 / ok 2 / 降级 0 / 失败 0" in out

        report = json.loads(next(tmp_path.glob("oos_refresh_*.json")).read_text(encoding="utf-8"))
        finance = report["warmup"]["finance"]
        assert finance["executed"] is True
        assert finance["requested"] == 2
        assert len(finance["problems"]) == 0
        assert report["options"]["warmup_finance"] is True


class TestFinanceWarmupDryRun:
    def test_official_dry_run_plans_finance_without_fetching(self, monkeypatch, capsys):
        _freeze(TRADING_DAY)
        _patch_pool_codes(
            monkeypatch,
            {"default": ["sh600000", "sh600001", "sh600002"], "large": ["sh600002", "sh600003"]},
        )

        def boom(*args, **kwargs):  # noqa: ANN001 - dry-run 不应取数
            raise AssertionError("dry-run 不应真实取财务/K 线数据")

        monkeypatch.setattr(refresh, "_get_finance", boom)
        monkeypatch.setattr(refresh, "_get_kline", boom)
        monkeypatch.setattr(refresh, "_run_subprocess", boom)

        rc = refresh.main(["--official", "--dry-run", "-j"])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        assert payload["official"] is True
        assert payload["options"]["warmup_finance"] is True
        finance = payload["warmup"]["finance"]
        assert finance["enabled"] is True
        assert finance["executed"] is False
        assert finance["requested"] == 4  # 跨池按代码去重
        assert finance["per_pool_requested"] == {"default": 3, "large": 2}
        assert finance["phase"] == "after_kline_before_pools"

    def test_official_dry_run_progress_mentions_finance(self, monkeypatch, capsys):
        _freeze(TRADING_DAY)
        _patch_pool_codes(monkeypatch, {"default": ["sh600000"], "large": ["sh600001"]})
        rc = refresh.main(["--official", "--dry-run", "-j"])
        assert rc == refresh.EXIT_OK
        captured = capsys.readouterr()
        assert "财务预热（计划）" in captured.err
        assert "engine._fetch_finance" in captured.err

    def test_default_report_includes_finance_schema(self, monkeypatch, capsys, tmp_path):
        _freeze(TRADING_DAY)
        monkeypatch.setattr(refresh, "_run_subprocess", _fake_success)
        monkeypatch.setattr(refresh, "OOS_FILE", _write_oos(tmp_path / "oos.json", _oos_payload()))
        rc = refresh.main(["-j", "--snapshot-sample", "0", "--verify-last-bar", "0", "--report-dir", str(tmp_path)])
        assert rc == refresh.EXIT_OK
        payload = json.loads(capsys.readouterr().out)
        finance = payload["warmup"]["finance"]
        assert set(finance) >= {
            "enabled",
            "executed",
            "requested",
            "ok",
            "degraded",
            "failed",
            "duration_sec",
            "problems",
        }
        assert finance["enabled"] is False
        assert payload["options"]["warmup_finance"] is False
