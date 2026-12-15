"""backtest CLI ``--oos-end-date`` 同义别名测试（review 2026-11-30 第七轮 §17.5-4）。

第六轮已提供 ``--eval-end-date``（历史截止：日期轴截断 + 最后一个 OOS 窗口锚定到该日，
不要求当日有收盘 bar）；本轮把 ``--oos-end-date`` 注册为**同 dest 别名**
（``parser.add_argument("--eval-end-date", "--oos-end-date", ...)``），两个 flag 完全
等价。这里锁死三件事：别名真的透传到 ``WalkForwardConfig.eval_end_date``、与
``--eval-end-date`` 行为一致、非法日期/未配 ``--walk-forward`` 的既有报错不变。
"""

from __future__ import annotations

import json
import sys

import pytest

PREV_TRADING_DAY = "2026-11-27"


class TestCliOosEndDateAlias:
    def _run_cli(self, monkeypatch, capsys, argv: list[str]):
        """跑 CLI 的 walk-forward JSON 分支，捕获传给 run_walk_forward 的 config。"""
        import backtest.cli as cli
        import backtest.walk_forward as wf

        captured: dict = {}

        def _fake_run(config):
            captured["config"] = config
            return wf.WalkForwardResult(
                config=config,
                oos_returns=[1.0],
                oos_total_return=1.0,
                oos_avg_return=1.0,
                oos_win_rate=100.0,
                n_valid_windows=1,
            )

        monkeypatch.setattr(wf, "run_walk_forward", _fake_run)
        monkeypatch.setattr(sys, "argv", ["backtest", *argv])
        cli.main()
        return captured, json.loads(capsys.readouterr().out)

    def test_alias_passes_value_to_config(self, monkeypatch, capsys):
        """`--walk-forward --oos-end-date` 与 --eval-end-date 同 dest：透传 + JSON 输出。"""
        captured, payload = self._run_cli(
            monkeypatch,
            capsys,
            ["--codes", "sh600519", "--walk-forward", "-j", "--n-windows", "2", "--oos-end-date", PREV_TRADING_DAY],
        )

        assert captured["config"].eval_end_date == PREV_TRADING_DAY
        assert payload["config"]["eval_end_date"] == PREV_TRADING_DAY

    def test_alias_equivalent_to_eval_end_date(self, monkeypatch, capsys):
        """两个 flag 产出的配置完全一致（同 dest，不是两套参数）。"""
        base_argv = ["--codes", "sh600519", "--walk-forward", "-j", "--n-windows", "2"]
        captured_eval, payload_eval = self._run_cli(
            monkeypatch, capsys, [*base_argv, "--eval-end-date", PREV_TRADING_DAY]
        )
        captured_oos, payload_oos = self._run_cli(monkeypatch, capsys, [*base_argv, "--oos-end-date", PREV_TRADING_DAY])

        assert captured_eval["config"].eval_end_date == captured_oos["config"].eval_end_date
        assert payload_eval["config"] == payload_oos["config"]

    def test_help_lists_both_flags(self, monkeypatch, capsys):
        """--help 必须把两个 flag 展示在同一行，用户才能发现别名。"""
        import backtest.cli as cli

        monkeypatch.setattr(sys, "argv", ["backtest", "--help"])
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        # 别名可发现性：两个 flag 必须出现在同一段选项帮助里。不能断言固定拼接形式——
        # Python 3.11–3.13 的 argparse 输出 "--eval-end-date YYYY-MM-DD, --oos-end-date YYYY-MM-DD"，
        # 3.14+ 改为 "--eval-end-date, --oos-end-date YYYY-MM-DD"（CI 覆盖 3.11/3.12/3.13）。
        option_lines = [line for line in out.splitlines() if "--eval-end-date" in line or "--oos-end-date" in line]
        assert any("--eval-end-date" in line and "--oos-end-date" in line for line in option_lines), out

    def test_alias_rejects_malformed_date(self, monkeypatch, capsys):
        """非法日期在 argparse 阶段拒绝（exit code 2），不进入回测。"""
        import backtest.cli as cli

        monkeypatch.setattr(
            sys,
            "argv",
            ["backtest", "--codes", "sh600519", "--walk-forward", "--oos-end-date", "2026/11/27"],
        )
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2

    def test_alias_rejected_without_walk_forward(self, monkeypatch, capsys):
        """`--oos-end-date` 与 --eval-end-date 一样只对 walk-forward 生效：显式拒绝。"""
        import backtest.cli as cli

        monkeypatch.setattr(
            sys,
            "argv",
            ["backtest", "--codes", "sh600519", "-j", "--oos-end-date", PREV_TRADING_DAY],
        )
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
