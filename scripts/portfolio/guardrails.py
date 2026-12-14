"""组合保护机制三件套（v1.24.0，Freqtrade Protections 的 A 股化）。

- 回撤熔断（MaxDrawdown）：组合清仓利润曲线峰谷回撤超阈值 → 停止加仓
- 连亏熔断（StoplossGuard）：连续 N 笔亏损 → 冷却期停手
- 冷却期（CooldownPeriod）：同票清仓后 N 个自然日内不再入场

数据来自 TradeLog（清仓记录）+ 当前持仓估值（回撤口径近似）。
纯函数可单独测试；check_protections 聚合输出供 /portfolio 渲染。
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional
from common.exceptions.silent_fallback import log_silent_fallback

# 默认阈值（Freqtrade 经验值 A 股化）
DEFAULT_DRAWDOWN_PCT = 15.0  # 累计利润曲线回撤 15% 熔断
DEFAULT_CONSECUTIVE_LOSSES = 3  # 连亏 3 笔熔断
DEFAULT_COOLDOWN_DAYS = 10  # 同票清仓后 10 个自然日冷却


def _sort_trades_newest_first(trades: list[dict]) -> list[dict]:
    """按卖出日期排序，最新在前。

    TradeLog.query() 返回的是降序（最新在前，trade_log.py:196），而
    本模块原实现用 reversed() 假设升序——同一批交易在两种顺序下结论相反
    （连亏计数 2 vs 0、冷却期取到最老的一笔）。这里统一按日期降序，
    不依赖调用方的顺序约定。
    """
    return sorted(trades, key=lambda t: t.get("sell_date", "") or "", reverse=True)


def check_max_drawdown(
    equity_points: list[float],
    threshold_pct: float = DEFAULT_DRAWDOWN_PCT,
) -> Optional[dict]:
    """回撤熔断：从权益序列峰谷计算当前回撤。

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
            f"累计利润回撤 {max_dd:.1f}% ≥ 阈值 {threshold_pct}%"
            if triggered
            else f"累计利润回撤 {max_dd:.1f}%（未触发，阈值 {threshold_pct}%）"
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


# 这些 reason 代表"真正清仓"，只有它们才进入冷却期/连亏熔断语义。
# review P1（2026-11-27）：部分减仓（partial_reduce）此前被当成清仓——
# reduce_position 在传了 sell_price 时会落一条 partial_reduce 记录，
# check_cooldown 只按 code 取最近一笔、不过滤 reason，于是"减了半仓"
# 会让该票进入 10 天冷却、加仓被硬阻止（Web 减仓表单本身就提供卖价输入）。
FULL_EXIT_REASONS = frozenset({"manual", "reduce_to_zero", "web_remove"})
EXIT_EXCLUDED_REASONS = frozenset({"partial_reduce"})


def _is_full_exit(trade: dict) -> bool:
    """该笔交易是否代表"清仓"（而非部分减仓）。"""
    reason = str(trade.get("reason") or "")
    if reason in EXIT_EXCLUDED_REASONS:
        return False
    # 兼容旧记录（无 reason 字段）：历史上只记清仓，视为清仓
    return reason in FULL_EXIT_REASONS or reason == ""


def check_consecutive_losses(
    trades: list[dict],
    n: int = DEFAULT_CONSECUTIVE_LOSSES,
) -> Optional[dict]:
    """连亏熔断：最近连续亏损笔数（按时间序，最新在末尾）。

    只统计**清仓**记录；部分减仓不计入连亏（它不是一次完整的交易了结）。
    """
    if not trades:
        return None
    recent = 0
    for t in _sort_trades_newest_first(trades):
        if not _is_full_exit(t):
            continue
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
        if t.get("code") != code:
            continue
        # review P1：部分减仓不触发冷却期（否则减仓 10 天内无法加仓）
        if not _is_full_exit(t):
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


