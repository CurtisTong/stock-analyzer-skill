"""screener 消费同日 close_snapshot 的 regime 口径（离线单测）。

锁定：
- snapshot regime 枚举映射到 strategies.regime.RegimeState，并保留快照来源/时间/降级标注；
- 快照缺失/过期/日期不符/regime 未知 → CloseSnapshotUnavailableError（CLI exit 2 data_not_ready），
  不静默回退到 detect_signals 实时检测；
- run_screening 显式使用快照 regime 时不调用 detect_signals；
- JSON 信封带 regime_source，文本模式打印口径行。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest


def _write_snapshot(
    path: Path,
    *,
    captured_at: str = "2026-12-20T15:05:00+08:00",
    target_date: str = "2026-12-20",
    regime: str = "sideways",
    degraded_fields: list[str] | None = None,
):
    payload = {
        "as_of": "2026-12-20T15:05:00",
        "regime": regime,
        "regime_label_zh": "震荡",
        "regime_confidence": "medium",
        "index_code": "sh000300",
        "index_change_pct": 0.12,
        "data_quality": {"degraded_fields": degraded_fields or []},
    }
    path.write_text(
        json.dumps(
            {
                "slot": "close_snapshot",
                "slot_at": "15:05",
                "target_date": target_date,
                "captured_at": captured_at,
                "source": "test",
                "payload": payload,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return payload


def _snapshot_args(path: Path | None = None):
    return SimpleNamespace(from_close_snapshot=True, close_snapshot=str(path) if path else None)


def test_resolve_close_snapshot_maps_regime_and_annotates_source(tmp_path: Path):
    from business.screening_pipeline import resolve_close_snapshot_regime
    from strategies.regime import RegimeState

    path = tmp_path / "close_snapshot.json"
    _write_snapshot(path, regime="sideways", degraded_fields=["breadth"])
    regime, source = resolve_close_snapshot_regime(_snapshot_args(path), now=datetime(2026, 12, 20, 16, 30))
    assert regime is RegimeState.RANGE
    assert source["source"] == "close_snapshot"
    assert source["snapshot_regime"] == "sideways"
    assert source["mapped_regime"] == "range"
    assert source["snapshot_regime_confidence"] == "medium"
    assert source["snapshot_degraded_fields"] == ["breadth"]
    assert source["target_date"] == "2026-12-20"
    assert source["captured_at"] == "2026-12-20T15:05:00+08:00"


@pytest.mark.parametrize(
    "regime,expected",
    [("bull", "bull"), ("bear", "bear"), ("panic", "panic"), ("defensive", "bear"), ("euphoria", "bull")],
)
def test_resolve_close_snapshot_regime_mapping(tmp_path: Path, regime: str, expected: str):
    from business.screening_pipeline import resolve_close_snapshot_regime

    path = tmp_path / "s.json"
    _write_snapshot(path, regime=regime)
    mapped, _ = resolve_close_snapshot_regime(_snapshot_args(path), now=datetime(2026, 12, 20, 16, 30))
    assert mapped.value == expected


def test_resolve_close_snapshot_rejects_missing_stale_mismatch_and_unknown(tmp_path: Path):
    from business.screening_pipeline import CloseSnapshotUnavailableError, resolve_close_snapshot_regime

    with pytest.raises(CloseSnapshotUnavailableError, match="missing"):
        resolve_close_snapshot_regime(_snapshot_args(tmp_path / "absent.json"), now=datetime(2026, 12, 20, 16, 30))

    path = tmp_path / "s.json"
    _write_snapshot(path)
    with pytest.raises(CloseSnapshotUnavailableError, match="stale"):
        resolve_close_snapshot_regime(_snapshot_args(path), now=datetime(2026, 12, 22, 16, 30))
    _write_snapshot(path, target_date="2026-12-19")
    with pytest.raises(CloseSnapshotUnavailableError, match="date_mismatch"):
        resolve_close_snapshot_regime(_snapshot_args(path), now=datetime(2026, 12, 20, 16, 30))

    _write_snapshot(path, regime="unknown_xyz")
    with pytest.raises(CloseSnapshotUnavailableError, match="regime 不可用"):
        resolve_close_snapshot_regime(_snapshot_args(path), now=datetime(2026, 12, 20, 16, 30))


def test_run_screening_uses_snapshot_regime_without_detect_signals(tmp_path: Path, monkeypatch, freeze_time):
    import business.screening_pipeline as sp
    import strategies.regime as sr

    freeze_time("2026-12-20 16:30:00")
    path = tmp_path / "close_snapshot.json"
    _write_snapshot(path, regime="bull")
    monkeypatch.setenv("TARGET_DATE", "2026-12-20")

    quotes = [{"code": "sh600000", "name": "浦发银行", "price": 10.0, "amount": 100000.0, "total_cap": 100.0}]
    monkeypatch.setattr(sp, "load_universe", lambda args: ["sh600000"])
    monkeypatch.setattr(sp, "fetch_batch_dicts", lambda codes: list(quotes))
    monkeypatch.setattr(sp, "prefetch_finance_all", lambda codes: {"sh600000": [{"eps": 1.0}]})
    monkeypatch.setattr(sp, "prefetch_kline_after_close", lambda codes, **kw: ({}, [], []))

    def _boom(*args, **kwargs):
        raise AssertionError("--from-close-snapshot 命中时不得调用实时 detect_signals")

    monkeypatch.setattr(sr, "detect_signals", _boom)
    seen_regimes = []

    def fake_analyze(q, strategy, args, finance_cache, regime=None, kline_cache=None):
        seen_regimes.append(regime)
        return {"code": q["code"], "score": 70.0, "rejected": [], "price": q["price"]}

    monkeypatch.setattr(sp, "analyze_code", fake_analyze)
    monkeypatch.setattr(sp, "_apply_sector_momentum", lambda rows, exclude: rows)
    args = SimpleNamespace(
        full_market=False,
        two_stage=False,
        from_close_snapshot=True,
        close_snapshot=str(path),
        no_regime=False,
        no_macro=True,
        strategy="balanced",
        top=1,
        no_normalize=True,
        no_constraints=True,
        snapshot=False,
        exclude_sector_momentum=False,
        min_amount=0,
        min_cap=0,
        exclude_loss=False,
        no_chip=True,
    )
    result = sp.run_screening(args)
    assert result["regime"].value == "bull"
    assert seen_regimes and seen_regimes[0].value == "bull"
    assert result["regime_source"]["source"] == "close_snapshot"
    assert result["regime_source"]["snapshot_regime"] == "bull"


def test_screener_cli_envelope_and_text_include_regime_source(monkeypatch, capsys):
    import screener

    source = {
        "source": "close_snapshot",
        "target_date": "2026-12-20",
        "captured_at": "2026-12-20T15:05:00+08:00",
        "snapshot_regime": "sideways",
        "snapshot_regime_confidence": "medium",
        "snapshot_degraded_fields": ["breadth"],
        "mapped_regime": "range",
    }
    row = {
        "code": "sh600519",
        "name": "贵州茅台",
        "price": 100.0,
        "score": 88.0,
        "rejected": False,
        "board": "主板",
        "industry": "白酒",
        "trend": 1,
        "momentum": 50.0,
    }
    monkeypatch.setattr(
        screener,
        "run_screening",
        lambda *a, **k: {"halted": False, "rows": [dict(row)], "data_warnings": [], "regime_source": source},
    )
    monkeypatch.setattr(screener, "_print_mainline_deviation_warning", lambda *a, **k: None)
    parser = screener._build_parser()
    args = parser.parse_args(["-j", "--json-envelope", "--from-close-snapshot", "--codes", "sh600519"])
    screener._run_main(args, parser)
    payload = json.loads(capsys.readouterr().out)
    assert payload["regime_source"] == source

    args = parser.parse_args(["--from-close-snapshot", "--codes", "sh600519"])
    screener._run_main(args, parser)
    out = capsys.readouterr().out
    assert "市场状态口径: close_snapshot" in out
    assert "mapped=range" in out


def test_screener_cli_snapshot_unavailable_exits_data_not_ready(monkeypatch, capsys):
    import screener
    from business.screening_pipeline import CloseSnapshotUnavailableError

    def _raise(*args, **kwargs):
        raise CloseSnapshotUnavailableError("close_snapshot 不可用: missing")

    monkeypatch.setattr(screener, "run_screening", _raise)
    parser = screener._build_parser()
    args = parser.parse_args(["-j", "--from-close-snapshot", "--codes", "sh600519"])
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)
    assert exc_info.value.code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "data_not_ready"
    assert "close_snapshot 不可用" in payload["error"]


def test_screener_cli_rejects_close_snapshot_without_flag_and_no_regime_conflict(capsys):
    import screener

    parser = screener._build_parser()
    args = parser.parse_args(["--close-snapshot", "/tmp/x.json", "--codes", "sh600519"])
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)
    assert exc_info.value.code == 2
    assert "--close-snapshot 仅用于 --from-close-snapshot" in capsys.readouterr().err

    args = parser.parse_args(["--from-close-snapshot", "--no-regime", "--codes", "sh600519"])
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)
    assert exc_info.value.code == 2
    assert "不能同时使用" in capsys.readouterr().err
