"""财报质量判断。个股研究、财务批量查询和探活共享同一套披露期规则。"""

from datetime import date

from common import data_quality as dq
from common.exceptions.silent_fallback import log_silent_fallback
from dev import clock

FINANCE_METRICS = ("eps", "roe", "net_profit_yoy", "revenue_yoy", "gross_margin", "debt_ratio")


def finance_meta_summary(meta, summary: dict, code: str, *, today: date | None = None) -> dict:
    """保留数据源声明的降级，叠加板块披露截止日检查。"""
    from business.finance_freshness import check_finance_freshness

    info = {
        "source": str(getattr(meta, "source", "") or summary.get("source") or ""),
        "fallback_source": str(getattr(meta, "fallback_source", "") or ""),
        "requested_periods": getattr(meta, "requested_periods", 0) or 0,
        "actual_periods": getattr(meta, "actual_periods", 0) or 0,
        "is_periods_truncated": bool(getattr(meta, "is_periods_truncated", False)),
        "is_degraded": bool(getattr(meta, "is_degraded", False)),
        "degraded_fields": list(getattr(meta, "degraded_fields", []) or []),
        "cache_hit": bool(getattr(meta, "cache_hit", False)),
        "fetch_time": summary.get("fetch_time") or getattr(meta, "fetch_time", ""),
        "is_stale": bool(getattr(meta, "is_stale", False)),
        "stale_reason": str(getattr(meta, "stale_reason", "") or ""),
    }
    try:
        if today is None:
            stale, reason = check_finance_freshness(summary, code=code)
        else:
            stale, reason = check_finance_freshness(summary, code=code, today=today)
        if stale:
            info.update(is_stale=True, stale_reason=reason)
    except Exception as exc:
        log_silent_fallback("finance_quality.check_freshness", exc)
        info.update(is_degraded=True, stale_reason="披露时效无法核实")
    return info


def assess_finance(
    rows: list[dict],
    meta,
    code: str,
    requested: int,
    *,
    today: date | None = None,
    latest: dict | None = None,
    metrics: tuple[str, ...] = FINANCE_METRICS,
) -> dict:
    """保留原始行序核对重复和乱序，可指定用于披露时效检查的最新报告。"""
    today = today or clock.market_now().date()
    if latest is None:
        latest = rows[0] if rows else {}
    info = finance_meta_summary(meta, latest, code, today=today)
    reasons = []
    dates: list[date] = []
    usable = 0
    for row in rows:
        try:
            period = date.fromisoformat(str(row.get("report_date") or "")[:10])
        except ValueError:
            reasons.append("报告日期缺失或无效")
            continue
        if period > today:
            reasons.append("报告日期晚于检查日")
            continue
        if announced := row.get("disclosure_date"):
            try:
                disclosure = date.fromisoformat(str(announced))
            except ValueError:
                reasons.append("披露日期无效")
            else:
                if not period <= disclosure <= today:
                    reasons.append("披露日期早于报告期或晚于检查日")
        if dates and period >= dates[-1]:
            reasons.append("报告期重复或未按时间倒序排列")
        dates.append(period)
        if any(dq.finite_number(row.get(key)) is not None for key in metrics):
            usable += 1
        else:
            reasons.append("报告期缺少可核验的核心指标")
    count = len(set(dates))
    truncated = info["is_periods_truncated"] or count < requested
    if not rows:
        reasons.append("未取得财报")
    elif truncated:
        reasons.append(f"独立报告期不足（{count}/{requested}）")
    if info["is_stale"] or info["stale_reason"]:
        reasons.append(info["stale_reason"] or "财报过期")
    if info["is_degraded"] or info["fallback_source"] or info["degraded_fields"]:
        reasons.append("数据源或字段降级")
    status = "failed" if not rows else "degraded" if reasons else "ok"
    return {
        **info,
        "status": status,
        "requested_periods": requested,
        "actual_periods": len(rows),
        "distinct_periods": count,
        "usable_periods": usable,
        "is_periods_truncated": truncated,
        "is_degraded": status != "ok",
        "report_date": latest.get("report_date"),
        "reasons": list(dict.fromkeys(reasons)),
    }


def finance_report(codes: list[str], results: dict, requested: int) -> dict:
    """返回所有请求代码的质量信息，只将确实取得的财报放入 records。"""
    records = {}
    metadata = {}
    today = clock.market_now().date()
    for code in codes:
        rows, meta = results.get(code) or ([], None)
        if rows:
            records[code] = rows
        metadata[code] = assess_finance(rows, meta, code, requested, today=today)
    return finance_envelope(records, metadata)


def finance_envelope(records: dict, metadata: dict) -> dict:
    """以逐股最终质量汇总整批结论许可。"""
    codes = list(metadata)
    missing = [c for c in codes if metadata[c]["status"] == "failed"]
    degraded = [c for c in codes if metadata[c]["status"] == "degraded"]
    sources = [metadata[c]["source"] for c in records if metadata[c]["source"]]
    payload = dq.envelope(
        {"records": records, "finance_meta": metadata},
        required=("finance",),
        failed=("finance",) if not records else (),
        degraded=("finance",) if missing or degraded else (),
        events={"finance": ()},
        reported_sources={"finance": " / ".join(dict.fromkeys(sources))},
        row_stats={"finance": (len(missing), len(codes))},
    )
    payload["data_quality"].update(missing_codes=missing, degraded_codes=degraded)
    return payload
