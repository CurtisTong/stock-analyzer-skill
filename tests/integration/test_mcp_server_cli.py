"""只读 MCP/JSON CLI 集成测试（离线，无网络）。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from business import research_run
from tests.helpers.cli_runner import CliRunner

PROJECT_ROOT = Path(__file__).resolve().parents[2]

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


def test_tools_and_call_json_cli(tmp_path, cli_runner):
    tools = cli_runner.run("mcp_server.py", "tools")
    tools.assert_ok()
    names = {tool["name"] for tool in json.loads(tools.stdout)["tools"]}
    assert names == {
        "get_quote",
        "get_kline",
        "get_finance",
        "calculate_valuation",
        "list_research_runs",
        "get_research_run",
        "get_portfolio_health",
        "get_market_anchor",
        "get_sector_strength",
        "get_plan_performance",
    }

    args = {
        "code": "600989",
        "price": 20.0,
        "finance": FIN,
        "discount_rate_pct": 10,
        "growth_rate_pct": 10,
    }
    call = cli_runner.run(
        "mcp_server.py", "call", "calculate_valuation", "--args", json.dumps(args, ensure_ascii=False)
    )
    call.assert_ok()
    payload = json.loads(call.stdout)
    assert payload["validation"]["ok"] is True
    assert payload["base"]["intrinsic_value"] > 0
    assert payload["source_data"]["code"] == "sh600989"

    args_file = tmp_path / "args.json"
    args_file.write_text(json.dumps(args), encoding="utf-8")
    from_file = cli_runner.run("mcp_server.py", "call", "calculate_valuation", "--args-file", str(args_file))
    from_file.assert_ok()
    assert json.loads(from_file.stdout)["base"]["intrinsic_value"] == payload["base"]["intrinsic_value"]

    bad_json = cli_runner.run("mcp_server.py", "call", "calculate_valuation", "--args", "{bad")
    assert bad_json.exit_code == 2
    assert json.loads(bad_json.stdout)["error_code"] == "invalid_arguments"

    unknown_tool = cli_runner.run("mcp_server.py", "call", "nope", "--args", "{}")
    assert unknown_tool.exit_code == 1
    assert json.loads(unknown_tool.stdout)["error_code"] == "tool_error"

    bad_args = cli_runner.run("mcp_server.py", "call", "get_quote", "--args", '{"codes": []}')
    assert bad_args.exit_code == 1
    assert "1-20" in json.loads(bad_args.stdout)["error"]


def test_call_read_research_runs_with_env(tmp_path):
    runs_dir = tmp_path / "runs"
    manifest = research_run.create_run(topic="只读记录", runs_dir=runs_dir)
    runner = CliRunner(extra_env={"STOCK_RESEARCH_RUNS_DIR": str(runs_dir)})

    listed = runner.run("mcp_server.py", "call", "list_research_runs", "--args", '{"limit": 5}')
    listed.assert_ok()
    payload = json.loads(listed.stdout)
    assert payload["runs"][0]["run_id"] == manifest["run_id"]

    shown = runner.run(
        "mcp_server.py",
        "call",
        "get_research_run",
        "--args",
        json.dumps({"run_id": manifest["run_id"], "verify": True}),
    )
    shown.assert_ok()
    data = json.loads(shown.stdout)
    assert data["manifest"]["run_id"] == manifest["run_id"]
    assert data["verification"]["ok"] is True


def test_stdio_mcp_protocol_subprocess_offline():
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "calculate_valuation",
                "arguments": {"price": 20.0, "finance": FIN, "discount_rate_pct": 10, "growth_rate_pct": 10},
            },
        },
        {"jsonrpc": "2.0", "id": 4, "method": "unknown/method"},
    ]
    input_text = "\n".join(json.dumps(item, ensure_ascii=False) for item in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "mcp_server.py")],
        input=input_text,
        capture_output=True,
        text=True,
        cwd=str(PROJECT_ROOT),
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert [item["id"] for item in responses] == [1, 2, 3, 4]
    assert responses[0]["result"]["serverInfo"]["name"] == "stock-analyzer-readonly"
    assert len(responses[1]["result"]["tools"]) == 10
    tool_payload = json.loads(responses[2]["result"]["content"][0]["text"])
    assert responses[2]["result"]["isError"] is False
    assert tool_payload["validation"]["ok"] is True
    assert responses[3]["error"]["code"] == -32601


def test_call_rejects_non_finite_and_arg_conflicts(tmp_path, cli_runner):
    for raw, expected_code, expected_exit in (
        ('{"price": NaN, "finance": {}}', "invalid_arguments", 2),
        ('{"price": 1e400, "finance": {}}', "invalid_arguments", 2),
        ('{"price": 20, "finance": {"net_margin": 1e400}}', "invalid_arguments", 2),
        ('{"price": 20, "finance": {"net_margin": "1e400"}}', "tool_error", 1),
    ):
        result = cli_runner.run("mcp_server.py", "call", "calculate_valuation", "--args", raw)
        assert result.exit_code == expected_exit
        payload = json.loads(result.stdout)
        assert payload["error_code"] == expected_code
        assert "Traceback" not in result.stderr

    both = cli_runner.run(
        "mcp_server.py",
        "call",
        "calculate_valuation",
        "--args",
        "{}",
        "--args-file",
        str(tmp_path / "x.json"),
    )
    assert both.exit_code == 2
    assert json.loads(both.stdout)["error_code"] == "invalid_arguments"

    missing = cli_runner.run(
        "mcp_server.py", "call", "calculate_valuation", "--args-file", str(tmp_path / "missing.json")
    )
    assert missing.exit_code == 2
    assert json.loads(missing.stdout)["error_code"] == "invalid_arguments"

    unknown_run = cli_runner.run("mcp_server.py", "call", "get_research_run", "--args", '{"run_id":"missing"}')
    assert unknown_run.exit_code == 1
    assert json.loads(unknown_run.stdout)["error_code"] == "tool_error"


def test_call_args_file_stdin_and_serve_invalid_utf8_protocol():
    payload = {"price": 20.0, "finance": FIN, "discount_rate_pct": 10, "growth_rate_pct": 10}
    proc = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "mcp_server.py"),
            "call",
            "calculate_valuation",
            "--args-file",
            "-",
        ],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=str(PROJECT_ROOT),
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["validation"]["ok"] is True

    # stdio MCP：非法 UTF-8 行应返回 -32700，而不是崩溃；随后合法请求仍可处理
    ping = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode("utf-8")
    proc = subprocess.run(
        [sys.executable, str(PROJECT_ROOT / "scripts" / "mcp_server.py")],
        input=b"\xff\xfe\n" + ping + b"\n",
        capture_output=True,
        cwd=str(PROJECT_ROOT),
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    responses = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    assert responses[0]["error"]["code"] == -32700
    assert responses[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}
