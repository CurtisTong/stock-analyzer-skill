"""只读 MCP/JSON 接口的单元测试（全离线，不访问网络）。"""

from __future__ import annotations

import io
import json

import pytest

from business import readonly_api as api
from business import research_run
from common.exceptions import BusinessError
from common.exceptions import DataError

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


class _FakeQuote:
    def __init__(self, code="sh600989", price=20.0, source="test"):
        self.price = price
        self.source = source
        self.fetch_time = "2026-12-18T15:00:00"
        self._row = {
            "code": code,
            "name": "测试股",
            "price": price,
            "change_pct": 1.0,
            "pe": 10.0,
            "turnover": 1.0,
            "total_cap": 100.0,
            "source": source,
            "fetch_time": self.fetch_time,
        }

    def to_dict(self):
        return dict(self._row)


class _FakeBar:
    def __init__(self, day="2026-12-18"):
        self._row = {
            "day": day,
            "open": 9.8,
            "high": 10.2,
            "low": 9.7,
            "close": 10.0,
            "volume": 10000,
        }

    def to_dict(self):
        return dict(self._row)


class _FakeRecord:
    def __init__(self, row):
        self._row = row

    def to_dict(self):
        return dict(self._row)


class _FakeMeta:
    source = "test-finance"
    fetch_time = "2026-12-18T15:05:00"
    is_degraded = False
    degraded_fields = []


def test_tool_definitions_are_valid_and_unique():
    names = [tool["name"] for tool in api.TOOL_DEFINITIONS]
    assert len(names) == len(set(names)) == len(api.TOOL_HANDLERS) == 6
    assert set(names) == set(api.TOOL_HANDLERS)
    for tool in api.TOOL_DEFINITIONS:
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert isinstance(tool["description"], str) and tool["description"]
    with pytest.raises(BusinessError, match="未知工具"):
        api.invoke_tool("does_not_exist", {})


def test_get_quote_normalizes_dedupes_and_limits(monkeypatch):
    calls = []

    def fake_get_quotes(codes, use_cache=True):
        calls.append((codes, use_cache))
        return [_FakeQuote(code=codes[0], price=20.0)]

    monkeypatch.setattr(api, "get_quotes", fake_get_quotes)
    payload = api.invoke_tool("get_quote", {"codes": ["600989", "sh600989"], "use_cache": False})
    assert calls == [(["sh600989"], False)]
    assert payload["rows"][0]["code"] == "sh600989"
    assert "data_quality" in payload

    with pytest.raises(BusinessError, match="1-20"):
        api.invoke_tool("get_quote", {"codes": []})
    with pytest.raises(BusinessError, match="1-20"):
        api.invoke_tool("get_quote", {"codes": [f"sh{600000 + i}" for i in range(21)]})
    with pytest.raises(BusinessError, match="未知参数"):
        api.invoke_tool("get_quote", {"codes": ["sh600989"], "evil": 1})


def test_get_kline_validates_args_and_returns_envelope(monkeypatch):
    calls = []

    def fake_get_kline(code, scale=240, datalen=30, use_cache=True, require_date=None):
        calls.append((code, scale, datalen, use_cache, require_date))
        return [_FakeBar()]

    monkeypatch.setattr(api, "get_kline", fake_get_kline)
    payload = api.invoke_tool(
        "get_kline",
        {"code": "600989", "scale": 240, "datalen": 1, "require_date": "2026-12-18"},
    )
    assert calls == [("sh600989", 240, 1, True, "2026-12-18")]
    assert payload["code"] == "sh600989" and payload["rows"][0]["close"] == 10.0
    assert "data_quality" in payload

    for bad in (
        {"code": "sh600989", "scale": 7},
        {"code": "sh600989", "datalen": 0},
        {"code": "sh600989", "datalen": 1001},
        {"code": "sh600989", "require_date": "2026-13-40"},
        {"code": ""},
    ):
        with pytest.raises(BusinessError):
            api.invoke_tool("get_kline", bad)


def test_get_finance_normalizes_and_delegates(monkeypatch):
    captured = {}

    def fake_get_finance(code, use_cache=True, periods=4):
        captured["code"] = code
        captured["periods"] = periods
        captured["use_cache"] = use_cache
        return [_FakeRecord({"report_date": "2025-09-30", "eps": 1.0, "roe": 10.0})], _FakeMeta()

    def fake_report(codes, results, requested):
        captured["report_codes"] = codes
        captured["report_requested"] = requested
        return {"records": results, "data_quality": {"status": "ok", "conclusions_allowed": True}}

    monkeypatch.setattr(api, "get_finance", fake_get_finance)
    monkeypatch.setattr(api, "finance_report", fake_report)
    payload = api.invoke_tool("get_finance", {"code": "600989", "periods": 8, "use_cache": False})
    assert captured == {
        "code": "SH600989",
        "periods": 8,
        "use_cache": False,
        "report_codes": ["SH600989"],
        "report_requested": 8,
    }
    assert payload["data_quality"]["status"] == "ok"
    for bad in ({"code": "sh600989", "periods": 0}, {"code": "sh600989", "periods": 13}, {}):
        with pytest.raises(BusinessError):
            api.invoke_tool("get_finance", bad)


