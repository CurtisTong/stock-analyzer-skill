"""2026-11-30 审查 §6.1 P1-21/P1-22、§6.3 P1-15 回归测试。

聚合型 CLI 的机器可读契约此前双向失效：
- 面一（失败）：`screener/announcements/events/chip/chip_dist/industry_beta`
  无数据/全失败仍 rc0（有的还输出"无重大事件"假结论）；`backtest`
  的 `--all/--walk-forward/--optimize` 全失败仍 rc0，optimize 还把
  `best_sharpe=-999` 当成功。
- 面二（成功）：`factor_ic/multi_stock_backtest/backtest --benchmark`
  的 `-j` stdout 混入中文进度或整段 markdown，`json.loads(stdout)` 必炸。

子进程固定取数与时间，真实执行 CLI、回测和 JSON 序列化，任何失败均不重试。
事件层另行区分取数失败与确实无事件。
"""

from __future__ import annotations

import json
import math
import sys
from types import SimpleNamespace

import pytest

from tests.helpers.offline_cli import ROOT, STOCKS, run_offline_cli

sys.path.insert(0, str(ROOT / "scripts"))


# ═══════════════════════════════════════════════════════════════
# 面一：无数据/全失败 → 合法 JSON（含 error/error_code）+ 非 0 退出
# ═══════════════════════════════════════════════════════════════

FAILURE_CASES = [
    pytest.param(
        "screener.py",
        ("-j", "--codes", "sh999999", "--strategy", "balanced", "--no-macro", "--no-regime"),
        id="screener-empty-result",  # 宏观 RED 另有独立用例
    ),
    pytest.param("announcements.py", ("-j", "sh999999"), id="announcements-invalid-code"),
    pytest.param("events.py", ("-j", "sh999999"), id="events-invalid-code"),
    pytest.param("chip.py", ("-j", "sh999999"), id="chip-invalid-code"),
    pytest.param("chip_dist.py", ("-j", "sh999999"), id="chip_dist-invalid-code"),
    pytest.param("industry_beta.py", ("-j", "sh999999"), id="industry_beta-invalid-code"),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh999999", "--all", "--days", "10", "--rounds", "2"),
        id="backtest-all-no-result",
    ),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh999999", "--walk-forward", "--n-windows", "2", "--train-days", "20", "--test-days", "10"),
        id="backtest-walk-forward-no-result",
    ),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh999999", "--optimize", "--days", "10", "--no-validate"),
        id="backtest-optimize-no-result",
    ),
    pytest.param(
        "factor_ic.py",
        ("-j", "--codes", "sh999999", "--days", "10", "--rounds", "2"),
        id="factor_ic-no-result",
    ),
    pytest.param(
        "multi_stock_backtest.py",
        ("-j", "--codes", "sh999999", "--strategies", "balanced", "--total-days", "10"),
        id="multi_stock_backtest-no-result",
    ),
]


@pytest.mark.parametrize("script,args", FAILURE_CASES)
def test_aggregator_no_data_emits_json_error_and_nonzero(script, args):
    """无数据/全失败必须是「JSON error + exit != 0」，不能 rc0 + 空结构。"""
    cp = run_offline_cli(script, *args)
    assert cp.returncode != 0, f"{script} {args} 失败仍 rc=0；stdout={cp.stdout[:300]}"
    assert cp.stdout.strip(), cp.stderr
    payload = json.loads(cp.stdout)
    assert payload.get("error"), f"{script} 缺少 error 字段: {payload}"
    if script == "screener.py":
        assert cp.returncode == 1 and payload["error_code"] == "no_data"
    elif script == "events.py":
        assert payload["data_quality"]["failed_domains"] == ["event.invalid_code"]
    assert payload.get("error_code") in ("no_data", "compute_failed", "halted_by_risk"), payload


# ═══════════════════════════════════════════════════════════════
# 面二：-j 成功 stdout 纯 JSON（进度/markdown 全部走 stderr）
# ═══════════════════════════════════════════════════════════════

SUCCESS_CASES = [
    pytest.param(
        "factor_ic.py",
        # IC 计算要求同一截面至少 5 只股票。
        ("-j", "--codes", ",".join(STOCKS), "--days", "20", "--rounds", "2", "--top", str(len(STOCKS))),
        ("strategy", "ic", "samples"),
        id="factor_ic-valid-code",
    ),
    pytest.param(
        "multi_stock_backtest.py",
        ("-j", "--codes", "sh600519", "--strategies", "balanced", "--total-days", "20", "--top", "1"),
        ("has_result", "strategies", "benchmarks"),
        id="multi_stock_backtest-valid-code",
    ),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh600519", "--days", "20", "--rounds", "2", "--benchmark", "sh000300"),
        ("strategy", "data_quality"),
        id="backtest-benchmark-valid-code",
    ),
]


