"""RSI 提醒跨次去重回归（2026-12-02 自我迭代闭环）。

此前 `--send` 每次把回看窗口内全部历史事件重发；本测试锁定：
- 第一次推送后写水位线，第二次无新事件不推送；
- 新事件 confirmed_at 超过水位线才推送；
- `--all` 可显式重发；`--reset-state` 可清除。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import rsi_alert as ra


def _events():
    return [
        {"index": 120, "type": "oversold_enter", "value": 29.0, "confirmed_at": 120, "lag": 0},
        {"index": 121, "type": "oversold_exit", "value": 36.0, "confirmed_at": 121, "lag": 0},
    ]


class _FakeManager:
    def __init__(self):
        self.calls = []

    def send(self, title, content):
        self.calls.append((title, content))


@pytest.fixture
def fake_env(monkeypatch, tmp_path):
    events = _events()

    def fake_kline(*args, **kwargs):
        return [{"close": 10 + i} for i in range(130)]

    def fake_events(*args, **kwargs):
        return list(events)

    monkeypatch.setattr(ra, "get_kline", fake_kline)
    monkeypatch.setattr(ra, "rsi_events", fake_events)
    managers = []

    class _Mgr(_FakeManager):
        def __init__(self):
            super().__init__()
            managers.append(self)

    monkeypatch.setattr(ra, "NotificationManager", _Mgr)
    return events, managers, tmp_path / "state.json"


class TestAlertState:
    def test_first_send_then_no_duplicate(self, fake_env, capsys):
        events, managers, state = fake_env
        rc1 = ra.main(["--send", "sh600989", "--state", str(state), "-j"])
        assert rc1 == 0
        assert len(managers[0].calls) == 1
        saved = json.loads(state.read_text(encoding="utf-8"))
        assert saved["codes"]["sh600989"]["last_confirmed_at"] == 121

        rc2 = ra.main(["--send", "sh600989", "--state", str(state), "-j"])
        assert rc2 == 0
        assert [len(m.calls) for m in managers] == [1, 0], "第二次运行不应产生新的推送"

    def test_new_event_after_watermark_sent_once(self, fake_env):
        events, managers, state = fake_env
        ra.main(["--send", "sh600989", "--state", str(state), "-j"])
        events.append({"index": 130, "type": "oversold_enter", "value": 28.0, "confirmed_at": 130, "lag": 0})
        ra.main(["--send", "sh600989", "--state", str(state), "-j"])
        assert len(managers) == 2
        content = managers[1].calls[0][1]
        assert "130" not in content  # 文案不打印 index；断言只发了一条
        saved = json.loads(state.read_text(encoding="utf-8"))
        assert saved["codes"]["sh600989"]["last_confirmed_at"] == 130

    def test_all_and_reset(self, fake_env):
        _events, managers, state = fake_env
        ra.main(["--send", "sh600989", "--state", str(state), "-j"])
        ra.main(["--send", "sh600989", "--state", str(state), "--all", "-j"])
        assert len(managers) == 2, "--all 必须显式重发"
        assert ra.main(["--reset-state", "sh600989", "--state", str(state), "-j"]) == 0
        saved = json.loads(state.read_text(encoding="utf-8"))
        assert "sh600989" not in saved["codes"]
