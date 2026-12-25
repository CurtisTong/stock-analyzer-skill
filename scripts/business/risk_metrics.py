"""组合风险量化指标。

扩展 risk_warning.py（仅宏观提示），加入：
- VaR（Value at Risk）：历史模拟法
- CVaR（Conditional VaR）：尾部风险
- 最大回撤
- 收益波动率
- 行业相关性矩阵提示

v2.4.0 新增。
"""

import math
import statistics
from typing import Any, Dict, List, Optional

from common.exceptions.silent_fallback import log_silent_fallback

# 标准正态分布 PDF，用于参数法 CVaR 计算
_NORMAL_PDF_CONST = 1.0 / math.sqrt(2.0 * math.pi)


def _normal_pdf(z: float) -> float:
    """标准正态分布概率密度函数 φ(z)。"""
    return _NORMAL_PDF_CONST * math.exp(-0.5 * z * z)


def historical_var(returns: List[float], confidence: float = 0.95) -> float:
    """历史模拟法 VaR。

    Args:
        returns: 日收益率序列（小数，例如 -0.02 表示 -2%）
        confidence: 置信度（默认 0.95）

    Returns:
        VaR 值（正数表示亏损幅度，例如 0.05 表示一天最多可能亏 5%）

    Example:
        var = historical_var([-0.05, 0.02, -0.01, 0.03, ...])
        # var ≈ 0.05 (一天最多亏 5%)
    """
    if not returns:
        return 0.0
    sorted_r = sorted(returns)
    idx = int((1 - confidence) * len(sorted_r))
    idx = max(0, min(idx, len(sorted_r) - 1))
    # 仅将亏损转为正数风险值；全正收益时 VaR 应为 0（abs 会把正收益误报为风险）
    return max(0.0, -sorted_r[idx])


def conditional_var(returns: List[float], confidence: float = 0.95) -> float:
    """CVaR（条件 VaR / Expected Shortfall）：亏损超过 VaR 时的平均亏损。

    比 VaR 更严格——它考虑了尾部极端损失的平均水平。
    """
    if not returns:
        return 0.0
    sorted_r = sorted(returns)
    cutoff = int((1 - confidence) * len(sorted_r))
    cutoff = max(1, cutoff)
    tail = sorted_r[:cutoff]
    # 仅将亏损转为正数；尾部全正收益时 CVaR 应为 0
    return max(0.0, -sum(tail) / len(tail))


def max_drawdown(prices: List[float]) -> Dict[str, Any]:
    """最大回撤（peak-to-trough）。

    Args:
        prices: 价格序列（递增列表）

    Returns:
        {"max_dd_pct": -0.15, "peak_idx": 100, "trough_idx": 150, "recovery_idx": 180}

    recovery_idx 语义--
        - 非空 int: 回撤后价格首次回升至峰值的位置索引（已恢复）
        - None: 在观测区间内未恢复至峰值（仍在回撤中或数据结束）
        recovery_idx == trough_idx 时也视为未恢复（返回 None）。
    """
    if len(prices) < 2:
        return {"max_dd_pct": 0.0, "peak_idx": 0, "trough_idx": 0, "recovery_idx": 0}

    peak = prices[0]
    peak_idx = 0
    max_dd = 0.0
    max_dd_peak_idx = 0
    trough_idx = 0
    recovery_idx = 0
    # 记录产生最大回撤时的 peak 值，用于 recovery 判断
    peak_at_max_dd = peak

    for i, p in enumerate(prices):
        if p > peak:
            peak = p
            peak_idx = i
        dd = (p - peak) / peak if peak > 0 else 0
        if dd < max_dd:
            max_dd = dd
            max_dd_peak_idx = peak_idx
            trough_idx = i
            recovery_idx = i  # 默认未恢复
            # 记录产生最大回撤时的 peak（即本次下跌起点的真实高点）
            peak_at_max_dd = peak

    # 寻找 trough 后的价格回到产生最大回撤时 peak 的位置
    for j in range(trough_idx + 1, len(prices)):
        if prices[j] >= peak_at_max_dd:
            recovery_idx = j
            break

    # 全程无回撤时保持旧语义：peak_idx 指向最后一个高点
    if max_dd == 0.0:
        max_dd_peak_idx = peak_idx

    return {
        "max_dd_pct": round(max_dd, 4),
        "peak_idx": max_dd_peak_idx,
        "trough_idx": trough_idx,
        "recovery_idx": recovery_idx if recovery_idx > trough_idx else None,
    }


def volatility(returns: List[float]) -> float:
    """收益波动率（年化）。

    Args:
        returns: 日收益率序列（小数）

    Returns:
        年化波动率（例如 0.25 = 25%）
    """
    if len(returns) < 2:
        return 0.0
    return statistics.stdev(returns) * math.sqrt(252)


def sharpe(returns: List[float], risk_free: float = 0.03) -> float:
    """夏普比率。

    Args:
        returns: 日收益率序列
        risk_free: 无风险年化利率（默认 3%）

    Returns:
        夏普比率（> 1 为优秀，< 0 为亏损）
    """
    if len(returns) < 2:
        return 0.0
    avg = statistics.mean(returns) * 252  # 年化收益
    vol = volatility(returns)
    if vol == 0:
        return 0.0
    return round((avg - risk_free) / vol, 2)


# P1（2026-11-27 审查 §4.9）：z 值按置信度查表，而不是
# `1.65 if confidence == 0.95 else 2.33`——原实现把 0.90 等任何非 0.95
# 置信度都当 99% 处理，风险值系统性虚高。表值即单尾标准正态分位数。
_Z_SCORES = {0.90: 1.28, 0.95: 1.65, 0.99: 2.33}

