"""A2/方案 B：空结果按「标的有效性」分流（标的有效但确无数据 ≠ 取数失败）。

背景：announcements / chip / chip_dist 三个 CLI 此前把空结果一律当失败
（``emit_error(code="no_data")`` + exit 1），导致调度/CI 把「这只票没有公告」
这种合法业务结论误报成取数故障。决策 A2=方案 B 的口径：

- 标的无效（行情接口查无此代码）或取数失败（异常/解析失败）→ 原 error + exit 1；
- 标的有效但数据确实为空 → 空结构 + ``data_quality`` 降级标记 + exit 0。

测试全部离线（``tests/unit/conftest.py`` 已禁止外网），四种场景：

1. 标的无效（探测 False）→ 原 error + exit 1；
2. 标的有效但空（探测 True）→ exit 0 + 约定空结构/降级标记（JSON 与文本各断言）；
3. 取数异常 → compute_failed / no_data 原行为，且不触发有效性探测；
4. 探测自身失败/超时（None）→ 保守回退原错误（不能把取数失败伪装成合法空）。

另单测 ``common.cli_base.probe_code_exists`` 三态判定与 ``emit_empty_result`` 信封。
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import announcements  # noqa: E402
import chip  # noqa: E402
import chip_dist  # noqa: E402
from common import cli_base  # noqa: E402

# ═══════════════════════════════════════════════════════════════
# 驱动工具 / fixtures
# ═══════════════════════════════════════════════════════════════


def _invoke(script_main, argv: list[str]) -> tuple[int, str, str]:
    """驱动 CLI ``main()``，捕获 (退出码, stdout, stderr)；不联网。"""
    out, err = io.StringIO(), io.StringIO()
    old_argv = sys.argv
    sys.argv = list(argv)
    code = 0
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            script_main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
    finally:
        sys.argv = old_argv
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def empty_announcements(monkeypatch):
    """公告/研报接口正常返回空列表（模拟标的有效但确实无数据）。"""
    announcements._LAST_DEGRADED["reason"] = None
    monkeypatch.setattr(announcements, "fetch_announcements", lambda code, **kw: [])
    monkeypatch.setattr(announcements, "fetch_reports", lambda code, **kw: [])
    yield
    announcements._LAST_DEGRADED["reason"] = None


@pytest.fixture
def empty_chip(monkeypatch):
    """融资融券/股东户数/十大流通三个数据域都正常返回空。"""
    monkeypatch.setattr(chip, "get_margin", lambda code, **kw: [])
    monkeypatch.setattr(chip, "get_holders", lambda code, **kw: [])
    monkeypatch.setattr(chip, "get_top_holders", lambda code, **kw: [])


def _patch_chip_dist(monkeypatch, *, error: str = "无 K 线数据", probe) -> None:
    """chip_dist.analyze_one 返回 chip=None + 指定 meta.error，并注入探测结果。"""
    monkeypatch.setattr(
        chip_dist,
        "analyze_one",
        lambda code, window, bins: {
            "meta": {
                "code": code,
                "as_of": "2026-12-02 15:00",
                "adjust": "qfq",
                "degraded": [],
                "notes": [],
                "error": error,
            },
            "chip": None,
        },
    )
    monkeypatch.setattr(chip_dist, "probe_code_exists", probe)


def _assert_json_error(code: int, out: str, *, error_code: str, message_part: str = "") -> dict:
    """失败契约：exit != 0 + stdout 是合法 JSON error（不得混入提示文本）。"""
    assert code == 1, f"失败路径必须 exit 1，实际 {code}；stdout={out[:300]}"
    payload = json.loads(out)
    assert payload.get("error"), f"缺少 error 字段: {payload}"
    assert payload.get("error_code") == error_code
    assert "error_code" in payload
    if message_part:
        assert message_part in payload["error"], payload["error"]
    return payload


# ═══════════════════════════════════════════════════════════════
# 场景 1：标的无效 → 保持原 error + exit 1
# ═══════════════════════════════════════════════════════════════


class TestInvalidCodeKeepsOriginalError:
    def test_announcements_invalid_code_exit1(self, monkeypatch, empty_announcements):
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: False)
        code, out, err = _invoke(announcements.main, ["announcements.py", "-j", "sh999999"])
        _assert_json_error(code, out, error_code="no_data", message_part="代码无效")
        assert "sh999999" in err

    def test_chip_invalid_code_exit1(self, monkeypatch, empty_chip):
        monkeypatch.setattr(chip, "probe_code_exists", lambda code: False)
        code, out, _ = _invoke(chip.main, ["chip.py", "-j", "sh999999"])
        _assert_json_error(code, out, error_code="no_data", message_part="代码无效")

    def test_chip_dist_invalid_code_exit1(self, monkeypatch):
        _patch_chip_dist(monkeypatch, probe=lambda code: False)
        code, out, _ = _invoke(chip_dist.main, ["chip_dist.py", "-j", "sh999999"])
        _assert_json_error(code, out, error_code="no_data")


# ═══════════════════════════════════════════════════════════════
# 场景 2：标的有效但数据确实为空 → exit 0 + 空结构 + 降级标记
# ═══════════════════════════════════════════════════════════════


class TestAnnouncementsValidButEmpty:
    """announcements 默认裸数组：保留 [] 兼容形态 + stderr 提示；信封模式加标记。"""

    def test_bare_array_backward_compatible_and_exit0(self, monkeypatch, empty_announcements):
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: True)
        code, out, err = _invoke(announcements.main, ["announcements.py", "-j", "sh600519"])
        assert code == 0, f"标的有效但空必须 exit 0，实际 {code}"
        assert json.loads(out) == []  # 默认 JSON 顶层形状不变（向后兼容）
        assert "标的有效" in err
        assert "暂无公告数据" in err
        assert "no_events" in err

    def test_json_envelope_has_degraded_marker(self, monkeypatch, empty_announcements):
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: True)
        code, out, err = _invoke(announcements.main, ["announcements.py", "-j", "--json-envelope", "sh600519"])
        assert code == 0
        payload = json.loads(out)
        assert payload["rows"] == []
        assert payload["empty_reason"] == "no_events"
        dq = payload["data_quality"]
        assert dq["status"] == "degraded"
        assert dq["degraded_reasons"] == ["no_events"]
        assert dq["required"] == ["announcement"]
        assert dq["conclusions_allowed"] is False
        assert "标的有效" in err

    def test_text_mode_reports_valid_empty_not_error(self, monkeypatch, empty_announcements):
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: True)
        code, out, _ = _invoke(announcements.main, ["announcements.py", "sh600519"])
        assert code == 0
        assert "标的有效，暂无公告数据" in out
        assert "no_events" in out
        assert "error_code" not in out
        assert "❌" not in out

    def test_reports_path_uses_its_own_reason(self, monkeypatch, empty_announcements):
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: True)
        code, out, _ = _invoke(announcements.main, ["announcements.py", "-j", "--json-envelope", "sh600519", "reports"])
        assert code == 0
        payload = json.loads(out)
        assert payload["rows"] == []
        assert payload["empty_reason"] == "no_reports"
        assert payload["data_quality"]["degraded_reasons"] == ["no_reports"]


class TestChipValidButEmpty:
    """chip JSON 默认已是 dict：直接追加 data_quality/empty_reason，旧键保留。"""

    def test_json_empty_structure_keeps_all_domain_keys(self, monkeypatch, empty_chip):
        monkeypatch.setattr(chip, "probe_code_exists", lambda code: True)
        code, out, err = _invoke(chip.main, ["chip.py", "-j", "sh600519"])
        assert code == 0
        payload = json.loads(out)
        # 旧键保留且值为空（消费方无需改解析逻辑）
        assert payload["margin"] == []
        assert payload["margin_summary"] == {}
        assert payload["holders"] == []
        assert payload["holders_summary"] == {}
        assert payload["top_holders"] == []
        assert payload["empty_reason"] == "no_chip_data"
        dq = payload["data_quality"]
        assert dq["status"] == "degraded"
        assert dq["degraded_reasons"] == ["no_chip_data"]
        assert dq["conclusions_allowed"] is False
        assert "标的有效" in err

    def test_single_requested_domain_keeps_minimal_shape(self, monkeypatch, empty_chip):
        monkeypatch.setattr(chip, "probe_code_exists", lambda code: True)
        code, out, _ = _invoke(chip.main, ["chip.py", "-j", "--margin", "sh600519"])
        assert code == 0
        payload = json.loads(out)
        assert payload["margin"] == []
        assert "holders" not in payload  # 未请求的域不凭空出现
        assert payload["empty_reason"] == "no_chip_data"

    def test_text_mode_reports_valid_empty_not_error(self, monkeypatch, empty_chip):
        monkeypatch.setattr(chip, "probe_code_exists", lambda code: True)
        code, out, _ = _invoke(chip.main, ["chip.py", "sh600519"])
        assert code == 0
        assert "标的有效，暂无资金面数据" in out
        assert "no_chip_data" in out
        assert "查询失败" not in out


class TestChipDistValidButEmpty:
    """chip_dist 单股：仅「无 K 线数据」是合法空；其余计算失败仍走 error。"""

    def test_json_empty_structure_has_degraded_marker(self, monkeypatch):
        _patch_chip_dist(monkeypatch, probe=lambda code: True)
        code, out, err = _invoke(chip_dist.main, ["chip_dist.py", "-j", "sh600519"])
        assert code == 0
        payload = json.loads(out)
        assert payload["chip"] is None
        # 合法空：meta.error 不再冒充失败原因
        assert payload["meta"]["error"] is None
        assert payload["empty_reason"] == "no_chip_data"
        dq = payload["data_quality"]
        assert dq["status"] == "degraded"
        assert dq["degraded_reasons"] == ["no_chip_data"]
        assert "标的有效" in err

    def test_text_mode_reports_valid_empty_not_error(self, monkeypatch):
        _patch_chip_dist(monkeypatch, probe=lambda code: True)
        code, out, _ = _invoke(chip_dist.main, ["chip_dist.py", "sh600519"])
        assert code == 0
        assert "标的有效，暂无筹码分布数据" in out
        assert "no_chip_data" in out
        assert "计算失败" not in out

    def test_no_probe_when_chip_computed(self, monkeypatch):
        """成功路径不得因 A2 多探测一次行情（探测只在空结果分支发生）。"""
        monkeypatch.setattr(
            chip_dist,
            "analyze_one",
            lambda code, window, bins: {
                "meta": {"code": code, "as_of": "2026-12-02 15:00", "adjust": "qfq", "degraded": [], "notes": []},
                "chip": {
                    "price": 10.0,
                    "avg_cost": 9.5,
                    "profit_ratio": 60.0,
                    "trapped_ratio": 40.0,
                    "tier": "筹码在脚下",
                    "main_cluster": None,
                    "cost_range_90": {"low": 8.0, "high": 11.0},
                    "turnover_window_pct": 120.0,
                    "wall_thick": None,
                    "rebound_to_main_pct": None,
                    "price_vs_avg_cost_pct": 5.3,
                },
            },
        )

        def _must_not_probe(code):
            raise AssertionError("有 chip 数据时不应触发有效性探测")

        monkeypatch.setattr(chip_dist, "probe_code_exists", _must_not_probe)
        code, out, _ = _invoke(chip_dist.main, ["chip_dist.py", "-j", "sh600519"])
        assert code == 0
        assert json.loads(out)["chip"]["price"] == 10.0


# ═══════════════════════════════════════════════════════════════
# 场景 3：取数异常 → compute_failed / no_data 原行为（不被伪装成合法空）
# ═══════════════════════════════════════════════════════════════


class TestFetchFailureKeepsErrorContract:
    def test_announcements_fetch_exception_compute_failed(self, monkeypatch):
        announcements._LAST_DEGRADED["reason"] = None

        def _boom(code, **kw):
            raise RuntimeError("网络超时")

        probe_calls: list[str] = []
        monkeypatch.setattr(announcements, "fetch_announcements", _boom)
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: probe_calls.append(code))
        code, out, _ = _invoke(announcements.main, ["announcements.py", "-j", "sh600519"])
        _assert_json_error(code, out, error_code="compute_failed", message_part="网络超时")
        assert probe_calls == [], "取数失败必须先按 compute_failed 退出，不应再做有效性探测"

    def test_announcements_parse_failure_compute_failed(self, monkeypatch, empty_announcements):
        """解析失败（_LAST_DEGRADED 有值）仍走 compute_failed，不探测、不输出合法空。"""
        announcements._LAST_DEGRADED["reason"] = "announcements.json_decode"
        probe_calls: list[str] = []
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: probe_calls.append(code))
        code, out, _ = _invoke(announcements.main, ["announcements.py", "-j", "sh600519"])
        _assert_json_error(code, out, error_code="compute_failed")
        assert probe_calls == []

    def test_chip_dist_compute_error_not_masked_as_empty(self, monkeypatch):
        """「数据不足/流通股本不可用」是计算失败，即使标的有效也不得输出合法空。"""
        _patch_chip_dist(monkeypatch, error="数据不足或流通股本不可用", probe=lambda code: True)
        code, out, _ = _invoke(chip_dist.main, ["chip_dist.py", "-j", "sh600519"])
        _assert_json_error(code, out, error_code="no_data", message_part="数据不足")


# ═══════════════════════════════════════════════════════════════
# 场景 4：探测自身失败/超时（None）→ 保守回退原错误
# ═══════════════════════════════════════════════════════════════


class TestProbeUnknownFallsBackToError:
    def test_announcements_probe_unknown_exit1(self, monkeypatch, empty_announcements):
        monkeypatch.setattr(announcements, "probe_code_exists", lambda code: None)
        code, out, err = _invoke(announcements.main, ["announcements.py", "-j", "sh600519"])
        _assert_json_error(code, out, error_code="no_data", message_part="探测失败")
        assert "标的有效，暂无" not in err  # 未知 ≠ 合法空，不得播报"有效但无数据"

    def test_chip_probe_unknown_exit1(self, monkeypatch, empty_chip):
        monkeypatch.setattr(chip, "probe_code_exists", lambda code: None)
        code, out, _ = _invoke(chip.main, ["chip.py", "-j", "sh600519"])
        _assert_json_error(code, out, error_code="no_data", message_part="探测失败")

    def test_chip_dist_probe_unknown_exit1(self, monkeypatch):
        _patch_chip_dist(monkeypatch, probe=lambda code: None)
        code, out, _ = _invoke(chip_dist.main, ["chip_dist.py", "-j", "sh600519"])
        _assert_json_error(code, out, error_code="no_data")


# ═══════════════════════════════════════════════════════════════
# probe_code_exists 三态判定（离线）
# ═══════════════════════════════════════════════════════════════


class TestProbeCodeExists:
    @staticmethod
    def _quote(price: float = 12.3, basic: bool = True) -> SimpleNamespace:
        return SimpleNamespace(price=price, has_basic_data=lambda: basic)

    def test_quote_with_basic_data_is_true(self, monkeypatch):
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: self._quote())
        assert cli_base.probe_code_exists("sh600519") is True

    def test_quote_price_only_is_true(self, monkeypatch):
        """接口对象缺 has_basic_data 方法时，price>0 也足以判存在。"""
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: SimpleNamespace(price=9.9))
        assert cli_base.probe_code_exists("sh600519") is True

    def test_quote_without_price_is_unknown(self, monkeypatch):
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: self._quote(price=0.0, basic=False))
        assert cli_base.probe_code_exists("sh600519") is None

    def test_all_empty_chain_is_false(self, monkeypatch):
        """行情为空但降级链全是 empty：接口正常响应、查无此标的 → 无效。"""
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: None)
        monkeypatch.setattr(
            "data.get_last_fallback_chain",
            lambda domain="quote", code=None: [
                {"provider": "tencent", "name": "tencent", "event": "empty", "detail": "无数据"},
                {"provider": "sina", "name": "sina", "event": "empty", "detail": "无数据"},
            ],
        )
        assert cli_base.probe_code_exists("sh999999") is False

    def test_failure_event_is_unknown(self, monkeypatch):
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: None)
        monkeypatch.setattr(
            "data.get_last_fallback_chain",
            lambda domain="quote", code=None: [
                {"provider": "tencent", "name": "tencent", "event": "empty", "detail": "无数据"},
                {"provider": "sina", "name": "sina", "event": "error", "detail": "boom"},
            ],
        )
        assert cli_base.probe_code_exists("sh600519") is None

    def test_empty_chain_is_unknown(self, monkeypatch):
        """链为空 = 一个源都没真正响应（熔断/限流跳过），不能判无效。"""
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: None)
        monkeypatch.setattr("data.get_last_fallback_chain", lambda domain="quote", code=None: [])
        assert cli_base.probe_code_exists("sh600519") is None

    def test_probe_exception_is_unknown(self, monkeypatch):
        def _boom(code, use_cache=True):
            raise RuntimeError("探测超时")

        monkeypatch.setattr("data.get_quote", _boom)
        assert cli_base.probe_code_exists("sh600519") is None

    def test_chain_read_exception_is_unknown(self, monkeypatch):
        monkeypatch.setattr("data.get_quote", lambda code, use_cache=True: None)

        def _boom(domain="quote", code=None):
            raise RuntimeError("血缘读取失败")

        monkeypatch.setattr("data.get_last_fallback_chain", _boom)
        assert cli_base.probe_code_exists("sh600519") is None


# ═══════════════════════════════════════════════════════════════
# 共用 helper：信封形状 / emit_error 行为不变
# ═══════════════════════════════════════════════════════════════


class TestSharedHelper:
    def test_empty_envelope_shape(self):
        env = cli_base.empty_result_envelope("no_events", topic="announcement")
        assert env["rows"] == []
        assert env["empty_reason"] == "no_events"
        dq = env["data_quality"]
        assert dq["status"] == "degraded"
        assert dq["degraded_reasons"] == ["no_events"]
        assert dq["required"] == ["announcement"]
        assert dq["conclusions_allowed"] is False

    def test_empty_envelope_keeps_custom_body_keys(self):
        env = cli_base.empty_result_envelope(
            "no_chip_data",
            topic="chip",
            data={"margin": [], "holders": [], "top_holders": []},
        )
        assert env["margin"] == []
        assert env["holders"] == []
        assert env["top_holders"] == []
        assert env["empty_reason"] == "no_chip_data"
        assert env["data_quality"]["degraded_reasons"] == ["no_chip_data"]

    def test_emit_error_still_exits_nonzero_with_json(self, capsys):
        code = 0
        try:
            cli_base.emit_error("未获取到数据", True, code="no_data")
        except SystemExit as exc:
            code = exc.code
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert code == 1
        assert payload == {"error": "未获取到数据", "error_code": "no_data"}
        assert "未获取到数据" in captured.err

    def test_no_probe_when_announcements_have_data(self, monkeypatch):
        announcements._LAST_DEGRADED["reason"] = None
        monkeypatch.setattr(
            announcements,
            "fetch_announcements",
            lambda code, **kw: [{"title": "分红公告", "notice_date": "2026-12-01 00:00:00"}],
        )

        def _must_not_probe(code):
            raise AssertionError("成功路径不应触发有效性探测")

        monkeypatch.setattr(announcements, "probe_code_exists", _must_not_probe)
        code, out, _ = _invoke(announcements.main, ["announcements.py", "-j", "sh600519"])
        assert code == 0
        assert json.loads(out)[0]["title"] == "分红公告"
