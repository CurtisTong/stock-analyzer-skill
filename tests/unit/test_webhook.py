"""`scripts/dev/webhook.py` 离线单测：渠道识别、长消息切分、关键词、响应校验与 CLI。"""

from __future__ import annotations

import json

import pytest

from dev import webhook

WECOM_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=TOPSECRET123"
DINGTALK_URL = "https://oapi.dingtalk.com/robot/send?access_token=DINGSECRET456"


class _Response:
    def __init__(self, status: int = 200, body: bytes = b""):
        self.status = status
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_detect_provider_and_limits():
    assert webhook.detect_provider(WECOM_URL) == "wecom"
    assert webhook.detect_provider(DINGTALK_URL) == "dingtalk"
    assert webhook.detect_provider("https://api.dingtalk.com/v1/robot/send") == "dingtalk"
    assert webhook.detect_provider("https://example.invalid/hook") == "generic"
    assert webhook.max_text_bytes(WECOM_URL) == 2048
    assert webhook.max_text_bytes(DINGTALK_URL) == 20000
    assert webhook.max_text_bytes("https://example.invalid/hook") == 2048
    assert webhook.max_text_bytes(WECOM_URL, 512) == 512


def test_mask_url_hides_query_credentials():
    masked = webhook.mask_url(WECOM_URL)
    assert "TOPSECRET123" not in masked
    assert masked == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?***"
    assert webhook.mask_url("https://example.invalid/hook") == "https://example.invalid/hook"


def test_build_payloads_short_message_unchanged():
    provider, payloads = webhook.build_payloads("测试告警", WECOM_URL)
    assert provider == "wecom"
    assert payloads == [{"msgtype": "text", "text": {"content": "测试告警"}}]


def test_keyword_prepended_once_and_not_duplicated():
    _, payloads = webhook.build_payloads("盘前策略卡", WECOM_URL, keyword=" stock-analyzer ")
    assert payloads[0]["text"]["content"] == "stock-analyzer\n盘前策略卡"
    _, payloads = webhook.build_payloads("stock-analyzer 盘前策略卡", WECOM_URL, keyword="stock-analyzer")
    assert payloads[0]["text"]["content"] == "stock-analyzer 盘前策略卡"


def test_keyword_for_channel_prefers_explicit_then_env(monkeypatch):
    monkeypatch.setenv(webhook.ALERT_KEYWORD_ENV, "告警词")
    monkeypatch.setenv(webhook.CONTENT_KEYWORD_ENV, "内容词")
    assert webhook.keyword_for_channel(webhook.ALERT_WEBHOOK_ENV) == "告警词"
    assert webhook.keyword_for_channel(webhook.CONTENT_WEBHOOK_ENV) == "内容词"
    assert webhook.keyword_for_channel(webhook.CONTENT_WEBHOOK_ENV, "显式词") == "显式词"
    assert webhook.keyword_for_channel(webhook.CONTENT_WEBHOOK_ENV, "") == ""


def test_split_text_parts_respects_utf8_byte_limit_and_reconstructs():
    text = "\n".join(f"第{i:03d}行：盘前策略卡与收盘快照正文内容，包含中文与符号✅" for i in range(120))
    limit = 512
    parts = webhook.split_text_parts(text, limit)
    assert len(parts) > 1
    for idx, part in enumerate(parts, start=1):
        assert len(part.encode("utf-8")) <= limit
        assert part.startswith(f"[{idx}/{len(parts)}]\n")
    rebuilt = "".join(part.split("\n", 1)[1] for part in parts)
    assert rebuilt == text


def test_long_message_keyword_present_in_every_part():
    text = "\n".join(f"第{i:03d}行：" + "盘前策略卡正文" * 12 for i in range(80))
    limit = 600
    parts = webhook.split_text_parts(text, limit, keyword="股票研究")
    assert len(parts) > 1
    for idx, part in enumerate(parts, start=1):
        assert len(part.encode("utf-8")) <= limit
        assert "股票研究" in part
        assert part.startswith(f"[{idx}/{len(parts)}]\n")
        assert part.split("\n", 3)[1] == "股票研究"
    rebuilt = "".join(part.split("\n", 2)[2] for part in parts)
    assert rebuilt == text


