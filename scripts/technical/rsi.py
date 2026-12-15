"""
RSI 指标（Wilder 平滑方法）。

P0（2026-11-29）：阈值/周期迁入 config/rsi.yaml（config.rsi.get_rsi_config），
默认值与历史硬编码完全一致。计算实现仍是唯一真源（backtest._calc_rsi 为薄封装）。

P1（2026-11-29）：新增 rsi_series / rsi_events（状态→事件）、底/顶背离、
趋势回调（RSI14<40 & MA5>MA20）、多周期上下文、波动分层、复权/涨跌停
quality/distortion 标记；均为附加字段，不改变既有字段语义。
"""

import math
import statistics
from typing import Any

from config.rsi import get_rsi_config


def _rsi_wilder(closes, period):
    """Wilder RSI 单周期计算。

    数据不足 period + 1 根时返回 None。

    口径说明（P0/2026-11-29 更正）：本实现是 **Wilder 平滑**（α=1/N，初始值用前 N 根
    涨跌的简单平均）。它与通达信/同花顺的 SMA(MAX(C-LC,0),N,1) /
    SMA(ABS(C-LC),N,1) 在数学上**恒等**——设 G/L 为平均涨/跌幅，因
    SMA(|Δ|)=SMA(gain)+SMA(loss)=G+L，故 100·G/(G+L) 就是 Wilder RSI。
    真实差异只有两处：初始化/预热（通达信自首根递归，Wilder 用前 N 根 SMA
    作种子）与图表 2 位小数舍入；差异随预热几何衰减（120 根约 0.22% 判定相反，
    ≥250 根约 0）。真正会大幅分叉的是 Cutler(SMA)/EMA(2/(N+1)) 口径
    （约 15%–17% 判定相反，约 1/6）。
    """
    if len(closes) < period + 1:
        return None

    # 计算涨跌序列
    gains, losses = [], []
    for i in range(1, len(closes)):
        chg = closes[i] - closes[i - 1]
        gains.append(max(chg, 0))
        losses.append(max(-chg, 0))

    # Wilder 平滑：初始值用 SMA，后续用指数平滑
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        # 全涨 → RSI 100；完全平坦（avg_gain 也 0）→ 中性 50，非超买
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100 - 100 / (1 + rs)


def rsi_series(closes, period=14):
    """逐日 RSI 序列（Wilder），长度与 closes 一致；前 period 个为 None。

    一次 O(n) 计算，供事件/回测复用，避免逐日重算的 O(n²)。
    """
    n = len(closes)
    series: list = [None] * n
    if n < period + 1:
        return series

    gains = [0.0] * (n - 1)
    losses = [0.0] * (n - 1)
    for i in range(1, n):
        chg = closes[i] - closes[i - 1]
        gains[i - 1] = max(chg, 0.0)
        losses[i - 1] = max(-chg, 0.0)

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    if avg_loss == 0:
        series[period] = 100.0 if avg_gain > 0 else 50.0
    else:
        series[period] = 100 - 100 / (1 + avg_gain / avg_loss)

    for i in range(period + 1, n):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        if avg_loss == 0:
            series[i] = 100.0 if avg_gain > 0 else 50.0
        else:
            series[i] = 100 - 100 / (1 + avg_gain / avg_loss)
    return series


def _get_bar_field(bar, key, default=None):
    if isinstance(bar, dict):
        return bar.get(key, default)
    return getattr(bar, key, default)


def is_st_name(name: str) -> bool:
    """ST / *ST / 退市整理期判定（与 data/pool.py:is_st 同口径的轻量本地版）。"""
    upper = (name or "").upper()
    return "ST" in upper or "退市" in upper or upper.endswith("退")


