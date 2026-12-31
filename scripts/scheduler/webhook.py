#!/usr/bin/env python3
"""定时任务 webhook 发送工具（标准库 urllib，无额外依赖）。

- 告警通道：STOCK_SCHEDULER_WEBHOOK_URL（失败/告警）
- 内容通道：STOCK_SCHEDULER_CONTENT_WEBHOOK_URL（盘前策略卡/收盘快照/盘后复盘正文）
- 关键词：STOCK_SCHEDULER_WEBHOOK_KEYWORD / STOCK_SCHEDULER_CONTENT_WEBHOOK_KEYWORD
  （钉钉/企业微信机器人「自定义关键词」安全设置；正文不含时自动补一行）
- 长消息：按渠道限制拆分（企业微信 2048 字节、钉钉 20000 字节、其他默认 2048），
  分段带 `[i/n]` 前缀，避免平台静默截断或 45009 超长报错
- 响应：企业微信/钉钉失败也可能返回 HTTP 200，解析 JSON `errcode != 0` 视为失败
企业微信/钉钉兼容 text JSON：{"msgtype":"text","text":{"content": ...}}
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.parse
import urllib.request

ALERT_WEBHOOK_ENV = "STOCK_SCHEDULER_WEBHOOK_URL"
CONTENT_WEBHOOK_ENV = "STOCK_SCHEDULER_CONTENT_WEBHOOK_URL"
ALERT_KEYWORD_ENV = "STOCK_SCHEDULER_WEBHOOK_KEYWORD"
CONTENT_KEYWORD_ENV = "STOCK_SCHEDULER_CONTENT_WEBHOOK_KEYWORD"
WEBHOOK_ENV = ALERT_WEBHOOK_ENV  # 兼容旧引用

WECOM_MAX_BYTES = 2048
DINGTALK_MAX_BYTES = 20000
DEFAULT_MAX_BYTES = 2048

_PROVIDER_MAX_BYTES = {
    "wecom": WECOM_MAX_BYTES,
    "dingtalk": DINGTALK_MAX_BYTES,
    "generic": DEFAULT_MAX_BYTES,
}
_KEYWORD_ENV_BY_CHANNEL = {
    ALERT_WEBHOOK_ENV: ALERT_KEYWORD_ENV,
    CONTENT_WEBHOOK_ENV: CONTENT_KEYWORD_ENV,
}

_SENSITIVE_QS_RE = re.compile(r"([?&](?:key|access_token|token|secret|sign)=)[^&\s'\"]+", re.IGNORECASE)


def _redact_text(text: str) -> str:
    """脱敏日志中的 webhook 查询参数密钥，避免泄露凭据。"""
    return _SENSITIVE_QS_RE.sub(r"\1***", text)


def mask_url(url: str) -> str:
    """只保留 scheme/host/path，隐藏查询串中的 key/access_token 等凭据。"""
    parsed = urllib.parse.urlparse(url)
    base = f"{parsed.scheme}://{parsed.netloc}{parsed.path}" if parsed.scheme else url
    return f"{base}?***" if parsed.query else base


def detect_provider(url: str) -> str:
    """根据 webhook 域名识别渠道（wecom / dingtalk / generic）。"""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host == "qyapi.weixin.qq.com" or host.endswith(".qyapi.weixin.qq.com"):
        return "wecom"
    if host == "dingtalk.com" or host.endswith(".dingtalk.com"):
        return "dingtalk"
    return "generic"


def max_text_bytes(url: str, max_bytes: int | None = None) -> int:
    """返回渠道单条 text 消息的字节上限。"""
    if max_bytes is not None:
        return int(max_bytes)
    return _PROVIDER_MAX_BYTES[detect_provider(url)]


def keyword_for_channel(channel_env: str, explicit: str | None = None) -> str:
    """解析通道关键词：显式参数优先，其次读该通道对应的环境变量。"""
    if explicit is not None:
        return explicit.strip()
    kw_env = _KEYWORD_ENV_BY_CHANNEL.get(channel_env)
    return os.environ.get(kw_env, "").strip() if kw_env else ""


def _ensure_keyword(text: str, keyword: str | None) -> str:
    kw = (keyword or "").strip()
    if not kw or kw in text:
        return text
    return f"{kw}\n{text}" if text else kw


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8"))


def _split_by_bytes(text: str, limit: int) -> list[str]:
    """按 UTF-8 字节数切分文本，优先在换行/空格处断开，不丢失字符。"""
    if _utf8_len(text) <= limit:
        return [text] if text else []
    parts: list[str] = []
    remaining = text
    while _utf8_len(remaining) > limit:
        used = 0
        idx = 0
        for ch in remaining:
            size = _utf8_len(ch)
            if used + size > limit:
                break
            used += size
            idx += 1
        if idx <= 0:  # limit 小于单个字符字节数（如 1 字节配 3 字节汉字）
            raise ValueError(f"单段字节上限过小: {limit}")
        cut = idx
        newline = remaining.rfind("\n", 0, idx)
        if newline > 0 and newline + 1 >= idx // 2:
            cut = newline + 1
        else:
            space = remaining.rfind(" ", 0, idx)
            if space > 0 and space + 1 >= idx // 2:
                cut = space + 1
        parts.append(remaining[:cut])
        remaining = remaining[cut:]
    if remaining:
        parts.append(remaining)
    return parts


def split_text_parts(text: str, limit: int, keyword: str | None = None) -> list[str]:
    """切分长文本；超过一段时每段加 `[i/n]\\n` 前缀且总字节不超过 limit。

    关键词需出现在每一段（钉钉/企业微信按单条消息校验）：未含关键词的段自动补
    ``关键词\\n``，并在拆分预算中预留关键词与前缀字节。
    """
    if limit <= 0:
        raise ValueError(f"字节上限必须为正数: {limit}")
    kw = (keyword or "").strip()
    kw_line = f"{kw}\n" if kw else ""
    kw_bytes = _utf8_len(kw_line)
    if kw and kw_bytes >= limit:
        raise ValueError(f"关键词过长，超过单段字节上限: {limit}")
    if not text:
        return [kw] if kw else [""]
    if not kw and _utf8_len(text) <= limit:
        return [text]
    if kw:
        ensured = _ensure_keyword(text, kw)
        if _utf8_len(ensured) <= limit:
            return [ensured]
    reserve = 0
    for _ in range(6):
        budget = limit - kw_bytes - reserve
        if budget <= 0:
            raise ValueError(f"单段字节上限过小，无法容纳关键词/分段前缀: {limit}")
        chunks = _split_by_bytes(text, budget)
        if len(chunks) <= 1:
            return [_ensure_keyword(chunks[0], kw) if chunks else (kw or "")]
        prefixes = [f"[{i}/{len(chunks)}]\n" for i in range(1, len(chunks) + 1)]
        needed = max(_utf8_len(p) for p in prefixes)
        if needed >= limit - kw_bytes:
            raise ValueError(f"单段字节上限过小，无法容纳分段前缀: {limit}")
        if needed <= reserve:
            parts: list[str] = []
            for prefix, chunk in zip(prefixes, chunks):
                add_kw = f"{kw}\n" if kw and kw not in chunk else ""
                parts.append(prefix + add_kw + chunk)
            if all(_utf8_len(p) <= limit for p in parts):
                return parts
        reserve = max(reserve, needed)
    raise ValueError(f"无法按字节上限切分文本: {limit}")


def build_payloads(
    message: str,
    url: str,
    *,
    keyword: str | None = None,
    max_bytes: int | None = None,
) -> tuple[str, list[dict]]:
    """构造要发送的 text JSON 列表（供发送与 dry-run 复用）。"""
    limit = max_text_bytes(url, max_bytes)
    parts = split_text_parts(message, limit, keyword=keyword)
    payloads = [{"msgtype": "text", "text": {"content": part}} for part in parts]
    return detect_provider(url), payloads


def _response_error(raw: object) -> str:
    """解析企业微信/钉钉 HTTP 200 响应里的 errcode；成功返回空串。"""
    if not raw:
        return ""
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = bytes(raw).decode("utf-8")
        except UnicodeDecodeError:
            return ""
    if not isinstance(raw, str):
        return ""
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return ""
    if not isinstance(data, dict):
        return ""
    if "errcode" in data:
        raw_errcode = data.get("errcode")
        if raw_errcode is None:
            return ""
        try:
            code = int(raw_errcode)
        except (TypeError, ValueError):
            return ""
        if code != 0:
            errmsg = str(data.get("errmsg", "")).strip()
            return f"errcode={code}" + (f" {errmsg}" if errmsg else "")
    return ""


def _post_text(payload: dict, url: str, timeout: float) -> bool:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            reader = getattr(resp, "read", None)
            raw = reader() if callable(reader) else b""
    except (OSError, ValueError) as exc:
        print(f"WARN webhook 发送失败: {_redact_text(str(exc))}", flush=True)
        return False
    if not 200 <= status < 300:
        print(f"WARN webhook HTTP {status}: {payload['text']['content'][:80]}", flush=True)
        return False
    error = _response_error(raw)
    if error:
        print(f"WARN webhook 返回错误: {error}", flush=True)
        return False
    return True


def send_text_webhook(
    message: str,
    url: str,
    timeout: float = 5.0,
    *,
    keyword: str | None = None,
    max_bytes: int | None = None,
) -> bool:
    """发送企业微信/钉钉兼容的 text webhook；超长自动分段，逐段校验响应。"""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        print("WARN webhook URL 非法（仅支持 http/https）", flush=True)
        return False
    provider, payloads = build_payloads(message, url, keyword=keyword, max_bytes=max_bytes)
    total = len(payloads)
    total_bytes = sum(_utf8_len(p["text"]["content"]) for p in payloads)
    for idx, payload in enumerate(payloads, start=1):
        if not _post_text(payload, url, timeout):
            if total > 1:
                print(f"WARN webhook 第 {idx}/{total} 段发送失败", flush=True)
            return False
    print(
        f"(webhook 已发送 provider={provider} bytes={total_bytes} parts={total})",
        flush=True,
    )
    return True


def push_content(message: str, url: str | None = None, timeout: float = 5.0) -> bool:
    """推送内容正文；未配置 CONTENT webhook 时只跳过（打印提示）。"""
    target = (url or os.environ.get(CONTENT_WEBHOOK_ENV, "")).strip()
    if not target:
        print(f"(content push 未配置 {CONTENT_WEBHOOK_ENV}，已跳过)", flush=True)
        return False
    keyword = keyword_for_channel(CONTENT_WEBHOOK_ENV)
    ok = (
        send_text_webhook(message, target, timeout=timeout, keyword=keyword)
        if keyword
        else send_text_webhook(message, target, timeout=timeout)
    )
    print(f"(content push {'已发送' if ok else '发送失败'})", flush=True)
    return ok


def _default_test_message(channel: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    if channel == "alert":
        return "stock-analyzer 告警通道测试消息"
    return "stock-analyzer 内容通道测试消息"


def _channel_spec(channel: str) -> tuple[str, str]:
    if channel == "alert":
        return ALERT_WEBHOOK_ENV, ALERT_KEYWORD_ENV
    return CONTENT_WEBHOOK_ENV, CONTENT_KEYWORD_ENV


def _cmd_check() -> int:
    configured = 0
    for channel in ("alert", "content"):
        url_env, kw_env = _channel_spec(channel)
        url = os.environ.get(url_env, "").strip()
        keyword = os.environ.get(kw_env, "").strip()
        if url:
            configured += 1
            print(f"{channel}: 已配置 {mask_url(url)}（关键词: {'已设置' if keyword else '未设置'}）")
        else:
            print(f"{channel}: 未配置 {url_env}")
    return 0 if configured else 1


def _cmd_test(channel: str, message: str | None, dry_run: bool) -> int:
    url_env, kw_env = _channel_spec(channel)
    url = os.environ.get(url_env, "").strip()
    keyword = os.environ.get(kw_env, "").strip()
    text = _default_test_message(channel, message)
    if dry_run:
        if not url:
            print(
                f"{channel}: 未配置 {url_env}；dry-run 仅按 generic {DEFAULT_MAX_BYTES} 字节预览，无法识别渠道上限",
                flush=True,
            )
            provider, payloads = build_payloads(text, f"https://example.invalid/{channel}", keyword=keyword or None)
        else:
            provider, payloads = build_payloads(text, url, keyword=keyword or None)
        print(
            f"DRY-RUN channel={channel} provider={provider} parts={len(payloads)} url={mask_url(url) if url else '<未配置>'}"
        )
        for payload in payloads:
            print(json.dumps(payload, ensure_ascii=False))
        return 0 if url else 2
    if not url:
        print(f"{channel}: 未配置 {url_env}，无法发送测试消息", flush=True)
        return 2
    ok = send_text_webhook(text, url, keyword=keyword or None)
    print(f"({channel} test {'已发送' if ok else '发送失败'})", flush=True)
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="定时任务 webhook 检查与通道测试（企业微信/钉钉兼容 text JSON）")
    parser.add_argument("--check", action="store_true", help="检查告警/内容通道配置（不发送，脱敏 URL）")
    parser.add_argument("--test", choices=("alert", "content"), help="向指定通道发送一条测试消息")
    parser.add_argument("--message", default=None, help="测试消息正文（默认使用内置测试文案）")
    parser.add_argument("--dry-run", action="store_true", help="配合 --test：只打印将发送的 JSON，不外发")
    args = parser.parse_args(argv)
    if args.check:
        return _cmd_check()
    if args.test:
        return _cmd_test(args.test, args.message, args.dry_run)
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
