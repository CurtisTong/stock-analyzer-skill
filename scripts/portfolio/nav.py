"""仅从显式指定的本地 JSON 回放现金账户。期初为收盘快照，每日事件按输入次序入账。"""

import argparse
import json
import math
from datetime import date, timedelta
from decimal import Decimal, DecimalException, localcontext
from pathlib import Path
from typing import Any

from common import data_quality as dq
from common.cli_base import emit_error
from common.utils import normalize_quote_code
from common.validators import STOCK_CODE_PATTERN
from dev.clock import market_now

BASIS = (
    "期初收盘净值为 1。日初先出入金，其余事件按录入顺序结算，逐日按未复权收盘价估值。"
    "日收益率 = 当日权益 /（前日权益 + 日初净入金）− 1，净值按日连乘，回撤按历史净值峰值计算。"
    "分红按税前总额入账，手续费和税费计入损益。"
)
LIMITATION = "仅核对输入区间和所报流水，工作日休市由输入声明，未与券商或交易日历核验。仅供核账，不构成投资建议。"
EVENT_FIELDS = {
    "deposit": {"amount"},
    "withdraw": {"amount"},
    "buy": {"code", "quantity", "price"},
    "sell": {"code", "quantity", "price"},
    "dividend": {"code", "amount"},
    "expense": set(),
}
ZERO = Decimal(0)


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"JSON 字段重复 {key!r}")
        obj[key] = value
    return obj


def _fields(obj: Any, required: set[str], optional: tuple[str, ...] = ()) -> None:
    if not isinstance(obj, dict):
        raise ValueError("应为 JSON 对象")
    missing = required - obj.keys()
    if missing:
        raise ValueError(f"缺少字段 {sorted(missing)}")
    unknown = obj.keys() - required - set(optional)
    if unknown:
        raise ValueError(f"不支持的字段 {sorted(unknown)}")


def _number(value: Any, name: str, *, zero: bool = False) -> Decimal:
    if type(value) not in (int, Decimal):
        raise ValueError(f"{name} 必须是数字")
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0 or (not zero and not amount):
        raise ValueError(f"{name} 必须是有限{'非负数' if zero else '正数'}")
    if amount >= 10**12 or amount != amount.quantize(Decimal("0.0001")):
        raise ValueError(f"{name} 超出范围或精度，要求小于万亿且最多四位小数")
    return amount


def _quantity(value: Any) -> int:
    if type(value) is not int or not 0 < value < 10**12:
        raise ValueError("quantity 必须为小于万亿的正整数")
    return value


def _date(value: Any, as_of: date) -> date:
    if not isinstance(value, str):
        raise ValueError("日期应为 YYYY-MM-DD")
    day = date.fromisoformat(value)
    if day.isoformat() != value or day > as_of or day.weekday() >= 5:
        raise ValueError(f"日期 {value!r} 格式错误、在未来或为周末")
    return day


def _code(value: Any) -> str:
    if not isinstance(value, str) or not value.isascii() or not STOCK_CODE_PATTERN.fullmatch(value):
        raise ValueError("证券代码无效")
    code = normalize_quote_code(value)
    if len(code) != 8 or (len(value) == 8 and code != value.lower()):
        raise ValueError(f"证券代码 {value} 缺少市场或市场不符")
    return code


def _by_code(value: Any) -> dict:
    if not isinstance(value, dict):
        raise ValueError("持仓或收盘价应为按证券代码索引的对象")
    result = {}
    for key, item in value.items():
        code = _code(key)
        if code in result:
            raise ValueError(f"证券代码重复 {code}")
        result[code] = item
    return result


def _snapshot(day: date, cash: Decimal, shares: dict[str, int], closes: dict) -> dict:
    missing = shares.keys() - closes.keys()
    if missing:
        raise ValueError(f"缺少持仓未复权收盘价 {sorted(missing)}")
    prices = {code: _number(value, f"{code} 收盘价") for code, value in closes.items()}
    positions = {}
    value = ZERO
    for code, qty in shares.items():
        market_value = qty * prices[code]
        positions[code] = {"quantity": qty, "close": prices[code], "market_value": market_value}
        value += market_value
    return {
        "date": day.isoformat(),
        "cash": cash,
        "positions": positions,
        "market_value": value,
        "equity": cash + value,
    }


