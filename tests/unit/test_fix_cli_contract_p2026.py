"""回归：CLI 机器可读契约（2026-11-27 审查 P0-5）。

三类契约问题：
1. 失败/无数据分支必须输出**合法 JSON**（json 模式）并给**非 0 退出码**，
   不能"打印一句中文 + exit 0"；
2. json 模式下 stdout 必须**只有 JSON**，进度/提示一律 stderr；
3. `-j` 全局开关不能被脚本自身的解析器吞掉。

这些用例都用子进程 + 显式 argv 驱动，用无效代码 / 无数据路径触发。
子进程注入确定性数据，成功和无数据路径均须一次通过。
"""

from __future__ import annotations

import json

import pytest

from tests.helpers.offline_cli import run_offline_cli


class TestFailureEmitsJsonAndNonZero:
    """P0-5 面一：失败分支必须 JSON + 非 0。"""

    @pytest.mark.parametrize(
        "script,args",
        [
            ("quote.py", ("-j", "sh999999")),
            ("kline.py", ("-j", "sh999999")),
            ("finance.py", ("-j", "sh999999")),
        ],
    )
    def test_quote_domain_failure(self, script, args):
        cp = run_offline_cli(script, *args)
        assert cp.returncode != 0, f"{script} 失败仍返回 0；{cp.stderr}"
        payload = json.loads(cp.stdout)  # 必须是合法 JSON
        assert payload.get("error_code") == "no_data", payload
        assert payload.get("error"), payload

    def test_block_trade_no_data_branch(self):
        cp = run_offline_cli("block_trade.py", "-j", "sh999999")
        assert cp.returncode != 0, cp.stdout
        payload = json.loads(cp.stdout)
        assert payload["error_code"] == "no_data", payload

    def test_cb_no_data_branch(self):
        cp = run_offline_cli("cb.py", "-j")
        assert cp.returncode != 0, cp.stdout
        payload = json.loads(cp.stdout)
        assert payload["error_code"] == "no_data", payload

    def test_backtest_error_is_nonzero_in_both_modes(self):
        cp_text = run_offline_cli("backtest.py", "--codes", "sh999999", "--days", "30", "--rounds", "2")
        assert cp_text.returncode != 0, cp_text.stderr
        cp_json = run_offline_cli("backtest.py", "-j", "--codes", "sh999999", "--days", "30", "--rounds", "2")
        assert cp_json.returncode != 0, cp_json.stderr
        payload = json.loads(cp_json.stdout)
        assert payload.get("error"), cp_json.stderr
        assert payload["data_quality"]["status"] == "failed", payload


class TestJsonStdoutPurity:
    """P0-5 面二：json 模式 stdout 必须可直接 json.loads。"""

    def test_backtest_stdout_is_pure_json(self):
        cp = run_offline_cli("backtest.py", "-j", "--codes", "sh600989", "--days", "40", "--rounds", "2")
        if cp.returncode != 0:
            payload = json.loads(cp.stdout)  # 失败也必须是 JSON
            assert payload.get("error"), cp.stderr
        assert cp.returncode == 0, cp.stderr
        payload = json.loads(cp.stdout)
        assert payload["total_trades"] > 0
        assert payload["effective_universe_codes"] == ["sh600989"]
        assert payload.get("strategy"), cp.stderr
        # 进度信息应出现在 stderr 而不是 stdout
        assert "回测股票池" not in cp.stdout, cp.stderr


class TestGlobalJsonFlag:
    """P0-5 面三：-j 不能被脚本自身解析器吞掉。"""

    @pytest.mark.parametrize("script", ["market_breadth.py", "monitor.py"])
    def test_dash_j_is_accepted(self, script):
        cp = run_offline_cli(script, "-j")
        # 关键不是输出内容，而是不能因 argparse 不认识 -j 而 rc=2
        assert "unrecognized arguments" not in cp.stderr, f"{script} 不支持 -j"
        assert cp.returncode == 0, cp.stderr
        payload = json.loads(cp.stdout)
        if script == "market_breadth.py":
            assert payload["breadth"]["total_stocks"] == 5050
            assert payload["breadth"]["up_ratio"] == 1.5
            assert payload["breadth"]["limit_up_count"] == 60
        else:
            assert payload["summary"]["total_fetchers"] > 0