def build_equity_curve(
    trades: list[dict],
    initial_capital: Optional[float] = None,
    position_pnl_amount: Optional[float] = None,
) -> list[float]:
    """构造权益曲线（时间顺序，绝对金额口径）。

    P0-3（2026-11-27 审查）：曲线**必须先以交易前的初始权益作为 t0 点**。
    原实现只 append「初始资金 + 逐笔累计利润」，首点是"第一笔平仓之后"的权益，
    峰值因此被低估——初始 10 万、先亏 -2 万再亏 -5 万时峰值取到 8 万而不是 10 万，
    真实 25% 的回撤被算成 6.25%，回撤熔断在"开局连亏、尚未创出利润新高"这个
    最危险的区间里静默不触发。这是本仓库风控链路上最贵的一处口径错误。

    Args:
        trades: 交易记录（内部按 sell_date 升序，不依赖调用方顺序）
        initial_capital: 账户初始资金；缺失时退化为累计利润口径（仅向后兼容）
        position_pnl_amount: 当前持仓浮动盈亏**金额**（不是百分比）；并入后
            曲线末端才是账户真实权益，持仓浮亏才看得到回撤

    Returns:
        权益序列。有 initial_capital 时首元素恒为该值（t0）。
    """
    ordered = sorted(trades or [], key=lambda t: t.get("sell_date", "") or "")
    equity: list[float] = []
    if initial_capital:
        equity.append(float(initial_capital))  # t0：任何交易发生之前的权益
    acc = 0.0
    for t in ordered:
        acc += t.get("profit", 0.0) or 0.0
        equity.append((initial_capital + acc) if initial_capital else acc)
    if position_pnl_amount is not None:
        unrlz = float(position_pnl_amount)
        if initial_capital:
            equity.append(initial_capital + acc + unrlz)
        else:
            # 无初始资金时无法折算成金额，用累计利润 + 未实现盈亏近似
            equity.append(acc + unrlz)
    return equity


def check_protections(
    trades: list[dict],
    position_pnl_pct: Optional[float] = None,
    cooldown_codes: Optional[list[str]] = None,
    initial_capital: Optional[float] = None,
    position_cost: Optional[float] = None,
    drawdown_enabled: bool = True,
    state_path=None,
) -> dict:
    """聚合三件套检查（供 portfolio health 渲染）。

    Args:
        trades: TradeLog records 列表（顺序不限，内部按 sell_date 排序）
        position_pnl_pct: 当前持仓整体盈亏%（并入回撤视角，简单口径）
        cooldown_codes: 需要检查冷却期的代码列表（如持仓/自选）
        initial_capital: 账户初始资金（回撤按权益口径计算时需要；
            缺省时退化为累计利润口径）
        position_cost: 当前持仓总成本（元）。浮动盈亏金额 = position_cost × pct/100。
            review P1（2026-11-27）：原实现用 initial_capital × pct 折算浮亏金额，
            而 pct 是"相对持仓成本"的比例——持仓只占总资产一半时浮亏会被放大 2 倍，
            报告端因此误报"回撤熔断已触发"（与写盘路径不一致）。
        drawdown_enabled: 是否启用回撤熔断检查。review P1-11（2026-11-30）：
            报告侧拿不到 total_assets 时，权益曲线退化为"累计清仓利润 + 浮亏"，
            一笔盈利清仓 + 当前浮亏就会算出 260% 的假回撤并建议暂停加仓。
            调用方在权益口径不可用时应传 False——此时 drawdown 恒为 None，
            连亏/冷却期两种保护不受影响（纯函数语义保持不变）。

    Returns:
        {"drawdown": ..., "losses": ..., "cooldowns": {...},
         "all_clear": bool, "summary": str}
    """
    result: dict = {}

    # 回撤：权益曲线（初始资金 + 累计清仓利润 + 当前持仓浮动盈亏）。
    # P0-3：曲线首点必须是交易前的初始权益（见 build_equity_curve）。
    if drawdown_enabled:
        pnl_amount: Optional[float] = None
        if position_pnl_pct is not None:
            base = position_cost if position_cost else initial_capital
            if base:
                pnl_amount = float(base) * float(position_pnl_pct) / 100.0
        equity = build_equity_curve(trades, initial_capital, pnl_amount)
        dd = check_max_drawdown(equity) if equity else None
        result["drawdown"] = dd
    else:
        # 权益口径不可用：显式置空，由报告侧输出"缺少 total_assets，无法计算权益回撤"
        result["drawdown"] = None
        result["drawdown_unavailable"] = "missing_equity_basis"
    if position_pnl_pct is not None:
        result["position_pnl_pct"] = round(position_pnl_pct, 2)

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
    result["all_clear"] = not triggered
    if triggered:
        result["summary"] = "保护触发: " + "、".join(triggered) + "（建议暂停加仓并复核仓位）"
    else:
        result["summary"] = "保护机制全部正常"
    return result


