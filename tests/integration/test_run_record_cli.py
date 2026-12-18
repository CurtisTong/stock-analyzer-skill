"""run_record CLI 集成测试（离线，无网络）。"""

from __future__ import annotations

import json

from tests.helpers.cli_runner import CliRunner

FIN = {
    "ocf_per_share": 2.0,
    "eps": 1.5,
    "net_profit_yoy": 10.0,
    "net_margin": 23.63,
    "total_revenue": 100.0,
    "total_assets": 187.6,
    "net_assets": 100.7,
    "roe": 23.45,
}


def _input_file(tmp_path):
    path = tmp_path / "valuation.json"
    path.write_text(
        json.dumps(
            {"price": 20.0, "discount_rate_pct": 10, "growth_rate_pct": 10, "finance": FIN},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


def _runner(tmp_path):
    return CliRunner(extra_env={"STOCK_RESEARCH_RUNS_DIR": str(tmp_path / "runs")})


def test_init_run_show_verify_finish_replay_cli(tmp_path):
    runner = _runner(tmp_path)
    input_path = _input_file(tmp_path)

    init = runner.run("run_record.py", "init", "--skill", "research", "--topic", "估值回放", "--code", "sh600989", "-j")
    init.assert_ok()
    run_id = json.loads(init.stdout)["run_id"]

    step = runner.run(
        "run_record.py",
        "run",
        "--run-id",
        run_id,
        "--name",
        "valuation",
        "--",
        "python3",
        "scripts/valuation.py",
        "--input",
        str(input_path),
        "-j",
        "--strict",
    )
    step.assert_ok()
    assert json.loads(step.stdout)["validation"]["ok"] is True
    assert step.stderr == ""

    show = runner.run("run_record.py", "show", "--run-id", run_id, "-j")
    show.assert_ok()
    manifest = json.loads(show.stdout)
    assert manifest["status"] == "open" and len(manifest["steps"]) == 1
    recorded = manifest["steps"][0]
    assert recorded["argv"][:2] == ["python3", "scripts/valuation.py"]
    assert recorded["script"] == "scripts/valuation.py"
    assert len(recorded["script_sha256"]) == 64
    assert recorded["json_valid"] is True
    assert recorded["output_summary"]["validation_ok"] is True
    assert (tmp_path / "runs" / run_id / recorded["stdout_file"]).is_file()

    # 拒绝非 scripts/ 脚本，且不追加步骤
    rejected = runner.run("run_record.py", "run", "--run-id", run_id, "--", "python3", "-c", "print(1)")
    assert rejected.exit_code == 2
    assert "scripts/" in rejected.stderr
    assert len(json.loads(runner.run("run_record.py", "show", "--run-id", run_id, "-j").stdout)["steps"]) == 1

    finish = runner.run("run_record.py", "finish", "--run-id", run_id, "--status", "completed", "-j")
    finish.assert_ok()
    assert json.loads(finish.stdout)["status"] == "completed"

    # 已结束记录不能继续 run
    after_finish = runner.run(
        "run_record.py", "run", "--run-id", run_id, "--", "python3", "scripts/valuation.py", "-h"
    )
    assert after_finish.exit_code == 2

    verify = runner.run("run_record.py", "verify", "--run-id", run_id, "-j")
    verify.assert_ok()
    assert json.loads(verify.stdout)["ok"] is True

    replay_plan = runner.run("run_record.py", "replay", "--run-id", run_id, "-j")
    replay_plan.assert_ok()
    plan_payload = json.loads(replay_plan.stdout)
    assert plan_payload["executed"] is False and len(plan_payload["steps"]) == 1

    replay = runner.run("run_record.py", "replay", "--run-id", run_id, "--execute", "-j")
    replay.assert_ok()
    replayed = json.loads(replay.stdout)
    assert replayed["executed"] is True
    assert replayed["replayed_from"] == run_id
    assert replayed["new_run_id"] != run_id
    assert replayed["all_exit_zero"] is True
    assert replayed["all_outputs_match"] is True

    listing = runner.run("run_record.py", "list", "-j")
    listing.assert_ok()
    rows = json.loads(listing.stdout)
    assert {row["run_id"] for row in rows} == {run_id, replayed["new_run_id"]}
    assert {row["status"] for row in rows} == {"completed"}


def test_verify_detects_tampered_snapshot_via_cli(tmp_path):
    runner = _runner(tmp_path)
    input_path = _input_file(tmp_path)
    run_id = json.loads(
        runner.run("run_record.py", "init", "--topic", "篡改检测", "-j").assert_ok().stdout
    )["run_id"]
    runner.run(
        "run_record.py",
        "run",
        "--run-id",
        run_id,
        "--",
        "python3",
        "scripts/valuation.py",
        "--input",
        str(input_path),
        "-j",
    ).assert_ok()
    manifest = json.loads(runner.run("run_record.py", "show", "--run-id", run_id, "-j").stdout)
    snapshot = tmp_path / "runs" / run_id / manifest["steps"][0]["stdout_file"]
    snapshot.write_text("{}", encoding="utf-8")

    result = runner.run("run_record.py", "verify", "--run-id", run_id, "-j")
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["ok"] is False
    assert any(not check["ok"] for check in payload["checks"])


def test_run_text_proxy_and_error_exit_code(tmp_path):
    runner = _runner(tmp_path)
    input_path = _input_file(tmp_path)
    run_id = json.loads(
        runner.run("run_record.py", "init", "--topic", "文本输出", "-j").assert_ok().stdout
    )["run_id"]

    # 文本模式透传子脚本 stdout 与退出码
    result = runner.run(
        "run_record.py",
        "run",
        "--run-id",
        run_id,
        "--name",
        "valuation-text",
        "--",
        "python3",
        "scripts/valuation.py",
        "--input",
        str(input_path),
    )
    result.assert_ok()
    assert "确定性估值报告" in result.stdout

    # valuation --strict 失败：透传退出码 1 并记录步骤
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"price": 20.0, "finance": {}}), encoding="utf-8")
    failed = runner.run(
        "run_record.py",
        "run",
        "--run-id",
        run_id,
        "--",
        "python3",
        "scripts/valuation.py",
        "--input",
        str(bad),
        "-j",
        "--strict",
    )
    assert failed.exit_code == 1
    assert json.loads(failed.stdout)["validation"]["ok"] is False
    manifest = json.loads(runner.run("run_record.py", "show", "--run-id", run_id, "-j").stdout)
    assert [step["exit_code"] for step in manifest["steps"]] == [0, 1]
    show_text = runner.run("run_record.py", "show", "--run-id", run_id)
    show_text.assert_ok()
    assert "exit=1" in show_text.stdout and "validation_ok=False" in show_text.stdout


