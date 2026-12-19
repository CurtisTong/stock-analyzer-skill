"""时间样本外（walk-forward 训练选参 + 冻结测试）证据读写与门禁测试。

背景：跨池核验 (`cross_pool_verified`) 不能证明时间样本外表现，策略此前全部
保持 in_sample。本文件锁定新增的时间 OOS 证据闭环：

1. 只有 ``--train-weights`` 模式、>=3 个互不重叠有效窗口、实际入池 >=30 只、
   指标可由逐窗 ``oos_returns`` 复算且收益/胜率/夏普达标，才允许
   ``time_oos_verified=True`` 与 ``validation_status=oos_verified``；
2. 手写顶层 ``time_oos_verified``/``oos_verified`` 或篡改汇总指标会被拒绝；
3. 证据超过 TTL 自动失效；跨池写入保留已有 time_oos 证据并重新复核。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from strategies import oos_validation as ov


@pytest.fixture(autouse=True)
def _isolate_oos(tmp_path):
    backup = ov.OOS_FILE
    ov.OOS_FILE = tmp_path / "strategy_oos_validation.json"
    yield
    ov.OOS_FILE = backup


def _codes(n: int = 35, start: int = 0) -> list[str]:
    return [f"sh{600000 + start + i}" for i in range(n)]


def _windows(n: int = 3) -> list[dict]:
    windows = []
    for i in range(n):
        start = f"2026-0{i + 1}-01"
        end = f"2026-0{i + 1}-20"
        train_end = f"2025-12-2{min(i + 1, 9)}"
        returns = [1.0, 0.8, 1.2] if i == 0 else [0.9, 1.1, 0.7]
        windows.append(
            {
                "window": i,
                "status": "ok",
                "train_start_date": "2025-09-01",
                "train_end_date": train_end,
                "test_start_date": start,
                "test_end_date": end,
                "selected_trial": "baseline",
                "selected_weights": {"quality": 0.5, "valuation": 0.5},
                "oos_total_return_pct": round(ov._compound_return_pct(returns), 2),
                "oos_returns": returns,
                "oos_date_range": {"start": start, "end": end},
            }
        )
    return windows


def _result(*, windows=None, codes=None, status="complete") -> dict:
    windows = windows if windows is not None else _windows()
    codes = codes if codes is not None else _codes()
    all_returns = [r for w in windows for r in (w.get("oos_returns") or [])]
    return {
        "config": {
            "strategy_name": "balanced",
            "train_days": 120,
            "test_days": 60,
            "n_windows": len(windows),
            "top_n": 5,
            "holding_days": 5,
            "eval_end_date": None,
            "train_weights": True,
        },
        "weight_selection": {"status": status},
        "n_valid_windows": sum(1 for w in windows if w.get("status") == "ok"),
        "oos_total_return_pct": round(ov._compound_return_pct(all_returns), 2) if all_returns else 0.0,
        "oos_win_rate_pct": (
            round(sum(1 for r in all_returns if r > 0) / len(all_returns) * 100, 1) if all_returns else 0.0
        ),
        "oos_sharpe": round(ov._time_oos_sharpe(all_returns, 5), 2) if all_returns else 0.0,
        "oos_max_drawdown_pct": 1.5,
        "errors": [],
        "effective_universe_codes": codes,
        "effective_universe_size": len(codes),
        "min_window_universe_size": len(codes),
        "windows": windows,
    }


def _evidence(**kwargs) -> dict:
    return ov.build_time_oos_evidence(_result(**kwargs), pool_type="large")


class TestEvaluateTimeOos:
    def test_valid_evidence_passes(self):
        ev = _evidence()
        status, note = ov.evaluate_time_oos(ev, now=datetime.fromisoformat(ev["validated_at"]))
        assert status == "time_oos_verified"
        assert "时间样本外验证通过" in note
        assert "3 个滚动窗口" in note

    @pytest.mark.parametrize(
        "mutate,keyword",
        [
            (lambda e: e["config"].update(train_weights=False), "训练选参"),
            (lambda e: e.update(weight_selection_status="partial"), "complete"),
            (lambda e: e.update(n_valid_windows=2), "不足"),
            (lambda e: e.update(oos_total_return_pct=99.0), "复算不一致"),
            (lambda e: e.update(oos_win_rate_pct=10.0), "复算不一致"),
            (lambda e: e["windows"][1].update(test_start_date=e["windows"][0]["test_end_date"]), "重叠"),
            (lambda e: e.update(effective_universe_codes=_codes(10), effective_universe_size=10), "不足"),
            (lambda e: e.update(universe_fingerprint="badfp"), "指纹"),
            (lambda e: e.update(errors=["window 2: oos_error"]), "错误"),
        ],
    )
    def test_tampered_or_incomplete_evidence_rejected(self, mutate, keyword):
        ev = _evidence()
        mutate(ev)
        status, note = ov.evaluate_time_oos(ev, now=datetime.fromisoformat(ev["validated_at"]))
        assert status == "in_sample"
        assert keyword in note

    def test_stale_evidence_rejected(self):
        ev = _evidence()
        now = datetime.fromisoformat(ev["validated_at"]) + timedelta(days=120)
        status, note = ov.evaluate_time_oos(ev, now=now)
        assert status == "in_sample" and "过期" in note

    def test_negative_oos_return_fails_threshold(self):
        ev = _evidence()
        # 逐窗收益为负但汇总字段保持一致：应因门槛被拒，而非复算不一致
        for w in ev["windows"]:
            w["oos_returns"] = [-1.0, -0.5, -0.8]
        all_r = [r for w in ev["windows"] for r in w["oos_returns"]]
        ev["oos_total_return_pct"] = round(ov._compound_return_pct(all_r), 2)
        ev["oos_win_rate_pct"] = 0.0
        ev["oos_sharpe"] = round(ov._time_oos_sharpe(all_r, 5), 2)
        status, note = ov.evaluate_time_oos(ev, now=datetime.fromisoformat(ev["validated_at"]))
        assert status == "in_sample"
        assert "门槛未通过" in note


class TestSaveTimeOosEvidence:
    def test_save_promotes_status_and_note(self):
        ev = _evidence()
        record = ov.save_time_oos_result("balanced", ev)
        assert record["time_oos_verified"] is True
        assert record["validation_status"] == "oos_verified"
        assert "时间样本外验证通过" in record["validation_note"]
        loaded = ov.load_oos_overrides()["balanced"]
        assert loaded["validation_status"] == "oos_verified"
        assert loaded["time_oos_verified"] is True
        assert loaded["cross_pool_verified"] is False
        assert loaded["time_oos"]["n_valid_windows"] == 3

    def test_failed_evidence_records_but_stays_in_sample(self):
        ev = _evidence(status="partial")
        record = ov.save_time_oos_result("balanced", ev)
        assert record["validation_status"] == "in_sample"
        assert record["time_oos_verified"] is False
        assert "complete" in record["validation_note"]

    def test_handwritten_top_level_flags_ignored(self):
        ov.OOS_FILE.write_text(
            json.dumps(
                {
                    "balanced": {
                        "validation_status": "oos_verified",
                        "time_oos_verified": True,
                        "cross_pool_verified": True,
                        "time_oos": _evidence(),
                    }
                }
            ),
            encoding="utf-8",
        )
        # 即使带 time_oos 证据，顶层手写状态与重算结果一致时才会被接受；
        # 但手写证据无法绕过 evaluate_time_oos 的逐窗复算。
        tampered = _evidence()
        tampered["oos_total_return_pct"] = 123.0
        ov.OOS_FILE.write_text(json.dumps({"balanced": {"time_oos": tampered}}), encoding="utf-8")
        from strategies import get_validation

        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert v["time_oos_verified"] is False

    def test_cross_pool_write_preserves_time_oos_evidence(self):
        ov.save_time_oos_result("balanced", _evidence())
        codes = _codes(30)
        ov.save_oos_result(
            "balanced",
            win_rate_pct=60.0,
            n_stocks=30,
            total_return_pct=5.0,
            pool_type="default",
            universe_fingerprint=ov.universe_fingerprint(codes),
            effective_universe_codes=codes,
        )
        loaded = ov.load_oos_overrides()["balanced"]
        assert loaded["time_oos_verified"] is True
        assert loaded["validation_status"] == "oos_verified"
        assert loaded["cross_pool_verified"] is False


class TestOosTimeRefreshScript:
    def test_dry_run_builds_walk_forward_train_weights_command(self, capsys):
        from dev import oos_time_refresh as otr

        rc = otr.main(
            [
                "--codes",
                "sh600519,sz000001",
                "--strategies",
                "balanced,growth_momentum",
                "--pool-type",
                "large",
                "--dry-run",
                "-j",
            ]
        )
        assert rc == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["dry_run"] and payload["code_count"] == 2
        assert len(payload["commands"]) == 2
        for cmd in payload["commands"]:
            joined = " ".join(cmd)
            assert "--walk-forward" in joined and "--train-weights" in joined
            assert "--train-days" in joined and "--test-days" in joined and "--n-windows" in joined

    def test_run_strategy_records_valid_evidence(self, monkeypatch, capsys):
        from dev import oos_time_refresh as otr

        payload = _result()
        payload["disclaimer"] = "test"

        class _Proc:
            returncode = 0
            stdout = json.dumps(payload)
            stderr = ""

        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return _Proc()

        monkeypatch.setattr(otr.subprocess, "run", fake_run)
        codes = _codes(35)
        rc = otr.main(
            [
                "--codes",
                ",".join(codes),
                "--strategies",
                "balanced",
                "--force",
                "-j",
            ]
        )
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is True
        row = out["results"][0]
        assert row["strategy"] == "balanced"
        assert row["time_oos_verified"] is True
        assert row["validation_status"] == "oos_verified"
        assert calls and "--train-weights" in calls[0]
        assert ov.OOS_FILE.exists()
        data = json.loads(ov.OOS_FILE.read_text(encoding="utf-8"))
        assert data["balanced"]["time_oos_verified"] is True

    def test_run_strategy_failure_does_not_write(self, monkeypatch, capsys):
        from dev import oos_time_refresh as otr

        class _Proc:
            returncode = 1
            stdout = json.dumps({"error": "no_data"})
            stderr = "失败"

        monkeypatch.setattr(otr.subprocess, "run", lambda cmd, **kwargs: _Proc())
        rc = otr.main(
            [
                "--codes",
                ",".join(_codes(35)),
                "--strategies",
                "balanced",
                "--force",
                "-j",
            ]
        )
        assert rc == 1
        out = json.loads(capsys.readouterr().out)
        assert out["ok"] is False and "error" in out["results"][0]
        assert not ov.OOS_FILE.exists()

    def test_gate_rejects_trading_day_intraday(self, monkeypatch):
        from dev import oos_time_refresh as otr

        monkeypatch.setattr(otr, "after_close_require_date", lambda scale: None)
        monkeypatch.setattr(otr, "market_now", lambda: datetime(2026, 12, 1, 10, 0))
        monkeypatch.setattr(otr, "is_trading_day", lambda d: True)
        args = otr._parse_args(["--dry-run"])
        args.dry_run = False
        ok, msg = otr._gate(args)
        assert not ok and "盘中" in msg


class TestBuildTimeOosEvidence:
    def test_build_shape(self):
        result = _result()
        ev = ov.build_time_oos_evidence(result, pool_type="large", validated_at="2026-12-19T10:00:00")
        assert ev["pool_type"] == "large"
        assert ev["validated_at"] == "2026-12-19T10:00:00"
        assert ev["n_windows"] == 3 and ev["n_valid_windows"] == 3
        assert ev["config"]["train_weights"] is True
        assert ev["effective_universe_size"] == 35
        assert ev["universe_fingerprint"] == ov.universe_fingerprint(_codes())
        assert len(ev["windows"]) == 3
        assert ev["windows"][0]["oos_returns"]

    def test_missing_effective_codes_fails_gate(self):
        result = _result()
        result["effective_universe_codes"] = []
        result["effective_universe_size"] = 0
        result["min_window_universe_size"] = 0
        status, note = ov.evaluate_time_oos(ov.build_time_oos_evidence(result))
        assert status == "in_sample" and "不足" in note