def _board_limit_ratio(code="", board="", is_st=False):
    """板限判定阈值（涨跌幅百分比，已留 0.2pp 舍入余量）。

    与 ``technical/astock.py`` v1.28.0 的单一阈值口径一致：主板 9.8 / 创业板
    19.8 / 科创板 19.8 / 北交所 29.8 / ST 主板 4.8。**调用方不得再乘 0.95**——
    旧实现用 "9.5*0.95=9.03%"，会把 +9.1% 的非涨停误判为涨停（同类 bug 见
    astock.py 头部注释），进而让失真标记误抑制 RSI 反转信号。
    """
    mapping = {"主板": 9.8, "创业板": 19.8, "科创板": 19.8, "北交所": 29.8}
    c = (code or "").lower()
    if is_st:
        if c.startswith(("sz300", "sz301", "sh688", "sh689")):
            return 19.8
        if c.startswith("bj"):
            return 29.8
        return 4.8
    if board in mapping:
        return mapping[board]
    c = (code or "").lower()
    if c.startswith(("sz300", "sz301", "sh688", "sh689")):
        return 19.8
    if c.startswith("bj") or c.startswith(("sz4", "sz8")) or "920" in c:
        return 29.8
    return 9.8


def _quality(closes, bars, cfg, check_gaps=True):
    """数据质量标记：复权口径/预热/有效根数/停牌缺口。

    gap_days 使用 data/a_share_holidays.json 的交易日历，统计相邻 bar 之间
    缺失的交易日数；suspended=True 表示窗口内存在停牌/数据缺口。
    """
    warmup = int(cfg.get("warmup_warn_bars", 120))
    # mypy：dict 值类型混杂（int/str/list/bool），显式声明为 dict[str, Any]
    quality: dict[str, Any] = {
        "bars": len(closes),
        "adjust": "unknown",
        "degraded": [],
        "dropped_bars": 0,
        "warmup": "ok",
        "sufficient": True,
        "gap_days": 0,
        "max_gap_days": 0,
        "suspended": False,
    }
    if len(closes) < warmup:
        quality["warmup"] = "insufficient"
        quality["degraded"].append("warmup_insufficient")
    if bars:
        adjust = _get_bar_field(bars[0], "adjust", "") or "unknown"
        quality["adjust"] = adjust
        if str(adjust).lower() in ("none", "raw") and cfg.get("quality", {}).get("treat_raw_adjust_as_degraded", True):
            quality["degraded"].append("raw_adjust")
        if check_gaps and len(bars) >= 2:
            try:
                from datetime import date, timedelta

                from data.config import holiday_table_years, is_trading_day

                covered_years = set(holiday_table_years())

                days = []
                for bar in bars:
                    day = _get_bar_field(bar, "day", "") or _get_bar_field(bar, "date", "")
                    if day:
                        days.append(date.fromisoformat(str(day)[:10]))
                gap_days = 0
                max_gap = 0
                for prev_day, cur_day in zip(days, days[1:]):
                    if cur_day <= prev_day:
                        continue
                    probe = prev_day + timedelta(days=1)
                    missing = 0
                    while probe < cur_day:
                        # 节假日表未覆盖的年份无法区分"休市"与"停牌"，
                        # 保守跳过，避免把国庆/春节等长假误判为停牌缺口。
                        if probe.year in covered_years and is_trading_day(probe):
                            missing += 1
                        probe += timedelta(days=1)
                    if missing:
                        gap_days += missing
                        max_gap = max(max_gap, missing)
                quality["gap_days"] = gap_days
                quality["max_gap_days"] = max_gap
                quality["suspended"] = gap_days > 0
                if max_gap >= 2:
                    quality["degraded"].append("suspension_gap")
            except (ImportError, ValueError, TypeError):
                pass
    return quality


def _distortion(closes, rsi, code="", board="", is_st=False):
    """连续涨/跌停失真标记（板限按 code/board/ST 参数化，阈值已含舍入余量，不再二次打折）。"""
    ratio = _board_limit_ratio(code, board, is_st)
    up = down = 0
    for i in range(len(closes) - 1, 0, -1):
        prev = closes[i - 1]
        if prev <= 0:
            break
        chg = (closes[i] - prev) / prev * 100
        if chg >= ratio:
            if down:
                break
            up += 1
        elif chg <= -ratio:
            if up:
                break
            down += 1
        else:
            break
    persistent = max(up, down) >= 2
    # §5.1：连续同向板 ≥2 **或** RSI 触 100/0 即视为情绪极端（旧实现误用 AND，阈值又被打折，
    # 导致正常 +9.1% 走势被判失真）。
    extreme = persistent or rsi >= 99.5 or rsi <= 0.5
    return {
        "limit_up_streak": up,
        "limit_down_streak": down,
        "persistent": persistent,
        "extreme": extreme,
    }