# 无历史波动数据时的降级口径（年化 20%）；输出会显式标注哪些标的是默认值。
_DEFAULT_ANNUAL_VOL = 0.20


def _z_score(confidence: float) -> float:
    """按置信度返回单尾 z 值（0.90→1.28 / 0.95→1.65 / 0.99→2.33）。

    非查表档位用标准正态分位数（stdlib ``statistics.NormalDist``）兜底，
    不再硬编码 2.33；置信度非法时回退 95% 档。
    """
    try:
        c = float(confidence)
    except (TypeError, ValueError):
        return _Z_SCORES[0.95]
    if c in _Z_SCORES:
        return _Z_SCORES[c]
    if 0.0 < c < 1.0:
        try:
            from statistics import NormalDist

            return round(NormalDist().inv_cdf(c), 2)
        except Exception as exc:
            # pylint 友好的收窄：statistics 缺失/极端分位不可算时回落到 95% 档
            log_silent_fallback("risk_metrics._z_score", exc)
    return _Z_SCORES[0.95]


def position_var_summary(
    positions: List[Dict],
    quotes: Optional[Dict[str, float]] = None,
    confidence: float = 0.95,
) -> dict:
    """组合层级 VaR 摘要（基于个股 VaR 加权聚合的近似）。

    Args:
        positions: [{code, name, cost, quantity, weight, vol?}, ...]
        quotes: {code: current_price} 估值。调用方未给 weight 时用它×quantity
            推算权重（原实现完全忽略该参数）。
        confidence: 置信度（0.90/0.95/0.99 查表，其他值按标准正态分位数）

    Returns:
        {"var_pct": 0.03, "cvar_pct": 0.05, "worst_scenarios": [...],
         "confidence": 0.95, "z_score": 1.65, "vol_source": "kline|mixed|default",
         "vol_missing": [code...]}
    """
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        conf = 0.95
    # CVaR 的 φ(z)/(z×(1-confidence)) 在 confidence≥1 时分母为 0 → 夹到合法区间
    if not 0.0 < conf < 1.0:
        conf = 0.95

    if not positions:
        return {
            "var_pct": 0.0,
            "cvar_pct": 0.0,
            "worst_scenarios": [],
            "confidence": conf,
            "z_score": _z_score(conf),
            "vol_source": "default",
            "vol_missing": [],
            "missing_vol": [],
            "note": "",
        }

    # quotes 此前完全未使用：未提供 weight 的调用方（如直接传原始持仓）
    # 全部按 0 权重聚合 → VaR 恒 0。现在按市值推算权重。
    if quotes and not any(p.get("weight") for p in positions):
        market_values = [(quotes.get(p.get("code", ""), 0) or 0) * (p.get("quantity", 0) or 0) for p in positions]
        total_mv = sum(market_values)
        if total_mv > 0:
            positions = [dict(p, weight=mv / total_mv) for p, mv in zip(positions, market_values)]

    z_score = _z_score(conf)
    total_var = 0.0
    total_cvar = 0.0
    worst = []
    vol_missing: List[str] = []

    for p in positions:
        code = p.get("code", "")
        weight = p.get("weight", 0.0)
        # P1：vol 缺省（None/0/非数字）不再静默按 20% 参与聚合而不告知——
        # 记入 vol_missing 并在返回的 vol_source 里标注降级。
        raw_vol = p.get("vol")
        if raw_vol is None:
            vol = _DEFAULT_ANNUAL_VOL
            vol_missing.append(code)
        else:
            try:
                vol = float(raw_vol)
            except (TypeError, ValueError):
                vol = _DEFAULT_ANNUAL_VOL
                vol_missing.append(code)
            else:
                if vol <= 0:
                    vol = _DEFAULT_ANNUAL_VOL
                    vol_missing.append(code)
        # 单股 VaR ≈ z × σ × sqrt(1/252)
        daily_vol = vol / math.sqrt(252)
        var_1d = z_score * daily_vol
        # 正态分布 CVaR = VaR × φ(z) / (z × (1 - confidence))
        # 其中 φ(z) 为标准正态 PDF。95% 时 ≈1.24，99% 时 ≈1.13（比固定 1.2 更准确）
        cvar_ratio = _normal_pdf(z_score) / (z_score * (1 - conf))
        cvar_1d = var_1d * cvar_ratio
        total_var += weight * var_1d
        total_cvar += weight * cvar_1d
        if weight > 0.05:
            worst.append(
                {
                    "code": code,
                    "name": p.get("name", ""),
                    "weight": round(weight, 3),
                    "var_1d_pct": round(var_1d * 100, 2),
                }
            )

    worst.sort(key=lambda x: x["var_1d_pct"], reverse=True)

    if not vol_missing:
        vol_source = "kline"
    elif len(vol_missing) == len(positions):
        vol_source = "default"
    else:
        vol_source = "mixed"

    return {
        "var_pct": round(total_var * 100, 2),
        "cvar_pct": round(total_cvar * 100, 2),
        "worst_scenarios": worst[:5],
        "confidence": conf,
        "z_score": z_score,
        "vol_source": vol_source,
        "vol_missing": vol_missing,
        "missing_vol": vol_missing,
        "note": "单股 VaR 按权重相加，未计持仓相关性，属偏保守上限近似"
        + (f"；缺历史波动按 20% 估算：{', '.join(vol_missing)}" if vol_missing else ""),
    }