def test_keyword_in_chunk_is_not_duplicated():
    text = "股票研究：策略正文" + "。" * 400
    parts = webhook.split_text_parts(text, 200, keyword="股票研究")
    assert len(parts) > 1
    for part in parts:
        assert "股票研究" in part
        assert len(part.encode("utf-8")) <= 200
    bodies = [part.split("\n", 1)[1] for part in parts]
    assert bodies[0].startswith("股票研究：策略正文")
    for body in bodies[1:]:
        assert body.startswith("股票研究\n")


def test_split_text_parts_handles_long_line_without_newline():
    text = "中" * 500  # 1500 字节，无换行
    parts = webhook.split_text_parts(text, 256)
    assert len(parts) > 1
    for part in parts:
        assert len(part.encode("utf-8")) <= 256
        part.encode("utf-8").decode("utf-8")  # 不切坏多字节字符
    rebuilt = "".join(part.split("\n", 1)[1] for part in parts)
    assert rebuilt == text


def test_send_webhook_splits_long_message_and_checks_errcode(monkeypatch):
    captured = []

    def fake_urlopen(req, timeout=0):
        body = json.loads(req.data.decode("utf-8"))
        captured.append(body["text"]["content"])
        return _Response(200, b'{"errcode":0,"errmsg":"ok"}')

    monkeypatch.setattr(webhook.urllib.request, "urlopen", fake_urlopen)
    message = "\n".join(f"第{i}行 " + "内容" * 40 for i in range(40))
    assert webhook.send_text_webhook(message, WECOM_URL, timeout=2) is True
    assert len(captured) > 1
    assert all(len(c.encode("utf-8")) <= webhook.WECOM_MAX_BYTES for c in captured)
    assert "".join(c.split("\n", 1)[1] for c in captured) == message


def test_send_webhook_nonzero_errcode_returns_false(monkeypatch, capsys):
    monkeypatch.setattr(
        webhook.urllib.request,
        "urlopen",
        lambda req, timeout=0: _Response(200, b'{"errcode":93000,"errmsg":"invalid webhook url"}'),
    )
    assert webhook.send_text_webhook("hi", WECOM_URL) is False
    out = capsys.readouterr().out
    assert "errcode=93000" in out
    assert "TOPSECRET123" not in out


def test_send_webhook_stops_on_middle_part_failure(monkeypatch, capsys):
    calls = []

    def fake_urlopen(req, timeout=0):
        calls.append(1)
        if len(calls) == 1:
            return _Response(200, b'{"errcode":0}')
        return _Response(200, b'{"errcode":45009,"errmsg":"api freq out of limit"}')

    monkeypatch.setattr(webhook.urllib.request, "urlopen", fake_urlopen)
    message = "长消息" * 1000
    assert webhook.send_text_webhook(message, WECOM_URL) is False
    assert len(calls) == 2
    out = capsys.readouterr().out
    assert "errcode=45009" in out
    assert "第 2/" in out and "段发送失败" in out


def test_scheduled_alert_send_uses_keyword_env(monkeypatch, capsys):
    from dev import scheduled_task as st

    bodies = []

    def fake_urlopen(req, timeout=0):
        bodies.append(json.loads(req.data.decode("utf-8")))
        return _Response(200, b'{"errcode":0}')

    monkeypatch.setenv(webhook.ALERT_KEYWORD_ENV, "告警词")
    monkeypatch.setattr(webhook.urllib.request, "urlopen", fake_urlopen)
    assert st._send_webhook("正文", WECOM_URL) is True
    assert bodies[0]["text"]["content"] == "告警词\n正文"
    assert "TOPSECRET123" not in capsys.readouterr().out