@pytest.mark.parametrize("script,args,required_keys", SUCCESS_CASES)
def test_json_mode_stdout_is_pure_json(script, args, required_keys):
    """成功输出整体可解析，且必须来自有效样本和真实计算。"""
    cp = run_offline_cli(script, *args)
    assert cp.stdout.strip(), f"{script} stdout 为空；stderr={cp.stderr[-400:]}"
    payload = json.loads(cp.stdout)
    if cp.returncode != 0:
        assert payload.get("error"), f"{script} 失败但 stdout 无 error: {payload}"
    assert cp.returncode == 0, (payload, cp.stderr)
    for key in required_keys:
        assert key in payload, f"{script} 缺少字段 {key}: {list(payload)[:8]}"
    if script == "factor_ic.py":
        assert payload["samples"] == 2 * len(STOCKS)
        assert payload["ic_stats"]["momentum"]["samples"] == payload["samples"]
        assert 0 < abs(payload["ic"]["momentum"]) <= 1
    elif script == "multi_stock_backtest.py":
        assert payload["has_result"] is True
        assert payload["strategies"][0]["effective_universe_size"] == 1
        assert {row["code"] for row in payload["benchmarks"]} == {"sh000300", "sh000905"}
        for row in payload["strategies"] + payload["benchmarks"]:
            assert math.isfinite(row["total_return_pct"])
    else:
        assert payload["data_quality"]["status"] == "ok"
        assert payload["total_trades"] > 0
        assert payload["benchmark"] == "sh000300"
        assert math.isfinite(payload["information_ratios"]["sh000300"])


# ═══════════════════════════════════════════════════════════════
# events：区分「取数失败/标的无效」与「确实无事件」（离线）
# ═══════════════════════════════════════════════════════════════


def _fake_fetcher(name: str = "event_mock", result=None, exc: Exception | None = None):
    """构造最小 event fetcher stub（供 fetch_with_breaker 属性访问）。"""
    f = SimpleNamespace()
    f.name = name
    f.provider = "mock"
    f.is_available = lambda: True
    f.on_failure = lambda: None
    f.on_success = lambda: None

    def _fetch(*args, **kwargs):
        if exc is not None:
            raise exc
        return result

    f.fetch = _fetch
    return f


class _StaticRegistry:
    def __init__(self, fetchers):
        self._fetchers = fetchers

    def get_all(self):
        return self._fetchers


def _patch_event_fetchers(monkeypatch, fetchers):
    """替换 event 注册表（保留真实 fetch_with_breaker，异常/指标路径与生产一致）。"""
    import data.event as event_mod

    monkeypatch.setattr(event_mod, "_registry", _StaticRegistry(fetchers))
    return event_mod


def _empty_event_fetchers():
    from data.event import EVENT_TYPES

    return [_fake_fetcher(kind, result={"type": kind, "items": []}) for kind in EVENT_TYPES]


