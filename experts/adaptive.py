"""只读回放专家逐窗口结算，不消费累计胜率或当前行情。"""

from collections import Counter
from datetime import date
from typing import NamedTuple

from experts import calibration as cal

PRIOR_SAMPLES = 20
WEIGHT_BOUNDS = (0.75, 1.25)


class _Bucket(NamedTuple):
    expert: str
    market_state: str | None
    horizon: str | None
    window_days: int


def _day(value: object) -> date:
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError("日期应为 YYYY-MM-DD")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("日期应为 YYYY-MM-DD")
    return parsed


def _synthetic(row: dict) -> bool:
    meta = row.get("_meta") or {}
    return (
        not isinstance(meta, dict)
        or bool(row.get("synthetic") or row.get("is_synthetic") or meta.get("synthetic"))
        or cal.is_synthetic_calibration(row)
        or cal.is_synthetic_calibration({"_meta": {"source": row.get("source")}})
    )


def _valid_windows(pred: dict, start: date, cutoff: date, require_dated: bool, excluded: Counter[str]):
    windows = pred.get("window_results")
    if not windows:
        excluded["no_results"] += 1
        return
    dates = pred.get("window_settled_on", {})
    if not isinstance(windows, dict) or not isinstance(dates, dict):
        excluded["invalid"] += 1
        return
    for end, window in windows.items():
        if not isinstance(window, dict) or not isinstance(window.get("experts"), dict):
            excluded["invalid"] += 1
            continue
        if _synthetic(window):
            excluded["synthetic"] += 1
            continue
        try:
            due = _day(end)
            actual = _day(dates[end]) if end in dates else None
            if due <= start or (actual and actual < due):
                raise ValueError
        except ValueError:
            excluded["invalid"] += 1
            continue
        if due > cutoff or (actual and actual > cutoff):
            excluded["future"] += 1
            continue
        if actual is None and require_dated:
            excluded["unknown_settlement_date"] += 1
            continue
        yield due, actual, window["experts"]


def _settlements(data: dict, cutoff: date, require_dated: bool, excluded: Counter[str]):
    # 回测初始化的库仍可能追加正式圆桌。只有明确标记的真实预测可跨过库级来源检查。
    seeded = _synthetic(data)
    seen_ids: set[tuple[str, str]] = set()
    seen_votes: set[tuple[str, date, str]] = set()
    for pred in data["predictions"]:
        if _synthetic(pred) or (seeded and pred.get("source") != "debate"):
            excluded["synthetic"] += 1
            continue
        try:
            start = _day(pred.get("date"))
            stock = cal.normalize_history_stock(pred.get("stock", ""))
        except ValueError:
            excluded["invalid"] += 1
            continue
        if start > cutoff:
            excluded["future"] += 1
            continue
        horizons = pred.get("expert_horizons", {})
        settled = pred.get("settled_experts")
        marked = pred.get("marked_experts", [])
        if (
            not isinstance(horizons, dict)
            or not isinstance(marked, list)
            or (settled is not None and not isinstance(settled, list))
        ):
            excluded["invalid"] += 1
            continue
        market = cal.market_label(pred.get("market_state"))
        horizon = pred.get("horizon")
        if horizon not in cal.INVESTMENT_HORIZONS:
            horizon = None
        for due, actual, votes in _valid_windows(pred, start, cutoff, require_dated, excluded):
            for name, vote in votes.items():
                if name not in cal.EXPERT_HORIZON_DAYS or not isinstance(vote, dict):
                    excluded["invalid"] += 1
                    continue
                if _synthetic(vote):
                    excluded["synthetic"] += 1
                    continue
                if (
                    not isinstance(vote.get("correct"), bool)
                    or name in marked
                    or (settled is not None and name not in settled)
                ):
                    excluded["unsettled"] += 1
                    continue
                expected = horizons.get(name) if horizons else pred.get("verify_after", due.isoformat())
                if expected != due.isoformat():
                    excluded["wrong_window"] += 1
                    continue
                # 在筛选环境前去重，别名股票、不同 ID 和重放到其他窗口均不能重复入账。
                identity = (stock, start, name)
                pred_id = pred.get("id")
                id_key = (str(pred_id), name)
                if identity in seen_votes or (pred_id and id_key in seen_ids):
                    excluded["duplicate"] += 1
                    continue
                seen_votes.add(identity)
                if pred_id:
                    seen_ids.add(id_key)
                cluster = str(pred_id) if pred_id else f"{stock}:{start.isoformat()}"
                yield _Bucket(name, market, horizon, (due - start).days), vote["correct"], actual, cluster, start


