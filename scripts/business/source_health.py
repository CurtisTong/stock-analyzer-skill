"""按指定证券验证数据源的实际返回内容，不使用本地行情缓存。"""

import re
from time import perf_counter

import data
from business.finance_quality import assess_finance
from common import data_quality as dq
from common.exceptions.silent_fallback import log_silent_fallback
from common.kline_quality import check_daily_kline
from common.utils import normalize_finance_code, normalize_quote_code
from data.config import get_quote_cache_ttl
from dev import clock


def _result(rows: list, reasons: list[str], *, failed: bool = False, **details) -> dict:
    sources = dict.fromkeys(row["source"] for row in rows if row.get("source"))
    if not rows:
        reasons = ["empty（无数据）"]
    status = "failed" if failed or not rows else "degraded" if reasons else "ok"
    return {
        "ok": status == "ok",
        "status": status,
        "rows": len(rows),
        "source": " / ".join(sources),
        "error": "，".join(reasons),
        **details,
    }


def _quote(code: str) -> dict:
    quote = data.get_quote(code, use_cache=False)
    rows = [quote.to_dict()] if quote else []
    payload = dq.envelope_rows(rows, expected_codes=[code], staleness_ttl=get_quote_cache_ttl())
    quality = payload["data_quality"]
    reasons = []
    if quality["missing_codes"]:
        reasons.append("标的不匹配或无有效价格")
    elif quality["stale"]:
        reasons.append("报价过期或收盘后仍为盘中价")
    elif not quality["conclusions_allowed"]:
        reasons.append("报价字段异常或来源降级")
    if not quality.get("data_time"):
        reasons.append("未记录报价时间")
    return _result(rows, reasons, failed=bool(quality["missing_codes"]), data_time=quality.get("data_time"))


def _kline(code: str) -> dict:
    count = 5
    bars = data.get_kline(code, scale=240, datalen=count, use_cache=False, adjust="qfq")
    rows = [bar.to_dict() for bar in bars or []]
    check = check_daily_kline(rows, today=clock.market_now().date())
    reasons = [check["reason"]] if check["reason"] else []
    if len(rows) < count:
        reasons.append(f"日线不足 {count} 根")
    valid = sum(
        all(dq.usable_price(row.get(key)) for key in ("open", "high", "low", "close", "volume")) for row in rows
    )
    if valid < len(rows):
        reasons.append(f"有效量价仅 {valid}/{len(rows)} 根")
    return _result(rows, reasons, failed=not valid, last_day=check["last_day"], adjust=check["adjust"])


def _finance(code: str) -> dict:
    records, meta = data.get_finance(normalize_finance_code(code), use_cache=False, periods=4)
    rows = [record.to_dict() for record in records]
    info = assess_finance(rows, meta, code, 4)
    return _result(rows, info["reasons"], failed=not info["usable_periods"], report_date=info["report_date"])


PROBES = {"quote": _quote, "kline": _kline, "finance": _finance}


def probe_sources(code: str = "sh600519", domain: str | None = None) -> dict:
    """单域失败不影响其他域。计时使用单调时钟，异常中可能包含请求 URL，不原样输出。"""
    code = normalize_quote_code(code)
    domains = {}
    for name in ([domain] if domain else list(PROBES)):
        started = perf_counter()
        try:
            result = PROBES[name](code)
        except Exception as exc:
            http_status = re.search(r"\bHTTP [1-5]\d\d\b", str(exc))
            reason = http_status.group() if http_status else type(exc).__name__
            log_silent_fallback(f"source_health.{name}", RuntimeError(reason))
            result = _result([], [])
            result["error"] = f"请求失败（{reason}）"
        result["elapsed_s"] = round(perf_counter() - started, 2)
        domains[name] = result
    ok = sum(item["ok"] for item in domains.values())
    return {
        "code": code,
        "probed_at": clock.market_now().isoformat(timespec="seconds"),
        "domains": domains,
        "summary": {"total": len(domains), "ok": ok, "failed": len(domains) - ok},
        "unavailable_domains": [name for name, item in domains.items() if item["status"] == "failed"],
        "degraded_domains": [name for name, item in domains.items() if item["status"] == "degraded"],
    }
