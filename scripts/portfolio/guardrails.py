"""组合保护机制三件套（v1.24.0，Freqtrade Protections 的 A 股化）。

- 回撤熔断（MaxDrawdown）：账户权益曲线峰谷回撤超阈值 → 停止加仓
- 连亏熔断（StoplossGuard）：连续 N 笔亏损 → 冷却期停手
- 冷却期（CooldownPeriod）：同票清仓后 N 个自然日内不再入场

数据来自 TradeLog（清仓记录）+ 当前持仓估值（回撤口径近似）。
纯函数可单独测试；check_protections 聚合输出供 /portfolio 渲染。
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional
from common.exceptions.silent_fallback import log_silent_fallback

# 默认阈值（Freqtrade 经验值 A 股化）
DEFAULT_DRAWDOWN_PCT = 15.0  # 权益曲线回撤 15% 熔断
DEFAULT_CONSECUTIVE_LOSSES = 3  # 连亏 3 笔熔断
DEFAULT_COOLDOWN_DAYS = 10  # 同票清仓后 10 个自然日冷却


def _sort_trades_newest_first(trades: list[dict]) -> list[dict]:
    """按卖出日期排序，最新在前。

    TradeLog.query() 返回的是降序（最新在前，trade_log.py:196），而
    本模块原实现用 reversed() 假设升序——同一批交易在两种顺序下结论相反
    （连亏计数 2 vs 0、冷却期取到最老的一笔）。这里统一按日期降序，
    不依赖调用方的顺序约定。
    """
    return sorted(trades, key=lambda t: (t.get("sell_date") or "", t.get("timestamp") or ""), reverse=True)


def check_max_drawdown(
    equity_points: list[float],
    threshold_pct: float = DEFAULT_DRAWDOWN_PCT,
) -> Optional[dict]:
    """回撤熔断：从权益序列峰谷计算最大回撤。

    Args:
        equity_points: 权益序列（时间顺序，绝对金额口径）
        threshold_pct: 熔断阈值（%）

    Returns:
        {"triggered": bool, "drawdown_pct": float, "message": str}
    """
    if len(equity_points) < 2:
        return None
    peak = equity_points[0]
    max_dd = 0.0
    for v in equity_points:
        if v > peak:
            peak = v
        # 分母为峰值权益。峰值 <= 0（亏损账户，权益为负）时不能用 peak 做分母，
        # 否则回撤恒为 0——"账户越亏越不会熔断"，方向完全反了。
        # 负权益段改用绝对值口径衡量权益的进一步恶化。
        if peak > 0:
            dd = (peak - v) / peak * 100
        elif peak < 0:
            dd = (peak - v) / abs(peak) * 100
        else:
            dd = 0.0
        if dd > max_dd:
            max_dd = dd
    triggered = max_dd >= threshold_pct
    return {
        "triggered": triggered,
        "drawdown_pct": round(max_dd, 2),
        "message": (
            f"权益最大回撤 {max_dd:.1f}% ≥ 阈值 {threshold_pct}%"
            if triggered
            else f"权益最大回撤 {max_dd:.1f}%（未触发，阈值 {threshold_pct}%）"
        ),
    }


def _is_loss_trade(trade: dict) -> bool:
    """判断一笔清仓是否为亏损（review P1-25）。

    原实现只看 ``profit_pct``，而清仓未传卖价时 profit/profit_pct 恒为 0，
    连亏熔断永不触发。这里绝对金额与百分比**任一为负**即算亏损，兼容
    profit_pct 缺失的旧记录；NaN/Infinity 视为无效（不算亏损也不污染统计）。
    """

    def _negative(key: str) -> bool:
        value = trade.get(key)
        if value is None or isinstance(value, bool):
            return False
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return False
        return math.isfinite(number) and number < 0

    return _negative("profit") or _negative("profit_pct")


def check_consecutive_losses(
    trades: list[dict],
    n: int = DEFAULT_CONSECUTIVE_LOSSES,
) -> Optional[dict]:
    """连亏熔断：最近连续亏损笔数（按时间序，最新在末尾）。"""
    if not trades:
        return None
    recent = 0
    for t in _sort_trades_newest_first(trades):
        if _is_loss_trade(t):
            recent += 1
        else:
            break
    triggered = recent >= n
    return {
        "triggered": triggered,
        "consecutive_losses": recent,
        "message": (
            f"连续 {recent} 笔亏损 ≥ 熔断阈值 {n} 笔，进入冷却"
            if triggered
            else f"最近连续亏损 {recent} 笔（阈值 {n}）"
        ),
    }


def check_cooldown(
    trades: list[dict],
    code: str,
    cooldown_days: int = DEFAULT_COOLDOWN_DAYS,
    today: Optional[str] = None,
) -> Optional[dict]:
    """冷却期：该股最近清仓后是否仍在冷却窗口内。"""
    today = today or datetime.now().strftime("%Y-%m-%d")
    for t in _sort_trades_newest_first(trades):
        if t.get("code") != code or t.get("reason") == "partial_reduce":
            continue
        sell_date = t.get("sell_date", "")[:10]
        if not sell_date:
            return None
        try:
            days_since = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(sell_date, "%Y-%m-%d")).days
        except ValueError:
            return None
        remaining = cooldown_days - days_since
        return {
            "triggered": remaining > 0,
            "days_left": max(remaining, 0),
            "message": (
                f"{code} 冷却期还有 {remaining} 天（{sell_date} 清仓后 {cooldown_days} 天）"
                if remaining > 0
                else f"{code} 已过冷却期（{sell_date} 清仓，{days_since} 天前）"
            ),
        }
    return None


def _finite(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def positive_amount(value) -> float | None:
    number = _finite(value)
    return number if number is not None and number > 0 else None


def account_initial_capital(data: dict) -> tuple[float | None, str]:
    """老账户未单独配置期初权益时兼容 total_assets。"""
    key = "initial_capital" if "initial_capital" in data else "total_assets"
    number = positive_amount(data.get(key))
    return number, key if number is not None else "missing"


def _equity_drawdown(trades: list[dict], capital: float | None, position_pnl: float | None = None):
    """按期初权益、逐笔已实现盈亏和当前浮盈亏金额重建权益采样点。"""
    capital = positive_amount(capital)
    if capital is None:
        return None
    equity = [capital]
    for trade in reversed(_sort_trades_newest_first(trades)):
        profit = _finite(trade.get("profit"))
        if profit is None:
            return None
        equity.append(equity[-1] + profit)
    floating = _finite(position_pnl)
    if floating is not None:
        equity.append(equity[-1] + floating)
    maximum = check_max_drawdown(equity)
    if maximum is None:
        return None
    # 历史最大回撤保留作参考，权益已修复后不因旧低点反复启动冷却期。
    peak = max(equity)
    current = (peak - equity[-1]) / peak * 100
    return {
        "triggered": current >= DEFAULT_DRAWDOWN_PCT,
        "drawdown_pct": round(current, 2),
        "max_drawdown_pct": maximum["drawdown_pct"],
        "message": (
            f"当前权益回撤 {current:.1f}%（阈值 {DEFAULT_DRAWDOWN_PCT}%），"
            f"历史最大回撤 {maximum['drawdown_pct']:.1f}%"
        ),
    }


def check_protections(
    trades: list[dict],
    position_pnl_pct: Optional[float] = None,
    cooldown_codes: Optional[list[str]] = None,
    initial_capital: Optional[float] = None,
    *,
    position_pnl: Optional[float] = None,
    state_path: Path | None = None,
) -> dict:
    """只读检查。持仓收益率仅供展示，回撤只使用账户权益和实际盈亏金额。"""
    result = {"drawdown": _equity_drawdown(trades, initial_capital, position_pnl)}
    if (pct := _finite(position_pnl_pct)) is not None:
        result["position_pnl_pct"] = round(pct, 2)
    if (amount := _finite(position_pnl)) is not None:
        result["position_pnl"] = round(amount, 2)

    # 连亏
    losses = check_consecutive_losses(trades) if trades else None
    result["losses"] = losses

    # 冷却期
    cooldowns = {}
    if cooldown_codes:
        for code in cooldown_codes:
            c = check_cooldown(trades, code)
            if c and c["triggered"]:
                cooldowns[code] = c
    result["cooldowns"] = cooldowns

    # 持久化熔断状态（v1.25 复审修复）：原实现是纯函数，熔断"是否处于熔断中"
    # 完全依赖当前交易内容——追加一笔盈利交易连亏计数归零，熔断自动解除，
    # 没有任何冷却锁定；进程重启后更是一片空白。
    #
    # 本函数只**读**状态（检查语义，不产生写副作用）；写入由
    # sync_breakers() 显式调用，避免"检查即落盘"的隐式行为。
    state = load_state(state_path)
    active = _active_breakers(state)
    if active:
        result["active_breakers"] = active
        result["breaker"] = {
            "triggered": True,
            "message": "；".join(b["message"] for b in active),
        }

    triggered = [k for k, v in result.items() if isinstance(v, dict) and v.get("triggered")]
    if cooldowns:
        triggered.append("cooldowns")
    result["triggered"] = bool(triggered)
    result["all_clear"] = not triggered and result["drawdown"] is not None
    if triggered:
        labels = {"drawdown": "权益回撤", "losses": "连续亏损", "breaker": "已生效熔断", "cooldowns": "清仓冷却期"}
        result["summary"] = "保护触发：" + "、".join(labels[k] for k in triggered)
    elif result["drawdown"] is None:
        result["summary"] = "权益回撤不可用，其他保护未触发"
    else:
        result["summary"] = "保护机制全部正常"
    return result


# ═══════════════════════════════════════════════════════════════
# 熔断状态持久化（v1.25 复审修复）
# ═══════════════════════════════════════════════════════════════

STATE_FILE = "guardrails_state.json"

# 熔断冷却期（自然日）：触发后在此期间内禁止加仓
DEFAULT_BREAKER_COOLDOWN_DAYS = 10


def _state_path():
    from portfolio._file_utils import data_dir

    return data_dir() / STATE_FILE


def load_state(state_path: Path | None = None) -> dict:
    """读取保护机制状态（不存在或损坏时返回空状态）。"""
    import json

    path = state_path or _state_path()
    if not path.exists():
        return {"breakers": []}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"breakers": []}
    if not isinstance(data, dict):
        return {"breakers": []}
    data.setdefault("breakers", [])
    return data


def save_state(state: dict, state_path: Path | None = None) -> None:
    """写入保护机制状态（原子写 + 文件锁）。"""
    from portfolio._file_utils import atomic_write

    atomic_write(state_path or _state_path(), state)


def record_breaker(
    kind: str, message: str, cooldown_days: int = DEFAULT_BREAKER_COOLDOWN_DAYS, *, state_path: Path | None = None
) -> dict:
    """记录一次熔断（带冷却期），返回状态条目。

    熔断在冷却期到期前持续生效——不因后续盈利交易而自动解除。

    Args:
        kind: 熔断类型（drawdown / losses / manual）
        message: 展示文案
        cooldown_days: 冷却天数（默认 10）

    Returns:
        写入的状态条目
    """
    from datetime import datetime

    state = load_state(state_path)
    now = datetime.now()
    entry = {
        "kind": kind,
        "message": message,
        "triggered_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "until": (now + timedelta(days=cooldown_days)).strftime("%Y-%m-%d"),
        "cooldown_days": cooldown_days,
    }
    breakers = [b for b in _active_breakers(state) if b.get("kind") != kind]
    breakers.append(entry)
    state["breakers"] = breakers
    save_state(state, state_path)
    return entry


def clear_breakers(kind: str | None = None, *, state_path: Path | None = None) -> int:
    """清除熔断状态（kind=None 清除全部），返回清除条数。"""
    state = load_state(state_path)
    before = len(state.get("breakers", []))
    if kind:
        state["breakers"] = [b for b in state.get("breakers", []) if b.get("kind") != kind]
    else:
        state["breakers"] = []
    save_state(state, state_path)
    return before - len(state["breakers"])


def _active_breakers(state: dict, today: str | None = None) -> list[dict]:
    """仅过滤过期条目，查询不清理文件或修改调用方的快照。"""
    today = today or datetime.now().strftime("%Y-%m-%d")
    return [b for b in state.get("breakers", []) if not b.get("until") or b["until"] >= today]


def sync_breakers(
    trades: list[dict],
    initial_capital: Optional[float] = None,
    cooldown_days: int = DEFAULT_BREAKER_COOLDOWN_DAYS,
    *,
    state_path: Path | None = None,
) -> list[dict]:
    """根据交易记录同步熔断状态（显式写入）。

    check_protections 是纯读检查；熔断状态的落盘由本函数显式触发，
    避免"检查即写盘"的隐式副作用（会污染数据文件、让检查不可重入）。

    Args:
        trades: 交易记录
        initial_capital: 账户初始资金（回撤按权益口径）
        cooldown_days: 熔断冷却天数

    Returns:
        当前生效的熔断条目列表
    """
    dd = _equity_drawdown(trades, initial_capital)
    # review P1-25：连亏判定同时看绝对 profit 与 profit_pct——
    # 清仓链路未喂卖价时两者恒 0 会让 sync_breakers 永不落盘熔断。
    # check_consecutive_losses 内部已改为双信号判定，这里保持单一事实源。
    losses = check_consecutive_losses(trades)

    for kind, check in (("drawdown", dd), ("losses", losses)):
        if check and check.get("triggered"):
            try:
                record_breaker(kind, check.get("message", kind), cooldown_days, state_path=state_path)
            except OSError:
                pass
    return _active_breakers(load_state(state_path))


def is_trading_allowed(
    code: str, cooldown_codes: list[str] | None = None, *, state_path: Path | None = None
) -> tuple[bool, str]:
    """硬阻止接口：是否允许对该股加仓。

    与"提示型"的 check_protections 互补——本函数给出可直接用于
    拒绝加仓的结论（True = 允许，False = 阻止 + 原因）。

    Args:
        code: 待加仓的股票代码
        cooldown_codes: 需要检查冷却期的代码列表（如当前持仓/自选）

    Returns:
        (allowed, reason)
    """
    state = load_state(state_path)
    active = _active_breakers(state)
    if active:
        return False, "；".join(b["message"] for b in active)

    if cooldown_codes:
        try:
            from portfolio.trade_log import TradeLog

            log = TradeLog(state_path.with_name("trade_log.json") if state_path else None)
            trades = log.query(code=code, limit=None)
        except Exception as exc:
            log_silent_fallback("guardrails.is_trading_allowed", exc)
            trades = []
        if trades:
            c = check_cooldown(trades, code)
            if c and c.get("triggered"):
                return False, c.get("message", f"{code} 在冷却期内")
    return True, ""


__all__ = [
    "check_max_drawdown",
    "check_consecutive_losses",
    "check_cooldown",
    "check_protections",
    "load_state",
    "save_state",
    "record_breaker",
    "clear_breakers",
    "sync_breakers",
    "is_trading_allowed",
    "DEFAULT_DRAWDOWN_PCT",
    "DEFAULT_CONSECUTIVE_LOSSES",
    "DEFAULT_COOLDOWN_DAYS",
    "DEFAULT_BREAKER_COOLDOWN_DAYS",
]
