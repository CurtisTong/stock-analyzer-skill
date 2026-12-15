"""组合复盘命令行到模块的真实接线测试。"""

import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import data
from experts import calibration


def _series(start=100.0, step=0.4, days=80):
    return [
        {"adjust": "qfq", "day": (date(2026, 1, 1) + timedelta(days=i)).isoformat(), "close": start + i * step}
        for i in range(days)
    ]


@pytest.fixture
def cli(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location(
        "review_cli", Path(__file__).parents[2] / "scripts/portfolio_review.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    positions = [
        {"code": "sh600001", "name": "甲", "quantity": 1000, "cost": 10.0, "tags": ["医药"]},
        {"code": "sh600002", "name": "乙", "quantity": 500, "cost": 20.0, "tags": ["科技"]},
        {"code": "sh600003", "name": "丙", "quantity": 100, "cost": 8.0, "tags": ["医药"]},
    ]
    monkeypatch.setattr(module, "_load_account", lambda virtual: (positions, "模拟盘" if virtual else "实盘"))
    monkeypatch.setattr(module, "_quotes", lambda codes: {"sh600001": {"price": 12.0}, "sh600002": {"price": 22.0}})
    index = _series(4000, 1.0)
    stock = _series(10, 0.05)

    def fake_kline(code, scale=240, datalen=30, use_cache=True, adjust=""):
        if code == "sh000300":
            return index[-datalen:]
        return [] if code == "sh600003" else stock[-datalen:]

    monkeypatch.setattr(data, "get_kline", fake_kline)
    import portfolio.stress as stress_mod

    monkeypatch.setattr(stress_mod, "get_kline", fake_kline)

    def invoke(*args, error=False):
        monkeypatch.setattr(sys, "argv", ["portfolio_review.py", *args])
        if error:
            with pytest.raises(SystemExit) as exc:
                module.main()
            assert exc.value.code == 2
            return capsys.readouterr().err
        module.main()
        return capsys.readouterr().out

    return invoke


def test_attribution_json_reports_coverage_and_missing(cli):
    payload = json.loads(cli("attribution", "--days", "20", "-j"))
    assert payload["account"] == "实盘" and payload["period_days"] == 20
    assert payload["portfolio"]["covered_value"] > 0
    assert [row["code"] for row in payload["missing"]] == ["sh600003"]
    assert 0 < payload["portfolio"]["coverage_pct"] < 100
    assert payload["benchmark"]["return_pct"] is not None and payload["excess_return_pct"] is not None
    # 单只缺失使覆盖率降到 96.6%，高于门槛，允许结论但必须点名缺口。
    assert payload["conclusions_allowed"] is True
    text = cli("attribution", "--days", "20")
    assert "覆盖" in text and "sh600003" in text


def test_attribution_blocks_conclusions_when_no_holding_covered(cli, monkeypatch):
    monkeypatch.setattr(data, "get_kline", lambda *args, **kwargs: [])
    payload = json.loads(cli("attribution", "--days", "20", "-j"))
    assert payload["portfolio"]["coverage_pct"] == 0
    assert payload["conclusions_allowed"] is False and payload["missing"]


def test_stress_json_discloses_assumptions(cli):
    payload = json.loads(cli("stress", "--days", "60", "-j"))
    assert payload["scenarios"] and payload["missing"]
    assert all({"key", "loss_pct", "assumptions", "status"} <= set(item) for item in payload["scenarios"])
    assert any("beta" in " ".join(item["assumptions"]) for item in payload["scenarios"])
    assert payload["conclusions_allowed"] is False
    text = cli("stress", "--days", "60")
    assert "情景" in text and "不构成投资建议" in text


def test_custom_scenario_reaches_module(cli):
    payload = json.loads(
        cli(
            "stress",
            "--days",
            "60",
            "--market-shock",
            "-8",
            "--sector",
            "医药",
            "--sector-shock",
            "-20",
            "--label",
            "医药回调",
            "-j",
        )
    )
    custom = [item for item in payload["scenarios"] if item["key"] == "custom"]
    assert custom and custom[0]["label"] == "医药回调"


def test_profile_uses_settled_windows_only(cli, tmp_path, monkeypatch):
    store = tmp_path / "expert_calibration.json"
    store.write_text(
        json.dumps(
            {
                "predictions": [
                    {
                        "stock": "sh600001",
                        "date": "2025-01-01",
                        "window_results": {
                            "2025-01-15": {"experts": {"lynch": {"score": 80, "direction": "看多", "correct": True}}},
                            "2025-06-30": {"experts": {"lynch": {"score": 30, "direction": "看空", "correct": False}}},
                        },
                    }
                ]
            }
        )
    )
    monkeypatch.setattr(calibration, "_CALIBRATION_FILE", store)
    payload = json.loads(cli("profile", "--min-samples", "1", "-j"))
    profile = payload["experts"]["lynch"]
    assert profile["overall"] == {"events": 2, "correct": 1, "hit_rate_pct": 50.0, "status": "ok"}
    assert profile["by_horizon"]["short"]["events"] == 1
    assert payload["synthetic"] is False
    assert "样本不足" in cli("profile", "--min-samples", "10")


def test_invalid_days_rejected(cli):
    assert "至少" in cli("attribution", "--days", "1", error=True)
    assert "40" in cli("stress", "--days", "1", error=True)