# ═══════════════════════════════════════════════════════════════
# 熔断状态持久化（v1.25 复审修复）
# ═══════════════════════════════════════════════════════════════

STATE_FILE = "guardrails_state.json"

# 熔断冷却期（自然日）：触发后在此期间内禁止加仓
DEFAULT_BREAKER_COOLDOWN_DAYS = 10


def account_initial_capital(data: dict) -> tuple[Optional[float], str]:
    """账户期初权益：显式 initial_capital 优先，旧账户兼容 total_assets。"""
    for key in ("initial_capital", "total_assets"):
        try:
            value = data.get(key)
            if value is None or isinstance(value, bool):
                continue
            number = float(value)
            if math.isfinite(number) and number > 0:
                return number, key
        except (TypeError, ValueError, OverflowError, AttributeError):
            continue
    return None, "missing"


def _state_path():
    from portfolio._file_utils import data_dir

    return data_dir() / STATE_FILE


def load_state(state_path=None) -> dict:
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


def save_state(state: dict, state_path=None) -> None:
    """写入保护机制状态（原子写 + 文件锁）。"""
    from portfolio._file_utils import atomic_write

    atomic_write(state_path or _state_path(), state)


def record_breaker(
    kind: str, message: str, cooldown_days: int = DEFAULT_BREAKER_COOLDOWN_DAYS, *, state_path=None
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
    breakers = [b for b in state.get("breakers", []) if b.get("kind") != kind]
    breakers.append(entry)
    state["breakers"] = breakers
    save_state(state, state_path)
    return entry


def clear_breakers(kind: str | None = None, *, state_path=None) -> int:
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
    """返回仍在冷却期内的熔断条目（已过期的自动清理）。"""
    from datetime import datetime

    today = today or datetime.now().strftime("%Y-%m-%d")
    active = []
    expired = []
    for b in state.get("breakers", []):
        until = b.get("until", "")
        if until and until < today:
            expired.append(b)
        else:
            active.append(b)
    if expired:
        # 顺手清理过期条目
        state["breakers"] = active
        try:
            save_state(state)
        except OSError:
            pass
    return active


def sync_breakers(
    trades: list[dict],
    initial_capital: Optional[float] = None,
    cooldown_days: int = DEFAULT_BREAKER_COOLDOWN_DAYS,
    *,
    state_path=None,
) -> list[dict]:
    """根据交易记录同步熔断状态（显式写入）。

    check_protections 是纯读检查；熔断状态的落盘由本函数显式触发，
    避免"检查即写盘"的隐式副作用（会污染数据文件、让检查不可重入）。

    review P1-11（2026-11-30）：**没有 ``initial_capital`` 时不落盘回撤熔断**。
    缺 total_assets 时权益曲线退化为"累计清仓利润"，一笔盈利清仓后回撤可被
    放大到数百个百分点，写侧落盘的假熔断会硬阻止后续加仓（报告侧已同步禁用）。
    连亏熔断不依赖权益口径，仍然照常落盘。

    Args:
        trades: 交易记录
        initial_capital: 账户初始资金（回撤按权益口径）
        cooldown_days: 熔断冷却天数

    Returns:
        当前生效的熔断条目列表
    """
    if not trades:
        return []
    # P0-3：与 check_protections 共用同一曲线构造（含 t0 初始权益点），
    # 否则"检查说触发了、落盘说没触发"两套口径会继续分叉。
    # P1-11：无 initial_capital 时曲线是利润口径，不代表账户权益——不据此落盘熔断。
    dd = None
    if initial_capital:
        equity = build_equity_curve(trades, initial_capital)
        dd = check_max_drawdown(equity) if equity else None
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
    code: str, cooldown_codes: list[str] | None = None, *, state_path=None, trades: list[dict] | None = None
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
            if trades is None:
                from portfolio.trade_log import TradeLog

                trades = TradeLog().query()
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