def _settle(events: Any, cash: Decimal, shares: dict[str, int], seen: set[str]) -> tuple[Decimal, dict]:
    if not isinstance(events, list):
        raise ValueError("events 必须是数组，无发生额请显式提供空数组")
    amounts = dict.fromkeys(("deposits", "withdrawals", "dividends", "fees", "taxes", "buys", "sells"), ZERO)
    started = False
    for i, event in enumerate(events, 1):
        kind = event.get("type") if isinstance(event, dict) else None
        if not isinstance(kind, str) or kind not in EVENT_FIELDS:
            raise ValueError(f"第 {i} 笔事件类型无效")
        _fields(event, {"type", "id", "fee", "tax"} | EVENT_FIELDS[kind])
        identity = event["id"]
        if not isinstance(identity, str) or not identity.strip() or identity != identity.strip() or identity in seen:
            raise ValueError(f"第 {i} 笔事件编号为空、无效或重复")
        seen.add(identity)
        fee = _number(event["fee"], "fee", zero=True)
        tax = _number(event["tax"], "tax", zero=True)
        amounts["fees"] += fee
        amounts["taxes"] += tax
        external = kind in ("deposit", "withdraw")
        if external and started:
            raise ValueError("出入金必须全部列在日初")
        started = not external
        if external:
            value = _number(event["amount"], "amount")
            amounts["deposits" if kind == "deposit" else "withdrawals"] += value
            cash += value if kind == "deposit" else -value
        elif kind == "expense":
            if fee + tax == 0:
                raise ValueError("独立费用事件须有手续费或税费")
        elif kind == "dividend":
            code = _code(event["code"])
            if code not in shares:
                raise ValueError(f"分红缺少对应持仓 {code}")
            value = _number(event["amount"], "amount")
            amounts["dividends"] += value
            cash += value
        else:
            code = _code(event["code"])
            qty = _quantity(event["quantity"])
            value = _number(event["price"], "price") * qty
            held = shares.get(code, 0)
            if kind == "buy":
                amounts["buys"] += value
                cash -= value
                shares[code] = held + qty
            else:
                if qty > held:
                    raise ValueError(f"卖超 {code}，持有 {held}，卖出 {qty}")
                amounts["sells"] += value
                cash += value
                if qty == held:
                    del shares[code]
                else:
                    shares[code] = held - qty
        cash -= fee + tax
        if cash < 0:
            raise ValueError(f"第 {i} 笔事件结算后现金不足")
    amounts["net_flow"] = amounts["deposits"] - amounts["withdrawals"]
    return cash, amounts


def _replay(data: dict, virtual: bool, as_of: date) -> dict:
    _fields(data, {"account", "price_basis", "opening", "days"}, ("non_trading_days",))
    expected = "virtual" if virtual else "real"
    if data["account"] != expected:
        raise ValueError(f"账户类型与命令不符，要求 account={expected}")
    if data["price_basis"] != "unadjusted":
        raise ValueError("仅支持未复权价格 unadjusted")
    initial = data["opening"]
    _fields(initial, {"date", "cash", "positions"})
    previous = _date(initial["date"], as_of)
    cash = _number(initial["cash"], "期初现金", zero=True)
    shares, closes = {}, {}
    for code, position in _by_code(initial["positions"]).items():
        _fields(position, {"quantity", "close"})
        shares[code] = _quantity(position["quantity"])
        closes[code] = position["close"]
    opening = _snapshot(previous, cash, shares, closes)
    equity = opening["equity"]
    if not isinstance(data["days"], list) or not data["days"]:
        raise ValueError("days 至少需要一个估值日")
    holidays = data.get("non_trading_days", [])
    if not isinstance(holidays, list):
        raise ValueError("non_trading_days 必须是工作日休市日期数组")
    skipped = {_date(d, as_of) for d in holidays}
    if len(skipped) != len(holidays):
        raise ValueError("休市日重复")

    daily = []
    seen: set[str] = set()
    nav = peak = Decimal(1)
    maximum = ZERO
    for i, row in enumerate(data["days"], 1):
        try:
            _fields(row, {"date", "events", "closes"})
            day = _date(row["date"], as_of)
            if day <= previous or day in skipped:
                raise ValueError("估值日重复、倒序或与休市日冲突")
            cursor = previous + timedelta(days=1)
            while cursor < day:
                if cursor.weekday() < 5:
                    if cursor not in skipped:
                        raise ValueError(f"缺少 {cursor} 的估值，若休市请列入 non_trading_days")
                    skipped.remove(cursor)
                cursor += timedelta(days=1)
            cash, amounts = _settle(row["events"], cash, shares, seen)
            point = _snapshot(day, cash, shares, _by_code(row["closes"]))
            base = equity + amounts["net_flow"]
            equity = point["equity"]
            if base <= 0 or equity <= 0:
                raise ValueError("日初收益基数和收盘权益必须为正，无法连续计算净值")
            pnl = equity - base
            nav = nav * equity / base
            peak = max(peak, nav)
            drawdown = (peak - nav) / peak * 100
            maximum = max(maximum, drawdown)
            point.update(amounts, pnl=pnl, return_pct=pnl / base * 100, nav=nav, drawdown_pct=drawdown)
            daily.append(point)
            previous = day
        except ValueError as exc:
            raise ValueError(f"第 {i} 个估值日，{exc}") from exc
    if skipped:
        raise ValueError("存在区间外或与期初重叠的休市日")
    totals = {key: sum(row[key] for row in daily) for key in ("net_flow", "pnl", "fees", "taxes", "dividends")}
    summary = dict(totals, final_equity=equity, final_nav=nav, return_pct=(nav - 1) * 100, max_drawdown_pct=maximum)
    return {
        "account": "模拟盘" if virtual else "实盘",
        "account_type": expected,
        "price_basis": data["price_basis"],
        "non_trading_days": holidays,
        "basis": BASIS,
        "opening": dict(opening, nav=1),
        "daily": daily,
        "summary": summary,
        "limitations": [LIMITATION],
        "conclusions_allowed": False,
    }