def test_calculate_valuation_offline_and_live(monkeypatch):
    offline = api.invoke_tool(
        "calculate_valuation",
        {
            "code": "600989",
            "price": 20.0,
            "finance": _FIN,
            "discount_rate_pct": 10,
            "growth_rate_pct": 10,
        },
    )
    assert offline["validation"]["ok"] is True
    assert offline["source_data"] == {"code": "sh600989", "finance_source": "input"}
    assert offline["inputs"]["code"] == "sh600989"

    with pytest.raises(BusinessError, match="price"):
        api.invoke_tool("calculate_valuation", {"finance": _FIN})
    with pytest.raises(BusinessError, match="需要提供"):
        api.invoke_tool("calculate_valuation", {})
    with pytest.raises(BusinessError, match="未知参数"):
        api.invoke_tool("calculate_valuation", {"code": "600989", "bad": 1})

    monkeypatch.setattr(api, "get_quotes", lambda codes, use_cache=True: [_FakeQuote()])
    monkeypatch.setattr(
        api,
        "get_finance",
        lambda code, use_cache=True, periods=4: ([_FakeRecord(_FIN)], _FakeMeta()),
    )
    live = api.invoke_tool(
        "calculate_valuation",
        {"code": "sh600989", "discount_rate_pct": 10, "growth_rate_pct": 10},
    )
    assert live["validation"]["ok"] is True
    assert live["base"]["price"] == 20.0
    assert live["source_data"]["quote_source"] == "test"
    assert live["source_data"]["finance_source"] == "test-finance"


def test_research_run_tools_are_readonly(tmp_path, monkeypatch):
    runs_dir = tmp_path / "runs"
    monkeypatch.setenv("STOCK_RESEARCH_RUNS_DIR", str(runs_dir))
    manifest = research_run.create_run(topic="只读查询", codes=["sh600989"], runs_dir=runs_dir)

    listed = api.invoke_tool("list_research_runs", {"limit": 5})
    assert [row["run_id"] for row in listed["runs"]] == [manifest["run_id"]]

    shown = api.invoke_tool("get_research_run", {"run_id": manifest["run_id"], "verify": True})
    assert shown["manifest"]["run_id"] == manifest["run_id"]
    assert shown["verification"]["ok"] is True

    with pytest.raises(BusinessError):
        api.invoke_tool("get_research_run", {"run_id": "../escape"})


def test_mcp_protocol_initialize_capabilities_and_errors(monkeypatch):
    init = api.handle_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}},
        }
    )
    assert init["id"] == 1
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert init["result"]["serverInfo"]["name"] == api.SERVER_NAME
    assert "tools" in init["result"]["capabilities"]

    fallback = api.handle_rpc_message(
        {"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}
    )
    assert fallback["result"]["protocolVersion"] == api.DEFAULT_PROTOCOL_VERSION
    assert api.handle_rpc_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert api.handle_rpc_message({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}

    listed = api.handle_rpc_message({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
    assert {tool["name"] for tool in listed["result"]["tools"]} == set(api.TOOL_HANDLERS)

    bad_tool = api.handle_rpc_message(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}
    )
    assert bad_tool["error"]["code"] == -32602
    unknown_method = api.handle_rpc_message({"jsonrpc": "2.0", "id": 6, "method": "foo/bar"})
    assert unknown_method["error"]["code"] == -32601
    assert api.handle_rpc_message({"id": 7, "method": "ping"})["error"]["code"] == -32600
    assert api.handle_rpc_message(["batch"])["error"]["code"] == -32600
    assert (
        api.handle_rpc_message({"jsonrpc": "2.0", "id": 8, "method": "ping", "params": []})["error"]["code"]
        == -32602
    )

    bad_args = api.handle_rpc_message(
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "get_quote", "arguments": {"codes": []}}}
    )
    result = bad_args["result"]
    assert result["isError"] is True
    assert "1-20" in json.loads(result["content"][0]["text"])["error"]

    ok = api.handle_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "tools/call",
            "params": {
                "name": "calculate_valuation",
                "arguments": {"price": 20.0, "finance": _FIN, "discount_rate_pct": 10, "growth_rate_pct": 10},
            },
        }
    )
    payload = json.loads(ok["result"]["content"][0]["text"])
    assert ok["result"]["isError"] is False
    assert payload["validation"]["ok"] is True


def test_serve_stdio_handles_lines_and_parse_errors():
    lines = "\n".join(
        [
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            "",
            "{not json",
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ]
    ) + "\n"
    out = io.StringIO()
    assert api.serve_stdio(io.StringIO(lines), out) == 0
    responses = [json.loads(line) for line in out.getvalue().splitlines()]
    assert len(responses) == 3
    assert responses[0]["id"] == 1 and "result" in responses[0]
    assert responses[1]["error"]["code"] == -32700
    assert responses[2]["id"] == 2 and len(responses[2]["result"]["tools"]) == 6


