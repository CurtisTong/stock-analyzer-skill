"""RSI 自我迭代闭环回归（2026-12-02）。

锁定四件事：
1. 同一份合成 fixture → 同一组决策（状态/模式/hash），代码改动导致漂移即失败；
2. 自动报告的关键结论必须由 acceptance 驱动：q>0.1 不得写「q<0.1」，H1 为负
   不得写「贴近下沿」，环境档有负值不得写「三档均正」；
3. 缺快照是友好错误（rc=2 + 可执行提示），不是 traceback；
4. record↔rsi.yaml 的 applied 配置必须对账，漂移即 exit 1。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import rsi_event_study as es
import rsi_iteration as it
from rsi_evidence import EvidenceError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "rsi" / "synthetic_bars.json.gz"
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
        assert fixture_record["git"]["commit"]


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
        assert it._aggregate_status(["pass", "insufficient"]) == "insufficient"
        assert it._aggregate_status([]) == "no_data"

    def test_run_pools_aggregates_two_fixtures(self):
        record = it.run_pools([FIXTURE, FIXTURE])
        assert record["evidence"]["n_pools"] == 2
        assert record["evidence"]["bundled"] is True
        assert len(record["evidence"]["pools"]) == 2
        assert record["evidence"]["pools"][0]["sha256"] == EXPECTED["fixture_sha256"]
        assert record["hypotheses"]["trend_pullback"]["n_pools"] == 2
        assert record["hypotheses"]["trend_pullback"]["status"] == "fail"
        assert record["scoring_gate"]["recommendation"] == "keep_disabled"
        assert record["pool_results"]["pool-1"]["snapshot"] == "synthetic_bars.json.gz"

    def test_check_record_multipool_strict(self):
        record = it.run_pools([FIXTURE, FIXTURE])
        errors, warnings = it.check_record(record, snapshot_path=[FIXTURE, FIXTURE], strict=True)
        assert errors == []
        assert warnings == []

    def test_cli_multipool_writes_artifacts(self, tmp_path):
        out_md = tmp_path / "multi.md"
        out_json = tmp_path / "multi.json"
        rc = it.main(
            [
                "--bars-json",
                str(FIXTURE),
                "--bars-json",
                str(FIXTURE),
                "--out-md",
                str(out_md),
                "--out-json",
                str(out_json),
            ]
        )
        assert rc == 0
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        assert payload["evidence"]["n_pools"] == 2
        assert "分池明细" in out_md.read_text(encoding="utf-8")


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
