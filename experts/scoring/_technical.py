"""专家技术面维度 ↔ technical 模块原始特征子项的适配层。

设计目的（统一口径）：
- ``scripts/technical.py -j`` 的 ``features`` 是技术指标的唯一事实来源
  （ma_system/macd/rsi/kdj/bollinger/volume/patterns/breakout/limit_analysis...）。
- 专家侧不再各自重算或猜测技术面（此前 ``experts_cli.build_stock_data`` 只传
  trend/rsi/macd_signal 三个简化标量，依赖 ``kline_data`` 的专家因缺原始 K 线
  退化为近似分支或固定分）。
- 专家仍保留各自哲学与权重（技术面权重 5%~40% 不同、规则不同），但消费的是
  同一份来自 technical 模块的原始特征子项。
- 无 ``technical_features`` 时返回 ``available=False``，调用方保留原
  ``kline_features`` / ``kline_data`` 路径，兼容旧调用方与既有单测。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# K 线反转形态关键词（来自 technical.candlestick.detect_candle_patterns 的 type 字符串）
_BULLISH_REVERSAL_KEYWORDS = (
    "锤子线",
    "阳包阴",
    "看涨",
    "平底",
    "底部反转",
    "支撑确认",
    "曙光",
    "早晨之星",
    "红三兵",
)
_BEARISH_REVERSAL_KEYWORDS = (
    "倒锤子",
    "阴包阳",
    "看跌",
    "平顶",
    "压力确认",
    "黄昏之星",
    "三只乌鸦",
    "射击之星",
    "吊颈",
    "乌云盖顶",
)


def _num(value: Any) -> Optional[float]:
    """转 float；None/空串/非法返回 None（不把缺失当 0）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        text = str(value).strip()
        if not text or text in ("--", "-", "None", "null", "N/A", "数据不足"):
            return None
        return float(text)
    except (TypeError, ValueError):
        return None


def _as_dict(value: Any) -> Dict:
    return value if isinstance(value, dict) else {}


def has_technical_features(stock_data: dict) -> bool:
    """stock_data 是否带有可用的 technical 模块 features。"""
    if not isinstance(stock_data, dict):
        return False
    features = stock_data.get("technical_features")
    return isinstance(features, dict) and bool(features)


def _match_any(texts: List[str], keywords: tuple) -> List[str]:
    return [t for t in texts if any(key in t for key in keywords)]