def _volatility_bucket(closes, cfg):
    """20 日已实现年化波动率分层（低/中/高；数据不足返回 None）。"""
    vol_cfg = cfg.get("volatility") or {}
    window = int(vol_cfg.get("window", 20))
    if len(closes) < window + 1:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - window, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 2:
        return None
    vol = statistics.stdev(rets) * math.sqrt(252)
    if vol < float(vol_cfg.get("low_max", 0.222)):
        return "low"
    if vol < float(vol_cfg.get("mid_max", 0.327)):
        return "mid"
    return "high"


def _ma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def _trend_pullback(closes, rsi, cfg):
    """E1 候选：RSI14 < rsi_max 且 MA5 > MA20（均值回归的趋势内回调确认）。"""
    tp = cfg.get("trend_pullback") or {}
    if rsi is None or rsi >= float(tp.get("rsi_max", 40)):
        return False
    fast = _ma(closes, int(tp.get("ma_fast", 5)))
    slow = _ma(closes, int(tp.get("ma_slow", 20)))
    return fast is not None and slow is not None and fast > slow


def _multi_period(period_values, cfg):
    """多周期上下文（仅展示/辅助，不作信号；阈值来自 zones）。"""
    zones = cfg["zones"]
    if not period_values or any(v is None for v in period_values):
        return "neutral"
    if all(v < zones["oversold"] for v in period_values):
        return "multi_oversold"
    if all(v > zones["strong"] for v in period_values):
        return "multi_overbought"
    return "neutral"


def _nearest_point(points, target, max_dist):
    candidates = [p for p in points if abs(p - target) <= max_dist]
    return min(candidates, key=lambda p: abs(p - target)) if candidates else None


def _detect_divergence(closes, rsi_values, cfg):
    """RSI 背离（尾随 lookback；swing window 右侧确认，非重绘）。"""
    from technical.core import _find_swing_points

    div_cfg = cfg.get("divergence") or {}
    window = int(div_cfg.get("swing_window", 5))
    lookback = min(int(div_cfg.get("lookback", 60)), len(closes))
    if lookback < window * 2 + 2:
        return None
    c = closes[-lookback:]
    r = rsi_values[-lookback:]
    if any(v is None for v in r):
        return None

    price_highs, price_lows = _find_swing_points(c, window, confirm=True)
    rsi_highs, rsi_lows = _find_swing_points(r, window, confirm=True)
    min_gap = int(div_cfg.get("min_pivot_gap", 8))
    max_dist = int(div_cfg.get("pair_max_dist", 5))
    top_ctx = float(div_cfg.get("top_context_rsi", 60))
    bottom_ctx = float(div_cfg.get("bottom_context_rsi", 40))

    if len(price_highs) >= 2:
        p0, p1 = sorted(price_highs[-2:])
        if p1 - p0 >= min_gap and c[p1] > c[p0]:
            q0 = _nearest_point(rsi_highs, p0, max_dist)
            q1 = _nearest_point(rsi_highs, p1, max_dist)
            if q0 is not None and q1 is not None and q0 != q1 and r[q1] < r[q0] and r[q1] > top_ctx:
                return {
                    "type": "顶背离(风险提示)",
                    "strength": round(abs(r[q0] - r[q1]), 1),
                    "lag": window,
                    "price_pivots": [p0, p1],
                    "rsi_pivots": [q0, q1],
                }

    if len(price_lows) >= 2:
        p0, p1 = sorted(price_lows[-2:])
        if p1 - p0 >= min_gap and c[p1] < c[p0]:
            q0 = _nearest_point(rsi_lows, p0, max_dist)
            q1 = _nearest_point(rsi_lows, p1, max_dist)
            if q0 is not None and q1 is not None and q0 != q1 and r[q1] > r[q0] and r[q1] < bottom_ctx:
                return {
                    "type": "底背离(看涨)",
                    "strength": round(abs(r[q1] - r[q0]), 1),
                    "lag": window,
                    "price_pivots": [p0, p1],
                    "rsi_pivots": [q0, q1],
                }
    return None


