"""回归：CLI 机器可读契约（2026-11-27 审查 P0-5）。

三类契约问题：
1. 失败/无数据分支必须输出**合法 JSON**（json 模式）并给**非 0 退出码**，
   不能"打印一句中文 + exit 0"；
2. json 模式下 stdout 必须**只有 JSON**，进度/提示一律 stderr；
3. `-j` 全局开关不能被脚本自身的解析器吞掉。

这些用例都用子进程 + 显式 argv 驱动，不依赖网络（用无效代码 / 无数据路径触发）。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


def _run(script: str, *args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PY, str(ROOT / "scripts" / script), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(ROOT),
    )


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
        cp = _run(script, *args)
        assert cp.returncode != 0, f"{script} 失败仍返回 0"
        payload = json.loads(cp.stdout)  # 必须是合法 JSON
        assert payload.get("error_code") == "no_data"
        assert payload.get("error")

    def test_block_trade_no_data_branch(self):
        cp = _run("block_trade.py", "-j", "sh999999")
        if cp.returncode == 0:
            # 有数据时正常输出，属健康路径
            json.loads(cp.stdout)
            pytest.skip("该标的当前有大宗交易记录，走的是成功路径")
        payload = json.loads(cp.stdout)
        assert payload["error_code"] == "no_data"

    def test_cb_no_data_branch(self):
        cp = _run("cb.py", "-j")
        if cp.returncode == 0:
            json.loads(cp.stdout)
            pytest.skip("可转债接口当前有数据")
        payload = json.loads(cp.stdout)
        assert payload["error_code"] == "no_data"

    def test_backtest_error_is_nonzero_in_both_modes(self):
        cp_text = _run("backtest.py", "--codes", "sh999999", "--days", "30", "--rounds", "2")
        assert cp_text.returncode != 0
        cp_json = _run("backtest.py", "-j", "--codes", "sh999999", "--days", "30", "--rounds", "2")
        assert cp_json.returncode != 0
        payload = json.loads(cp_json.stdout)
        assert payload.get("error")
        assert payload["data_quality"]["status"] == "failed"


class TestJsonStdoutPurity:
    """P0-5 面二：json 模式 stdout 必须可直接 json.loads。"""

    def test_backtest_stdout_is_pure_json(self):
        cp = _run("backtest.py", "-j", "--codes", "sh600989", "--days", "40", "--rounds", "2")
        if cp.returncode != 0:
            payload = json.loads(cp.stdout)  # 失败也必须是 JSON
            assert payload.get("error")
            return
        payload = json.loads(cp.stdout)
        assert payload.get("strategy")
        # 进度信息应出现在 stderr 而不是 stdout
        assert "回测股票池" not in cp.stdout


class TestGlobalJsonFlag:
    """P0-5 面三：-j 不能被脚本自身解析器吞掉。"""

    @pytest.mark.parametrize("script", ["market_breadth.py", "monitor.py"])
    def test_dash_j_is_accepted(self, script):
        cp = _run(script, "-j")
        # 关键不是输出内容，而是不能因 argparse 不认识 -j 而 rc=2
        assert "unrecognized arguments" not in cp.stderr, f"{script} 不支持 -j"
