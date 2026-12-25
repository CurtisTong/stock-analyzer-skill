"""RSI 自动化：配置自动落盘（rsi_patch）与定时刷新脚本（rsi_refresh）离线单测。"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest
import yaml

import rsi_iteration as it
from config import rsi_patch as rsp
from dev import rsi_refresh as rr

REAL_YAML = Path(__file__).resolve().parents[2] / "scripts" / "config" / "rsi.yaml"


def _record(
    *,
    dirty: bool = False,
    n_pools: int = 2,
    scoring_rec: str = "enable_candidate",
    adaptive_rec: str = "keep_disabled",
    applied_scoring: bool = False,
    applied_adaptive: bool = False,
) -> dict:
    return {
        "git": {"dirty": dirty, "commit": "abc", "patch_sha256": "deadbeef" if dirty else ""},
        "evidence": {"n_pools": n_pools},
        "applied": {"scoring_enabled": applied_scoring, "adaptive_enabled": applied_adaptive},
        "recommendations": {
            "scoring_enabled": scoring_rec,
            "adaptive_enabled": adaptive_rec,
            "trend_pullback": "display_only",
            "bottom_divergence": "display_only",
        },
    }


class TestPlanConfigChanges:
    def test_enable_candidate_requires_two_pools_and_clean(self):
        changes, skipped = rsp.plan_config_changes(_record(n_pools=2, dirty=False))
        assert [(c["path"], c["from"], c["to"]) for c in changes] == [("rsi.scoring.enabled", False, True)]
        # 非开关类 recommendations 记录为 no_config_switch
        assert any(s["key"] == "trend_pullback" and s["reason"] == "no_config_switch" for s in skipped)
        assert any(s["key"] == "bottom_divergence" and s["reason"] == "no_config_switch" for s in skipped)

    def test_single_pool_enable_is_skipped(self):
        changes, skipped = rsp.plan_config_changes(_record(n_pools=1))
        assert changes == []
        assert any(s["key"] == "scoring_enabled" and s["reason"] == "requires_2_pools_oos" for s in skipped)

    def test_dirty_record_skips_everything(self):
        changes, skipped = rsp.plan_config_changes(_record(dirty=True))
        assert changes == []
        assert skipped == [{"key": "*", "reason": "record_dirty"}]

    def test_hold_for_oos_not_decisive(self):
        changes, skipped = rsp.plan_config_changes(_record(scoring_rec="hold_for_oos"))
        assert changes == []
        assert any(s["key"] == "scoring_enabled" and s["reason"] == "not_decisive" for s in skipped)

    def test_keep_disabled_disables_when_currently_on(self):
        changes, _ = rsp.plan_config_changes(
            _record(scoring_rec="keep_disabled", applied_scoring=True, adaptive_rec="keep_disabled")
        )
        assert [(c["path"], c["from"], c["to"]) for c in changes] == [("rsi.scoring.enabled", True, False)]

    def test_no_change_when_already_matches(self):
        changes, skipped = rsp.plan_config_changes(_record(scoring_rec="keep_disabled", applied_scoring=False))
        assert changes == []
        assert all(s["key"] != "scoring_enabled" for s in skipped)


class TestPatchRsiYaml:
    def test_patch_preserves_comments_and_only_target_key(self):
        text = REAL_YAML.read_text(encoding="utf-8")
        changes = [{"section": "scoring", "field": "enabled", "from": False, "to": True, "path": "rsi.scoring.enabled"}]
        new_text = rsp.patch_rsi_yaml_text(text, changes)
        old = yaml.safe_load(text)
        new = yaml.safe_load(new_text)
        assert old["rsi"]["scoring"]["enabled"] is False
        assert new["rsi"]["scoring"]["enabled"] is True
        assert new["rsi"]["adaptive"]["enabled"] == old["rsi"]["adaptive"]["enabled"]
        # 除 scoring.enabled 外语义完全一致
        expected = yaml.safe_load(text)
        expected["rsi"]["scoring"]["enabled"] = True
        assert new == expected
        # 注释块仍保留
        assert "# P2：评分门槛" in new_text
        assert "唯一阈值源" in new_text

    def test_apply_config_changes_writes_and_rejects_mismatch(self, tmp_path, monkeypatch):
        yaml_path = tmp_path / "rsi.yaml"
        yaml_path.write_text(REAL_YAML.read_text(encoding="utf-8"), encoding="utf-8")
        changes = [{"section": "scoring", "field": "enabled", "from": False, "to": True, "path": "rsi.scoring.enabled"}]
        dry = rsp.apply_config_changes(changes, yaml_path=yaml_path, dry_run=True)
        assert dry["changed"] is True and dry["written"] is False
        assert yaml.safe_load(yaml_path.read_text(encoding="utf-8"))["rsi"]["scoring"]["enabled"] is False
        real = rsp.apply_config_changes(changes, yaml_path=yaml_path, dry_run=False)
        assert real["changed"] is True and real["written"] is True
        assert yaml.safe_load(yaml_path.read_text(encoding="utf-8"))["rsi"]["scoring"]["enabled"] is True
        # 前置值与 YAML 当前值不一致 → 拒绝
        with pytest.raises(ValueError, match="前置条件不一致"):
            rsp.apply_config_changes(changes, yaml_path=yaml_path, dry_run=True)

    def test_apply_record_recommendations_dry_run(self, tmp_path, monkeypatch):
        yaml_path = tmp_path / "rsi.yaml"
        yaml_path.write_text(REAL_YAML.read_text(encoding="utf-8"), encoding="utf-8")
        monkeypatch.setattr(
            rsp,
            "get_rsi_config",
            lambda: {"scoring": {"enabled": False}, "adaptive": {"enabled": False}},
        )
        result = rsp.apply_record_recommendations(_record(n_pools=2), yaml_path=yaml_path, dry_run=True)
        assert result["changed"] is True and result["written"] is False
        assert result["changes"][0]["path"] == "rsi.scoring.enabled"
        assert yaml.safe_load(yaml_path.read_text(encoding="utf-8"))["rsi"]["scoring"]["enabled"] is False


class TestApplyAutoConfigSyncsRecord:
    def test_changed_config_updates_applied_and_pending(self, tmp_path, monkeypatch):
        yaml_path = tmp_path / "rsi.yaml"
        yaml_path.write_text(REAL_YAML.read_text(encoding="utf-8"), encoding="utf-8")

        def fake_get_rsi_config():
            data = (yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}).get("rsi") or {}
            return {
                "scoring": {"enabled": bool((data.get("scoring") or {}).get("enabled", False))},
                "adaptive": {"enabled": bool((data.get("adaptive") or {}).get("enabled", False))},
            }

        monkeypatch.setattr(rsp, "get_rsi_config", fake_get_rsi_config)
        monkeypatch.setattr(it, "get_rsi_config", fake_get_rsi_config)
        monkeypatch.setattr(it, "reload_config", lambda *a, **k: None)
        record = _record(n_pools=2, dirty=False)
        record["pending_action"] = True
        record["pending_actions"] = {"scoring_enabled": {"action": "enable"}}
        result = it._apply_auto_config(record, yaml_path=yaml_path)
        assert result["changed"] is True
        assert record["applied"] == {"scoring_enabled": True, "adaptive_enabled": False}
        assert record["pending_action"] is False and record["pending_actions"] == {}
        assert yaml.safe_load(yaml_path.read_text(encoding="utf-8"))["rsi"]["scoring"]["enabled"] is True


class TestRsiRefreshHelpers:
    def test_snapshot_bytes_deterministic_and_gzip_mtime_zero(self):
        payload = {"sh000001": {"rows": [{"day": "2026-01-01", "close": 3000.0}]}}
        a = rr.snapshot_bytes(payload)
        b = rr.snapshot_bytes(payload)
        assert a == b
        # gzip header MTIME 字段 bytes[4:8] 为 0
        assert a[4:8] == b"\x00\x00\x00\x00"
        assert json.loads(gzip.decompress(a)) == payload

    def test_store_snapshot_changes_only_once(self, tmp_path):
        path = tmp_path / "s.json.gz"
        data = rr.snapshot_bytes({"a": 1})
        assert rr.store_snapshot(path, data) is True
        assert path.read_bytes() == data
        assert rr.store_snapshot(path, data) is False
        assert rr.store_snapshot(path, rr.snapshot_bytes({"a": 2})) is True

    def test_fetch_and_store_uses_injected_fetcher(self, tmp_path):
        calls = []

        def fake_fetch(pool, start, end, override):
            calls.append((pool, start, end, override))
            return {"sh000001": {"rows": []}, "sh600000": {"rows": []}}

        out = tmp_path / "baostock_core.json.gz"
        first = rr.fetch_and_store("core", out_path=out, start="2023-01-01", end="2026-01-01", fetch_fn=fake_fetch)
        assert first["changed"] is True
        assert first["n_symbols"] == 2
        import hashlib

        assert first["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()
        second = rr.fetch_and_store("core", out_path=out, start="2023-01-01", end="2026-01-01", fetch_fn=fake_fetch)
        assert second["changed"] is False
        assert calls[0] == ("core", "2023-01-01", "2026-01-01", None)

    def test_resolve_pool_window(self):
        config = {
            "pools": {
                "core": {"stocks": []},
                "expanded": {"stocks": [], "window": {"start": "2016-01-01", "end": "2026-12-02"}},
            }
        }
        assert rr.resolve_pool_window("core", config, today="2026-12-19") == ("2023-08-14", "2026-12-19")
        assert rr.resolve_pool_window("expanded", config, today="2026-12-19") == ("2016-01-01", "2026-12-19")
        assert rr.resolve_pool_window("expanded", config, start="2018-01-01", end="2025-01-01") == (
            "2018-01-01",
            "2025-01-01",
        )
        with pytest.raises(ValueError):
            rr.resolve_pool_window("nope", config)

    def test_iteration_command_flags(self):
        update_cmd = rr._iteration_command(
            ["core", "extended"],
            auto_apply=True,
            require_clean=True,
            out_md=Path("/tmp/a.md"),
            out_json=Path("/tmp/a.json"),
        )
        assert "--update-record" in update_cmd
        assert "--require-clean" in update_cmd and "--auto-apply-config" in update_cmd
        assert update_cmd.count("--bars-json") == 2
        check_cmd = rr._iteration_command(["core", "extended"], check=True)
        assert "--check" in check_cmd and "--strict" in check_cmd
        assert "--update-record" not in check_cmd and "--auto-apply-config" not in check_cmd

    def test_cli_dry_run_prints_plan(self, capsys):
        rc = rr.main(["--dry-run"])
        assert rc == 0
        out = json.loads(capsys.readouterr().out)
        assert out["dry_run"] is True
        assert out["record_pools"] == ["core", "extended"]
        assert {p["pool"] for p in out["fetch"]} == {"core", "extended", "expanded"}

    def test_cli_push_requires_commit(self, capsys):
        rc = rr.main(["--push"])
        assert rc == 2
        assert "--commit" in capsys.readouterr().err

    def test_cli_auto_apply_requires_update_record(self, capsys):
        rc = it.main(["--fixture", "--auto-apply-config"])
        assert rc == 2
        assert "--update-record" in capsys.readouterr().err

    def test_git_is_clean_ignores_untracked(self, monkeypatch):
        from types import SimpleNamespace

        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        monkeypatch.setattr(rr, "_run", fake_run)
        assert rr.git_is_clean() is True
        assert "--untracked-files=no" in calls[0]

    def test_cli_pull_failure_returns_precondition(self, monkeypatch, capsys):
        from types import SimpleNamespace

        def fake_run(cmd, **kwargs):
            return SimpleNamespace(returncode=1, stdout="", stderr="CONFLICT")

        monkeypatch.setattr(rr, "_run", fake_run)
        rc = rr.main(["--pull"])
        assert rc == 2
        err = capsys.readouterr().err
        assert "git pull --rebase origin main 失败" in err and "CONFLICT" in err

    def test_local_slot_uses_pull_commit_push(self):
        from dev import scheduled_task as st

        slot = next(s for s in st.SLOTS if s["name"] == "rsi_refresh")
        assert slot["at"] == "18:35"
        cmd = slot["runner_command"]
        assert cmd[:4] == ["scripts/dev/scheduled_job.py", "--name", "rsi_refresh", "scripts/dev/rsi_refresh.py"]
        for flag in ("--pull", "--commit", "--push", "--auto-apply-config"):
            assert flag in cmd