def test_push_content_uses_keyword_env(monkeypatch):
    calls = []

    def fake_send(message, url, timeout=5.0, *, keyword=None, max_bytes=None):
        calls.append((message, url, keyword))
        return True

    monkeypatch.setenv(webhook.CONTENT_WEBHOOK_ENV, WECOM_URL)
    monkeypatch.setenv(webhook.CONTENT_KEYWORD_ENV, "策略")
    monkeypatch.setattr(webhook, "send_text_webhook", fake_send)
    assert webhook.push_content("盘前卡") is True
    assert calls == [("盘前卡", WECOM_URL, "策略")]


def test_cli_check_reports_and_redacts(monkeypatch, capsys):
    monkeypatch.setenv(webhook.ALERT_WEBHOOK_ENV, WECOM_URL)
    monkeypatch.setenv(webhook.ALERT_KEYWORD_ENV, "告警词")
    monkeypatch.delenv(webhook.CONTENT_WEBHOOK_ENV, raising=False)
    monkeypatch.delenv(webhook.CONTENT_KEYWORD_ENV, raising=False)
    assert webhook.main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "TOPSECRET123" not in out
    assert "已配置" in out and "关键词: 已设置" in out
    assert "content: 未配置" in out


def test_cli_check_returns_1_when_nothing_configured(monkeypatch, capsys):
    for env in (
        webhook.ALERT_WEBHOOK_ENV,
        webhook.CONTENT_WEBHOOK_ENV,
        webhook.ALERT_KEYWORD_ENV,
        webhook.CONTENT_KEYWORD_ENV,
    ):
        monkeypatch.delenv(env, raising=False)
    assert webhook.main(["--check"]) == 1
    assert "未配置" in capsys.readouterr().out


def test_cli_test_dry_run_without_env_warns_and_returns_2(monkeypatch, capsys):
    monkeypatch.delenv(webhook.CONTENT_WEBHOOK_ENV, raising=False)
    monkeypatch.delenv(webhook.CONTENT_KEYWORD_ENV, raising=False)
    assert webhook.main(["--test", "content", "--dry-run"]) == 2
    out = capsys.readouterr().out
    assert "未配置" in out
    assert "generic 2048" in out
    assert "DRY-RUN channel=content provider=generic" in out


def test_cli_test_dry_run_does_not_send(monkeypatch, capsys):
    def _boom(*args, **kwargs):
        raise AssertionError("dry-run 不得外发")

    monkeypatch.setattr(webhook.urllib.request, "urlopen", _boom)
    monkeypatch.setenv(webhook.CONTENT_WEBHOOK_ENV, WECOM_URL)
    monkeypatch.setenv(webhook.CONTENT_KEYWORD_ENV, "策略")
    assert webhook.main(["--test", "content", "--message", "正文", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "DRY-RUN channel=content provider=wecom parts=1" in out
    assert "TOPSECRET123" not in out
    assert '"content": "策略\\n正文"' in out


def test_cli_test_missing_env_returns_2(monkeypatch, capsys):
    monkeypatch.delenv(webhook.ALERT_WEBHOOK_ENV, raising=False)
    assert webhook.main(["--test", "alert"]) == 2
    assert "未配置" in capsys.readouterr().out


def test_cli_test_sends_with_keyword(monkeypatch, capsys):
    bodies = []

    def fake_urlopen(req, timeout=0):
        bodies.append(json.loads(req.data.decode("utf-8")))
        return _Response(200, b'{"errcode":0}')

    monkeypatch.setattr(webhook.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv(webhook.ALERT_WEBHOOK_ENV, WECOM_URL)
    monkeypatch.setenv(webhook.ALERT_KEYWORD_ENV, "告警词")
    assert webhook.main(["--test", "alert", "--message", "告警正文"]) == 0
    assert bodies[0]["text"]["content"] == "告警词\n告警正文"
    out = capsys.readouterr().out
    assert "alert test 已发送" in out
    assert "TOPSECRET123" not in out


@pytest.mark.parametrize("limit", [0, 3])
def test_split_text_parts_rejects_impossible_limit(limit):
    if limit == 0:
        with pytest.raises(ValueError):
            webhook.split_text_parts("x", limit)
    else:
        with pytest.raises(ValueError):
            webhook.split_text_parts("中文中文", limit)
