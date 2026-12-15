"""baostock 的 login/logout 打印不得污染 stdout（2026-12-02 第十轮实测）。

背景：baostock 包在 login 成功时 `print("login success!")`、logout 失败时
`print("logout failed!")` 到 stdout。K 线取数一旦回落到 baostock，
`multi_stock_backtest -j` / `oos_refresh.py` 的"stdout 只能是 JSON"契约会被
首行 `login success!` 破坏（实测导致 OOS 刷新池执行失败）。修复：fetcher 在
login/logout 期间把包内打印重定向到 stderr。
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


@pytest.fixture()
def baostock_mod(monkeypatch):
    """注入会 print 到 stdout 的假 baostock 模块，并重置登录状态。"""
    from fetchers.kline import baostock_kline as mod

    class _FakeBS:
        def login(self):
            print("login success!")
            return SimpleNamespace(error_code="0", error_msg="")

        def logout(self):
            print("logout failed!")

    # raising=False：CI 环境不装 baostock，模块里没有 `bs` 属性（import 失败分支只置
    # HAS_BAOSTOCK=False），默认 raising=True 会让 fixture 直接报 AttributeError。
    monkeypatch.setattr(mod, "bs", _FakeBS(), raising=False)
    monkeypatch.setattr(mod, "_bs_logged_in", False)
    monkeypatch.setattr(mod, "HAS_BAOSTOCK", True)
    yield mod


def test_login_print_redirected_to_stderr(baostock_mod, capsys):
    baostock_mod._ensure_logged_in()
    captured = capsys.readouterr()
    assert captured.out == "", "stdout 必须保持纯净（JSON 契约）"
    assert "login success!" in captured.err, "原始打印应重定向到 stderr 而非丢弃"


def test_logout_print_redirected_to_stderr(baostock_mod, capsys):
    baostock_mod._bs_logged_in = True
    baostock_mod._logout()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "logout failed!" in captured.err
