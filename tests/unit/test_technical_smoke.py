"""冒烟测试须识别真实快评的降级状态，禁止关键词误判。"""

import importlib.util
import subprocess
import sys
from datetime import date, timedelta
from unittest.mock import Mock

import pytest

from tests.helpers import technical_smoke as smoke

CODE = "sh600989"
DEGRADED = f"""> ⚠️ 数据完整性：degraded 2/2 · kline（eastmoney） · 数据源 tencent · 仅列事实和待核项，暂停方向与仓位判断
测试股 ({CODE})，K线日期 2026-12-15，已过 0 个交易日。
数据不完整，暂停技术判断。纯技术视角，不构成投资建议。"""


@pytest.mark.parametrize("classify", [False, True])
@pytest.mark.parametrize("adjust", ["qfq", "none"])
def test_check_real_quick_render(classify, adjust, monkeypatch, capsys, freeze_time):
    freeze_time("2026-12-15 15:30:00")
    spec = importlib.util.spec_from_file_location("smoke_target", smoke.ROOT / "scripts/technical.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    bars = [
        dict(
            day=(date(2026, 12, 15) - timedelta(days=i)).isoformat(),
            adjust=adjust,
            source="fixture",
            open=10,
            high=11,
            low=9,
            close=10,
            volume=10000,
        )
        for i in reversed(range(60))
    ]
    monkeypatch.setattr("common.cache.cleanup_tmp_files", lambda: None)
    monkeypatch.setattr(cli, "fetch_kline", lambda *args: bars)
    monkeypatch.setattr(cli, "fetch_batch", lambda *args: [{"name": "测试股", "price": 10, "code": CODE}])
    monkeypatch.setattr(cli, "_compute_all", lambda *_: {"macd": {"signal": 1}})
    monkeypatch.setattr(
        cli, "composite_score", lambda *a, **kw: dict(score=60, grade="中性", buy_signals=[], sell_signals=[])
    )
    flags = ["--classify", "--no-chan"] if classify else []
    monkeypatch.setattr(sys, "argv", ["technical.py", CODE, "--quick", *flags])
    cli.main()
    message = smoke.check_output(capsys.readouterr().out, CODE)
    assert ("评分与 MACD 正常" if adjust == "qfq" else "降级保护正常") in message


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "评分: 65/100",
        DEGRADED + "\n买入: 信号",
        DEGRADED + "\n评分: 70/100",
        DEGRADED.replace("degraded", "failed"),
        DEGRADED.replace("暂停技术判断", ""),
        DEGRADED.replace(CODE, "sh600001"),
    ],
)
def test_false_success_is_rejected(bad):
    with pytest.raises(ValueError):
        smoke.check_output(bad, CODE)


def test_nonzero_command_cannot_pass_with_a_valid_report(monkeypatch):
    run = Mock(return_value=subprocess.CompletedProcess([], 1, stdout=DEGRADED))
    monkeypatch.setattr(smoke.subprocess, "run", run)
    assert smoke.main([CODE, "--quick"]) == 1
    assert run.call_args.args[0][-2:] == [CODE, "--quick"]
    assert smoke.check_output(DEGRADED, CODE).startswith("降级保护正常")