def _summarize(key: _Bucket, votes: list[tuple[bool, date | None, str, date]]) -> dict:
    n = len(votes)
    hits = sum(vote[0] for vote in votes)
    enough = n >= cal.MIN_CALIBRATION_SAMPLES
    low, high = WEIGHT_BOUNDS
    weight = max(low, min(high, 1 + (2 * hits - n) / (n + PRIOR_SAMPLES))) if enough else 1.0
    known_dates = [vote[1] for vote in votes if vote[1]]
    clusters = {vote[2] for vote in votes}
    prediction_days = {vote[3] for vote in votes if isinstance(vote[3], date)}
    ci = cal.wilson_interval(hits, n) if enough else None
    return {
        **key._asdict(),
        "events": n,
        "correct": hits,
        "hit_rate_pct": round(100 * hits / n, 1) if enough else None,
        "hit_rate_ci_low_pct": round(ci[0] * 100, 1) if ci else None,
        "hit_rate_ci_high_pct": round(ci[1] * 100, 1) if ci else None,
        "independent_predictions": len(clusters),
        "prediction_days": len(prediction_days),
        "weight": round(weight, 4),
        "status": "ok" if enough else "insufficient",
        "last_settled_on": max(known_dates).isoformat() if known_dates else None,
        "unknown_settlement_dates": n - len(known_dates),
    }


def adaptive_calibration(
    *,
    as_of: str | None = None,
    market_state: str | None = None,
    horizon: str | None = None,
    window_days: int | None = None,
    require_dated: bool = False,
) -> dict:
    """按预测时的环境、投资期限和实际验证天数分别计算，不跨桶借用样本。"""
    today = date.today()
    try:
        cutoff = today if as_of is None else _day(as_of)
    except ValueError as exc:
        raise ValueError("--as-of 应为有效日期 YYYY-MM-DD") from exc
    if cutoff > today:
        raise ValueError("--as-of 不能晚于今天")
    market = cal.market_label(market_state)
    if market_state is not None and not market:
        raise ValueError("--market-state 应为牛市、熊市、震荡、冰点、亢奋或防御型")
    if horizon is not None and horizon not in cal.INVESTMENT_HORIZONS:
        raise ValueError("--horizon 应为 short、medium 或 long")
    if window_days is not None and (type(window_days) is not int or window_days <= 0):
        raise ValueError("--window-days 必须为正整数")

    excluded: Counter[str] = Counter()
    buckets: dict[_Bucket, list[tuple[bool, date | None, str, date]]] = {}
    snapshot = cal.read_calibration_snapshot()
    for key, hit, day, cluster, start_day in _settlements(snapshot, cutoff, require_dated or cutoff < today, excluded):
        if (market and market != key.market_state) or (horizon and horizon != key.horizon):
            excluded["other_context"] += 1
            continue
        if window_days and window_days != key.window_days:
            excluded["other_window"] += 1
            continue
        buckets.setdefault(key, []).append((hit, day, cluster, start_day))

    # 明确查询的组合即使从未出现也要显示中性值，避免拿其他窗口的权重顶替。
    present = {key.expert for key in buckets}
    for name, days in cal.EXPERT_HORIZON_DAYS.items():
        if name not in present or (market and horizon):
            buckets.setdefault(_Bucket(name, market, horizon, window_days or days), [])
    items = [
        _summarize(key, buckets[key])
        for key in sorted(buckets, key=lambda k: (k.expert, k.market_state or "", k.horizon or "", k.window_days))
    ]
    return {
        "as_of": cutoff.isoformat(),
        "filters": {"market_state": market, "horizon": horizon, "window_days": window_days},
        "min_samples": cal.MIN_CALIBRATION_SAMPLES,
        "prior_samples": PRIOR_SAMPLES,
        "weight_bounds": list(WEIGHT_BOUNDS),
        "items": items,
        "excluded": dict(excluded),
        "scorecard": cal.compute_system_scorecard(),
        "note": (
            "仅统计正式预测的专家窗口结算。旧记录缺实际结算日仅供今日查看，缺环境或期限单列，不用于圆桌加权。"
            "命中率附 Wilson 95% 区间与独立预测/交易日数；样本不足时权重为 1，命中率不展示。"
            "基准对照见 scorecard。仅供复盘，历史表现不构成投资建议。"
        ),
    }