class TestStepThreeReviewRegressions:
    def test_non_finite_and_schema_validation(self):
        offline_schema = next(t for t in api.TOOL_DEFINITIONS if t["name"] == "calculate_valuation")["inputSchema"]
        assert "oneOf" in offline_schema and "anyOf" not in offline_schema

        for bad_args in (
            {"price": float("nan"), "finance": _FIN},
            {"price": float("inf"), "finance": _FIN},
            {"price": 0, "finance": _FIN},
            {"price": -1, "finance": _FIN},
            {"price": 20.0, "finance": {**_FIN, "net_margin": float("nan")}},
            {"price": 20.0, "finance": {**_FIN, "net_margin": "nan"}},
            {"price": 20.0, "finance": {**_FIN, "net_margin": "1e400"}},
            {"price": 20.0, "finance": _FIN, "periods": 0},
            {"price": 20.0, "finance": _FIN, "periods": "x"},
            {"price": 20.0, "finance": _FIN, "discount_rate_pct": 0},
            {"price": 20.0, "finance": _FIN, "discount_rate_pct": 100},
            {"price": 20.0, "finance": _FIN, "growth_rate_pct": float("inf")},
        ):
            with pytest.raises(BusinessError):
                api.invoke_tool("calculate_valuation", bad_args)

    def test_live_valuation_validates_before_any_fetch(self, monkeypatch):
        calls = []
        monkeypatch.setattr(api, "get_quotes", lambda *a, **k: calls.append("quote"))
        monkeypatch.setattr(api, "get_finance", lambda *a, **k: calls.append("finance"))
        for bad in (
            {"code": "sh600989", "cycle_position": "bad"},
            {"code": "sh600989", "years_high": 0},
            {"code": "sh600989", "discount_rate_pct": 100},
            {"code": "not-a-code", "discount_rate_pct": 10},
        ):
            with pytest.raises(BusinessError):
                api.invoke_tool("calculate_valuation", bad)
        assert calls == []

    def test_quote_batch_branch_and_kline_error_conversion(self, monkeypatch):
        from data.types import QuoteBatch

        rows = [
            {
                "code": "sh600989",
                "name": "测试",
                "price": 20.0,
                "change_pct": 1.0,
                "pe": 10.0,
                "turnover": 1.0,
                "total_cap": 100.0,
                "fetch_time": "2026-12-18T15:00:00",
                "source": "test",
            }
        ]
        monkeypatch.setattr(api, "get_quotes", lambda codes, use_cache=True: QuoteBatch([_FakeQuote()], {}))
        payload = api.invoke_tool("get_quote", {"codes": ["sh600989"]})
        assert payload["rows"][0]["code"] == "sh600989"

        monkeypatch.setattr(api, "get_kline", lambda *a, **k: [])
        empty = api.invoke_tool("get_kline", {"code": "sh600989"})
        assert empty["rows"] == [] and empty["data_quality"]["status"] == "failed"

        def boom(*a, **k):
            raise BusinessError("close not ready")

        monkeypatch.setattr(api, "get_kline", boom)
        resp = api.handle_rpc_message(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_kline", "arguments": {"code": "sh600989"}},
            }
        )
        assert resp["result"]["isError"] is True
        assert json.loads(resp["result"]["content"][0]["text"])["error_code"] == "tool_error"

    def test_protocol_notifications_and_null_id(self):
        null_id = api.handle_rpc_message({"jsonrpc": "2.0", "id": None, "method": "ping"})
        assert null_id == {"jsonrpc": "2.0", "id": None, "result": {}}
        assert api.handle_rpc_message({"jsonrpc": "2.0", "method": "ping"}) is None
        # 通知即使 params 非法也不得响应
        assert (
            api.handle_rpc_message(
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": []}
            )
            is None
        )
        # 带 id 的 notifications/* 不是通知，应按请求返回错误
        with_id = api.handle_rpc_message({"jsonrpc": "2.0", "id": 1, "method": "notifications/cancelled"})
        assert with_id["id"] == 1 and with_id["error"]["code"] == -32601

    def test_get_research_run_missing_and_nonfinite_result_is_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STOCK_RESEARCH_RUNS_DIR", str(tmp_path / "runs"))
        with pytest.raises(BusinessError):
            api.invoke_tool("get_research_run", {"run_id": "missing"})

        monkeypatch.setattr(api, "invoke_tool", lambda name, args: {"bad": float("nan")})
        resp = api.handle_rpc_message(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "calculate_valuation", "arguments": {"price": 1.0}},
            }
        )
        assert resp["result"]["isError"] is True
        assert json.loads(resp["result"]["content"][0]["text"])["error_code"] == "internal_error"
