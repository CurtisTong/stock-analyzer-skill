"""P0-2 收口回归（2026-11-27 review §4.2）：pytdx 复权口径与优先级。

两个缺陷：
1. ``pytdx_kline.py`` 文件头/类 docstring 都写"不支持复权、返回不复权数据"，
   但 fetch 结果**没有** ``adjust`` 字段 → data 层 ``_infer_kline_adjust()`` 按
   source 推断时 pytdx 不在名单里 → ``KlineBar.adjust`` 落空串，下游无法识别口径。
2. YAML ``kline_sources.pytdx.priority=5`` 高于 efinance(4)/akshare(3)/tushare(2)/
   baostock(1) —— **不复权源压过前复权源**，除权日 OHLC 跳变会污染 MA/MACD/回测收益。
"""

from __future__ import annotations

import pytest

# 前复权源（K 线域）：不复权源必须排在它们**全部**之后
QFQ_KLINE_SOURCES = ("eastmoney", "tencent", "efinance", "akshare", "tushare", "baostock")


def _kline_yaml() -> dict:
    from config.loader import ConfigLoader

    return ConfigLoader.load("data_source.yaml").get("kline_sources", {})


# ──────────────────────────── 优先级 ────────────────────────────


def test_yaml_pytdx_priority_below_every_qfq_source():
    """YAML：不复权源必须排在前复权源之后（修复前 pytdx=5 压过 efinance/akshare/tushare/baostock）。"""
    sources = _kline_yaml()
    assert "pytdx" in sources
    for name in QFQ_KLINE_SOURCES:
        assert (
            sources["pytdx"]["priority"] < sources[name]["priority"]
        ), f"不复权源 pytdx({sources['pytdx']['priority']}) 不得高于前复权源 {name}({sources[name]['priority']})"


def test_yaml_pytdx_remains_above_last_resort_sina():
    """pytdx 仍应高于同为不复权、仅作最后兜底的 sina(0)：0.5 > 0。"""
    sources = _kline_yaml()
    assert sources["pytdx"]["priority"] > sources["sina"]["priority"]


def test_kline_manager_orders_pytdx_after_qfq_sources():
    """生产 manager（YAML 生效后）里 pytdx 必须排在 eastmoney/tencent 等前复权源之后。"""
    from fetchers import get_kline_manager

    mgr = get_kline_manager()
    names = [f.name for f in mgr.fetchers]
    assert "pytdx_kline" in names, "pytdx 应仍参与降级链（只是优先级靠后）"
    idx = {name: i for i, name in enumerate(names)}
    for qfq in ("eastmoney_kline", "tencent_kline"):
        assert idx[qfq] < idx["pytdx_kline"], f"{qfq}（前复权）必须排在 pytdx_kline（不复权）之前"

    pytdx = next(f for f in mgr.fetchers if f.name == "pytdx_kline")
    assert pytdx.priority < 1, "不复权源运行时优先级必须低于所有前复权源（baostock=1）"


# ──────────────────────────── 复权口径标注 ────────────────────────────


class _FakeApi:
    """pytdx 行情 API 的最小替身（离线，不触网）。"""

    def get_security_bars(self, category, market, plain, start, count):
        return [
            {
                "datetime": "2026-11-27 15:00",
                "open": 10.0,
                "close": 10.5,
                "high": 10.8,
                "low": 9.9,
                "vol": 1234,
            }
        ]


class _FakePool:
    def get(self):
        return _FakeApi(), "127.0.0.1", 7709

    def put(self, *args):  # noqa: D401 - 连接归还，无需行为
        return None


@pytest.fixture
def fake_pytdx(monkeypatch):
    import fetchers.kline.pytdx_kline as mod

    monkeypatch.setattr(mod, "HAS_PYTDX", True)
    monkeypatch.setattr(mod, "any_server_available", lambda servers: True)
    monkeypatch.setattr(mod, "get_default_pool", lambda servers: _FakePool())
    return mod


def test_pytdx_fetch_marks_adjust_none(fake_pytdx):
    """fetch 结果必须显式带 adjust="none"（修复前无该字段）。"""
    records = fake_pytdx.PytdxKlineFetcher().fetch("sh600989", scale=240, datalen=30)
    assert records, "假 API 应返回 1 根 K 线"
    assert all(r["adjust"] == "none" for r in records), "pytdx 返回不复权数据，必须显式标注口径"


def test_pytdx_bar_adjust_reaches_klinebar(fake_pytdx):
    """口径必须一路透传到 KlineBar.adjust（下游识别依据）。"""
    from data import _dict_to_kline_bar

    records = fake_pytdx.PytdxKlineFetcher().fetch("sh600989", scale=240, datalen=30)
    bar = _dict_to_kline_bar(records[0], "sh600989")
    assert bar.adjust == "none", "pytdx 不复权口径未透传到 KlineBar"


def test_pytdx_source_inference_still_blank_without_explicit_adjust():
    """反证：只靠 source 名推断时 pytdx 仍是未知口径 —— 所以 fetcher 必须显式标注。"""
    from data import _infer_kline_adjust

    assert _infer_kline_adjust({"source": "pytdx"}) == ""
