"""按自然季度对齐财报，保留推算依据和不可比原因。"""

from datetime import date, timedelta
from math import isfinite

from business.finance_quality import FINANCE_METRICS, assess_finance, finance_envelope
from common.data_quality import finite_number
from dev import clock

FLOWS = ("total_revenue", "parent_net_profit", "deducted_net_profit")
RATES = ("gross_margin", "net_margin", "roe", "debt_ratio")
LABELS = {
    "total_revenue": "营收",
    "parent_net_profit": "归母净利",
    "deducted_net_profit": "扣非净利",
    "gross_margin": "毛利率",
    "net_margin": "净利率",
    "roe": "ROE",
    "debt_ratio": "期末资产负债率",
    "ocf_per_share": "每股经营现金流",
}
BASES = {
    "qoq": ("单季环比", "latest", "previous"),
    "yoy": ("单季同比", "latest", "year_ago"),
    "previous_yoy": ("上季单季同比", "previous", "previous_year_ago"),
    "cumulative_yoy": ("累计同比", "latest", "year_ago"),
}
QUARTER_ENDS = ("03-31", "06-30", "09-30", "12-31")


def _previous(end: str) -> str:
    day = date.fromisoformat(end)
    return (day.replace(month=day.month - 2, day=1) - timedelta(days=1)).isoformat()


def _index(rows, today, reasons):
    reports = {}
    for row in rows:
        end = str(row.get("report_date") or "")[:10]
        try:
            day = date.fromisoformat(end)
        except ValueError:
            continue  # 无效日期和未来日期由 assess_finance 统一告警
        if day > today:
            continue
        if end != day.isoformat() or end[5:] not in QUARTER_ENDS or day.year < 3:
            reasons.append(f"{end} 不是可用的自然季末")
            continue
        if end in reports:
            reasons.append(f"{end} 重复，未选用任一版本")
            reports[end] = {}
        else:
            reports[end] = row
    return reports


def _cumulative(row):
    """Q1 单季等于年初累计。其余季末不能只凭日期认定累计。"""
    kind = row.get("period_type")
    end = row.get("report_date", "")[:10]
    return (
        kind == "cumulative"
        or (kind == "annual" and end.endswith("12-31"))
        or (kind == "quarterly" and end.endswith("03-31"))
    )


def _difference(current, base):
    if current is None or base is None:
        return None
    return finite_number(round(current - base, 8))


def _quarter(end, reports, reasons):
    row = reports.get(end) or {}
    prior = None
    values = dict.fromkeys(FLOWS)
    if not row:
        method = "报告缺失或重复"
    elif row.get("period_type") == "quarterly" or (_cumulative(row) and end.endswith("03-31")):
        method = "单季直取"
        values = {key: finite_number(row.get(key)) for key in FLOWS}
    elif _cumulative(row):
        prior = _previous(end)
        base = reports.get(prior, {})
        if _cumulative(base):
            method = "同年累计相减推算"
            values = {key: _difference(finite_number(row.get(key)), finite_number(base.get(key))) for key in FLOWS}
        else:
            method = "缺少相邻同年累计基数"
    else:
        method = "报告口径不明或与日期冲突"
    missing = [LABELS[key] for key, value in values.items() if value is None]
    if missing:
        basis = f"（基数 {prior}）" if prior else ""
        reasons.append(f"{end} {method}{basis}，缺少{'、'.join(missing)}")
    # 资产负债率是期末时点值，不随年内累计拆分。
    return {
        "report_date": end,
        "method": method,
        "subtract_date": prior,
        "debt_ratio": finite_number(row.get("debt_ratio")),
        **values,
    }


def _compare(key, current, base):
    current, base = finite_number(current), finite_number(base)
    rate = key in RATES
    unit = "%" if rate else "元/股" if key == "ocf_per_share" else "亿元"
    diff = _difference(current, base)
    result = dict(
        current=current, base=base, unit=unit, delta=None, change_pct=None, change_pp=None, transition=None, reason=None
    )
    if diff is None:
        result["reason"] = "本期或基期缺数、口径不可比或差额无效"
    elif rate:
        result["change_pp"] = diff
    else:
        result["delta"] = diff
        if key != "total_revenue" and current * base < 0:
            result["transition"] = (
                ("亏转盈" if current > 0 else "盈转亏") if key in FLOWS else ("负转正" if current > 0 else "正转负")
            )
            result["reason"] = "跨零，仅列差额"
        elif base <= 0:
            result["reason"] = "基数非正，仅列差额"
        else:
            result["change_pct"] = finite_number(round(diff / base * 100, 4))
            if result["change_pct"] is None:
                result["reason"] = "变动率超出有效范围"
    return result


