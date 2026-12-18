"""估值 CLI 集成测试（离线，无网络）。"""

from __future__ import annotations

import json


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


def _write(tmp_path, name, payload):
    path = tmp_path / name
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(path)


def test_cli_flat_payload_json(tmp_path, cli_runner):
    input_file = _write(
        tmp_path,
        "valuation.json",
        {"price": 20.0, "industry": "消费", "growth_rate_pct": 10, "discount_rate_pct": 10, "finance": FIN},
    )
    result = cli_runner.run("valuation.py", "--input", input_file, "-j")
    result.assert_ok()
    payload = json.loads(result.stdout)
    assert payload["method"] == "deterministic_valuation"
    assert payload["validation"]["ok"] is True
    assert payload["base"]["intrinsic_value"] > 0
    assert payload["dupont"]["reconciliation_ok"] is True


def test_cli_reads_finance_envelope_and_overrides(tmp_path, cli_runner):
    input_file = _write(
        tmp_path,
        "finance_envelope.json",
        {
            "data_quality": {"status": "ok", "conclusions_allowed": True},
            "records": {"SH600989": [FIN], "SZ000001": [{"ocf_per_share": 1.0, "eps": 1.0}]},
            "finance_meta": {
                "SH600989": {
                    "status": "ok",
                    "source": "eastmoney",
                    "fetch_time": "2026-12-18T15:05:00",
                    "is_degraded": False,
                    "degraded_fields": [],
                }
            },
        },
    )
    result = cli_runner.run(
        "valuation.py",
        "--input",
        input_file,
        "--code",
        "sh600989",
        "--price",
        "25",
        "--discount-rate-pct",
        "10",
        "-j",
    )
    result.assert_ok()
    payload = json.loads(result.stdout)
    assert payload["base"]["price"] == 25.0
    assert payload["inputs"]["industry"] == "默认"
    assert payload["base"]["wacc_source"] == "用户传入"
    assert payload["inputs"]["code"] == "SH600989"
    assert payload["source_data"]["code"] == "sh600989"
    assert payload["source_data"]["finance_source"] == "eastmoney"
    assert payload["source_data"]["finance_fetch_time"] == "2026-12-18T15:05:00"
    assert payload["validation"]["ok"] is True, payload["validation"]["issues"]


def test_cli_input_data_quality_false_is_preserved_and_fails_validation(tmp_path, cli_runner):
    input_file = _write(
        tmp_path,
        "degraded_envelope.json",
        {
            "data_quality": {"status": "failed", "conclusions_allowed": False, "missing": ["finance"]},
            "records": {"sh600989": [FIN]},
            "finance_meta": {"sh600989": {"status": "failed", "source": ""}},
        },
    )
    result = cli_runner.run(
        "valuation.py",
        "--input",
        input_file,
        "--price",
        "20",
        "--discount-rate-pct",
        "10",
        "--growth-rate-pct",
        "10",
        "-j",
    )
    result.assert_ok()
    payload = json.loads(result.stdout)
    assert payload["data_quality"]["conclusions_allowed"] is False
    assert payload["validation"]["ok"] is False
    assert any("input_data_quality_usable" in issue for issue in payload["validation"]["issues"])


def test_cli_invalid_discount_rate_returns_validation_failure_not_crash(tmp_path, cli_runner):
    input_file = _write(
        tmp_path,
        "bad_rate.json",
        {"price": 20.0, "growth_rate_pct": 10, "discount_rate_pct": -100, "finance": FIN},
    )
    result = cli_runner.run("valuation.py", "--input", input_file, "-j")
    result.assert_ok()
    payload = json.loads(result.stdout)
    assert payload["validation"]["ok"] is False
    assert "折现率" in payload["base"]["error"]

    strict = cli_runner.run("valuation.py", "--input", input_file, "-j", "--strict")
    assert strict.exit_code == 1
    assert json.loads(strict.stdout)["validation"]["ok"] is False


def test_cli_text_output_and_strict_failure(tmp_path, cli_runner):
    good = _write(
        tmp_path,
        "good.json",
        {"price": 20.0, "discount_rate_pct": 10, "growth_rate_pct": 10, "finance": FIN},
    )
    result = cli_runner.run("valuation.py", "--input", good)
    result.assert_ok()
    assert "确定性估值报告" in result.stdout
    assert "校验: ✅ 全部通过" in result.stdout

    bad = _write(tmp_path, "bad.json", {"price": 20.0, "finance": {}})
    result = cli_runner.run("valuation.py", "--input", bad, "-j")
    result.assert_ok()
    assert json.loads(result.stdout)["validation"]["ok"] is False

    strict = cli_runner.run("valuation.py", "--input", bad, "-j", "--strict")
    assert strict.exit_code == 1
    assert json.loads(strict.stdout)["validation"]["ok"] is False


def test_cli_missing_price_reports_validation_error(tmp_path, cli_runner):
    input_file = _write(tmp_path, "no_price.json", {"finance": FIN})
    result = cli_runner.run("valuation.py", "--input", input_file, "-j")
    assert result.exit_code != 0
    payload = json.loads(result.stdout)
    assert payload["error_code"] == "compute_failed"
    assert "股价" in payload["error"]
