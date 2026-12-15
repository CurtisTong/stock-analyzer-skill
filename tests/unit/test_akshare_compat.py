"""akshare 接口改名兼容层的单元测试（全程 fake，不依赖真实网络）。

覆盖：
- 解析函数：新名优先 / 旧名回退 / 两者皆无时清晰报错 / 延迟导入
- fetcher：只有新名（旧名缺失）与只有旧名时均能取数，6 个 scale 分支共用解析结果
- probe：改用兼容解析，失败消息明确标注实际探测的接口名
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from fetchers._common import akshare_compat, akshare_probe
from fetchers.kline import akshare_kline

# ── fake akshare：用 SimpleNamespace 只暴露指定接口名 ──────────────────


def _fake_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "日期": ["2024-01-02", "2024-01-03"],
            "开盘": [10, 11],
            "收盘": [11, 12],
            "最高": [12, 13],
            "最低": [9, 10],
            "成交量": [100, 200],
        }
    )


def _fake_module(*, new_name: bool = False, old_name: bool = False, calls: list | None = None):
    """构造 fake akshare 模块：按开关暴露 stock_zh_a_hist_em / stock_zh_a_hist。"""

    def _hist(**kwargs):
        if calls is not None:
            calls.append(kwargs)
        return _fake_df()

    attrs = {}
    if new_name:
        attrs[akshare_compat.NEW_NAME] = _hist
    if old_name:
        attrs[akshare_compat.OLD_NAME] = _hist
    return SimpleNamespace(**attrs)


@pytest.fixture(autouse=True)
def _reset_probe_cache():
    """探活结果带进程级 TTL 缓存，每个用例前后清空避免串扰。"""
    akshare_probe.reset_probe_cache()
    yield
    akshare_probe.reset_probe_cache()


def _fetch(monkeypatch, fake, scale: int = 240) -> list | None:
    """把 fake 模块注入 fetcher 并取数。"""
    monkeypatch.setattr(akshare_kline, "ak", fake, raising=False)
    monkeypatch.setattr(akshare_kline, "HAS_AKSHARE", True)
    return akshare_kline.AkshareKlineFetcher().fetch("sh600000", scale=scale, datalen=2)


# ── 解析函数 ────────────────────────────────────────────────────────────


class TestResolveHistFunc:
    def test_prefers_new_name_when_both_present(self):
        """新旧名同时存在时优先新名（akshare >= 1.20.70）。"""

        def new(**kw):
            return None

        def old(**kw):
            return None

        fake = SimpleNamespace(stock_zh_a_hist_em=new, stock_zh_a_hist=old)
        assert akshare_compat.get_stock_zh_a_hist(fake) is new
        assert akshare_compat.resolve_stock_zh_a_hist_name(fake) == "stock_zh_a_hist_em"

    def test_falls_back_to_old_name(self):
        """只有旧名时回退到 stock_zh_a_hist（兼容旧版 akshare）。"""

        def old(**kw):
            return None

        fake = SimpleNamespace(stock_zh_a_hist=old)
        assert akshare_compat.get_stock_zh_a_hist(fake) is old
        assert akshare_compat.resolve_stock_zh_a_hist_name(fake) == "stock_zh_a_hist"

    def test_raises_clear_error_when_neither_present(self):
        """两个接口名都不存在时抛 AttributeError，消息含双接口名与升级提示。"""
        with pytest.raises(AttributeError) as exc:
            akshare_compat.get_stock_zh_a_hist(SimpleNamespace())
        msg = str(exc.value)
        assert "stock_zh_a_hist_em" in msg
        assert "stock_zh_a_hist" in msg
        assert "pip install -U akshare" in msg

    def test_lazy_import_from_sys_modules(self, monkeypatch):
        """不显式传模块时延迟 import akshare（可被 sys.modules 注入替换）。"""
        fake = _fake_module(new_name=True)
        monkeypatch.setitem(sys.modules, "akshare", fake)
        assert akshare_compat.get_stock_zh_a_hist() is fake.stock_zh_a_hist_em

    def test_no_akshare_bound_at_module_import(self):
        """兼容层模块导入期不绑定 ak，未装 akshare 也可安全 import。"""
        assert not hasattr(akshare_compat, "ak")


# ── fetcher ─────────────────────────────────────────────────────────────


class TestFetcherWithFakeModules:
    def test_only_new_name_still_fetches(self, monkeypatch):
        """只有新名（旧名缺失）时 fetcher 仍能取数。"""
        calls: list = []
        fake = _fake_module(new_name=True, calls=calls)
        assert not hasattr(fake, "stock_zh_a_hist")  # 确认旧名确实缺失

        result = _fetch(monkeypatch, fake)

        assert result is not None
        assert len(result) == 2
        assert result[0]["close"] == "11"
        assert result[0]["source"] == "akshare"
        assert calls[0]["period"] == "daily"
        assert calls[0]["symbol"] == "600000"

    def test_only_old_name_still_fetches(self, monkeypatch):
        """只有旧名时 fetcher 仍能取数。"""
        calls: list = []
        fake = _fake_module(old_name=True, calls=calls)
        assert not hasattr(fake, "stock_zh_a_hist_em")

        result = _fetch(monkeypatch, fake)

        assert result is not None
        assert len(result) == 2
        assert result[0]["close"] == "11"
        assert calls[0]["period"] == "daily"

    def test_all_scales_use_resolved_func(self, monkeypatch):
        """6 个 scale 分支都走兼容解析后的函数，无一直接调旧名。"""
        calls: list = []
        fake = _fake_module(new_name=True, calls=calls)

        for scale in (240, 60, 30, 15, 5, 999):
            assert _fetch(monkeypatch, fake, scale=scale) is not None

        assert [c["period"] for c in calls] == ["daily", "60", "30", "15", "5", "daily"]

    def test_column_alias_tolerance_preserved(self, monkeypatch):
        """原有列名容错（交易日/open 别名）保持可用。"""
        fake = SimpleNamespace(
            stock_zh_a_hist_em=lambda **kw: pd.DataFrame(
                {
                    "交易日": ["2024-01-02"],
                    "open": [10],
                    "close": [11],
                    "high": [12],
                    "low": [9],
                    "volume": [100],
                }
            )
        )

        result = _fetch(monkeypatch, fake)

        assert result is not None
        assert result[0]["day"] == "2024-01-02"
        assert result[0]["close"] == "11"


# ── 探活 ────────────────────────────────────────────────────────────────


class TestProbeUsesCompatResolver:
    def test_probe_reports_new_name(self, monkeypatch):
        """只有新名时探活成功，消息标明实际接口名。"""
        monkeypatch.setitem(sys.modules, "akshare", _fake_module(new_name=True))
        result = akshare_probe.probe_kline()
        assert result.ok
        assert "stock_zh_a_hist_em" in result.message

    def test_probe_reports_old_name(self, monkeypatch):
        """只有旧名时探活成功，消息标明旧接口名。"""
        monkeypatch.setitem(sys.modules, "akshare", _fake_module(old_name=True))
        result = akshare_probe.probe_kline()
        assert result.ok
        assert "stock_zh_a_hist" in result.message
        assert "stock_zh_a_hist_em" not in result.message

    def test_probe_both_missing_names_both_interfaces(self, monkeypatch):
        """两接口名皆无时探活失败，消息明确列出两个接口名。"""
        monkeypatch.setitem(sys.modules, "akshare", SimpleNamespace())
        result = akshare_probe.probe_kline()
        assert not result.ok
        assert "stock_zh_a_hist_em" in result.message
        assert "stock_zh_a_hist" in result.message