def detect_divergence(closes, rsi_values=None, *, config=None):
    """公开的背离检测入口（与 `rsi_features`/`rsi_events` 同一实现）。

    研究/回测脚本（`scripts/rsi_event_study.py`、`scripts/rsi_p2_validation.py`）
    必须调用本函数，不得再维护本地副本——否则实证口径与上线信号会分叉。

    Args:
        closes: 收盘价序列（按时间升序）
        rsi_values: 与 closes 等长的 RSI 序列；为 None 时内部按主周期计算
        config: RSI 配置（可选）

    Returns:
        dict | None：{"type", "strength", "lag", "price_pivots", "rsi_pivots"}
    """
    # 显式传 {} 表示"关闭全部门"，不能被当成未传而回退到默认配置
    cfg = get_rsi_config() if config is None else config
    if not cfg.get("divergence"):
        return None
    series = rsi_values
    if series is None:
        series = rsi_series(closes, int(cfg["periods"]["main"]))
    return _detect_divergence(closes, series, cfg)


def rsi_divergence_events(closes, *, config=None, series=None):
    """背离确认事件的**唯一入口**：逐日回溯检测 + 右侧确认 + cooldown。

    `detect_divergence()` 只负责单点形态判定（不含 cooldown）；事件口径（包括
    cooldown、确认日对齐、同方向去重）全部收在本函数。生产事件流 `rsi_events`
    与实证研究 `rsi_event_study` 都必须调用本函数，不得各自复制 cooldown 逻辑——
    否则同一份数据会得出不同的"背离事件数"，实证结论无法复现到上线信号。

    Args:
        closes: 收盘价序列（按时间升序）
        config: RSI 配置（None=用默认；显式 {} = 关闭背离检测）
        series: 预计算的 RSI 序列；为 None 时按主周期计算

    Returns:
        [{"index", "type", "value", "prev", "confirmed_at", "lag", "strength"}]
    """
    cfg = get_rsi_config() if config is None else config
    div_cfg = cfg.get("divergence") or {}
    if not div_cfg:
        return []
    period = int(cfg["periods"]["main"])
    if series is None:
        series = rsi_series(closes, period)
    lookback = int(div_cfg.get("lookback", 60))
    cooldown = int(div_cfg.get("cooldown", 10))
    last_div_t: dict[str, int] = {}
    seen: set = set()
    events: list[dict] = []
    for t in range(period, len(closes)):
        prefix = closes[: t + 1]
        div = _detect_divergence(prefix, series[: t + 1], cfg)
        if not div:
            continue
        offset = len(prefix) - min(lookback, len(prefix))
        abs_p1 = offset + div["price_pivots"][1]
        # 只在"枢轴 + 右侧确认窗口 == t"的当天发一次事件，避免确认后每日重复
        if abs_p1 + div["lag"] != t:
            continue
        key = (div["type"], abs_p1)
        if key in seen:
            continue
        kind = "bottom" if "底背离" in div["type"] else "top"
        # cooldown：同方向相邻两轮确认间隔不足 N 根时抑制，避免反复抖动告警
        if kind in last_div_t and t - last_div_t[kind] < cooldown:
            continue
        last_div_t[kind] = t
        seen.add(key)
        events.append(
            {
                "index": t,
                "type": "divergence_bottom_confirmed" if kind == "bottom" else "divergence_top_confirmed",
                "value": round(series[t], 1) if series[t] is not None else None,
                "prev": None,
                "confirmed_at": t,
                "lag": div["lag"],
                "strength": div["strength"],
            }
        )
    return events


def _fixed_thresholds(cfg):
    return (
        float(cfg["events"]["oversold_enter"]),
        float(cfg["events"]["overbought_enter"]),
    )