class TestEventsFetchFailureVsNoEvents:
    """P1-15：取数失败 ≠ 确实无事件。"""

    def test_all_fetchers_failed_is_failed_not_no_events(self, monkeypatch):
        fetchers = [
            _fake_fetcher("f1", exc=ConnectionError("boom")),
            _fake_fetcher("f2", exc=TimeoutError("timeout")),
        ]
        event_mod = _patch_event_fetchers(monkeypatch, fetchers)
        result = event_mod.get_events("sh600519")
        assert result["data_quality"]["status"] == "failed"
        assert result["data_quality"]["conclusions_allowed"] is False
        assert len(result["data_quality"]["failed_domains"]) == 2
        assert "无重大事件" not in result["summary"]

    def test_partial_failure_is_degraded_and_no_no_event_claim(self, monkeypatch):
        fetchers = [
            _fake_fetcher("ok", result={"type": "earnings", "items": []}),
            _fake_fetcher("bad", exc=ConnectionError("boom")),
        ]
        event_mod = _patch_event_fetchers(monkeypatch, fetchers)
        result = event_mod.get_events("sh600519")
        assert result["data_quality"]["status"] == "degraded"
        assert result["data_quality"]["failed_domains"] == ["bad"]
        assert "无重大事件" not in result["summary"]
        assert "无法下" in result["summary"] or "取数失败" in result["summary"]

    def test_valid_code_no_events_stays_ok(self, monkeypatch):
        fetchers = _empty_event_fetchers()
        event_mod = _patch_event_fetchers(monkeypatch, fetchers)
        monkeypatch.setattr(event_mod, "_code_has_quote", lambda code: True)
        result = event_mod.get_events("sh600519", probe_invalid_code=True)
        assert result["data_quality"]["status"] == "ok"
        assert "无重大事件" in result["summary"]

    def test_invalid_code_marked_failed(self, monkeypatch):
        fetchers = _empty_event_fetchers()
        event_mod = _patch_event_fetchers(monkeypatch, fetchers)
        monkeypatch.setattr(event_mod, "_code_has_quote", lambda code: False)
        result = event_mod.get_events("sh999999", probe_invalid_code=True)
        assert result["data_quality"]["status"] == "failed"
        assert "event.invalid_code" in result["data_quality"]["failed_domains"]
        assert "无重大事件" not in result["summary"]

    def test_partial_empty_sources_do_not_hide_invalid_code(self, monkeypatch):
        event_mod = _patch_event_fetchers(monkeypatch, [_fake_fetcher("ok", result={"type": "earnings", "items": []})])
        monkeypatch.setattr(event_mod, "_code_has_quote", lambda code: False)
        result = event_mod.get_events("sh999999", probe_invalid_code=True)
        assert result["data_quality"]["status"] == "failed"
        assert "event.invalid_code" in result["data_quality"]["failed_domains"]

    def test_probe_skipped_by_default_for_batch_consumers(self, monkeypatch):
        """内部批量调用方（事件因子）不传 probe 时不得逐票探测行情。"""
        fetchers = _empty_event_fetchers()
        event_mod = _patch_event_fetchers(monkeypatch, fetchers)
        called = {"n": 0}

        def _probe(code):
            called["n"] += 1
            return False

        monkeypatch.setattr(event_mod, "_code_has_quote", _probe)
        result = event_mod.get_events("sh600519")
        assert called["n"] == 0
        assert result["data_quality"]["status"] == "ok"


class TestEventsCliContract:
    """events.py CLI：失败 JSON + exit 1；degraded 输出 data_quality 且不改写摘要。"""

    def _run_main(self, monkeypatch, capsys, payload):
        import events

        monkeypatch.setattr(events, "get_events", lambda code, days, **kw: payload)
        monkeypatch.setattr(sys, "argv", ["events.py", "-j", "sh999999"])
        code = 0
        try:
            events.main()
        except SystemExit as exc:
            code = exc.code
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def test_failed_status_emits_json_error_and_exit1(self, monkeypatch, capsys):
        payload = {
            "code": "sh999999",
            "query_days": 30,
            "earnings": [],
            "lockup": [],
            "dividend": [],
            "shareholder": [],
            "violation": [],
            "forecast": [],
            "summary": "事件取数失败（2 个数据域失败），无法判断是否有重大事件",
            "data_quality": {
                "status": "failed",
                "failed_domains": ["f1", "f2"],
                "total_fetchers": 2,
                "failed_count": 2,
                "conclusions_allowed": False,
            },
        }
        code, out, _err = self._run_main(monkeypatch, capsys, payload)
        assert code == 1
        result = json.loads(out)
        assert result["error_code"] == "no_data"
        assert result["error"]

    def test_degraded_status_outputs_data_quality_without_no_event_claim(self, monkeypatch, capsys):
        payload = {
            "code": "sh600519",
            "query_days": 30,
            "earnings": [],
            "lockup": [],
            "dividend": [],
            "shareholder": [],
            "violation": [],
            "forecast": [],
            "summary": "部分事件数据域取数失败，无法判断是否有重大事件",
            "data_quality": {
                "status": "degraded",
                "failed_domains": ["f1"],
                "total_fetchers": 2,
                "failed_count": 1,
                "conclusions_allowed": False,
            },
        }
        code, out, _err = self._run_main(monkeypatch, capsys, payload)
        assert code == 0
        result = json.loads(out)
        assert result["data_quality"]["status"] == "degraded"
        assert result["data_quality"]["failed_domains"] == ["f1"]
        assert "无重大事件" not in result["summary"]


# ═══════════════════════════════════════════════════════════════
# 输出层离线断言（不依赖网络）
# ═══════════════════════════════════════════════════════════════


