#!/usr/bin/env python3
"""定时任务 webhook 发送工具（标准库 urllib，无额外依赖）。

- 告警通道：STOCK_SCHEDULER_WEBHOOK_URL（失败/告警）
- 内容通道：STOCK_SCHEDULER_CONTENT_WEBHOOK_URL（盘前策略卡/收盘快照/盘后复盘正文）
企业微信/钉钉兼容 text JSON：{"msgtype":"text","text":{"content": ...}}
"""

from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request

ALERT_WEBHOOK_ENV = "STOCK_SCHEDULER_WEBHOOK_URL"
CONTENT_WEBHOOK_ENV = "STOCK_SCHEDULER_CONTENT_WEBHOOK_URL"
WEBHOOK_ENV = ALERT_WEBHOOK_ENV  # 兼容旧引用

_SENSITIVE_QS_RE = re.compile(r"([?&](?:key|access_token|token|secret|sign)=)[^&\s'\"]+", re.IGNORECASE)


def _redact_text(text: str) -> str:
    """脱敏日志中的 webhook 查询参数密钥，避免泄露凭据。"""
    return _SENSITIVE_QS_RE.sub(r"\1***", text)


def send_text_webhook(message: str, url: str, timeout: float = 5.0) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        print("WARN webhook URL 非法（仅支持 http/https）", flush=True)
        return False
    payload = json.dumps({"msgtype": "text", "text": {"content": message}}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
    except (OSError, ValueError) as exc:
        print(f"WARN webhook 发送失败: {_redact_text(str(exc))}", flush=True)
        return False
    if not 200 <= status < 300:
        print(f"WARN webhook HTTP {status}: {message[:80]}", flush=True)
        return False
    return True


def push_content(message: str, url: str | None = None, timeout: float = 5.0) -> bool:
    """推送内容正文；未配置 CONTENT webhook 时只跳过（打印提示）。"""
    target = (url or os.environ.get(CONTENT_WEBHOOK_ENV, "")).strip()
    if not target:
        print(f"(content push 未配置 {CONTENT_WEBHOOK_ENV}，已跳过)", flush=True)
        return False
    ok = send_text_webhook(message, target, timeout=timeout)
    print(f"(content push {'已发送' if ok else '发送失败'})", flush=True)
    return ok