def _output(value: Any, key: str = "") -> Any:
    if isinstance(value, dict):
        return {k: _output(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_output(v) for v in value]
    if isinstance(value, Decimal):
        number = float(value)
        if not math.isfinite(number) or (value and not number):
            raise ValueError(f"{key} 超出输出数值范围")
        if key.endswith(("nav", "_pct")):
            return number
        if Decimal(str(number)) != value:
            raise ValueError(f"{key} 金额超出可精确输出范围")
        return number
    return value


def nav_review(path: str | Path, *, virtual: bool = False, as_of: date | None = None) -> dict:
    """只读指定文件。任何一日校验失败则拒绝整个区间，不输出部分曲线。"""
    if as_of is None:
        now = market_now()
        as_of = now.date() if now.hour >= 15 else now.date() - timedelta(days=1)
    source = Path(path)
    if not source.is_file():
        raise ValueError("--input 必须是可读的本地 JSON 文件")
    try:
        with localcontext() as context:
            context.prec = 50
            data = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique, parse_float=Decimal)
            report = _output(_replay(data, virtual, as_of))
    except (DecimalException, OverflowError, RecursionError) as exc:
        raise ValueError("输入数值或嵌套层数超出范围") from exc
    sources = {domain: "用户提供的本地 JSON" for domain in ("opening", "daily")}
    result = dq.envelope(
        report,
        required=list(sources),
        events={domain: [] for domain in sources},
        reported_sources=sources,
        data_time=report["daily"][-1]["date"],
    )
    # 输入完整只表示可以核账，不能据此给出投资判断。
    result["data_quality"]["conclusions_allowed"] = result["conclusions_allowed"]
    result["disclaimer"] = LIMITATION
    return result


def format_nav(report: dict) -> str:
    opening, summary = report["opening"], report["summary"]
    lines = [
        dq.render_header(report["data_quality"]),
        f"{report['account']} · 历史净值回放（元） · 用户提供的本地 JSON",
        report["basis"],
        f"期初 {opening['date']}  现金 {opening['cash']:,.4f}  市值 {opening['market_value']:,.4f}  权益 {opening['equity']:,.4f}",
        "日期  现金  持仓市值  权益  净入金  分红  手续费  税费  当日损益  日收益率  净值  回撤",
    ]
    for row in report["daily"]:
        amounts = ("cash", "market_value", "equity", "net_flow", "dividends", "fees", "taxes", "pnl")
        values = "  ".join(f"{row[k]:,.4f}" for k in amounts)
        lines.append(
            f"{row['date']}  {values}  {row['return_pct']:+.4f}%  {row['nav']:.8f}  {row['drawdown_pct']:.4f}%"
        )
    lines.append(
        f"累计损益 {summary['pnl']:+,.4f} 元  累计收益率 {summary['return_pct']:+.4f}%  最大回撤 {summary['max_drawdown_pct']:.4f}%"
    )
    return "\n".join(lines + report["limitations"])


def run_nav(args: argparse.Namespace) -> None:
    json_output = getattr(args, "json_output", False)
    try:
        report = nav_review(args.input, virtual=args.virtual)
    except (ValueError, OSError) as exc:
        emit_error(f"历史净值回放失败，{exc}", json_output, code="invalid_input", exit_code=2)
        return
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) if json_output else format_nav(report))


def register_nav(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser("nav", help="只读本地完整台账，按日回放账户净值和回撤")
    parser.add_argument("--input", required=True, help="完整成交、资金流和未复权收盘价 JSON 文件")
    parser.add_argument("--virtual", action="store_true", help="要求文件标明模拟盘（默认实盘）")
    parser.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)
    parser.set_defaults(func=run_nav)