def _comparisons(quarters, reports, reasons):
    def cumulative(name):
        end = quarters[name]["report_date"]
        row = reports.get(end, {})
        if _cumulative(row):
            return row
        reasons.append(f"{end} 无法核实年初累计口径")
        return {}

    result = {}
    keys: tuple[str, ...]
    for basis, (_, current, base) in BASES.items():
        if basis == "cumulative_yoy":
            a, b = cumulative(current), cumulative(base)
            keys = (*FLOWS, "gross_margin", "net_margin", "roe", "ocf_per_share")
        else:
            a, b = quarters[current], quarters[base]
            keys = (*FLOWS, "debt_ratio")
        result[basis] = {key: _compare(key, a.get(key), b.get(key)) for key in keys}
    return result


def _flags(comparisons):
    """只识别已发生的符号变化，不将单次环比改善等同于持续反转。"""
    flags = []
    for key in FLOWS:
        for basis in ("qoq", "yoy"):
            change = comparisons[basis][key]
            if change["transition"]:
                flags.append(
                    dict(
                        metric=key,
                        basis=basis,
                        signal=change["transition"],
                        current=change["current"],
                        base=change["base"],
                        unit="亿元",
                    )
                )
        current = comparisons["yoy"][key]["delta"]
        previous = comparisons["previous_yoy"][key]["delta"]
        if current is not None and previous is not None and current * previous < 0:
            signal = "单季同比差额由负转正" if current > 0 else "单季同比差额由正转负"
            flags.append(
                dict(metric=key, basis="yoy_delta", signal=signal, current=current, base=previous, unit="亿元")
            )
    return flags


def _caveats(comparisons):
    notes = ["金额以亿元计，累计差分受原始金额四舍五入影响。单季环比受季节性影响，一次变化不能确认持续拐点。"]
    yoy = comparisons["yoy"]
    profit = yoy["parent_net_profit"]["delta"]
    deducted = yoy["deducted_net_profit"]["delta"]
    if profit is not None and profit > 0 and deducted is not None and deducted <= 0:
        notes.append("单季归母同比增加但扣非未增加，需核对非经常性损益。")
    cumulative = comparisons["cumulative_yoy"]
    cash = cumulative["ocf_per_share"]
    profit_delta = cumulative["parent_net_profit"]["delta"]
    if cash["delta"] is None:
        notes.append("累计每股经营现金流不可比，无法核对现金流支持。")
    elif profit_delta is not None and profit_delta > 0 and (cash["delta"] < 0 or cash["current"] <= 0):
        notes.append("累计归母同比增加，但每股经营现金流下降或非正，需核对回款及股本变化。")
    return notes


def changes_report(codes, results, requested, *, today=None):
    today = today or clock.market_now().date()
    records, metadata, changes = {}, {}, {}
    for code in codes:
        rows, meta = results.get(code) or ([], None)
        reasons = []
        if rows:
            records[code] = [
                {k: None if isinstance(v, float) and not isfinite(v) else v for k, v in row.items()} for row in rows
            ]
        reports = _index(rows, today, reasons)
        latest = max(reports, default=None)
        info = assess_finance(
            rows,
            meta,
            code,
            requested,
            today=today,
            latest=reports.get(latest) or {"report_date": latest},
            metrics=FINANCE_METRICS + FLOWS,
        )
        metadata[code] = info
        item = dict(periods={}, quarters={}, comparisons={}, flags=[], caveats=[], conclusions_allowed=False)
        changes[code] = item
        if latest:
            year_ago = date.fromisoformat(latest).replace(year=int(latest[:4]) - 1).isoformat()
            periods = dict(
                latest=latest, previous=_previous(latest), year_ago=year_ago, previous_year_ago=_previous(year_ago)
            )
            quarters = {name: _quarter(end, reports, reasons) for name, end in periods.items()}
            comparisons = _comparisons(quarters, reports, reasons)
            item.update(periods=periods, quarters=quarters, comparisons=comparisons, caveats=_caveats(comparisons))
            sources = {row.get("source") for row in rows if row.get("source")}
            if not info["source"] or len(sources | {info["source"]}) > 1:
                reasons.append("财报来源缺失或不一致")
        if reasons:
            info["reasons"].extend(dict.fromkeys(reasons))
            info.update(status="degraded", is_degraded=True)
    report = finance_envelope(records, metadata)
    if report["data_quality"]["conclusions_allowed"]:
        for item in changes.values():
            item.update(conclusions_allowed=True, flags=_flags(item["comparisons"]))
    report["changes"] = changes
    return report