def rsi_adaptive_thresholds(closes, cfg=None):
    """P2 opt-in：个股滚动分位阈值（默认返回固定 30/70）。"""
    cfg = get_rsi_config() if cfg is None else cfg
    adaptive = cfg.get("adaptive") or {}
    if not adaptive.get("enabled"):
        return _fixed_thresholds(cfg)
    window = int(adaptive.get("window", 252))
    if len(closes) < window + 1:
        return _fixed_thresholds(cfg)
    series = [v for v in rsi_series(closes, int(cfg["periods"]["main"])) if v is not None][-window:]
    if len(series) < 60:
        return _fixed_thresholds(cfg)
    lower_q = float(adaptive.get("lower_q", 0.15))
    upper_q = float(adaptive.get("upper_q", 0.85))
    try:
        cuts = statistics.quantiles(series, n=100)
    except statistics.StatisticsError:
        return _fixed_thresholds(cfg)
    lower = cuts[min(max(int(lower_q * 100) - 1, 0), 98)]
    upper = cuts[min(max(int(upper_q * 100) - 1, 0), 98)]
    clamp = adaptive.get("clamp") or {}
    lo, hi = clamp.get("lower", [15, 35]), clamp.get("upper", [65, 85])
    lower = min(max(round(lower, 1), float(lo[0])), float(lo[1]))
    upper = min(max(round(upper, 1), float(hi[0])), float(hi[1]))
    return lower, upper


def rsi_features(closes, period=None, *, bars=None, code="", board="", is_st=False, extras=True, config=None):
    """RSI 分析：主周期（默认 config.periods.main=14）+ 多档参考（默认 6/12/24）。

    主键 rsi/signal/zone_desc 基于主周期计算；附加 rsi{p} 供报告层展示多周期。
    数据不足返回 None。阈值全部来自 config/rsi.yaml（默认值与历史一致）。

    P1 附加字段：divergence/divergence_meta/trend_pullback/multi_period/
    volatility_bucket/distortion/quality；均为只增字段。
    """
    cfg = get_rsi_config() if config is None else config
    main_period = int(period if period is not None else cfg["periods"]["main"])

    rsi = _rsi_wilder(closes, main_period)
    if rsi is None:
        return None

    ref_values = {f"rsi{p}": _rsi_wilder(closes, p) for p in cfg["periods"]["refs"]}
    series = rsi_series(closes, main_period)
    oversold, overbought = (
        rsi_adaptive_thresholds(closes, cfg) if cfg.get("adaptive", {}).get("enabled") else _fixed_thresholds(cfg)
    )

    signal = 0
    if rsi < oversold:
        signal = 1
    elif rsi > overbought:
        signal = -1

    # 区间描述（固定档位；与 KDJ/BOLL 的 signal_desc/position_desc 风格一致）
    zones = cfg["zones"]
    if rsi < zones["extreme_oversold"]:
        zone_desc = "极度超卖"
    elif rsi < zones["oversold"]:
        zone_desc = "超卖区"
    elif rsi < zones["weak"]:
        zone_desc = "偏弱"
    elif rsi <= zones["neutral_high"]:
        zone_desc = "中性"
    elif rsi <= zones["strong"]:
        zone_desc = "偏强"
    elif rsi <= zones["overbought"]:
        zone_desc = "超买区"
    else:
        zone_desc = "极度超买"

    divergence = detect_divergence(closes, series, config=cfg) if extras else None
    result = {"rsi": round(rsi, 1)}
    for key, value in ref_values.items():
        result[key] = round(value, 1) if value is not None else None
    result.update(
        {
            "signal": signal,
            "zone_desc": zone_desc,
            "zone": _zone_key(rsi, zones),
            "divergence": divergence["type"] if divergence else None,
            "divergence_meta": divergence,
            "trend_pullback": _trend_pullback(closes, rsi, cfg),
            "multi_period": _multi_period(list(ref_values.values()), cfg),
            "volatility_bucket": _volatility_bucket(closes, cfg),
            "distortion": _distortion(closes, rsi, code=code, board=board, is_st=is_st),
            "quality": _quality(closes, bars, cfg, check_gaps=extras),
        }
    )
    return result


def _zone_key(rsi, zones):
    if rsi < zones["extreme_oversold"]:
        return "extreme_oversold"
    if rsi < zones["oversold"]:
        return "oversold"
    if rsi < zones["weak"]:
        return "weak"
    if rsi <= zones["neutral_high"]:
        return "neutral"
    if rsi <= zones["strong"]:
        return "strong"
    if rsi <= zones["overbought"]:
        return "overbought"
    return "extreme_overbought"


