"""docs/code-review-2026-11-27.md §4.11 顶层 CLI `-j` 契约剩余问题回归测试。

覆盖 5 组：
(a) `market_breadth.py` 只认 `--json`（`-j` → argparse rc=2）
(b) `monitor.py` 只认 `--json/--log-json`（`-j` → rc=2）
(c) `strategy_performance.py` / `sentiment_panel.py` 子命令 `-j` 覆盖父解析器
    （`-j report` 走文本、`report -j` 走 JSON）
(d) `calibration_sync.py` / `calibration_backfill.py` / `perf_bench.py`
    继承全局 `-j` 却从不输出 JSON（"接受却忽略"）

断言方式：argparse 层直接断言两种参数顺序等价；JSON 端到端断言 stdout
整体可被 `json.loads` 解析（旧实现要么 rc=2，要么输出中文文本）。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PKG_ROOT / "scripts"))
sys.path.insert(0, str(PKG_ROOT))


def _load_top_module(name: str):
    """按文件路径加载顶层脚本（避开 monitor 包同名冲突）。"""
    spec = importlib.util.spec_from_file_location(name, PKG_ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def monitor_cli():
    return _load_top_module("monitor")


# ═══════════════════════════════════════════════════════════════
# (a) market_breadth：-j 与 --json 等价
# ═══════════════════════════════════════════════════════════════


class TestMarketBreadthJsonFlag:
    def test_dash_j_sets_json_output(self):
        import market_breadth as mb

        assert mb.build_parser().parse_args(["-j"]).json is True

    def test_long_json_still_supported(self):
        import market_breadth as mb

        assert mb.build_parser().parse_args(["--json"]).json is True

    def test_default_is_text(self):
        import market_breadth as mb

        assert mb.build_parser().parse_args([]).json is False

    def test_dash_j_main_outputs_valid_json(self, monkeypatch, capsys):
        """端到端：`-j` 走 main() 时 stdout 必须是合法 JSON（不联网）。"""
        import market_breadth as mb

        monkeypatch.setattr(mb, "get_market_breadth", lambda: {"limit_up_count": 5, "_degraded": False})
        monkeypatch.setattr(mb, "get_market_state", lambda breadth: {"state": "中性", "confidence": 0.5})
        monkeypatch.setattr(sys, "argv", ["market_breadth.py", "-j"])
        mb.main()
        payload = json.loads(capsys.readouterr().out)
        assert payload["breadth"]["limit_up_count"] == 5


# ═══════════════════════════════════════════════════════════════
# (b) monitor：-j / --json / --log-json 三者等价（dest 仍为 log_json）
# ═══════════════════════════════════════════════════════════════


class TestMonitorJsonFlag:
    def test_dash_j_sets_log_json(self, monitor_cli):
        assert monitor_cli.build_parser().parse_args(["-j"]).log_json is True

    def test_json_and_log_json_aliases_keep_semantics(self, monitor_cli):
        parser = monitor_cli.build_parser()
        assert parser.parse_args(["--json"]).log_json is True
        assert parser.parse_args(["--log-json"]).log_json is True

    def test_with_other_options(self, monitor_cli):
        args = monitor_cli.build_parser().parse_args(["--sources", "-j"])
        assert args.sources is True and args.log_json is True

    def test_default_is_text(self, monitor_cli):
        assert monitor_cli.build_parser().parse_args([]).log_json is False

    def test_health_check_json_output(self, monitor_cli, monkeypatch, capsys):
        """run_health_check(log_json=True) 输出合法 JSON（不触网、不读真实缓存）。"""
        monkeypatch.setattr(
            monitor_cli,
            "check_cache_status",
            lambda: {"total_files": 0, "total_size_kb": 0, "expired_files": 0, "by_prefix": {}},
        )
        monkeypatch.setattr(monitor_cli, "check_sources", lambda: {})
        monitor_cli.run_health_check(log_json=True)
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"]["total_fetchers"] == 0


# ═══════════════════════════════════════════════════════════════
# (c) 子命令 -j 不得覆盖父解析器的全局 -j（两种顺序等价）
# ═══════════════════════════════════════════════════════════════


class TestSubcommandJsonNotOverridingGlobal:
    @pytest.mark.parametrize("sub", ["record", "report", "compare"])
    def test_strategy_performance_both_orders(self, sub):
        import strategy_performance as sp

        parser = sp.build_parser()
        assert parser.parse_args(["-j", sub]).json_output is True
        assert parser.parse_args([sub, "-j"]).json_output is True
        assert parser.parse_args([sub]).json_output is False

    @pytest.mark.parametrize("sub", ["refresh", "show"])
    def test_sentiment_panel_both_orders(self, sub):
        import sentiment_panel as sn

        parser = sn.build_parser()
        assert parser.parse_args(["-j", sub]).json_output is True
        assert parser.parse_args([sub, "-j"]).json_output is True
        assert parser.parse_args([sub]).json_output is False

    def test_strategy_performance_report_json_end_to_end(self, monkeypatch, capsys, tmp_path):
        """`-j report` 与 `report -j` 都必须输出 JSON（旧实现前者是文本）。"""
        import strategy_performance as sp

        perf = tmp_path / "strategy_performance.json"
        perf.write_text(json.dumps({"records": []}), encoding="utf-8")
        monkeypatch.setattr(sp, "PERFORMANCE_FILE", perf)

        for argv in (["strategy_performance.py", "-j", "report"], ["strategy_performance.py", "report", "-j"]):
            monkeypatch.setattr(sys, "argv", argv)
            sp.main()
            out = capsys.readouterr().out
            assert json.loads(out)["by_month"] == {}, f"{argv} 输出不是 JSON: {out[:120]}"

    def test_strategy_performance_report_text_without_flag(self, monkeypatch, capsys, tmp_path):
        """不带 -j 时保持人类可读文本（防止修成"永远 JSON"）。"""
        import strategy_performance as sp

        perf = tmp_path / "strategy_performance.json"
        perf.write_text(json.dumps({"records": []}), encoding="utf-8")
        monkeypatch.setattr(sp, "PERFORMANCE_FILE", perf)
        monkeypatch.setattr(sys, "argv", ["strategy_performance.py", "report"])
        sp.main()
        out = capsys.readouterr().out
        assert "按月报告" in out
        with pytest.raises(json.JSONDecodeError):
            json.loads(out)


# ═══════════════════════════════════════════════════════════════
# (d) 三个"继承 -j 却从不输出 JSON"的脚本现在必须输出结构化结果
# ═══════════════════════════════════════════════════════════════


class TestCalibrationSyncJson:
    def test_status_dash_j_both_orders(self):
        import calibration_sync as cs

        parser = cs.build_parser()
        assert parser.parse_args(["--status", "-j"]).json_output is True
        assert parser.parse_args(["-j", "--status"]).json_output is True
        assert parser.parse_args(["--status"]).json_output is False

    def test_status_main_outputs_valid_json(self, monkeypatch, capsys, tmp_path):
        """实测复现：`calibration_sync.py --status -j` 曾输出中文表格 rc=0。"""
        import calibration_sync as cs

        monkeypatch.setattr(cs, "_CALIBRATION_FILE", tmp_path / "expert_calibration.json")
        monkeypatch.setattr(cs, "_find_gist", lambda: None)  # 不调用 gh CLI
        monkeypatch.setattr(sys, "argv", ["calibration_sync.py", "--status", "-j"])
        cs.main()
        payload = json.loads(capsys.readouterr().out)
        assert payload["command"] == "status"
        assert payload["remote"]["gist_id"] is None
        assert payload["local"]["exists"] is False

    def test_status_key_fields_cover_text_output(self, monkeypatch, capsys, tmp_path):
        """JSON 字段要覆盖文本输出的关键信息（本地/远程条数与已验证数）。"""
        import calibration_sync as cs

        calib = tmp_path / "expert_calibration.json"
        calib.write_text(
            json.dumps(
                {
                    "predictions": [{"stock": "sh600989", "verified": True}, {"stock": "sh600519"}],
                    "experts": {"lynch": {"events": 2, "correct": 1}},
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(cs, "_CALIBRATION_FILE", calib)
        monkeypatch.setattr(cs, "_find_gist", lambda: None)
        monkeypatch.setattr(sys, "argv", ["calibration_sync.py", "--status", "-j"])
        cs.main()
        payload = json.loads(capsys.readouterr().out)
        assert payload["local"] == {
            "exists": True,
            "predictions": 2,
            "verified": 1,
            "experts_with_data": 1,
        }


class TestCalibrationBackfillJson:
    @pytest.mark.parametrize("sub", ["status", "verify"])
    def test_dash_j_both_orders(self, sub):
        import calibration_backfill as cb

        parser = cb.build_parser()
        assert parser.parse_args(["-j", sub]).json_output is True
        assert parser.parse_args([sub, "-j"]).json_output is True
        assert parser.parse_args([sub]).json_output is False

    def test_import_dash_j_after_subcommand(self, tmp_path):
        import calibration_backfill as cb

        args = cb.build_parser().parse_args(["import", "--file", str(tmp_path / "x.json"), "-j"])
        assert args.json_output is True

    def test_status_main_outputs_valid_json(self, monkeypatch, capsys):
        import calibration_backfill as cb

        monkeypatch.setattr(cb, "get_pending_predictions", lambda: [])
        monkeypatch.setattr(
            cb,
            "get_calibration",
            lambda: {"lynch": {"events": 4, "correct": 3, "last_updated": "2026-11-01"}},
        )
        monkeypatch.setattr(sys, "argv", ["calibration_backfill.py", "status", "-j"])
        cb.main()
        payload = json.loads(capsys.readouterr().out)
        assert payload["command"] == "status"
        assert payload["pending_count"] == 0
        assert payload["experts"]["lynch"]["accuracy_pct"] == 75.0

    def test_status_text_without_flag(self, monkeypatch, capsys):
        import calibration_backfill as cb

        monkeypatch.setattr(cb, "get_pending_predictions", lambda: [])
        monkeypatch.setattr(cb, "get_calibration", lambda: {})
        monkeypatch.setattr(sys, "argv", ["calibration_backfill.py", "status"])
        cb.main()
        assert "校准数据状态" in capsys.readouterr().out


class TestPerfBenchJson:
    @pytest.mark.parametrize("sub", ["all", "screener", "backtest", "save"])
    def test_dash_j_both_orders(self, sub):
        import perf_bench as pb

        parser = pb.build_parser()
        assert parser.parse_args(["-j", sub]).json_output is True
        assert parser.parse_args([sub, "-j"]).json_output is True
        assert parser.parse_args([sub]).json_output is False

    def test_main_outputs_valid_json_and_redirects_progress(self, monkeypatch, capsys):
        """JSON 模式下 stdout 只能是 JSON；被压测模块的进度行降级到 stderr。"""
        import perf_bench as pb

        def fake_bench(codes, rounds):
            print("被压测模块的进度行")  # 模拟 screener/backtest 的进度打印
            return {"module": "screener.analyze_code", "avg_per_round": 0.1}

        monkeypatch.setattr(pb, "bench_screener", fake_bench)
        monkeypatch.setattr(pb, "bench_backtest", fake_bench)
        monkeypatch.setattr(sys, "argv", ["perf_bench.py", "screener", "-j"])
        pb.main()
        captured = capsys.readouterr()
        payload = json.loads(captured.out)  # 整体可解析 = 没有进度污染
        assert payload["command"] == "screener"
        assert payload["results"]["screener"]["avg_per_round"] == 0.1
