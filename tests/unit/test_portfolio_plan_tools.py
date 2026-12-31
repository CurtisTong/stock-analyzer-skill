"""A3 交易计划绩效报告、一致性审计与目录解耦工具单元测试。"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from portfolio.plan_tools import (
    audit_plan_workspace,
    build_plan_performance_report,
    count_trading_days,
    migrate_plan_directory,
    render_plan_performance_report,
)


def _sample_state() -> dict:
    return {
        "initial_capital": 1000000.0,
        "cash": 900970.0,
        "start_date": "2026-12-09",
        "end_date": "2027-01-08",
        "trades": [
            {
                "date": "2026-12-10",
                "code": "sh600519",
                "name": "贵州茅台",
                "side": "buy",
                "shares": 100,
                "price": 1500.0,
                "amount": 150000.0,
                "fee": 50.0,
            },
            {
                "date": "2026-12-15",
                "code": "sh600519",
                "name": "贵州茅台",
                "side": "sell",
                "shares": 50,
                "price": 1600.0,
                "amount": 80000.0,
                "fee": 80.0,
            },
            {
                "date": "2026-12-20",
                "code": "sz000001",
                "name": "平安银行",
                "side": "buy",
                "shares": 3000,
                "price": 10.0,
                "amount": 30000.0,
                "fee": 20.0,
            },
            {
                "date": "2026-12-22",
                "code": "sz000001",
                "name": "平安银行",
                "side": "sell",
                "shares": 3000,
                "price": 9.5,
                "amount": 28500.0,
                "fee": 30.0,
            },
            {
                "date": "2026-12-23",
                "code": "sh600519",
                "name": "贵州茅台",
                "side": "buy",
                "shares": 10,
                "price": 2735.0,
                "amount": 27350.0,
                "fee": 0.0,
            },
        ],
        "positions": [
            {"code": "sh600519", "name": "贵州茅台", "shares": 60, "cost": 1706.0, "stop": 1500.0, "target": 1900.0}
        ],
        "nav_history": [
            {"date": "2026-12-10", "cash": 849950.0, "market_value": 150000.0, "nav": 999950.0},
            {"date": "2026-12-15", "cash": 929870.0, "market_value": 80000.0, "nav": 1009870.0},
            {"date": "2026-12-23", "cash": 900970.0, "market_value": 102000.0, "nav": 1002970.0},
        ],
    }


def test_count_trading_days_uses_2027_holiday_calendar():
    # 2027-01-01 元旦休市、01-02/03 周末、01-04~08 为 5 个交易日
    assert count_trading_days(date(2027, 1, 1), date(2027, 1, 8)) == 5


def test_build_plan_performance_report_metrics():
    report = build_plan_performance_report(_sample_state(), as_of=date(2027, 1, 1))
    assert report["nav"] == pytest.approx(1002970.0)
    assert report["nav_stale"] is False
    assert report["remaining_trading_days"] == 5
    assert report["trades"]["n_closed"] == 2
    assert report["trades"]["win_rate_pct"] == pytest.approx(50.0)
    assert report["trades"]["profit_loss_ratio"] is not None and report["trades"]["profit_loss_ratio"] > 1.0
    assert report["max_drawdown_pct"] < 0
    text = render_plan_performance_report(report)
    assert "账户绩效报告" in text
    assert "不构成投资建议" in text


def test_audit_plan_workspace_pass_and_failures(tmp_path: Path):
    state = _sample_state()
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "nav.csv").write_text(
        "date,cash,market_value,nav\n2026-12-23,900970.0,102000.0,1002970.0\n", encoding="utf-8"
    )
    (tmp_path / "DASHBOARD.md").write_text("# 看板\n最新净值：1,002,970.00\n见 [说明](README.md)\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# 说明\n", encoding="utf-8")

    ok_res = audit_plan_workspace(tmp_path)
    assert ok_res["ok"] is True, ok_res["issues"]

    # 制造断链与缺少止损，必须检出
    state["positions"][0]["stop"] = None
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (tmp_path / "DASHBOARD.md").write_text("# 看板\n最新净值：999.00\n[断链](missing.md)\n", encoding="utf-8")
    bad_res = audit_plan_workspace(tmp_path)
    assert bad_res["ok"] is False
    assert any("缺少止损" in msg for msg in bad_res["issues"])
    assert any("DASHBOARD" in msg for msg in bad_res["issues"])
    assert any("断链" in msg for msg in bad_res["issues"])


def test_migrate_plan_directory_dry_run_and_verified_copy(tmp_path: Path):
    src = tmp_path / "plan"
    dst = tmp_path / "private_plan"
    (src / "orders").mkdir(parents=True)
    (src / "state.json").write_text('{"cash": 100}', encoding="utf-8")
    (src / "orders" / "2026-12-30.md").write_text("# order", encoding="utf-8")

    preview = migrate_plan_directory(src, dst, dry_run=True)
    assert preview["dry_run"] is True
    assert preview["file_count"] == 2
    assert not dst.exists()

    copied = migrate_plan_directory(src, dst, dry_run=False)
    assert copied["verified"] is True
    assert copied["mismatched"] == []
    assert (dst / "orders" / "2026-12-30.md").read_text(encoding="utf-8") == "# order"
    # 源目录完好保留
    assert (src / "state.json").exists()

    with pytest.raises(FileExistsError):
        migrate_plan_directory(src, dst, dry_run=False)