class TestBacktestPayloadHasResult:
    """P1-21：optimize 的 best_sharpe=-999 不得判成功。"""

    def test_optimize_sentinel_is_failure(self):
        from backtest.cli import _payload_has_result

        assert not _payload_has_result(
            {"strategy": "balanced", "best_sharpe": -999, "all_results": [], "best_weights": {"quality": 0.28}}
        )

    def test_optimize_with_trials_is_success(self):
        from backtest.cli import _payload_has_result

        assert _payload_has_result(
            {"strategy": "balanced", "best_sharpe": 1.2, "all_results": [{"sharpe": 1.2}], "best_weights": {}}
        )

    def test_walk_forward_requires_valid_window(self):
        from backtest.cli import _payload_has_result

        assert not _payload_has_result({"n_valid_windows": 0, "oos_total_return_pct": 0.0, "errors": ["x"]})
        assert _payload_has_result({"n_valid_windows": 2, "oos_total_return_pct": 3.5})


class TestIndustryBetaMainContract:
    """industry_beta 的判空分支必须可达（beta=None 的 truthy dict）。"""

    def test_beta_none_exits_nonzero_with_json_error(self, monkeypatch, capsys):
        import industry_beta

        monkeypatch.setattr(
            industry_beta,
            "compute_beta",
            lambda *a, **k: {"stock_code": "sh999999", "beta": None, "n_observations": 0},
        )
        monkeypatch.setattr(sys, "argv", ["industry_beta.py", "-j", "sh999999"])
        code = 0
        try:
            industry_beta.main()
        except SystemExit as exc:
            code = exc.code
        out = capsys.readouterr().out
        assert code == 1
        payload = json.loads(out)
        assert payload["error_code"] == "compute_failed"


class TestAnnouncementsMainContract:
    def test_empty_data_exits_nonzero_with_json_error(self, monkeypatch, capsys):
        import announcements

        announcements._LAST_DEGRADED["reason"] = None
        monkeypatch.setattr(announcements, "fetch_announcements", lambda code, **kw: [])
        # A2/方案 B：空结果语义按标的有效性分流；本用例锁定「标的无效」分支（原契约）。
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: False)
        monkeypatch.setattr(sys, "argv", ["announcements.py", "-j", "sh999999"])
        code = 0
        try:
            announcements.main()
        except SystemExit as exc:
            code = exc.code
        out = capsys.readouterr().out
        assert code == 1
        payload = json.loads(out)
        assert payload["error_code"] == "no_data"


class TestChipMainContract:
    def test_all_domains_empty_exits_nonzero_with_json_error(self, monkeypatch, capsys):
        import chip

        monkeypatch.setattr(chip, "get_margin", lambda code, **kw: [])
        monkeypatch.setattr(chip, "get_holders", lambda code, **kw: [])
        monkeypatch.setattr(chip, "get_top_holders", lambda code, **kw: [])
        # A2/方案 B：锁定「标的无效」分支（原契约），避免真实行情探测。
        monkeypatch.setattr(chip, "probe_code_exists", lambda code: False)
        monkeypatch.setattr(sys, "argv", ["chip.py", "-j", "sh999999"])
        code = 0
        try:
            chip.main()
        except SystemExit as exc:
            code = exc.code
        out = capsys.readouterr().out
        assert code == 1
        payload = json.loads(out)
        assert payload["error_code"] == "no_data"


class TestChipDistMainContract:
    def test_chip_none_exits_nonzero_with_json_error(self, monkeypatch, capsys):
        import chip_dist

        monkeypatch.setattr(
            chip_dist,
            "analyze_one",
            lambda code, window, bins: {"meta": {"code": code, "error": "无 K 线数据"}, "chip": None},
        )
        # A2/方案 B：锁定「标的无效」分支（原契约），避免真实行情探测。
        monkeypatch.setattr(chip_dist, "probe_code_exists", lambda code: False)
        monkeypatch.setattr(sys, "argv", ["chip_dist.py", "-j", "sh999999"])
        code = 0
        try:
            chip_dist.main()
        except SystemExit as exc:
            code = exc.code
        out = capsys.readouterr().out
        assert code == 1
        payload = json.loads(out)
        assert payload["error_code"] == "no_data"


def test_screener_halted_emits_json_error_and_exit_code(monkeypatch, capsys):
    """宏观 RED 暂停选股：JSON 模式必须给出机器可读"未执行"+非 0 退出。

    2026-12-02 回归：此前 halted 分支在 -j 下输出裸 [] + exit 0，消费方无法
    区分"宏观风控未执行"与"跑完但没选到"（P1-21 契约漏网分支）。
    """
    import screener

    parser = screener._build_parser()
    args = parser.parse_args(["-j", "--codes", "sh600519", "--strategy", "balanced", "--no-cache"])
    monkeypatch.setattr(
        screener,
        "run_screening",
        lambda *a, **k: {"halted": True, "rows": [], "data_warnings": []},
    )
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args)
    assert exc_info.value.code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "halted_by_risk"
    assert "系统性风险" in payload["error"]