def test_cli_whitelist_timeout_and_malformed_manifest(tmp_path):
    runner = _runner(tmp_path)
    run_id = json.loads(runner.run("run_record.py", "init", "--topic", "边界", "-j").assert_ok().stdout)["run_id"]

    rejected = runner.run(
        "run_record.py", "run", "--run-id", run_id, "--", "python3", "scripts/calibration_sync.py", "-j"
    )
    assert rejected.exit_code == 2
    assert "白名单" in rejected.stderr

    bad_timeout = runner.run(
        "run_record.py",
        "run",
        "--run-id",
        run_id,
        "--timeout",
        "nan",
        "--",
        "python3",
        "scripts/valuation.py",
        "-h",
    )
    assert bad_timeout.exit_code == 2
    assert "timeout" in bad_timeout.stderr

    manifest_path = tmp_path / "runs" / run_id / "manifest.json"
    manifest_path.write_bytes(b"\xff\xfe")
    show = runner.run("run_record.py", "show", "--run-id", run_id, "-j")
    assert show.exit_code == 2 and "损坏" in show.stderr
    verify = runner.run("run_record.py", "verify", "--run-id", run_id, "-j")
    assert verify.exit_code == 1
    assert json.loads(verify.stdout)["ok"] is False
    listing = runner.run("run_record.py", "list", "-j")
    listing.assert_ok()
    assert "error" in json.loads(listing.stdout)[0]

    manifest_path.write_text(
        json.dumps({"run_id": run_id, "schema_version": 1, "status": "open", "steps": 5}), encoding="utf-8"
    )
    show_text = runner.run("run_record.py", "show", "--run-id", run_id)
    show_text.assert_ok()
    assert "steps: 字段损坏" in show_text.stdout


def test_cli_replay_exit_code_semantics(tmp_path):
    runner = _runner(tmp_path)
    input_path = _input_file(tmp_path)
    run_id = json.loads(
        runner.run("run_record.py", "init", "--topic", "回放漂移", "-j").assert_ok().stdout
    )["run_id"]
    runner.run(
        "run_record.py",
        "run",
        "--run-id",
        run_id,
        "--",
        "python3",
        "scripts/valuation.py",
        "--input",
        str(input_path),
        "-j",
    ).assert_ok()
    runner.run("run_record.py", "finish", "--run-id", run_id, "-j").assert_ok()

    # 原始失败（exit 1）的回放保持一致：回放退出码应为 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"price": 20.0, "finance": {}}), encoding="utf-8")
    fail_run = json.loads(
        runner.run("run_record.py", "init", "--topic", "非零一致", "-j").assert_ok().stdout
    )["run_id"]
    failed_step = runner.run(
        "run_record.py",
        "run",
        "--run-id",
        fail_run,
        "--",
        "python3",
        "scripts/valuation.py",
        "--input",
        str(bad),
        "-j",
        "--strict",
    )
    assert failed_step.exit_code == 1
    runner.run("run_record.py", "finish", "--run-id", fail_run, "-j").assert_ok()
    replay_same = runner.run("run_record.py", "replay", "--run-id", fail_run, "--execute", "-j")
    replay_same.assert_ok()
    same_payload = json.loads(replay_same.stdout)
    assert same_payload["matches_original"] is True
    assert same_payload["all_exit_zero"] is False

    # 输入变化导致输出漂移：回放退出码为 1
    changed = json.loads(input_path.read_text(encoding="utf-8"))
    changed["price"] = 25.0
    input_path.write_text(json.dumps(changed, ensure_ascii=False), encoding="utf-8")
    replay_drift = runner.run("run_record.py", "replay", "--run-id", run_id, "--execute", "-j")
    assert replay_drift.exit_code == 1
    drift_payload = json.loads(replay_drift.stdout)
    assert drift_payload["matches_original"] is False
    assert drift_payload["all_outputs_match"] is False
