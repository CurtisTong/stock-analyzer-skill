"""多步研究可重放运行记录（research_run 模块）的单元测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from business.research_run import (
    RUN_SCHEMA_VERSION,
    create_run,
    execute_step,
    finish_run,
    list_runs,
    load_manifest,
    normalize_command,
    replay_plan,
    replay_run,
    verify_run,
)
from common.exceptions import BusinessError

_FIN = {
    "ocf_per_share": 2.0,
    "eps": 1.5,
    "net_profit_yoy": 10.0,
    "net_margin": 23.63,
    "total_revenue": 100.0,
    "total_assets": 187.6,
    "net_assets": 100.7,
    "roe": 23.45,
}


def _valuation_input(tmp_path: Path) -> Path:
    path = tmp_path / "valuation.json"
    path.write_text(
        json.dumps(
            {"price": 20.0, "discount_rate_pct": 10, "growth_rate_pct": 10, "finance": _FIN},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def test_create_finish_list_roundtrip(tmp_path):
    runs_dir = tmp_path / "runs"
    manifest = create_run(
        skill="research",
        topic="测试主题",
        codes=["sh600989", "sh600989", "sz000001"],
        note="n",
        runs_dir=runs_dir,
    )
    assert manifest["schema_version"] == RUN_SCHEMA_VERSION
    assert manifest["status"] == "open"
    assert manifest["codes"] == ["sh600989", "sz000001"]
    assert manifest["steps"] == []
    assert (runs_dir / manifest["run_id"] / "manifest.json").is_file()

    rows = list_runs(runs_dir)
    assert [row["run_id"] for row in rows] == [manifest["run_id"]]
    assert rows[0]["step_count"] == 0

    finished = finish_run(manifest["run_id"], "completed", runs_dir=runs_dir)
    assert finished["status"] == "completed" and finished["finished_at"]
    # 同状态重试幂等
    assert finish_run(manifest["run_id"], "completed", runs_dir=runs_dir)["status"] == "completed"
    with pytest.raises(BusinessError):
        finish_run(manifest["run_id"], "aborted", runs_dir=runs_dir)


def test_normalize_command_whitelist(tmp_path):
    normalized, rel_script, path = normalize_command(("python3", "scripts/valuation.py", "--input", "x.json", "-j"))
    assert normalized == ["python3", "scripts/valuation.py", "--input", "x.json", "-j"]
    assert rel_script == "scripts/valuation.py"
    assert path == (Path(__file__).resolve().parents[2] / "scripts" / "valuation.py").resolve()

    normalized2, _, _ = normalize_command([sys.executable, "scripts/valuation.py", "-h"])
    assert normalized2[:2] == ["python3", "scripts/valuation.py"]
    normalized3, _, _ = normalize_command(["--", "scripts/valuation.py", "-h"])
    assert normalized3[:2] == ["python3", "scripts/valuation.py"]

    for bad in (
        ["python3", "-c", "print(1)"],
        ["sh", "-c", "echo hi"],
        ["python3", "/etc/passwd"],
        ["python3", "scripts/../README.md"],
        ["python3", "scripts/not_exists.py"],
        [],
    ):
        with pytest.raises(BusinessError):
            normalize_command(bad)


def test_execute_verify_tamper_and_script_drift(tmp_path):
    runs_dir = tmp_path / "runs"
    input_file = _valuation_input(tmp_path)
    manifest = create_run(topic="估值", codes=["sh600989"], runs_dir=runs_dir)
    run_id = manifest["run_id"]

    result = execute_step(
        run_id,
        ["python3", "scripts/valuation.py", "--input", str(input_file), "-j", "--strict"],
        name="valuation",
        runs_dir=runs_dir,
    )
    step = result["step"]
    assert step["index"] == 1 and step["exit_code"] == 0
    assert step["json_valid"] is True
    assert step["output_summary"]["validation_ok"] is True
    assert step["stdout_file"] == "steps/001-valuation.stdout.json"
    assert (
        result["stdout_bytes"]
        == json.dumps(json.loads(result["stdout_bytes"]), ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    )
    assert json.loads(result["stdout_bytes"])["validation"]["ok"] is True

    verified = verify_run(run_id, runs_dir=runs_dir)
    assert verified["ok"] is True, verified

    # 篡改 stdout 快照 → 校验失败
    snapshot = runs_dir / run_id / step["stdout_file"]
    snapshot.write_bytes(snapshot.read_bytes() + b" ")
    tampered = verify_run(run_id, runs_dir=runs_dir)
    assert tampered["ok"] is False
    assert any("artifacts_integrity" == item["name"] and not item["ok"] for item in tampered["checks"])

    # 恢复内容；改 manifest 记录脚本哈希 → 仅产生源码漂移告警，不判失败
    snapshot.write_bytes(result["stdout_bytes"])
    manifest_path = runs_dir / run_id / "manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    data["steps"][0]["script_sha256"] = "0" * 64
    manifest_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    drift = verify_run(run_id, runs_dir=runs_dir)
    assert drift["ok"] is True
    assert any("脚本已变更" in warning for warning in drift["warnings"])


def test_timeout_is_recorded_and_verify_still_passes(tmp_path):
    runs_dir = tmp_path / "runs"
    input_file = _valuation_input(tmp_path)
    run_id = create_run(topic="超时", runs_dir=runs_dir)["run_id"]
    result = execute_step(
        run_id,
        ["python3", "scripts/valuation.py", "--input", str(input_file), "-j"],
        name="slow",
        timeout=0.0001,
        runs_dir=runs_dir,
    )
    step = result["step"]
    assert step["timed_out"] is True
    assert step["exit_code"] == 124
    assert "超时" in result["stderr_bytes"].decode("utf-8")
    assert verify_run(run_id, runs_dir=runs_dir)["ok"] is True


def test_finished_or_invalid_run_cannot_be_appended(tmp_path):
    runs_dir = tmp_path / "runs"
    manifest = create_run(topic="finished", runs_dir=runs_dir)
    run_id = manifest["run_id"]
    finish_run(run_id, "aborted", runs_dir=runs_dir)
    with pytest.raises(BusinessError):
        execute_step(run_id, ["python3", "scripts/valuation.py", "-h"], runs_dir=runs_dir)
    with pytest.raises(BusinessError):
        load_manifest("../outside", runs_dir=runs_dir)
    with pytest.raises(BusinessError):
        execute_step("missing-run", ["python3", "scripts/valuation.py", "-h"], runs_dir=runs_dir)


def test_replay_plan_execute_creates_new_run_and_matches_deterministic_output(tmp_path):
    runs_dir = tmp_path / "runs"
    input_file = _valuation_input(tmp_path)
    source = create_run(topic="回放", codes=["sh600989"], runs_dir=runs_dir)
    source_id = source["run_id"]
    execute_step(
        source_id,
        ["python3", "scripts/valuation.py", "--input", str(input_file), "-j"],
        name="valuation",
        runs_dir=runs_dir,
    )
    finish_run(source_id, "completed", runs_dir=runs_dir)

    plan = replay_plan(source_id, runs_dir=runs_dir)
    assert plan["steps"][0]["argv"][:2] == ["python3", "scripts/valuation.py"]
    dry = replay_run(source_id, execute=False, runs_dir=runs_dir)
    assert dry["executed"] is False and len(dry["steps"]) == 1

    replayed = replay_run(source_id, execute=True, runs_dir=runs_dir)
    assert replayed["executed"] is True
    assert replayed["new_run_id"] != source_id
    assert replayed["replayed_from"] == source_id
    assert replayed["all_exit_zero"] is True
    assert replayed["all_outputs_match"] is True
    assert verify_run(replayed["new_run_id"], runs_dir=runs_dir)["ok"] is True
    new_manifest = load_manifest(replayed["new_run_id"], runs_dir=runs_dir)
    assert new_manifest["replayed_from"] == source_id
    assert new_manifest["status"] == "completed"


def test_verify_corrupt_or_missing_manifest_fails_closed(tmp_path):
    runs_dir = tmp_path / "runs"
    run_id = create_run(topic="corrupt", runs_dir=runs_dir)["run_id"]
    (runs_dir / run_id / "manifest.json").write_text("{", encoding="utf-8")
    result = verify_run(run_id, runs_dir=runs_dir)
    assert result["ok"] is False
    assert result["checks"][0]["name"] == "manifest_readable"

    rows = list_runs(runs_dir)
    assert rows and "error" in rows[0]
    assert verify_run("does-not-exist", runs_dir=runs_dir)["ok"] is False


class TestStepTwoReviewRegressions:
    def test_write_scripts_rejected_by_whitelist(self):
        for script in (
            "scripts/calibration_sync.py",
            "scripts/init_pool.py",
            "scripts/refresh_pool.py",
            "scripts/run_record.py",
        ):
            with pytest.raises(BusinessError, match="白名单"):
                normalize_command(["python3", script, "-j"])

    def test_timeout_must_be_finite_positive(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "runs"
            run_id = create_run(topic="timeout", runs_dir=root)["run_id"]
            for bad in (float("nan"), float("inf"), float("-inf"), 0, -1):
                with pytest.raises(BusinessError, match="timeout"):
                    execute_step(
                        run_id,
                        ["python3", "scripts/valuation.py", "-h"],
                        timeout=bad,
                        runs_dir=root,
                    )

    def test_malformed_manifest_types_fail_closed(self, tmp_path):
        runs_dir = tmp_path / "runs"
        run_id = create_run(topic="bad manifest", runs_dir=runs_dir)["run_id"]
        manifest_path = runs_dir / run_id / "manifest.json"

        manifest_path.write_bytes(b"\xff\xfe{")
        assert verify_run(run_id, runs_dir=runs_dir)["ok"] is False
        rows = list_runs(runs_dir)
        assert rows and "error" in rows[0]

        manifest_path.write_text(json.dumps({"run_id": run_id, "schema_version": 1, "steps": 5}), encoding="utf-8")
        verify = verify_run(run_id, runs_dir=runs_dir)
        assert verify["ok"] is False
        assert any("steps 字段不是数组" in str(c.get("detail")) for c in verify["checks"])
        rows = list_runs(runs_dir)
        assert rows[0]["step_count"] is None

        manifest_path.write_text('{"run_id": "x", "schema_version": 1, "steps": [], "bad": NaN}', encoding="utf-8")
        assert verify_run(run_id, runs_dir=runs_dir)["ok"] is False

    def test_unreadable_or_symlinked_artifact_fails_without_raising(self, tmp_path):
        runs_dir = tmp_path / "runs"
        input_file = _valuation_input(tmp_path)
        run_id = create_run(topic="artifact", runs_dir=runs_dir)["run_id"]
        result = execute_step(
            run_id,
            ["python3", "scripts/valuation.py", "--input", str(input_file), "-j"],
            name="valuation",
            runs_dir=runs_dir,
        )
        snapshot = runs_dir / run_id / result["step"]["stdout_file"]
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        snapshot.unlink()
        snapshot.symlink_to(outside)
        verify = verify_run(run_id, runs_dir=runs_dir)
        assert verify["ok"] is False
        assert any("路径非法" in str(c.get("detail")) or "快照" in str(c.get("detail")) for c in verify["checks"])

        snapshot.unlink()
        snapshot.write_bytes(result["stdout_bytes"])
        snapshot.chmod(0o000)
        try:
            verify = verify_run(run_id, runs_dir=runs_dir)
            assert verify["ok"] is False
            assert any("不可读" in str(c.get("detail")) for c in verify["checks"])
            assert str(tmp_path) not in json.dumps(verify, ensure_ascii=False)
        finally:
            snapshot.chmod(0o600)

    def test_missing_argv_or_script_hash_fails_structure(self, tmp_path):
        runs_dir = tmp_path / "runs"
        input_file = _valuation_input(tmp_path)
        run_id = create_run(topic="structure", runs_dir=runs_dir)["run_id"]
        execute_step(
            run_id,
            ["python3", "scripts/valuation.py", "--input", str(input_file), "-j"],
            runs_dir=runs_dir,
        )
        manifest_path = runs_dir / run_id / "manifest.json"
        original = json.loads(manifest_path.read_text(encoding="utf-8"))
        for field in ("argv", "script_sha256"):
            data = json.loads(json.dumps(original))
            data["steps"][0].pop(field, None)
            manifest_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            verify = verify_run(run_id, runs_dir=runs_dir)
            assert verify["ok"] is False
            assert any(not c["ok"] and c["name"] == "steps_structure" for c in verify["checks"])

    def test_replay_refuses_tampered_source_or_whitelist_violation(self, tmp_path):
        runs_dir = tmp_path / "runs"
        input_file = _valuation_input(tmp_path)
        run_id = create_run(topic="replay guard", runs_dir=runs_dir)["run_id"]
        first = execute_step(
            run_id,
            ["python3", "scripts/valuation.py", "--input", str(input_file), "-j"],
            runs_dir=runs_dir,
        )
        finish_run(run_id, "completed", runs_dir=runs_dir)
        snapshot = runs_dir / run_id / first["step"]["stdout_file"]
        snapshot.write_bytes(first["stdout_bytes"] + b"x")
        with pytest.raises(BusinessError, match="校验未通过"):
            replay_run(run_id, execute=True, runs_dir=runs_dir)
        assert len(list_runs(runs_dir)) == 1

        snapshot.write_bytes(first["stdout_bytes"])
        manifest_path = runs_dir / run_id / "manifest.json"
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        data["steps"][0]["argv"] = ["python3", "scripts/calibration_sync.py", "-j"]
        manifest_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(BusinessError, match="校验未通过"):
            replay_run(run_id, execute=True, runs_dir=runs_dir)

    def test_replay_failure_marks_new_run_aborted(self, tmp_path, monkeypatch):
        import business.research_run as rr

        runs_dir = tmp_path / "runs"
        input_file = _valuation_input(tmp_path)
        source_id = create_run(topic="abort", runs_dir=runs_dir)["run_id"]
        for _ in range(2):
            execute_step(
                source_id,
                ["python3", "scripts/valuation.py", "--input", str(input_file), "-j"],
                runs_dir=runs_dir,
            )
        finish_run(source_id, "completed", runs_dir=runs_dir)
        real_execute = rr.execute_step
        calls = {"n": 0}

        def flaky(*args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")
            return real_execute(*args, **kwargs)

        monkeypatch.setattr(rr, "execute_step", flaky)
        with pytest.raises(RuntimeError, match="boom"):
            rr.replay_run(source_id, execute=True, runs_dir=runs_dir)
        rows = {row["run_id"]: row for row in list_runs(runs_dir)}
        new_rows = [row for rid, row in rows.items() if rid != source_id]
        assert len(new_rows) == 1 and new_rows[0]["status"] == "aborted"

    def test_replay_records_exit_code_and_stderr_match_semantics(self, tmp_path):
        runs_dir = tmp_path / "runs"
        bad = tmp_path / "bad.json"
        bad.write_text(json.dumps({"price": 20.0, "finance": {}}), encoding="utf-8")
        source_id = create_run(topic="nonzero", runs_dir=runs_dir)["run_id"]
        execute_step(
            source_id,
            ["python3", "scripts/valuation.py", "--input", str(bad), "-j", "--strict"],
            runs_dir=runs_dir,
        )
        finish_run(source_id, "completed", runs_dir=runs_dir)
        replayed = replay_run(source_id, execute=True, runs_dir=runs_dir)
        assert replayed["all_exit_zero"] is False  # 原步骤退出码 1
        assert replayed["all_exit_codes_match"] is True
        assert replayed["all_outputs_match"] is True
        assert replayed["matches_original"] is True
        assert replayed["steps"][0]["stderr_matches_original"] is True

    def test_private_directory_permissions(self, tmp_path):
        import stat

        runs_dir = tmp_path / "private" / "runs"
        manifest = create_run(topic="perm", runs_dir=runs_dir)
        for path in (
            runs_dir,
            Path(str(runs_dir) + "/../"),
            runs_dir / manifest["run_id"],
            runs_dir / manifest["run_id"] / "steps",
        ):
            if path.exists():
                assert stat.S_IMODE(path.stat().st_mode) == 0o700