def technical_snapshot(stock_data: dict) -> Dict[str, Any]:
    """把 technical.py ``features`` 归一为专家可消费的只读快照。

    Returns:
        ``available=False`` 时仅含 ``{"available": False, "source": "legacy"}``；
        否则返回统一键（缺失字段为 None/空，不伪造 0）。
    """
    if not has_technical_features(stock_data):
        return {"available": False, "source": "legacy"}

    features = stock_data["technical_features"]
    quote = _as_dict(stock_data.get("quote"))

    ma_sys = _as_dict(features.get("ma_system"))
    alignment = str(ma_sys.get("alignment") or "")
    ma = {f"ma{p}": _num(ma_sys.get(f"ma{p}")) for p in (5, 10, 20, 60, 120)}
    if "多头" in alignment:
        trend = 1
    elif "空头" in alignment:
        trend = -1
    elif alignment:
        trend = 0
    else:
        trend = 0

    price = _num(quote.get("price"))
    ma20 = ma.get("ma20")
    price_above_ma20 = (price > ma20) if (price is not None and ma20 is not None) else None

    macd = _as_dict(features.get("macd"))
    macd_bar = _num(macd.get("macd_bar"))
    macd_bar_sign = 0
    if macd_bar is not None and macd_bar > 0:
        macd_bar_sign = 1
    elif macd_bar is not None and macd_bar < 0:
        macd_bar_sign = -1
    cross_raw = macd.get("signal")
    macd_cross = int(cross_raw) if isinstance(cross_raw, (int, float)) and int(cross_raw) in (-1, 0, 1) else 0

    rsi_data = _as_dict(features.get("rsi"))
    rsi_val = _num(rsi_data.get("rsi"))
    rsi_signal_raw = rsi_data.get("signal")
    rsi_signal = 0
    if isinstance(rsi_signal_raw, (int, float)) and int(rsi_signal_raw) in (-1, 0, 1):
        rsi_signal = int(rsi_signal_raw)

    volume = _as_dict(features.get("volume"))
    vol_signal_raw = volume.get("volume_price_signal")
    volume_signal = (
        int(vol_signal_raw) if isinstance(vol_signal_raw, (int, float)) and int(vol_signal_raw) in (-1, 0, 1) else 0
    )
    shrink_raw = volume.get("shrink_signal")
    shrink_signal = int(shrink_raw) if isinstance(shrink_raw, (int, float)) else 0

    boll = _as_dict(features.get("bollinger"))
    kdj = _as_dict(features.get("kdj"))

    patterns_raw = features.get("patterns")
    pattern_available = isinstance(patterns_raw, list)
    pattern_types: List[str] = []
    if isinstance(patterns_raw, list):
        for item in patterns_raw:
            if isinstance(item, dict) and item.get("type"):
                pattern_types.append(str(item["type"]))
            elif isinstance(item, str):
                pattern_types.append(item)
    bullish_patterns = _match_any(pattern_types, _BULLISH_REVERSAL_KEYWORDS)
    bearish_patterns = _match_any(pattern_types, _BEARISH_REVERSAL_KEYWORDS)
    # "倒锤子"含"锤子"子串：若已命中看跌关键词则不重复计为看涨
    bullish_patterns = [p for p in bullish_patterns if "倒锤子" not in p]

    local_raw = features.get("local_patterns")
    local_patterns = local_raw.get("patterns") if isinstance(local_raw, dict) else None
    local_bullish: List[str] = []
    local_bearish: List[str] = []
    local_available = isinstance(local_patterns, list)
    if isinstance(local_patterns, list):
        for item in local_patterns:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            ptype = str(item.get("type") or "")
            if "看涨" in ptype:
                local_bullish.append(name)
            elif "看跌" in ptype:
                local_bearish.append(name)

    limit = _as_dict(features.get("limit_analysis"))
    limit_available = bool(limit)
    limit_streak = int(_num(limit.get("limit_streak")) or 0) if limit_available else 0
    limit_up_30d = _num(limit.get("limit_up_30d_count")) if limit_available else None

    sr = _as_dict(features.get("support_resistance"))
    breakout = _as_dict(features.get("breakout"))
    breakdown_raw = features.get("breakdown")

    return {
        "available": True,
        "source": "technical_features",
        "ma_alignment": alignment,
        "trend": trend,
        "ma": ma,
        "price": price,
        "price_above_ma20": price_above_ma20,
        "macd_signal": macd_bar_sign,  # 兼容旧口径：柱体正负
        "macd_cross": macd_cross,
        "macd_bar": macd_bar,
        "macd_bar_trend": str(macd.get("bar_trend") or ""),
        "macd_divergence": macd.get("divergence"),
        "rsi": rsi_val,
        "rsi_zone": str(rsi_data.get("zone") or ""),
        "rsi_signal": rsi_signal,
        "rsi_divergence": rsi_data.get("divergence"),
        "rsi_trend_pullback": bool(rsi_data.get("trend_pullback")),
        "kdj_signal": str(kdj.get("signal") or ""),
        "boll_position": _num(boll.get("position")),
        "volume_signal": volume_signal,
        "volume_ratio": _num(volume.get("volume_ratio")),
        "shrink_signal": shrink_signal,
        "volume_available": bool(volume),
        "pattern_available": pattern_available,
        "pattern_types": pattern_types,
        "bullish_patterns": bullish_patterns,
        "bearish_patterns": bearish_patterns,
        "has_bullish_reversal_pattern": bool(bullish_patterns),
        "local_patterns_available": local_available,
        "local_bullish": local_bullish,
        "local_bearish": local_bearish,
        "limit_available": limit_available,
        "limit_streak": limit_streak,
        "limit_up_30d_count": int(limit_up_30d) if limit_up_30d is not None else None,
        "limit_board_status": str(limit.get("board_status") or ""),
        "limit_streak_type": str(limit.get("streak_type") or ""),
        "limit_streak_volume": str(limit.get("streak_volume") or ""),
        "breakout_status": str(breakout.get("status") or ""),
        "breakout_resistance": _num(breakout.get("resistance")),
        "breakdown": breakdown_raw if isinstance(breakdown_raw, bool) else None,
        "wave": str(features.get("wave") or ""),
        "nearest_support": _num(sr.get("nearest_support")),
        "nearest_resistance": _num(sr.get("nearest_resistance")),
    }


def technical_dimension_score(stock_data: dict) -> float:
    """通用技术面维度分（供 sector_specialist / risk_manager 等复用）。

    与 ``_utils._score_technical`` 保持同一启发式规则（trend ±20、RSI 档位、
    MACD ±10），但优先消费 technical 模块的原始特征快照；无 technical_features
    时回退旧 ``kline_features`` 实现，保持既有行为与单测稳定。
    """
    snap = technical_snapshot(stock_data)
    if not snap.get("available"):
        from ._utils import _score_technical

        return _score_technical((stock_data or {}).get("kline_features") or {})

    score = 50.0
    trend = snap.get("trend") or 0
    if trend > 0:
        score += 20
    elif trend < 0:
        score -= 20

    # RSI 档位阈值统一来自 config/rsi.yaml，与旧实现同源
    try:
        from config.rsi import get_rsi_config

        zones = get_rsi_config()["zones"]
    except Exception as e:
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("experts.scoring._technical.rsi_zones", e)
        zones = {
            "extreme_oversold": 20,
            "oversold": 30,
            "weak": 40,
            "neutral_high": 60,
            "strong": 70,
            "overbought": 80,
        }

    rsi = snap.get("rsi")
    if rsi is None:
        rsi = 50.0
    if zones["oversold"] <= rsi <= zones["strong"]:
        score += 5
    elif rsi > zones["overbought"]:
        score -= 15
    elif rsi < zones["extreme_oversold"]:
        score -= 5

    macd = snap.get("macd_signal") or 0
    if macd > 0:
        score += 10
    elif macd < 0:
        score -= 10

    return max(0.0, min(100.0, score))


__all__ = [
    "has_technical_features",
    "technical_snapshot",
    "technical_dimension_score",
]
