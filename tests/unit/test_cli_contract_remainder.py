"""2026-11-30 审查第二轮 §13.5 第 1/4 条回归：CLI 失败契约收口 + JSON 免责统一。

覆盖两条主线：

1. **失败/无数据契约**：`technical.py` / `sector.py` / `snapshots.py diff` /
   `hot_rank.py`（缺 all_stocks.json）此前"空 stdout + 文本"或 traceback；`chan.py` /
   `classifier.py` 失败仍 exit 0。现在统一为 ``-j`` 合法 JSON（含 error）+ exit≠0，
   文本模式维持可读提示。
2. **JSON 免责统一**：`cli_base.attach_disclaimer()` 给 stock/technical/sector/chan/
   classifier/screener 的 ``-j`` 顶层加 disclaimer；`stock.py --brief` 文本结论也带
   免责声明（此前 brief 走 format_output 逃逸了 format_footer 的免责行）。

测试策略（与 ``test_cli_contract_aggregators.py`` 同风格）：
- 失败路径用**子进程**端到端驱动（契约是进程级行为，含退出码与流分离）；
- 成功路径的 disclaimer 用**输出层 monkeypatch 单测**（monkeypatch 取数层后直接跑
  各脚本 main / 输出函数）——避免把联网成功/失败变成假绿或假红；
- `stock.py --brief` 另有一条真实子进程断言，环境无数据时退化为 skip（断言失败时
  不会误报成功）。
"""

from __future__ import annotations

import importlib.util
import json
import runpy
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable

sys.path.insert(0, str(ROOT / "scripts"))

from common.cli_base import DISCLAIMER_TEXT, attach_disclaimer  # noqa: E402


def _run(*args: str, timeout: int = 300) -> subprocess.CompletedProcess:
    """在仓库根目录跑脚本（显式 argv，捕获 stdout/stderr）。"""
    return subprocess.run(
        [PY, str(ROOT / "scripts" / args[0]), *args[1:]],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(ROOT),
    )


