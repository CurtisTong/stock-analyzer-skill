"""RSI 阈值配置（唯一事实源）。

设计依据：docs/design/rsi-scheme-design.md（2026-11-29 评审通过）。
P0 起 signals/scoring/momentum/experts/rsi 五处消费方统一从本模块取阈值，
默认值与 v1.33.1 的硬编码行为逐项一致（由 tests/unit/test_rsi_config.py 锁死）。

用法::

    from config.rsi import get_rsi_config
    zones = get_rsi_config()["zones"]
"""

from copy import deepcopy
from typing import Any

from .loader import safe_get

# 默认值 = v1.33.1 硬编码行为（不可随意改动；改默认值必须同步设计文档与测试）。
RSI_CONFIG_DEFAULTS: dict[str, Any] = {
    "method": "wilder",
    "warmup_warn_bars": 120,
    "periods": {"main": 14, "refs": [6, 12, 24]},
    "zones": {
        "extreme_oversold": 20,
        "oversold": 30,
        "weak": 40,
        "neutral_high": 60,
        "strong": 70,
        "overbought": 80,
    },
    "events": {
        "oversold_enter": 30,
        "oversold_exit": 35,
        "overbought_enter": 70,
        "overbought_exit": 65,
    },
    "signal": {"buy_candidate": 35, "sell_candidate": 70},
    "divergence": {
        "lookback": 60,
        "swing_window": 5,
        "pair_max_dist": 5,
        "min_pivot_gap": 8,
        "cooldown": 10,
        "bottom_context_rsi": 40,
        "top_context_rsi": 60,
        "use_top_as_sell": False,
    },
    "trend_pullback": {"rsi_max": 40, "ma_fast": 5, "ma_slow": 20},
    "volatility": {
        "window": 20,
        "low_max": 0.222,
        "mid_max": 0.327,
        "disable_oversold_reversal_below": 0.222,
    },
    "multi_period": {"use_as_signal": False},
    "extreme": {"allow_as_signal": False},
    "scoring": {
        "enabled": False,
        "low_vol_zero": True,
        "strong_env_zero": True,
        "downtrend_penalty": 0.6,
        "divergence_bonus": 2.0,
        "trend_pullback_bonus": 2.0,
        "divergence_cap": 8.0,
    },
    "adaptive": {
        "enabled": False,
        "method": "quantile",
        "window": 252,
        "lower_q": 0.15,
        "upper_q": 0.85,
        "clamp": {"lower": [15, 35], "upper": [65, 85]},
    },
    "quality": {"treat_raw_adjust_as_degraded": True, "min_bars": 15},
}


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并配置：override 覆盖 base，字典逐层合并，其余类型整体替换。"""
    merged = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def get_rsi_config() -> dict[str, Any]:
    """返回合并后的 RSI 配置（YAML 覆盖代码默认值；文件缺失时返回默认值）。"""
    raw = safe_get("rsi.yaml", "rsi", {}) or {}
    if not isinstance(raw, dict):
        raw = {}
    return _deep_merge(RSI_CONFIG_DEFAULTS, raw)


__all__ = ["RSI_CONFIG_DEFAULTS", "get_rsi_config"]
