"""回归：CLI 机器可读契约（2026-11-27 审查 P0-5）。

三类契约问题：
1. 失败/无数据分支必须输出**合法 JSON**（json 模式）并给**非 0 退出码**，
   不能"打印一句中文 + exit 0"；
2. json 模式下 stdout 必须**只有 JSON**，进度/提示一律 stderr；
3. `-j` 全局开关不能被脚本自身的解析器吞掉。

这些用例都用子进程 + 显式 argv 驱动，用无效代码 / 无数据路径触发。
其中失败分支的**结构断言不容忍重试**；但取数链（K 线多源聚合/可转债接口/
大宗交易）在数据源限流、连接重置等瞬时状态下可能以异常冒泡，导致 stdout 为空
（环境性失败）。2026-12-02 第九轮起，这类"输入侧依赖外部数据源状态"的用例走
``tests/helpers/cli_retry.py`` 的受限重试：仅当 stderr 出现环境关键词且 stdout
为空/非确定性 JSON 时重试；JSON 结构、error_code 集合、退出码断言不变。
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable

from tests.helpers.cli_retry import CliRetryResult, run_cli_with_retry  # noqa: E402


def _run(script: str, *args: str, timeout: int = 90) -> subprocess.CompletedProcess:
    """一次性调用：结构性契约用例（argparse 开关等）不允许重试。"""
    return subprocess.run(
        [PY, str(ROOT / "scripts" / script), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(ROOT),
    )


def _run_retried(script: str, *args: str, timeout: int = 90, attempts: int = 2) -> CliRetryResult:
    """数据源依赖用例：仅对"环境性失败"（限流/超时/连接/空 stdout）有限重试。

    重试不改变断言语义（用尽后仍失败即正常 fail）；predicate 见
    ``tests/helpers/cli_retry.py``（合法 JSON 的确定性失败不重试）。
    """
    return run_cli_with_retry(script, *args, timeout=timeout, attempts=attempts, cwd=ROOT)


def _note(cp) -> str:
    return getattr(cp, "retry_note", "未重试")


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
        # 失败分支本身是结构契约；但取数链（K 线多源聚合）在限流/连接重置时
        # 可能以异常冒泡（stdout 为空），属环境性失败，允许有限重试。
        cp = _run_retried(script, *args)
        assert cp.returncode != 0, f"{script} 失败仍返回 0；{_note(cp)}"
        payload = cp.json()  # 必须是合法 JSON
        assert payload.get("error_code") == "no_data", f"{payload}；{_note(cp)}"
        assert payload.get("error"), f"{payload}；{_note(cp)}"

    def test_block_trade_no_data_branch(self):
        cp = _run_retried("block_trade.py", "-j", "sh999999")
        if cp.returncode == 0:
            # 有数据时正常输出，属健康路径
            cp.json()
            pytest.skip("该标的当前有大宗交易记录，走的是成功路径")
        payload = cp.json()
        assert payload["error_code"] == "no_data", f"{payload}；{_note(cp)}"

    def test_cb_no_data_branch(self):
        cp = _run_retried("cb.py", "-j")
        if cp.returncode == 0:
            cp.json()
            pytest.skip("可转债接口当前有数据")
        payload = cp.json()
        assert payload["error_code"] == "no_data", f"{payload}；{_note(cp)}"

    def test_backtest_error_is_nonzero_in_both_modes(self):
        cp_text = _run_retried("backtest.py", "--codes", "sh999999", "--days", "30", "--rounds", "2")
        assert cp_text.returncode != 0, _note(cp_text)
        cp_json = _run_retried("backtest.py", "-j", "--codes", "sh999999", "--days", "30", "--rounds", "2")
        assert cp_json.returncode != 0, _note(cp_json)
        payload = cp_json.json()
        assert payload.get("error"), f"{_note(cp_json)}"
        assert payload["data_quality"]["status"] == "failed", f"{payload}；{_note(cp_json)}"


class TestJsonStdoutPurity:
    """P0-5 面二：json 模式 stdout 必须可直接 json.loads。"""

    def test_backtest_stdout_is_pure_json(self):
        # 成功路径需要真实 K 线（有效代码），属数据源依赖用例，允许环境性重试。
        cp = _run_retried("backtest.py", "-j", "--codes", "sh600989", "--days", "40", "--rounds", "2")
        if cp.returncode != 0:
            payload = cp.json()  # 失败也必须是 JSON
            assert payload.get("error"), f"{_note(cp)}"
            return
        payload = cp.json()
        assert payload.get("strategy"), f"{_note(cp)}"
        # 进度信息应出现在 stderr 而不是 stdout
        assert "回测股票池" not in cp.stdout, f"{_note(cp)}"


class TestGlobalJsonFlag:
    """P0-5 面三：-j 不能被脚本自身解析器吞掉。"""

    @pytest.mark.parametrize("script", ["market_breadth.py", "monitor.py"])
    def test_dash_j_is_accepted(self, script):
        cp = _run(script, "-j")
        # 关键不是输出内容，而是不能因 argparse 不认识 -j 而 rc=2
        assert "unrecognized arguments" not in cp.stderr, f"{script} 不支持 -j"
