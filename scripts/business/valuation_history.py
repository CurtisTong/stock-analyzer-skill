"""历史日估值的同日对齐与经验分位。只使用截至日及以前的同口径观测。"""

import math
import re
from datetime import date, timedelta
from pathlib import Path

from common import data_quality as dq
from common.validators import normalize_code
from data.config import is_trading_day
from dev.clock import market_now
from fetchers.valuation_history import load_history

WINDOWS = (3, 5, 10)
MIN_PER_YEAR = 120
MAX_START_DELAY = 31
MAX_SAMPLE_GAP = 93
MAX_AGE = 7
METRICS = {
    "pe_ttm": ("PE-TTM", "倍", "滚动12个月市盈率，仅正值"),
    "pb": ("PB", "倍", "市净率，仅正值"),
    "dividend_yield": ("股息率", "%", "滚动12个月股息率，2.5 表示 2.5%，真实零值有效"),
}


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 闰日回溯到非闰年
        return day.replace(year=day.year - years, day=28)


def _date(raw: object) -> date | None:
    if isinstance(raw, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _code(raw: object) -> str:
    text = str(raw).strip().lower()
    if re.fullmatch(r"[0-9]{6}\.(sh|sz|bj)", text):
        text = text[-2:] + text[:6]
    if not re.fullmatch(r"(?:sh|sz|bj)?[0-9]{6}", text):
        raise ValueError("请提供 A 股证券代码，如 sh600519")
    normalized = normalize_code(text)
    if len(text) == 8 and text != normalized:
        raise ValueError("证券代码与交易所前缀不匹配")
    return normalized


def _number(raw: object) -> float | None:
    if isinstance(raw, bool) or not isinstance(raw, (float, int, str)):
        return None
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _align(rows: list[dict], code: str, start: date, end: date) -> tuple[dict[date, dict[str, set[float]]], dict]:
    days: dict[date, dict[str, set[float]]] = {}
    counts = dict(input_rows=len(rows), invalid_dates=0, after_as_of=0, before_window=0, non_trading=0, duplicates=0)
    for row in rows:
        day = _date(row.get("date"))
        if day is None:
            counts["invalid_dates"] += 1
        elif day > end:
            counts["after_as_of"] += 1
        elif day <= start:
            counts["before_window"] += 1
        elif not is_trading_day(day):
            counts["non_trading"] += 1
        else:
            if "code" in row and _code(row["code"]) != code:
                raise ValueError("历史文件包含其他证券，请先按 code 筛选")
            if day in days:
                counts["duplicates"] += 1
            else:
                days[day] = {key: set() for key in METRICS}
            for key in METRICS:
                value = _number(row.get(key))
                if value is not None:
                    days[day][key].add(value)
    counts["unique_dates"] = len(days)
    return dict(sorted(days.items())), counts


def _window(samples: dict[date, float], current: float | None, end: date, years: int, blocked: str | None) -> dict:
    start = _years_before(end, years)
    dates = [day for day in samples if day > start]
    count = len(dates)
    gap = max(((b - a).days for a, b in zip(dates, dates[1:])), default=0)
    out: dict = {
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "first_date": dates[0].isoformat() if dates else None,
        "last_date": dates[-1].isoformat() if dates else None,
        "sample_count": count,
        "min_samples": MIN_PER_YEAR * years,
        "max_gap_days": gap if count > 1 else None,
        "percentile": None,
        "status": "unavailable",
        "reason": blocked,
    }
    if blocked or current is None:
        return out
    if count < MIN_PER_YEAR * years:
        out.update(status="insufficient", reason=f"有效日样本不足 {MIN_PER_YEAR * years} 条")
    elif (dates[0] - start).days > MAX_START_DELAY:
        out.update(status="insufficient", reason="历史未覆盖窗口起点")
    elif gap > MAX_SAMPLE_GAP:
        out.update(status="insufficient", reason=f"连续有效样本相隔 {gap} 天，历史中断")
    else:
        below = sum(samples[d] < current for d in dates)
        equal = sum(samples[d] == current for d in dates)
        percentile = round(100 * (below + equal / 2) / count, 2)
        out.update(status="ok", below_count=below, equal_count=equal, percentile=percentile)
    return out


def _metric(key: str, days: dict[date, dict[str, set[float]]], end: date, stale: bool) -> dict:
    label, unit, basis = METRICS[key]
    samples = {}
    conflicts = invalid = missing = 0
    current = None
    blocked = "窗口内没有日估值"
    # 按日升序，末行决定三个指标的共同观察日；缺值或冲突时不回看前一日。
    for day, row in days.items():
        values = row[key]
        current = None
        if not values:
            missing += 1
            blocked = "观察日缺少有效值"
        elif len(values) > 1:
            conflicts += 1
            blocked = "观察日同一指标存在冲突值"
        else:
            current = next(iter(values))
            if current < 0 or (key != "dividend_yield" and current == 0):
                invalid += 1
                blocked = "负股息率无效" if key == "dividend_yield" else f"{label} 非正，不参与分位"
            else:
                samples[day] = current
                blocked = ""
    if stale:
        blocked = f"观察日距截止日超过 {MAX_AGE} 天，数据过期"
    windows = {f"{n}y": _window(samples, current, end, n, blocked or None) for n in WINDOWS}
    valid = sum(w["status"] == "ok" for w in windows.values())
    status = "ok" if valid == len(WINDOWS) else "partial" if valid else "unavailable"
    return {
        "label": label,
        "unit": unit,
        "basis": basis,
        "value": current,
        "status": status,
        "excluded": {"missing_or_invalid": missing, "conflicting": conflicts, "out_of_range": invalid},
        "windows": windows,
    }


def analyze_valuation_history(code: str, as_of: str, history_file: Path | None = None) -> dict:
    code = _code(code)
    end = _date(as_of)
    if end is None or end.year <= max(WINDOWS) or end > market_now().date():
        raise ValueError("--as-of 必须为有效的 YYYY-MM-DD，且不晚于北京时间今天")
    start = _years_before(end, max(WINDOWS))
    rows, source, error = load_history(code, start + timedelta(days=1), end, history_file)
    days, diagnostics = _align(rows, code, start, end)
    latest = max(days, default=None)
    age = (end - latest).days if latest else None
    stale = age is not None and age > MAX_AGE
    diagnostics.update(age_days=age, stale=stale)
    metrics = {key: _metric(key, days, end, stale) for key in METRICS}
    result: dict = {
        "code": code,
        "as_of": end.isoformat(),
        "observation_date": latest.isoformat() if latest else None,
        "source": source,
        "diagnostics": diagnostics,
        "methodology": {
            "sample": "(截止日减 N 年, 截止日] 的有效日值等权，含观察日，排除周末和已知休市日",
            "alignment": "三项取同一最近观测日，不跨日补值。同日同值合并，非空数值冲突仅剔除该日该指标",
            "percentile": "100 × (小于观察值的样本数 + 同值样本数 / 2) / 有效样本数，按数值升序",
            "coverage": f"至少 {MIN_PER_YEAR} × N 条，首样本距左界 ≤{MAX_START_DELAY} 天，相邻间隔 ≤{MAX_SAMPLE_GAP} 天，观察日距截止日 ≤{MAX_AGE} 天",
            "scope": "按交易日期截断，无法排除上游事后修订。仅描述历史位置，不代表投资回报。",
        },
        "metrics": metrics,
    }
    missing = [
        k for k, m in metrics.items() if m["excluded"]["missing_or_invalid"] + m["excluded"]["conflicting"] == len(days)
    ]
    degraded = [
        k
        for k, m in metrics.items()
        if m["status"] != "ok" or m["excluded"]["conflicting"] or diagnostics["invalid_dates"]
    ]
    if len(missing) == len(metrics):
        result.update(error=error or "截至指定日期没有可核验的日估值，请检查历史文件和日期", error_code="no_data")
    enriched = dq.envelope(
        result,
        required=tuple(METRICS),
        failed=missing,
        degraded=degraded,
        events={key: [] for key in METRICS},
        reported_sources={key: source for key in METRICS},
        data_time=result["observation_date"],
    )
    # 历史查询的陈旧度相对用户指定的截止日，checked_at 仍为实际检查时间。
    enriched["data_quality"].update(stale=stale, staleness_seconds=age * 86400 if age is not None else None)
    return enriched
