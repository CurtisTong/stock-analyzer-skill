#!/usr/bin/env python3
"""09:30 / 14:30 / 15:10 持仓类槽位的共享只读快照与条件单口径。

只读 portfolio.json（不存在时拒绝使用示例持仓）、批量取实时行情、读取可选
conditional_orders.json，产出持仓/自选/条件单触发事实。不写持仓、不代下单、
不生成交易指令。三个槽位脚本共用同一套成本线口径：

- 成本纪律线：成本 × 0.95（-5%，与 portfolio health 的 cost breakdown 同口径）
- 止损参考线：成本 × 0.92（-8%，与 health_report POSITION_STOP_LOSS_REF_PCT 同口径）
- 跳空幅度：(今开 - 昨收) / 昨收 × 100，|跳空| ≥ 3% 提示
- 尾盘日内波动：当日涨跌幅绝对值 ≥ 5% 提示

可选条件单文件 scripts/data/conditional_orders.json（不入库）：
{
  "version": 1,
  "orders": [
    {"id": "o1", "code": "sh600989", "side": "sell",
     "trigger": "lte", "price": 18.40, "qty": 500, "note": "止损观察"}
  ]
}
side 仅 buy/sell，trigger 仅 lte/gte；只评估触发事实，不执行交易。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from common import data_quality as dq, to_float
from common.utils import normalize_quote_code
from portfolio.quotes import QuoteSnapshot

logger = logging.getLogger(__name__)

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ORDERS = SCRIPTS_DIR / "data" / "conditional_orders.json"

EXIT_DATA_NOT_READY = 2
GAP_ALERT_PCT = 3.0
INTRADAY_ALERT_PCT = 5.0
COST_DISCIPLINE_PCT = -5.0
STOP_LOSS_REF_PCT = -8.0

ACCOUNT_LABELS = {"real": "实盘", "virtual": "模拟盘", "example": "示例持仓"}


class DataNotReady(RuntimeError):
    """槽位所需的真实持仓或行情尚未就绪，runner 应 exit 2 重试。"""


def _pct(value: float | None, digits: int = 2) -> float | None:
    return round(value, digits) if value is not None else None


def _round_price(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


def load_conditional_orders(path: Path | str | None = None) -> tuple[list[dict[str, Any]], str]:
    """读取并校验可选条件单文件；不存在返回 ([], "")，格式错误返回 ([], reason)。"""
    target = Path(path) if path is not None else DEFAULT_ORDERS
    if not target.exists():
        return [], ""
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [], f"conditional_orders 解析失败: {exc}"
    if not isinstance(payload, dict) or not isinstance(payload.get("orders"), list):
        return [], "conditional_orders 格式错误: 需要 {orders: [...]}"
    orders: list[dict[str, Any]] = []
    for index, item in enumerate(payload["orders"]):
        if not isinstance(item, dict):
            return [], f"conditional_orders 第 {index + 1} 条不是对象"
        code = normalize_quote_code(str(item.get("code") or ""))
        if not code:
            return [], f"conditional_orders 第 {index + 1} 条缺少 code"
        side = str(item.get("side") or "sell").lower()
        trigger = str(item.get("trigger") or "").lower()
        price = to_float(item.get("price"), default=None)
        if side not in ("buy", "sell"):
            return [], f"conditional_orders 第 {index + 1} 条 side 非法: {side}"
        if trigger not in ("lte", "gte"):
            return [], f"conditional_orders 第 {index + 1} 条 trigger 非法: {trigger}"
        if price is None or price <= 0:
            return [], f"conditional_orders 第 {index + 1} 条 price 非法"
        qty = to_float(item.get("qty"), default=None)
        if qty is not None and qty <= 0:
            return [], f"conditional_orders 第 {index + 1} 条 qty 非法"
        orders.append(
            {
                "id": str(item.get("id") or f"order_{index + 1}"),
                "code": code,
                "side": side,
                "trigger": trigger,
                "price": price,
                "qty": int(qty) if qty is not None else None,
                "note": str(item.get("note") or ""),
            }
        )
    return orders, ""


def _default_quotes(codes: list[str]) -> QuoteSnapshot:
    return QuoteSnapshot.fetch(codes, use_cache=False)


def _default_manager():
    from portfolio import PortfolioManager

    return PortfolioManager()


def collect_snapshot(
    *,
    manager_factory: Callable[[], Any] | None = None,
    quotes_fn: Callable[[list[str]], QuoteSnapshot] | None = None,
    orders_path: Path | str | None = None,
) -> dict[str, Any]:
    """读取真实持仓、行情与条件单，返回只读快照。"""
    manager = (manager_factory or _default_manager)()
    if getattr(manager, "is_example", False):
        raise DataNotReady("portfolio.json 不存在或回退示例持仓，拒绝使用示例数据")
    positions = list(manager.get_positions() or [])
    watchlist = list(manager.get_watchlist() or [])
    orders, orders_error = load_conditional_orders(orders_path)
    order_status = "error" if orders_error else ("ok" if orders else "not_configured")

    codes = list(
        dict.fromkeys(
            normalize_quote_code(str(item["code"]))
            for item in positions + watchlist + list(orders)
            if item.get("code")
        )
    )
    if not codes:
        raise DataNotReady("portfolio.json 无持仓、自选或条件单")

    raw_quotes = (quotes_fn or _default_quotes)(codes)
    if not isinstance(raw_quotes, QuoteSnapshot):
        raw_quotes = QuoteSnapshot(raw_quotes, codes)
    quality = dict(raw_quotes.quality)
    coverage = raw_quotes.coverage(positions + watchlist)
    usable_codes = [code for code in codes if dq.usable_price((raw_quotes.get(code) or {}).get("price"))]
    if not usable_codes:
        raise DataNotReady("持仓/自选行情全部缺失，等待数据就绪")

    position_rows: list[dict[str, Any]] = []
    for item in positions:
        code = normalize_quote_code(str(item["code"]))
        quote = raw_quotes.get(code) or {}
        price = to_float(quote.get("price"), default=None)
        cost = to_float(item.get("cost"), default=None)
        open_price = to_float(quote.get("open"), default=None)
        prev_close = to_float(quote.get("prev_close"), default=None)
        change_pct = to_float(quote.get("change_pct"), default=None)
        quantity = to_float(item.get("quantity"), default=None)
        usable = dq.usable_price(price) and not quote.get("is_degraded")
        gap_pct = None
        if open_price and prev_close and prev_close > 0:
            gap_pct = _pct((open_price - prev_close) / prev_close * 100)
        pnl_pct = _pct((price / cost - 1) * 100) if usable and cost and cost > 0 else None
        stop_line = _round_price(cost * (1 + STOP_LOSS_REF_PCT / 100)) if cost and cost > 0 else None
        discipline_line = _round_price(cost * (1 + COST_DISCIPLINE_PCT / 100)) if cost and cost > 0 else None
        market_value = price * quantity if usable and quantity else None
        position_rows.append(
            {
                "code": code,
                "name": item.get("name") or quote.get("name") or "",
                "quantity": int(quantity) if quantity is not None else None,
                "cost": cost,
                "price": price if usable else None,
                "prev_close": prev_close,
                "open": open_price,
                "change_pct": change_pct,
                "gap_pct": gap_pct,
                "pnl_pct": pnl_pct,
                "market_value": _pct(market_value, 2) if market_value is not None else None,
                "stop_loss_line": stop_line,
                "cost_discipline_line": discipline_line,
                "quote_ok": bool(usable),
                "quote_degraded": bool(quote.get("is_degraded")),
                "source": quote.get("source") or "",
                "fetch_time": quote.get("fetch_time") or "",
            }
        )

    watch_rows: list[dict[str, Any]] = []
    for item in watchlist:
        code = normalize_quote_code(str(item["code"]))
        quote = raw_quotes.get(code) or {}
        price = to_float(quote.get("price"), default=None)
        usable = dq.usable_price(price) and not quote.get("is_degraded")
        target_buy = to_float(item.get("target_buy"), default=None)
        target_sell = to_float(item.get("target_sell"), default=None)
        watch_rows.append(
            {
                "code": code,
                "name": item.get("name") or quote.get("name") or "",
                "price": price if usable else None,
                "target_buy": target_buy,
                "target_sell": target_sell,
                "reached_buy": bool(usable and target_buy and target_buy > 0 and price <= target_buy),
                "reached_sell": bool(usable and target_sell and target_sell > 0 and price >= target_sell),
                "quote_ok": bool(usable),
            }
        )

    evaluated_orders: list[dict[str, Any]] = []
    triggered_orders: list[dict[str, Any]] = []
    for order in orders:
        quote = raw_quotes.get(order["code"]) or {}
        price = to_float(quote.get("price"), default=None)
        usable = dq.usable_price(price) and not quote.get("is_degraded")
        triggered = False
        if usable:
            triggered = price <= order["price"] if order["trigger"] == "lte" else price >= order["price"]
        row = {**order, "current_price": price if usable else None, "triggered": bool(triggered)}
        evaluated_orders.append(row)
        if triggered:
            triggered_orders.append(row)

    if orders_error:
        quality["conditional_orders_error"] = orders_error
    return {
        "account_type": "virtual" if getattr(manager, "is_virtual", False) else "real",
        "account_label": "模拟盘" if getattr(manager, "is_virtual", False) else "实盘",
        "positions": position_rows,
        "watchlist": watch_rows,
        "condition_orders": evaluated_orders,
        "triggered_orders": triggered_orders,
        "conditional_orders_status": order_status,
        "conditional_orders_error": orders_error,
        "data_quality": quality,
        "quote_coverage": coverage,
    }


def _order_message(order: dict[str, Any]) -> str:
    side = "买入" if order["side"] == "buy" else "卖出"
    relation = "≤" if order["trigger"] == "lte" else "≥"
    qty = f" {order['qty']} 股" if order.get("qty") else ""
    return (
        f"条件单 {order['id']} 触发：{order['code']} {side}{qty} "
        f"触发价 {relation} {order['price']}，现价 {order['current_price']}"
    )


def _position_flags(row: dict[str, Any]) -> list[tuple[str, str]]:
    """返回 (kind, message) 列表，供各槽位按自己的关注点筛选。"""
    if not row.get("quote_ok"):
        return [("quote_missing", f"{row['code']} {row['name']} 报价缺失或降级，待核实")]
    flags: list[tuple[str, str]] = []
    pnl = row.get("pnl_pct")
    if pnl is not None:
        if pnl <= STOP_LOSS_REF_PCT:
            flags.append(
                (
                    "stop_loss",
                    f"{row['code']} {row['name']} 浮亏 {pnl:+.2f}%，触及止损参考线（{STOP_LOSS_REF_PCT:.0f}%）",
                )
            )
        elif pnl <= COST_DISCIPLINE_PCT:
            flags.append(
                (
                    "cost_discipline",
                    f"{row['code']} {row['name']} 浮亏 {pnl:+.2f}%，低于成本纪律线（{COST_DISCIPLINE_PCT:.0f}%）",
                )
            )
    return flags


def gap_alerts(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for row in snapshot["positions"]:
        if row.get("quote_ok") and row.get("gap_pct") is not None and abs(row["gap_pct"]) >= GAP_ALERT_PCT:
            direction = "高开" if row["gap_pct"] > 0 else "低开"
            alerts.append(
                {
                    "kind": "gap",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 跳空{direction} {row['gap_pct']:+.2f}%",
                }
            )
        for kind, message in _position_flags(row):
            alerts.append({"kind": kind, "code": row["code"], "message": message})
    for row in snapshot["watchlist"]:
        if row["reached_buy"]:
            alerts.append(
                {
                    "kind": "watch_buy",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 到达目标买入价 {row['target_buy']}（现价 {row['price']}）",
                }
            )
        if row["reached_sell"]:
            alerts.append(
                {
                    "kind": "watch_sell",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 到达目标卖出价 {row['target_sell']}（现价 {row['price']}）",
                }
            )
    for order in snapshot["triggered_orders"]:
        alerts.append({"kind": "order", "code": order["code"], "message": _order_message(order)})
    return alerts


def tail_alerts(snapshot: dict[str, Any]) -> list[dict[str, str]]:
    alerts: list[dict[str, str]] = []
    for row in snapshot["positions"]:
        if row.get("quote_ok"):
            change = row.get("change_pct")
            if change is not None and abs(change) >= INTRADAY_ALERT_PCT:
                alerts.append(
                    {
                        "kind": "intraday_move",
                        "code": row["code"],
                        "message": f"{row['code']} {row['name']} 当日涨跌 {change:+.2f}%，波动达到复核阈值",
                    }
                )
            distance = None
            if row.get("stop_loss_line") and row.get("price"):
                distance = round((row["price"] - row["stop_loss_line"]) / row["price"] * 100, 2)
            if distance is not None and distance <= 3:
                alerts.append(
                    {
                        "kind": "near_stop",
                        "code": row["code"],
                        "message": f"{row['code']} {row['name']} 距止损参考线 {row['stop_loss_line']} 仅 {distance:.2f}%",
                    }
                )
        for kind, message in _position_flags(row):
            alerts.append({"kind": kind, "code": row["code"], "message": message})
    for row in snapshot["watchlist"]:
        if row["reached_buy"]:
            alerts.append(
                {
                    "kind": "watch_buy",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 到达目标买入价 {row['target_buy']}（现价 {row['price']}）",
                }
            )
        if row["reached_sell"]:
            alerts.append(
                {
                    "kind": "watch_sell",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 到达目标卖出价 {row['target_sell']}（现价 {row['price']}）",
                }
            )
    for order in snapshot["triggered_orders"]:
        alerts.append({"kind": "order", "code": order["code"], "message": _order_message(order)})
    return alerts


def stop_rows(snapshot: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    rows: list[dict[str, Any]] = []
    alerts: list[dict[str, str]] = []
    for row in snapshot["positions"]:
        status = "normal"
        if not row.get("quote_ok"):
            status = "quote_missing"
        elif row.get("pnl_pct") is not None and row["pnl_pct"] <= STOP_LOSS_REF_PCT:
            status = "stop_loss"
        elif row.get("pnl_pct") is not None and row["pnl_pct"] <= COST_DISCIPLINE_PCT:
            status = "cost_discipline"
        rows.append({**row, "status": status})
        if status == "quote_missing":
            alerts.append(
                {
                    "kind": "quote_missing",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 报价缺失或降级，无法完成止损复核",
                }
            )
        elif status == "stop_loss":
            alerts.append(
                {
                    "kind": "stop_loss",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 浮亏 {row['pnl_pct']:+.2f}%，触发止损参考线 {row['stop_loss_line']}",
                }
            )
        elif status == "cost_discipline":
            alerts.append(
                {
                    "kind": "cost_discipline",
                    "code": row["code"],
                    "message": f"{row['code']} {row['name']} 浮亏 {row['pnl_pct']:+.2f}%，低于成本纪律线 {row['cost_discipline_line']}",
                }
            )
    for order in snapshot["triggered_orders"]:
        alerts.append({"kind": "order", "code": order["code"], "message": _order_message(order)})
    return rows, alerts


def _fmt(value: Any, suffix: str = "") -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:+.2f}{suffix}" if suffix in ("%",) else f"{value:.2f}{suffix}"
    return f"{value}{suffix}"


def render_markdown(
    record: dict[str, Any], *, title: str, columns: str, rows: list[str], alerts: list[dict[str, Any]]
) -> str:
    dq_header = dq.render_header(record.get("data_quality"))
    lines = [
        dq_header,
        f"# {title}（{record.get('target_date') or record.get('generated_at', '')[:10]}）",
        f"> 生成时间：{record.get('generated_at')} | 账户：{record.get('account_label', '实盘')} | 来源：{record.get('source', '')}",
        "",
        columns,
    ]
    lines.extend(rows or ["| 暂无数据 |"])
    lines.extend(["", "## 触发/复核清单"])
    if alerts:
        lines.extend(f"- {item['message']}" for item in alerts)
    else:
        lines.append("- 无触发项")
    orders_status = record.get("conditional_orders_status")
    if orders_status == "not_configured":
        lines.append("- 条件单：未配置 `scripts/data/conditional_orders.json`（可选）")
    elif orders_status == "error":
        lines.append(f"- 条件单：配置错误，未评估（{record.get('conditional_orders_error')}）")
    else:
        lines.append(
            f"- 条件单：已评估 {len(record.get('condition_orders') or [])} 条，触发 {len(record.get('triggered_orders') or [])} 条"
        )
    breadth = record.get("breadth")
    if isinstance(breadth, dict) and breadth:
        degraded = breadth.get("_degraded_reason") or ""
        if breadth.get("up_count") is not None:
            lines.append(
                f"- 市场宽度：上涨 {breadth.get('up_count')} / 下跌 {breadth.get('down_count')}，"
                f"涨停 {breadth.get('limit_up_count')} / 跌停 {breadth.get('limit_down_count')}"
                + (f"（降级：{degraded}）" if degraded else "")
            )
        else:
            lines.append(f"- 市场宽度不可用：{degraded or '上游未返回有效数据'}")
    elif record.get("breadth_error"):
        lines.append(f"- 市场宽度不可用：{record.get('breadth_error')}")
    lines.extend(
        [
            "",
            "> 仅作数据汇总与风险复核参考，不构成交易指令或投资建议；不自动下单、不修改持仓。",
            "> AI 辅助生成，仅供参考，不构成投资建议。",
        ]
    )
    return "\n".join(lines)


def write_outputs(record: dict[str, Any], output_json: Path, output_md: Path) -> None:
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_md.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_json.with_suffix(output_json.suffix + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output_json)
    tmp_md = output_md.with_suffix(output_md.suffix + ".tmp")
    tmp_md.write_text(record["markdown"] + "\n", encoding="utf-8")
    tmp_md.replace(output_md)


def reject_historical_target_date(slot: str, generated: datetime) -> None:
    import os

    target_date = os.environ.get("TARGET_DATE", "")
    if target_date and target_date != generated.date().isoformat():
        raise ValueError(
            f"{slot} 不支持历史日回补：TARGET_DATE={target_date} 与当前日 {generated.date().isoformat()} 不一致"
        )


def position_table(rows: list[dict[str, Any]]) -> list[str]:
    lines = []
    for row in rows:
        state = "正常"
        if not row.get("quote_ok"):
            state = "报价待核实"
        elif row.get("pnl_pct") is not None and row["pnl_pct"] <= STOP_LOSS_REF_PCT:
            state = "触发止损参考线"
        elif row.get("pnl_pct") is not None and row["pnl_pct"] <= COST_DISCIPLINE_PCT:
            state = "低于成本纪律线"
        lines.append(
            f"| {row['code']} | {row['name']} | {_fmt(row.get('price'))} | {_fmt(row.get('prev_close'))} | "
            f"{_fmt(row.get('open'))} | {_fmt(row.get('gap_pct'), '%')} | {_fmt(row.get('change_pct'), '%')} | "
            f"{_fmt(row.get('cost'))} | {_fmt(row.get('pnl_pct'), '%')} | {state} |"
        )
    return lines


POSITION_HEADER = "| 代码 | 名称 | 现价 | 昨收 | 开盘 | 跳空 | 当日涨跌 | 成本 | 盈亏 | 状态 |\n|---|---|---|---|---|---|---|---|---|---|"
