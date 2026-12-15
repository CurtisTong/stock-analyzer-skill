"""2026-11-30 审查 §6.1 P1-21/P1-22、§6.3 P1-15 回归测试。

聚合型 CLI 的机器可读契约此前双向失效：
- 面一（失败）：`screener/announcements/events/chip/chip_dist/industry_beta`
  无数据/全失败仍 rc0（有的还输出"无重大事件"假结论）；`backtest`
  的 `--all/--walk-forward/--optimize` 全失败仍 rc0，optimize 还把
  `best_sharpe=-999` 当成功。
- 面二（成功）：`factor_ic/multi_stock_backtest/backtest --benchmark`
  的 `-j` stdout 混入中文进度或整段 markdown，`json.loads(stdout)` 必炸。

测试策略：
1. 子进程端到端驱动（与 tests/unit/test_fix_cli_contract_p2026.py 同风格）：
   无数据路径断言 `exit != 0` + stdout 是合法 JSON 且含 error；
   成功路径用有效代码断言 stdout 整体可 `json.loads`（网络不可用时退化为
   断言失败路径仍是纯 JSON 并 skip，避免环境把契约测试变成假绿）。
2. **环境容错分层**（2026-12-02 第九轮）：结构性契约（失败路径输出形状 /
   error_code 集合，如 announcements/events/chip/chip_dist/industry_beta）
   一次性严格断言；回测无结果用例在子进程注入空日线。依赖真实取数链的用例（factor_ic /
   multi_stock_backtest / 成功路径）走 ``tests/helpers/cli_retry.py`` 的受限
   重试——只重试"stderr 有 429/限流/超时/连接/空数据信号且 stdout 为空或非
   确定性 JSON"的环境性失败，JSON 结构/error_code/退出码断言不变。screener 的
   宏观 RED 以合法错误码 ``halted_by_risk`` 表达，属契约内替代输出，不重试。
3. events 的「取数失败 vs 确实无事件」用离线 monkeypatch 覆盖数据层与输出层。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable

sys.path.insert(0, str(ROOT / "scripts"))

from tests.helpers.cli_retry import CliRetryResult, run_cli_with_retry  # noqa: E402


def _run(script: str, *args: str, timeout: int = 180) -> subprocess.CompletedProcess:
    """在仓库根目录跑脚本（显式 argv，捕获 stdout/stderr）。

    结构性契约用例用这一次性调用：任何输出异常都应原样暴露，不重试。
    """
    return subprocess.run(
        [PY, str(ROOT / "scripts" / script), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(ROOT),
    )


def _run_retried(script: str, *args: str, timeout: int = 180, attempts: int = 2) -> CliRetryResult:
    """数据源依赖用例：仅对"环境性失败"（限流/超时/连接/空 stdout）有限重试。

    重试不改变断言语义（失败即正常 fail）；predicate 见 tests/helpers/cli_retry.py。
    """
    return run_cli_with_retry(script, *args, timeout=timeout, attempts=attempts, cwd=ROOT)


def _note(cp) -> str:
    """重试审计说明（一次性调用的 CompletedProcess 无此属性）。"""
    return getattr(cp, "retry_note", "未重试")


# ═══════════════════════════════════════════════════════════════
# 面一：无数据/全失败 → 合法 JSON（含 error/error_code）+ 非 0 退出
# ═══════════════════════════════════════════════════════════════

FAILURE_CASES = [
    # retried=False：结构性契约（失败路径输出形状/退出码），一次性严格断言。
    # retried=True：输入侧依赖真实取数链（K 线/回测池），允许有限环境性重试。
    pytest.param(
        "screener.py",
        ("-j", "--codes", "sh999999", "--strategy", "balanced", "--no-macro", "--no-regime"),
        False,
        id="screener-empty-result",  # 宏观 RED 另有独立用例
    ),
    pytest.param("announcements.py", ("-j", "sh999999"), False, id="announcements-invalid-code"),
    pytest.param("events.py", ("-j", "sh999999"), False, id="events-invalid-code"),
    pytest.param("chip.py", ("-j", "sh999999"), False, id="chip-invalid-code"),
    pytest.param("chip_dist.py", ("-j", "sh999999"), False, id="chip_dist-invalid-code"),
    pytest.param("industry_beta.py", ("-j", "sh999999"), False, id="industry_beta-invalid-code"),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh999999", "--all", "--days", "10", "--rounds", "2"),
        False,
        id="backtest-all-no-result",
    ),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh999999", "--walk-forward", "--n-windows", "2", "--train-days", "20", "--test-days", "10"),
        False,
        id="backtest-walk-forward-no-result",
    ),
    pytest.param(
        "backtest.py",
        ("-j", "--codes", "sh999999", "--optimize", "--days", "10", "--no-validate"),
        False,
        id="backtest-optimize-no-result",
    ),
    pytest.param(
        "factor_ic.py",
        ("-j", "--codes", "sh999999", "--days", "10", "--rounds", "2"),
        True,
        id="factor_ic-no-result",
    ),
    pytest.param(
        "multi_stock_backtest.py",
        ("-j", "--codes", "sh999999", "--strategies", "balanced", "--total-days", "10"),
        True,
        id="multi_stock_backtest-no-result",
    ),
]


@pytest.mark.parametrize("script,args,retried", FAILURE_CASES)
def test_aggregator_no_data_emits_json_error_and_nonzero(script, args, retried):
    """无数据/全失败必须是「JSON error + exit != 0」，不能 rc0 + 空结构。

    retried=True 的用例只是把"数据源瞬时抖动导致 stdout 为空/非 JSON"这类
    **环境性失败**重试掉；JSON 结构 / error_code 集合 / 退出码断言不变。
    """
    if script in ("backtest.py", "screener.py"):
        # 固定无数据场景的取数边界，保留真实 CLI、业务流程及进程退出码。
        cp = subprocess.run(
            [
                PY,
                "-c",
                """