def rsi_events(closes, *, config=None, code="", board="", is_st=False, bars=None):
    """边沿触发 RSI 事件（t 日收盘确认，只使用 ≤t 数据）。

    事件类型：oversold_enter/oversold_exit/overbought_enter/overbought_exit/
    trend_pullback_enter/divergence_bottom_confirmed/divergence_top_confirmed。
    返回 [{"index", "type", "value", "prev", "confirmed_at", "lag", "strength"?}]。

    code/board/is_st/bars 仅在需要提醒侧失真/质量防护时传入：传入后每个事件附加
    `distorted` / `distortion` / `degraded`（按事件当日时点计算），不传则事件结构与
    历史完全一致。背离事件统一由 `rsi_divergence_events()` 产生。
    """
    cfg = get_rsi_config() if config is None else config
    period = int(cfg["periods"]["main"])
    series = rsi_series(closes, period)
    events = []
    oversold_enter = float(cfg["events"]["oversold_enter"])
    oversold_exit = float(cfg["events"]["oversold_exit"])
    overbought_enter = float(cfg["events"]["overbought_enter"])
    overbought_exit = float(cfg["events"]["overbought_exit"])
    tp_cfg = cfg.get("trend_pullback") or {}
    ma_fast = int(tp_cfg.get("ma_fast", 5))
    ma_slow = int(tp_cfg.get("ma_slow", 20))
    rsi_max = float(tp_cfg.get("rsi_max", 40))

    in_oversold = in_overbought = in_pullback = False
    for t, value in enumerate(series):
        if value is None:
            continue
        prev = series[t - 1] if t > 0 else None
        if not in_oversold and value < oversold_enter:
            in_oversold = True
            events.append(
                {
                    "index": t,
                    "type": "oversold_enter",
                    "value": round(value, 1),
                    "prev": round(prev, 1) if prev is not None else None,
                    "confirmed_at": t,
                    "lag": 0,
                }
            )
        elif in_oversold and value > oversold_exit:
            in_oversold = False
            events.append(
                {
                    "index": t,
                    "type": "oversold_exit",
                    "value": round(value, 1),
                    "prev": round(prev, 1) if prev is not None else None,
                    "confirmed_at": t,
                    "lag": 0,
                }
            )
        if not in_overbought and value > overbought_enter:
            in_overbought = True
            events.append(
                {
                    "index": t,
                    "type": "overbought_enter",
                    "value": round(value, 1),
                    "prev": round(prev, 1) if prev is not None else None,
                    "confirmed_at": t,
                    "lag": 0,
                }
            )
        elif in_overbought and value < overbought_exit:
            in_overbought = False
            events.append(
                {
                    "index": t,
                    "type": "overbought_exit",
                    "value": round(value, 1),
                    "prev": round(prev, 1) if prev is not None else None,
                    "confirmed_at": t,
                    "lag": 0,
                }
            )

        pullback = False
        if value < rsi_max and t + 1 >= ma_slow:
            fast = sum(closes[t - ma_fast + 1 : t + 1]) / ma_fast
            slow = sum(closes[t - ma_slow + 1 : t + 1]) / ma_slow
            pullback = fast > slow
        if pullback and not in_pullback:
            events.append(
                {
                    "index": t,
                    "type": "trend_pullback_enter",
                    "value": round(value, 1),
                    "prev": round(prev, 1) if prev is not None else None,
                    "confirmed_at": t,
                    "lag": 0,
                }
            )
        in_pullback = pullback

    # 背离事件统一走公开入口（含 cooldown / 确认日对齐），不再本地复制判定逻辑
    events.extend(rsi_divergence_events(closes, config=cfg, series=series))
    # 提醒侧防护：按事件当日时点附加失真/质量标记（仅调用方需要时计算，保持旧调用零变化）
    if code or board or is_st or bars:
        for ev in events:
            idx = ev["index"]
            rsi_at = series[idx] if series[idx] is not None else 50.0
            dist = _distortion(closes[: idx + 1], rsi_at, code=code, board=board, is_st=is_st)
            ev["distortion"] = dist
            ev["distorted"] = bool(dist.get("persistent") or dist.get("extreme"))
            qual = _quality(closes[: idx + 1], (bars or [])[: idx + 1], cfg)
            ev["degraded"] = list(qual.get("degraded") or [])
    events.sort(key=lambda e: (e["index"], e["type"]))
    return events
