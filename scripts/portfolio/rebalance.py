"""PortfolioManager 调仓建议子模块（v1.17.0 god-class 拆分 准备）。

从 ``scripts/portfolio/manager.py`` 抽取的 ``advisory_rebalance`` 方法。
纯只读操作，不修改 ``manager._data``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from portfolio.manager import PortfolioManager


def advisory_rebalance(
    manager: "PortfolioManager",
    target_ratio: float = 1.0,
    quotes: dict | None = None,
    cash: float | None = None,
) -> list:
    """(#12) 宏观仓位控制的调仓建议（纯只读，不修改 portfolio）。

    根据 MacroState.position_ratio 生成减仓建议。当提供 ``cash``（账户现金）时，
    按真实总权益 ``total_stock + cash`` 计算当前仓位：若当前仓位已 <= ``target_ratio``
    则不建议减仓；否则按 ``scale = target_ratio / current_ratio`` 等比缩减各持仓。
    未传 ``cash`` 时保持按原满仓假设将各持仓缩减至 ``target_ratio``。

    Args:
        manager: PortfolioManager 实例
        target_ratio: 目标仓位比例（0.0~1.0，来自 MacroState.position_ratio）
        quotes: {code: current_price} 市价估值（缺省用成本价）
        cash: 可选账户现金（元），传入时基于真实仓位判断是否超仓

    Returns:
        调仓建议列表；GREEN（target_ratio=1.0）或未超仓时返回空列表。
    """
    if target_ratio < 0.0 or target_ratio > 1.0:
        raise ValueError(f"target_ratio 必须在 [0.0, 1.0] 之间，收到: {target_ratio}")

    positions = manager.get_positions()
    if not positions or target_ratio >= 1.0:
        return []

    valued_positions = []
    total_stock_value = 0.0
    for pos in positions:
        code = pos.get("code", "")
        name = pos.get("name", "")
        cost = float(pos.get("cost", 0))
        quantity = float(pos.get("quantity", 0))
        current_price = float(quotes[code]) if (quotes and code in quotes) else cost
        current_value = current_price * quantity
        valued_positions.append((code, name, current_value))
        total_stock_value += current_value

    if total_stock_value <= 0:
        return []

    if cash is not None and cash >= 0:
        total_equity = total_stock_value + float(cash)
        current_ratio = total_stock_value / total_equity if total_equity > 0 else 1.0
        if current_ratio <= target_ratio:
            return []
        scale = target_ratio / current_ratio
    else:
        scale = target_ratio

    suggestions = []
    for code, name, current_value in valued_positions:
        target_value = current_value * scale
        reduce_value = current_value - target_value

        if reduce_value > 0:
            suggestions.append(
                {
                    "code": code,
                    "name": name,
                    "action": "reduce",
                    "current_value": round(current_value, 2),
                    "target_value": round(target_value, 2),
                    "reduce_value": round(reduce_value, 2),
                    "reason": f"宏观{int(target_ratio * 100)}%仓位控制",
                }
            )

    return suggestions


__all__ = ["advisory_rebalance"]
