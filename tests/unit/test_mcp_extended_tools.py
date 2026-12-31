"""D1 扩展只读 MCP 工具集单元测试（完全离线）。"""

from __future__ import annotations

import pytest

from business import readonly_api as api
from common.exceptions import BusinessError


def test_get_plan_performance_via_mcp_rpc():
    state = {
        "initial_capital": 1000000.0,
        "cash": 950000.0,
        "start_date": "2026-12-09",
        "end_date": "2027-01-08",
        "trades": [
            {
                "date": "2026-12-10",
                "code": "sh600519",
                "name": "贵州茅台",
                "side": "buy",
                "shares": 100,
                "price": 500.0,
                "amount": 50000.0,
                "fee": 20.0,
            },
            {
                "date": "2026-12-20",
                "code": "sh600519",
                "name": "贵州茅台",
                "side": "sell",
                "shares": 100,
                "price": 550.0,
                "amount": 55000.0,
                "fee": 60.0,
            },
        ],
        "positions": [],
        "nav_history": [{"date": "2026-12-20", "cash": 1004920.0, "market_value": 0.0, "nav": 1004920.0}],
    }
    resp = api.handle_rpc_message(
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "get_plan_performance",
                "arguments": {"state": state, "as_of": "2027-01-01"},
            },
        }
    )
    assert resp is not None
    assert resp["result"]["isError"] is False
    import json

    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["remaining_trading_days"] == 5
    assert payload["trades"]["win_rate_pct"] == pytest.approx(100.0)


def test_get_sector_strength_and_market_anchor_validation(monkeypatch):
    import business.theme_strength as ts_mod
    import market_anchor

    monkeypatch.setattr(
        ts_mod,
        "analyze_theme_strength",
        lambda sectors=None, days=45, benchmark_code="sh000300": {
            "as_of": "2026-12-30",
            "benchmark": {"code": benchmark_code},
            "rows": [{"sector": (sectors or ["半导体"])[0], "stage": "主升"}],
            "data_quality": {"status": "ok", "conclusions_allowed": True},
        },
    )
    out = api.invoke_tool("get_sector_strength", {"sectors": ["半导体"], "days": 45})
    assert out["rows"][0]["stage"] == "主升"

    with pytest.raises(BusinessError, match="sectors"):
        api.invoke_tool("get_sector_strength", {"sectors": []})

    monkeypatch.setattr(
        market_anchor,
        "analyze",
        lambda **kwargs: {"regime": "range_choppy", "target_date": kwargs.get("target_date")},
    )
    anchor = api.invoke_tool("get_market_anchor", {"target_date": "2026-12-30"})
    assert anchor["regime"] == "range_choppy"
    assert anchor["target_date"] == "2026-12-30"

    with pytest.raises(BusinessError, match="target_date"):
        api.invoke_tool("get_market_anchor", {"target_date": "not-a-date"})


def test_get_portfolio_health_readonly_offline(monkeypatch):
    import portfolio.manager as pm_mod

    class _FakeMgr:
        def __init__(self, virtual=False):
            self.virtual = virtual

        def health_report(self, quotes=None):
            return {"virtual": self.virtual, "quotes_passed": quotes, "status": "ok"}

    monkeypatch.setattr(pm_mod, "PortfolioManager", _FakeMgr)
    res = api.invoke_tool("get_portfolio_health", {"virtual": True, "fetch_quotes": False})
    assert res == {"virtual": True, "quotes_passed": None, "status": "ok"}


def test_get_quote_passes_max_age_sec(monkeypatch):
    seen: dict = {}

    class _Q:
        def to_dict(self):
            return {"code": "sh600519", "price": 1500.0, "source": "tencent", "fetch_time": "2026-12-30T10:00:00"}

    def _fake_get_quotes(codes, use_cache=True, max_age_sec=None):
        seen["codes"] = codes
        seen["use_cache"] = use_cache
        seen["max_age_sec"] = max_age_sec
        return [_Q()]

    monkeypatch.setattr(api, "get_quotes", _fake_get_quotes)
    res = api.invoke_tool("get_quote", {"codes": ["sh600519"], "max_age_sec": 30})
    assert seen == {"codes": ["sh600519"], "use_cache": True, "max_age_sec": 30}
    assert res["rows"][0]["code"] == "sh600519"
