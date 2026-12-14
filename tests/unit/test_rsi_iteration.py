"""RSI 自我迭代闭环回归（2026-12-02 初版；2026-12-03 增强对账）。

锁定：
1. 同一份合成 fixture → 同一组决策（状态/模式/hash），代码改动导致漂移即失败；
2. 自动报告的关键结论必须由 acceptance 驱动：q>0.1 不得写「q<0.1」，H1 为负
   不得写「贴近下沿」，环境档有负值不得写「三档均正」；
3. 缺快照是友好错误（rc=2 + 可执行提示），不是 traceback；
4. record↔rsi.yaml 的 applied 配置必须对账，漂移即 exit 1；
5. **严格对账**：数值/参数/建议/待办/证据/配置指纹/分池明细的篡改必须被
   `--check --strict` 抓出；参数从记录恢复，CLI 显式参数只能「断言一致」；
6. **多池独立**：同一快照重复、或股票宇宙 Jaccard ≥ 0.8，必须拒绝；
7. **零效果不放行**：评分门槛两臂完全相同（arms_identical）判 insufficient。
"""

from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path

import pytest

import rsi_event_study as es
import rsi_iteration as it
import rsi_score_backtest as sb
from rsi_evidence import EvidenceError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "synthetic_bars.json.gz"
CORE = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "baostock_core.json.gz"
EXTENDED = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "baostock_extended.json.gz"
EXPECTED = json.loads((FIXTURE.parent / "synthetic_decision.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fixture_record():
    return it.run_evidence(FIXTURE, source="synthetic-fixture", bundled=True)


class TestFixtureDecision:
    def test_matches_expected_contract(self, fixture_record):
        assert fixture_record["evidence"]["sha256"] == EXPECTED["fixture_sha256"]
        assert fixture_record["evidence"]["n_stocks"] == EXPECTED["n_stocks"]
        assert fixture_record["evidence"]["n_bars"] == EXPECTED["n_bars"]
        assert fixture_record["evidence"]["n_bars_total"] == EXPECTED["n_bars_total"]
        for key, want in EXPECTED["hypotheses"].items():
            got = fixture_record["hypotheses"][key]
            assert got["status"] == want["status"], key
            assert got["mode"] == want["mode"], key
        assert fixture_record["scoring_gate"]["status"] == EXPECTED["scoring_status"]
        assert fixture_record["scoring_gate"]["recommendation"] == EXPECTED["scoring_recommendation"]

    def test_record_contains_required_sections(self, fixture_record):
        assert fixture_record["schema_version"] == it.RECORD_SCHEMA_VERSION
        assert fixture_record["applied"] == it._applied()
        assert fixture_record["pending_action"] is False
        assert fixture_record["pending_actions"] == {}
        assert fixture_record["history"] == []
        assert fixture_record["git"]["commit"]
        assert fixture_record["config"] == it._config_fingerprint()
        assert fixture_record["evidence"]["universe_fingerprint"]
        assert fixture_record["evidence"]["codes"]
        # 参数是唯一复现来源：8 个键必须齐全
        assert set(it._PARAM_KEYS) <= set(fixture_record["evidence"]["params"])
        # 时间分段验证与 dirty 追溯字段
        assert fixture_record["scoring_gate"]["time_split"]["split_day"] == "2025-08-01"
        assert fixture_record["scoring_gate"]["time_split"]["h2_status"] in {"pass", "fail", "insufficient"}
        assert "patch_sha256" in fixture_record["git"]


class TestReportTruthfulness:
    def test_key_findings_follow_acceptance(self):
        bars = es.load_bars_offline(FIXTURE)
        env, _ = es.replay_environment(bars[es.INDEX_CODE]["rows"])
        study = es.build_study(bars, env)
        es._CTX["base"] = study["base"]
        result = es.analyze(study, (1, 3, 5, 10, 20), "2025-08-01")
        acceptance = es.judge_acceptance(result)
        text = "\n".join(es._key_findings(result, acceptance))

        assert "未通过" in text
        assert "q=0.721<0.1" not in text
        assert "n=75" not in text
        assert "三档均为正" not in text
        assert "存在非正档" in text
        assert "+nan" not in text

    def test_cli_writes_valid_reproduce_command_and_report(self, tmp_path, capsys):
        out_md = tmp_path / "rsi.md"
        out_json = tmp_path / "rsi.json"
        rc = es.main(
            [
                "--bars-json",
                str(FIXTURE),
                "--out-md",
                str(out_md),
                "--out-json",
                str(out_json),
            ]
        )
        assert rc == 0
        report = out_md.read_text(encoding="utf-8")
        assert "--bars-json" in report and str(FIXTURE) in report
        assert "--bars-json online:" not in report
        assert "q=0.721<0.1" not in report
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["meta"]["snapshot_sha256"] == EXPECTED["fixture_sha256"]
        assert all(row["status"] in {"pass", "fail", "insufficient", "no_data"} for row in payload["acceptance"])


class TestEvidenceErrors:
    def test_missing_snapshot_raises_evidence_error(self, tmp_path):
        with pytest.raises(EvidenceError, match="不存在"):
            it.run_evidence(tmp_path / "nope.json")

    def test_event_study_cli_missing_snapshot_is_friendly(self, tmp_path, capsys):
        rc = es.main(["--bars-json", str(tmp_path / "nope.json"), "--out-md", str(tmp_path / "x.md")])
        assert rc == 2
        err = capsys.readouterr().err
        assert "不存在" in err
        assert "Traceback" not in err


class TestCheckRecord:
    def test_record_only_check_passes_with_warning(self, fixture_record):
        errors, warnings = it.check_record(fixture_record)
        assert errors == []
        assert any("未提供证据快照" in w for w in warnings)

    def test_strict_without_snapshot_fails(self, fixture_record):
        errors, _ = it.check_record(fixture_record, strict=True)
        assert any("--strict" in e for e in errors)

    def test_config_drift_detected(self, fixture_record, monkeypatch):
        cfg = it.get_rsi_config()
        cfg["scoring"]["enabled"] = not cfg["scoring"]["enabled"]
        monkeypatch.setattr(it, "get_rsi_config", lambda: cfg)
        errors, _ = it.check_record(fixture_record)
        assert any("applied.scoring_enabled" in e for e in errors)
        assert any("config.rsi" in e for e in errors)

    def test_config_fingerprint_tamper_detected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["config"]["rsi"] = "0" * 12
        errors, _ = it.check_record(bad)
        assert any("config.rsi" in e for e in errors)

    def test_numeric_tamper_detected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["hypotheses"]["div_bot"]["excess_pp"] = 999.0
        errors, _ = it.check_record(bad, snapshot_path=FIXTURE, strict=True)
        assert any("excess_pp" in e for e in errors)

    def test_params_tamper_detected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["evidence"]["params"]["warmup"] = 1
        errors, _ = it.check_record(bad, snapshot_path=FIXTURE, strict=True)
        assert errors

    def test_recommendations_tamper_detected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["recommendations"]["scoring_enabled"] = "enable_candidate"
        errors, _ = it.check_record(bad, snapshot_path=FIXTURE, strict=True)
        assert any("pending_action" in e for e in errors)

    def test_pending_action_tamper_detected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["pending_action"] = True
        errors, _ = it.check_record(bad)
        assert any("pending_action" in e for e in errors)

    def test_evidence_removed_rejected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad.pop("evidence")
        errors, _ = it.check_record(bad)
        assert any("evidence" in e for e in errors)

    def test_missing_history_rejected(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad.pop("history")
        errors, _ = it.check_record(bad)
        assert any("history" in e for e in errors)

    def test_cli_param_override_mismatch_detected(self, fixture_record):
        errors, _ = it.check_record(fixture_record, snapshot_path=FIXTURE, strict=True, params={"warmup": 50})
        assert any("参数覆盖与记录不一致" in e for e in errors)

    def test_non_default_params_record_roundtrips(self):
        """核心修复：参数从记录恢复，非默认参数生成的记录必须能通过严格复核。"""
        record = it.run_evidence(FIXTURE, warmup=50, split_day="2024-06-01", source="synthetic-fixture", bundled=True)
        errors, warnings = it.check_record(record, snapshot_path=FIXTURE, strict=True)
        assert errors == [], errors
        # 本地/CI 工作区是否 dirty 不影响参数往返；只允许 dirty 提示
        assert all("dirty" in w for w in warnings)


class TestIterationCli:
    def test_fixture_run_writes_artifacts(self, tmp_path):
        out_md = tmp_path / "iter.md"
        out_json = tmp_path / "iter.json"
        rc = it.main(["--fixture", "--out-md", str(out_md), "--out-json", str(out_json)])
        assert rc == 0
        assert out_md.is_file() and out_json.is_file()
        assert "RSI 自我迭代决策记录" in out_md.read_text(encoding="utf-8")

    def test_check_fixture_strict_matches_record(self):
        record = FIXTURE.parent / "synthetic_record.json"
        assert it.main(["--check", "--fixture", "--strict", "--record", str(record)]) == 0

    def test_check_rejects_config_drift(self, fixture_record, monkeypatch):
        cfg = it.get_rsi_config()
        cfg["scoring"]["enabled"] = not cfg["scoring"]["enabled"]
        monkeypatch.setattr(it, "get_rsi_config", lambda: cfg)
        assert it.check_record(fixture_record)[0]

    def test_check_strict_without_snapshot_returns_2(self, tmp_path):
        record = FIXTURE.parent / "synthetic_record.json"
        assert it.main(["--check", "--strict", "--record", str(record)]) == 2

    def test_reproduce_command_carries_params(self, fixture_record):
        command = it._reproduce_command(fixture_record)
        assert "--warmup 70" in command
        assert "--hold 1,3,5,10,20" in command
        assert "--split-day 2025-08-01" in command


class TestSnapshotSidecar:
    def test_dump_bars_writes_sha256_sidecar(self, tmp_path):
        dump = tmp_path / "bars.json"
        rc = es.main(
            [
                "--bars-json",
                str(FIXTURE),
                "--dump-bars",
                str(dump),
                "--out-md",
                str(tmp_path / "r.md"),
                "--out-json",
                str(tmp_path / "r.json"),
            ]
        )
        assert rc == 0
        sidecar = tmp_path / "bars.json.sha256"
        assert sidecar.is_file()
        assert sidecar.read_text(encoding="utf-8").strip() == it.sha256_file(dump)

    def test_sha256_mismatch_returns_3(self, tmp_path):
        rc = es.main(
            [
                "--bars-json",
                str(FIXTURE),
                "--sha256",
                "0" * 64,
                "--out-md",
                str(tmp_path / "r.md"),
            ]
        )
        assert rc == 3


class TestMultiPool:
    def test_aggregate_status_rules(self):
        assert it._aggregate_status(["pass", "pass"]) == "pass"
        assert it._aggregate_status(["pass", "fail"]) == "fail"
        assert it._aggregate_status(["fail", "insufficient"]) == "fail"
        assert it._aggregate_status(["pass", "insufficient"]) == "insufficient"
        assert it._aggregate_status([]) == "no_data"

    def test_run_pools_rejects_duplicate_pools(self):
        with pytest.raises(EvidenceError, match="重复"):
            it.run_pools([FIXTURE, FIXTURE])

    def test_run_pools_rejects_overlapping_universe(self, tmp_path):
        payload = json.loads(gzip.decompress(CORE.read_bytes()))
        payload.pop("sz000876", None)  # 删一只股票 → 与原 core 的 Jaccard ≈ 0.97
        overlapping = tmp_path / "overlap.json.gz"
        with gzip.open(overlapping, "wb") as fh:
            fh.write(json.dumps(payload).encode())
        with pytest.raises(EvidenceError, match="重合度"):
            it.run_pools([CORE, overlapping])

    def test_run_pools_aggregates_real_pools(self):
        record = it.run_pools([CORE, EXTENDED])
        evidence = record["evidence"]
        assert evidence["n_pools"] == 2
        assert evidence["source"] == "bundled-multi-pool"
        assert len(evidence["pools"]) == 2
        assert evidence["pools"][0]["sha256"] == it.sha256_file(CORE)
        assert evidence["pools"][0]["universe_fingerprint"] != evidence["pools"][1]["universe_fingerprint"]
        assert evidence["codes"] == sorted(set(evidence["pools"][0]["codes"]) | set(evidence["pools"][1]["codes"]))
        assert record["hypotheses"]["trend_pullback"]["n_pools"] == 2
        # 多池不再丢弃时间分层：H1/H2 是 n 加权值
        assert record["hypotheses"]["trend_pullback"]["h1_pp"] is not None
        assert record["hypotheses"]["trend_pullback"]["h2_pp"] is not None
        assert record["scoring_gate"]["recommendation"] == "keep_disabled"
        assert record["scoring_gate"]["arms_identical"] is False
        assert record["scoring_gate"]["time_split"]["h2_status"] in {"pass", "fail", "insufficient"}
        assert record["pool_results"]["pool-1"]["snapshot"] == "baostock_core.json.gz"
        errors, _ = it.check_record(record)
        assert errors == []


class TestScoreGateRules:
    def test_arms_identical_is_insufficient(self, monkeypatch):
        """两臂完全相同（门槛零效果）不得判 pass。"""
        fixed = [
            {
                "day": f"2024-01-{i + 1:02d}",
                "picks": [{"code": f"c{j}", "score": float(5 - j)} for j in range(5)],
                "ret": 0.01,
            }
            for i in range(30)
        ]

        def fake_rounds(bars, env, hold, top, enabled=False):
            return fixed

        monkeypatch.setattr(it, "_round_returns", fake_rounds)
        gate = it._score_gate({}, {}, hold=10, top=5, split_day="2025-08-01")
        assert gate["arms_identical"] is True
        assert gate["status"] == "insufficient"
        assert gate["reason"] == "arms_identical"


class TestOnlineQualityGate:
    def test_unknown_adjust_is_skipped_by_default(self, monkeypatch):
        class _Bar:
            adjust = ""

            def to_dict(self):
                return {"day": "2025-01-02", "open": 1, "close": 1, "high": 1, "low": 1, "volume": 1}

        monkeypatch.setattr("data.get_kline", lambda *a, **k: [_Bar()])
        bars = es.load_bars_online(100, [("sh600000", "测试", "测试")])
        assert bars == {}

    def test_unknown_adjust_allowed_for_exploration(self, monkeypatch):
        class _Bar:
            adjust = ""

            def to_dict(self):
                return {"day": "2025-01-02", "open": 1, "close": 1, "high": 1, "low": 1, "volume": 1}

        monkeypatch.setattr("data.get_kline", lambda *a, **k: [_Bar()] * 100)
        bars = es.load_bars_online(100, [("sh600000", "测试", "测试")], allow_unknown_adjust=True)
        assert "sh600000" in bars


class TestCheckRequireClean:
    def test_dirty_record_fails_require_clean(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["git"] = {**bad["git"], "dirty": True, "patch_sha256": "deadbeef"}
        errors, warnings = it.check_record(bad, require_clean=True)
        assert any("dirty" in e for e in errors)
        assert not any("dirty" in w for w in warnings)

    def test_dirty_record_warns_by_default(self, fixture_record):
        bad = copy.deepcopy(fixture_record)
        bad["git"] = {**bad["git"], "dirty": True, "patch_sha256": "deadbeef"}
        errors, warnings = it.check_record(bad)
        assert errors == []
        assert any("dirty" in w for w in warnings)

    def test_cli_require_clean_rejects_dirty_worktree(self, tmp_path, monkeypatch):
        monkeypatch.setattr(it, "_git_info", lambda: {"commit": "x", "dirty": True, "patch_sha256": "y"})
        rc = it.main(
            [
                "--fixture",
                "--require-clean",
                "--record",
                str(tmp_path / "r.json"),
                "--out-md",
                str(tmp_path / "r.md"),
                "--out-json",
                str(tmp_path / "r.json.out"),
            ]
        )
        assert rc == 2


class TestRoundReturnsTradability:
    @staticmethod
    def _bars(n=110):
        from datetime import date, timedelta

        start = date(2024, 1, 1)

        def _row(i):
            day = (start + timedelta(days=i)).isoformat()
            if i <= 70:
                return {"day": day, "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1000}
            if i <= 80:
                # t+1 开盘 15、T+H 收盘 15 → 可成交时收益恰为 -0.2% 成本
                return {"day": day, "open": 15.0, "high": 15.5, "low": 14.5, "close": 15.0, "volume": 1000}
            return {"day": day, "open": 16.0, "high": 16.5, "low": 15.5, "close": 16.0, "volume": 1000}

        base = [_row(i) for i in range(n)]
        tradable = {"rows": [dict(r) for r in base]}
        one_word = {"rows": [dict(r) for r in base]}
        one_word["rows"][71] = {
            "day": base[71]["day"],
            "open": 15.0,
            "high": 15.0,
            "low": 15.0,
            "close": 15.0,
            "volume": 1000,
        }
        return {"sh000001": {"rows": [dict(r) for r in base]}, "sh600000": tradable, "sz000003": one_word}

    def test_one_word_limit_is_not_tradable(self, monkeypatch):
        bars = self._bars()
        monkeypatch.setattr(sb, "_features", lambda *a, **k: {})
        monkeypatch.setattr(sb, "composite_score", lambda *a, **k: {"score": 1.0})
        rounds = sb._round_returns(bars, {}, 10, 2, enabled=False)
        assert rounds, "应至少有可成交轮次"
        # sz000003 在 t+1 一字板，不能按 15 买入；若计入会得到约 +6.6% 收益
        assert rounds[0]["ret"] == pytest.approx(-0.002, abs=1e-9)

    def test_suspended_stock_is_not_tradable(self, monkeypatch):
        bars = self._bars()
        for i in (71, 81):
            bars["sz000003"]["rows"][i]["volume"] = 0
        monkeypatch.setattr(sb, "_features", lambda *a, **k: {})
        monkeypatch.setattr(sb, "composite_score", lambda *a, **k: {"score": 1.0})
        rounds = sb._round_returns(bars, {}, 10, 2, enabled=False)
        assert rounds and rounds[0]["ret"] == pytest.approx(-0.002, abs=1e-9)

    def test_does_not_pollute_input_bars(self, monkeypatch):
        bars = self._bars()
        monkeypatch.setattr(sb, "_features", lambda *a, **k: {})
        monkeypatch.setattr(sb, "composite_score", lambda *a, **k: {"score": 1.0})
        sb._round_returns(bars, {}, 10, 2, enabled=False)
        assert "_closes" not in bars["sh600000"]
        assert "_dates" not in bars["sh600000"]


class TestAcceptanceGate:
    def test_acceptance_carries_significance_metadata(self):
        bars = es.load_bars_offline(FIXTURE)
        env, _ = es.replay_environment(bars[es.INDEX_CODE]["rows"])
        study = es.build_study(bars, env)
        es._CTX["base"] = study["base"]
        acceptance = es.judge_acceptance(es.analyze(study, (1, 3, 5, 10, 20), "2025-08-01"))
        for row in acceptance:
            assert row["min_n"] >= 30
            assert "q" in row
            if row["key"] in {"div_bot", "trend_pullback", "os30", "ob70"}:
                assert row["require_q"] is True
                assert "q≤0.1" in row["criterion"]
            else:
                assert row["require_q"] is False