def _load_cli(name: str):
    """按文件路径加载顶层 CLI 脚本（避免与同名包冲突，如 technical.py vs technical/）。"""
    spec = importlib.util.spec_from_file_location(f"{name}_cli", ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _json_out(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


# ═══════════════════════════════════════════════════════════════
# 0. attach_disclaimer 语义
# ═══════════════════════════════════════════════════════════════


class TestAttachDisclaimer:
    def test_exact_text(self):
        """免责措辞固定（合规口径不能各脚本自拟）。"""
        assert DISCLAIMER_TEXT == "本工具输出为数据汇总与个人研判参考，不构成投资建议。"

    def test_returns_new_dict_and_does_not_mutate_input(self):
        original = {"code": "sh600519"}
        enriched = attach_disclaimer(original)
        assert enriched is not original
        assert enriched["code"] == "sh600519"
        assert enriched["disclaimer"] == DISCLAIMER_TEXT
        assert "disclaimer" not in original

    def test_overwrites_existing_disclaimer(self):
        """已有 disclaimer 必须被覆盖，避免子模块自拟措辞与统一口径漂移。"""
        enriched = attach_disclaimer({"disclaimer": "随便写的"})
        assert enriched["disclaimer"] == DISCLAIMER_TEXT

    def test_non_mapping_passthrough(self):
        """裸数组（如 sector --list -j）不强塞字段，保持既有契约。"""
        payload = ["金融", "科技"]
        assert attach_disclaimer(payload) == payload


# ═══════════════════════════════════════════════════════════════
# 1. 失败/无数据：子进程断言「exit≠0 + stdout 合法 JSON + error」
# ═══════════════════════════════════════════════════════════════


FAILURE_CASES = [
    pytest.param("technical.py", ("sh999999", "-j"), 300, id="technical-kline-missing"),
    pytest.param("sector.py", ("sh999999", "-j"), 120, id="sector-unknown-code"),
    pytest.param("stock.py", ("sh999999", "-j"), 300, id="stock-bad-code"),
    pytest.param("chan.py", ("sh999999", "-j"), 300, id="chan-insufficient-kline"),
    pytest.param("classifier.py", ("sh999999", "-j"), 300, id="classifier-no-quote-kline"),
    pytest.param(
        "snapshots.py",
        ("-j", "diff", "/nonexistent-snapshot-a.json", "/nonexistent-snapshot-b.json"),
        60,
        id="snapshots-diff-missing-file",
    ),
]


@pytest.mark.parametrize("script,args,timeout", FAILURE_CASES)
def test_failure_emits_json_error_and_nonzero(script, args, timeout):
    """失败/无数据必须「合法 JSON + error + exit≠0」，不得空 stdout 或 exit 0。"""
    cp = _run(script, *args, timeout=timeout)
    assert cp.returncode != 0, f"{script} {args} 失败仍 rc=0；stdout={cp.stdout[:300]}"
    payload = json.loads(cp.stdout)  # 失败时 stdout 必须是合法 JSON
    assert payload.get("error"), f"{script} 失败但 stdout 无 error 字段: {payload}"
    # 失败提示同时要给人看（stderr），不能只写进 JSON 字段
    assert cp.stderr.strip(), f"{script} 失败但 stderr 为空"


def test_chan_failure_keeps_error_and_valid_fields():
    """chan.py 失败 JSON 保持原 {"error","valid":false} 形状（只补退出码/免责）。"""
    cp = _run("chan.py", "sh999999", "-j", timeout=300)
    payload = json.loads(cp.stdout)
    assert cp.returncode != 0
    assert payload.get("valid") is False


class TestHotRankMissingAllStocks:
    """hot_rank.py 缺 all_stocks.json：-j 必须 JSON error + exit≠0。

    用 monkeypatch DATA_DIR 到空临时目录（真实仓库可能已有池文件，不能靠环境缺失）。
    """

    def test_json_error_and_nonzero(self, tmp_path, monkeypatch, capsys):
        import hot_rank

        monkeypatch.setattr(hot_rank, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr(sys, "argv", ["hot_rank.py", "--top", "2", "-j"])
        with pytest.raises(SystemExit) as exc:
            hot_rank.main()
        assert exc.value.code == 1
        payload = _json_out(capsys)
        assert payload.get("error") and "all_stocks.json" in payload["error"]

    def test_text_mode_keeps_human_message(self, tmp_path, monkeypatch, capsys):
        """文本模式维持现状：stderr 给可读提示 + exit≠0（不输出 JSON）。"""
        import hot_rank

        monkeypatch.setattr(hot_rank, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr(sys, "argv", ["hot_rank.py", "--top", "2"])
        with pytest.raises(SystemExit) as exc:
            hot_rank.main()
        assert exc.value.code == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert "all_stocks.json" in captured.err


# ═══════════════════════════════════════════════════════════════
# 2. 成功路径 disclaimer（输出层 monkeypatch，离线可复现）
# ═══════════════════════════════════════════════════════════════


class TestTechnicalJsonDisclaimer:
    def test_json_success_has_disclaimer(self, monkeypatch, capsys):
        """technical.py -j 成功顶层带 disclaimer（取数/指标层 monkeypatch）。"""
        mod = _load_cli("technical")
        records = [
            {
                "day": f"2026-08-{(i % 28) + 1:02d}",
                "open": 10.0,
                "high": 10.5,
                "low": 9.5,
                "close": 10.0 + (i % 5) * 0.1,
                "volume": 1000 + i,
                "source": "sina",
                "adjust": "qfq",
            }
            for i in range(250)
        ]
        quote = {"code": "sh600519", "name": "贵州茅台", "price": 100.0, "change_pct": 1.0}
        monkeypatch.setattr(mod, "fetch_kline", lambda *a, **k: records)
        monkeypatch.setattr(mod, "fetch_batch", lambda codes: [quote])
        monkeypatch.setattr(mod, "_compute_all", lambda inp: {})
        monkeypatch.setattr(mod, "composite_score", lambda *a, **k: {"score": 50.0, "grade": "中性"})
        monkeypatch.setattr(sys, "argv", ["technical.py", "sh600519", "-j"])

        mod.main()

        payload = _json_out(capsys)
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["meta"]["code"] == "sh600519"


class TestSectorJsonDisclaimer:
    def test_json_success_has_disclaimer(self, monkeypatch, capsys):
        """sector.py -j 成功顶层带 disclaimer（行情层 monkeypatch）。"""
        mod = _load_cli("sector")
        monkeypatch.setattr(mod, "_load_sector_stocks", lambda: {"测试板块": ["sh600519"]})
        monkeypatch.setattr(mod, "get_sector_stocks", lambda name, data: ["sh600519"])
        monkeypatch.setattr(
            mod,
            "fetch_sector_quotes",
            lambda codes: [
                {
                    "code": "sh600519",
                    "name": "贵州茅台",
                    "price": 100.0,
                    "change_pct": 1.0,
                    "pe": 20.0,
                    "pb": 5.0,
                    "turnover": 1.0,
                    "total_cap": 1000.0,
                }
            ],
        )
        monkeypatch.setattr(mod, "fetch_sector_finance", lambda codes: {})
        monkeypatch.setattr(sys, "argv", ["sector.py", "测试板块", "-j"])

        mod.main()

        payload = _json_out(capsys)
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["sector"] == "测试板块"


class TestStockJsonDisclaimer:
    def test_json_success_has_disclaimer(self, monkeypatch, capsys):
        """stock.py -j 成功顶层带 disclaimer（业务层 monkeypatch）。"""
        mod = _load_cli("stock")

        class _FakeService:
            def analyze(self, *args, **kwargs):
                return {
                    "code": "sh600519",
                    "name": "贵州茅台",
                    "price": 100.0,
                    "change_pct": 1.0,
                    "kline_count": 240,
                    "finance": {"roe": 20.0},
                    "technical": {},
                    "score": {"score": 60.0, "grade": "中性"},
                    "data_failed": [],
                    "data_degraded": [],
                    "data_sources": ["行情[tencent]"],
                    "data_time": "2026-11-28 15:00",
                }

        monkeypatch.setattr(mod, "StockAnalysisService", lambda: _FakeService())
        monkeypatch.setattr(sys, "argv", ["stock.py", "sh600519", "-j"])

        mod.main()

        payload = _json_out(capsys)
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["code"] == "sh600519"


class TestChanJsonDisclaimer:
    def test_json_success_has_disclaimer(self, monkeypatch, capsys):
        """chan.py 成功 JSON 顶层带 disclaimer（依赖 chan 包实现，用 monkeypatch 定桩）。"""
        import chan as chan_pkg

        monkeypatch.setattr(chan_pkg, "chan_full_analysis", lambda records: {"valid": True, "bi_count": 4})
        kline_mod = types.ModuleType("kline")
        kline_mod.fetch = lambda *a, **k: [{"day": "2026-11-28", "close": 10.0}] * 40
        monkeypatch.setitem(sys.modules, "kline", kline_mod)
        monkeypatch.setattr(sys, "argv", ["chan.py", "sh600519", "-j"])

        runpy.run_path(str(ROOT / "scripts" / "chan.py"), run_name="__main__")

        payload = _json_out(capsys)
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["valid"] is True


class TestClassifierJsonDisclaimer:
    def test_json_success_has_disclaimer(self, monkeypatch, capsys):
        """classifier.py 成功 JSON 顶层带 disclaimer（取数层 monkeypatch）。"""
        quote_mod = types.ModuleType("quote")
        quote_mod.fetch_batch = lambda codes: [
            {"code": "sh600519", "name": "贵州茅台", "circulating_cap": 300, "turnover": 2, "pe": 20}
        ]
        kline_mod = types.ModuleType("kline")
        kline_mod.fetch = lambda *a, **k: [
            {"day": f"2026-10-{i + 1:02d}", "close": 10.0, "open": 9.9, "high": 10.5, "low": 9.5, "volume": 1000}
            for i in range(20)
        ]
        finance_mod = types.ModuleType("finance")
        finance_mod.fetch = lambda *a, **k: [
            {"roe": 22.0, "net_profit_yoy": 45.0, "gross_margin": 60.0, "debt_ratio": 30.0}
        ]
        monkeypatch.setitem(sys.modules, "quote", quote_mod)
        monkeypatch.setitem(sys.modules, "kline", kline_mod)
        monkeypatch.setitem(sys.modules, "finance", finance_mod)
        monkeypatch.setattr(sys, "argv", ["classifier.py", "sh600519"])

        runpy.run_path(str(ROOT / "scripts" / "classifier.py"), run_name="__main__")

        payload = _json_out(capsys)
        assert payload["disclaimer"] == DISCLAIMER_TEXT
        assert payload["type"] == "强成长股"


class TestScreenerEnvelopeDisclaimer:
    def test_envelope_mode_has_disclaimer(self, monkeypatch, capsys):
        """screener.py --json-envelope 信封顶层带 disclaimer；裸数组模式不变形。"""
        import screener

        rows = [{"code": "sh600519", "name": "贵州茅台", "price": 100.0, "score": 80.0}]
        screener._emit_json_with_validation(rows, "balanced", envelope=True)
        envelope_payload = _json_out(capsys)
        assert envelope_payload["disclaimer"] == DISCLAIMER_TEXT
        assert "rows" in envelope_payload and "data_quality" in envelope_payload

        rows = [{"code": "sh600519", "name": "贵州茅台", "price": 100.0, "score": 80.0}]
        screener._emit_json_with_validation(rows, "balanced", envelope=False)
        bare_payload = _json_out(capsys)
        # 向后兼容：默认仍是裸数组（数组没有顶层键，无法承载 disclaimer）
        assert isinstance(bare_payload, list) and bare_payload


# ═══════════════════════════════════════════════════════════════
# 3. stock.py：status=failed 判定 + --brief 免责
# ═══════════════════════════════════════════════════════════════


class TestStockFailedStatus:
    @pytest.fixture(autouse=True)
    def _no_chain(self, monkeypatch):
        from common import data_quality as dq

        monkeypatch.setattr(dq, "_chain_events", lambda domain, code=None: [])
        monkeypatch.setattr(dq, "_winner_provider", lambda domain, code=None: None)

    def test_all_core_domains_missing_is_failed(self):
        """坏代码（price=0 + 无 K 线/财务）必须判 failed，供 main 走失败退出。"""
        import stock

        out = stock._with_data_quality(
            {"code": "sh999999", "price": 0, "change_pct": 0, "data_failed": [], "data_degraded": []},
            "sh999999",
        )
        assert out["data_quality"]["status"] == "failed"
        assert out["data_quality"]["conclusions_allowed"] is False

    def test_single_domain_missing_stays_partial(self):
        """部分缺失保持 partial（设计取舍：exit 0 降级信封，不判失败）。"""
        import stock

        out = stock._with_data_quality(
            {"code": "sh600519", "price": 100.0, "change_pct": 1.0, "kline_count": 240, "data_failed": []},
            "sh600519",
        )
        assert out["data_quality"]["status"] == "partial"


class TestBriefDisclaimer:
    RESULT = {
        "code": "sh600519",
        "name": "贵州茅台",
        "price": 100.0,
        "change_pct": 1.0,
        "score": {"score": 60.0, "grade": "中性"},
        "technical": {},
        "finance": {},
    }

    def test_render_brief_contains_disclaimer(self):
        """--brief 必须带免责声明（"仅供参考，不构成投资建议"口径）。"""
        import stock

        out = stock.render_brief(dict(self.RESULT))
        assert "不构成投资建议" in out
        assert "仅供参考" in out

    def test_brief_subprocess_contains_disclaimer(self):
        """真实 CLI：`stock.py sh600519 --brief` 文本输出含免责；无数据则 skip。"""
        cp = _run("stock.py", "sh600519", "--brief", timeout=300)
        if cp.returncode != 0:
            pytest.skip(f"联网成功路径暂不可用（stderr 尾部: {cp.stderr[-200:]}）")
        assert "不构成投资建议" in cp.stdout
