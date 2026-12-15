"""PortfolioManager 分析子模块（v1.17.0 god-class 拆分 准备）。

从 ``scripts/portfolio/manager.py`` 抽取的纯只读分析方法：
- ``to_dict`` / ``summary``
- ``risk_summary``（基于 ``business.risk_metrics``）
- ``attribution_report``（基于 ``portfolio.brinson``）

设计原则（v1.16.0）：
- 每个函数接收一个 ``manager: PortfolioManager`` 参数
- 不持有状态、不修改 ``manager._data``
- 仅作为"组织性拆分"的第一步，便于 v1.17.0 完整抽离
- 现有 ``PortfolioManager.summary`` 等方法保留 thin wrapper 调用此处
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from portfolio.manager import PortfolioManager


def to_dict(manager: "PortfolioManager") -> dict:
    """返回完整数据浅副本。

    Args:
        manager: PortfolioManager 实例

    Returns:
        dict with positions/watchlist 为新 list，元素为共享引用
    """
    d = dict(manager._data)
    if "positions" in d:
        d["positions"] = list(d["positions"])
    if "watchlist" in d:
        d["watchlist"] = list(d["watchlist"])
    return d


def summary(manager: "PortfolioManager") -> str:
    """返回持仓摘要文本。

    Args:
        manager: PortfolioManager 实例

    Returns:
        文本摘要（持仓数 + 持仓明细 + 自选明细）
    """
    pos = manager.get_positions()
    watch = manager.get_watchlist()
    lines = [f"持仓 {len(pos)} 只，自选 {len(watch)} 只"]
    if pos:
        lines.append("持仓: " + ", ".join(f"{p.get('name') or p['code']}({p['quantity']}股)" for p in pos))
    if watch:
        lines.append("自选: " + ", ".join(w.get("name") or w["code"] for w in watch))
    return "\n".join(lines)


def _annualized_volatility(code: str, datalen: int = 120) -> float | None:
    """个股年化波动率（小数，0.35 = 35%）；无历史 K 线时返回 None。

    P1（2026-11-27 审查 §4.9）：VaR 原先完全不看持仓波动——analytics 构造的
    weighted 只有 code/name/weight，risk_metrics 回退默认 20% 年化，导致任意
    组合恒为 2.08%/2.58%。这里用已缓存的日 K 算日收益标准差再年化。

    失败/数据不足返回 None（由 risk_metrics 显式标注默认口径），绝不编造波动率。
    """
    try:
        import math

        from data import get_kline
        from portfolio.risk_weights import daily_volatility_from_closes

        bars = get_kline(code, 240, datalen, use_cache=True)
        if not bars:
            return None
        closes = [b.close for b in bars]
        daily_pct = daily_volatility_from_closes(closes)
        if not daily_pct:
            return None
        return round(daily_pct / 100 * math.sqrt(252), 4)
    except Exception as e:
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("portfolio.analytics._annualized_volatility", e)
        return None


def risk_summary(
    manager: "PortfolioManager",
    quotes: dict | None = None,
    confidence: float = 0.95,
) -> str:
    """持仓组合 VaR 风险摘要（基于 ``business.risk_metrics``）。

    Args:
        manager: PortfolioManager 实例
        quotes: {code: current_price} 估值（未提供时用成本）
        confidence: 置信度（0.90 / 0.95 / 0.99）

    Returns:
        风险摘要文本
    """
    positions = manager.get_positions()
    if not positions:
        return "暂无持仓"

    # 默认估值：成本作为当前价（零 P&L）
    if not quotes:
        quotes = {p["code"]: p.get("cost", 0) for p in positions}

    # 计算组合权重（市值占比）
    total_mv = sum(quotes.get(p["code"], p.get("cost", 0)) * p.get("quantity", 0) for p in positions)
    weighted = []
    for p in positions:
        price = quotes.get(p["code"], p.get("cost", 0))
        mv = price * p.get("quantity", 0)
        weighted.append(
            {
                "code": p["code"],
                "name": p.get("name", ""),
                "weight": mv / total_mv if total_mv > 0 else 0.0,
                # P1（2026-11-27 审查 §4.9）：按个股波动传入 vol；
                # 无历史 K 线时显式 None（risk_metrics 会标注降级口径），
                # 不再让所有组合共用默认 20% 而得到同一个 VaR。
                "vol": _annualized_volatility(p["code"]),
            }
        )

    try:
        from business.risk_metrics import position_var_summary

        result = position_var_summary(weighted, quotes, confidence=confidence)
        var_pct = result.get("var_pct", 0)
        cvar_pct = result.get("cvar_pct", 0)
        worst = result.get("worst_scenarios", [])
        note = result.get("note", "")
    except ImportError:
        return "⚠️ business.risk_metrics 模块不可用，无法生成风险摘要"

    lines = [
        f"组合 VaR（{int(confidence * 100)}% 置信，1 日）: -{var_pct}%",
        f"组合 CVaR（{int(confidence * 100)}% 置信，1 日）: -{cvar_pct}%",
    ]
    if note:
        lines.append(f"口径：{note}")
    # 降级可见性：哪些标的没有历史波动、按默认 20% 年化估算
    vol_missing = result.get("vol_missing") or []
    if vol_missing:
        lines.append(f"波动率降级：{len(vol_missing)}/{len(weighted)} 只使用默认波动率")
    if worst:
        lines.append(
            "主要风险贡献: "
            + ", ".join(f"{w['code']}(权重{w['weight']:.0%}, VaR {w['var_1d_pct']}%)" for w in worst[:3])
        )
    return "\n".join(lines)


def attribution_report(
    manager: "PortfolioManager",
    quotes: dict | None = None,
    period: str = "1M",
) -> str:
    """组合 Brinson 归因报告（基于 ``portfolio.brinson``）。

    Args:
        manager: PortfolioManager 实例
        quotes: {code: current_price} 估值（必传，否则使用成本）
        period: 期间（仅显示用途）

    Returns:
        归因报告文本
    """
    try:
        from portfolio.attribution import format_attribution_report, portfolio_attribution
    except ImportError:
        return "⚠️ 归因模块不可用，无法生成归因报告"

    positions = manager.get_positions()
    if not positions:
        return "暂无持仓"

    if not quotes:
        quotes = {p["code"]: p.get("cost", 0) for p in positions}

    days = {"1M": 20, "3M": 60, "6M": 120, "1Y": 250}.get(period.upper(), 20)
    result = portfolio_attribution(positions, quotes, period_days=days)
    return format_attribution_report(result)


__all__ = [
    "to_dict",
    "summary",
    "risk_summary",
    "attribution_report",
]