import runpy, sys
from pathlib import Path
sys.argv = sys.argv[1:]
sys.path.insert(0, str(Path(sys.argv[0]).parent))
if Path(sys.argv[0]).name == "screener.py":
    from business import screening_pipeline
    screening_pipeline.fetch_batch_dicts = lambda codes: []
    screening_pipeline.prefetch_finance_all = lambda codes: {}
else:
    import data
    data.get_kline = lambda *args, **kwargs: []
runpy.run_path(sys.argv[0], run_name="__main__")
""",
                str(ROOT / "scripts" / script),
                *args,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
    else:
        cp = _run_retried(script, *args) if retried else _run(script, *args)
    assert cp.returncode != 0, f"{script} {args} 失败仍 rc=0；{_note(cp)}；stdout={cp.stdout[:300]}"
    # 失败时 stdout 必须是合法 JSON（重试用例在解析失败时自动带重试记录）
    payload = cp.json() if retried else json.loads(cp.stdout)
    assert payload.get("error"), f"{script} 缺少 error 字段: {payload}；{_note(cp)}"
    if script == "screener.py":
        assert cp.returncode == 1 and payload["error_code"] == "no_data"
    # 2026-12-02：宏观 RED 暂停选股是独立语义（halted_by_risk + exit 2），
    # 与 no_data/compute_failed 一样不得是 rc0 + 空结构。
    assert payload.get("error_code") in ("no_data", "compute_failed", "halted_by_risk"), f"{payload}；{_note(cp)}"


# ═══════════════════════════════════════════════════════════════
# 面二：-j 成功 stdout 纯 JSON（进度/markdown 全部走 stderr）
# ═══════════════════════════════════════════════════════════════

SUCCESS_CASES = [
    pytest.param(
        "factor_ic.py",
        ("-j", "--codes", "sh600519", "--days", "20", "--rounds", "2", "--top", "1"),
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
    """`-j` 成功时 stdout 整体可直接 json.loads（不得混入进度/markdown）。

    成功路径必须真实取数（K 线/基准），属数据源依赖用例：仅对"环境性失败"
    有限重试；若数据源确实长期不可用，沿用既有退化路径（断言失败分支仍是纯
    JSON 后 skip），不把环境问题判成契约失败，也不把失败判成成功。
    """
    cp = _run_retried(script, *args)
    assert cp.stdout.strip(), f"{script} stdout 为空；{_note(cp)}；stderr={cp.stderr[-400:]}"
    # 整体可解析 = 没有进度/正文污染；解析失败时把 stdout 前 200 字打进断言便于定位
    payload = cp.json()

    if cp.returncode != 0:
        # 网络/数据源不可用：成功路径未覆盖，但失败路径也必须是纯 JSON（契约仍成立）
        assert payload.get("error"), f"{script} 失败但 stdout 无 error: {payload}；{_note(cp)}"
        pytest.skip(f"{script} 联网成功路径暂不可用（环境数据源失败），已断言失败路径纯 JSON；{_note(cp)}")

    for key in required_keys:
        assert key in payload, f"{script} 缺少字段 {key}: {list(payload)[:8]}；{_note(cp)}"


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
