#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A 股模拟账户跟踪工具（默认 100 万初始资金，供每日操作使用）。

账户状态默认保存在 ``plan/state.json``，每日净值同步写入 ``plan/nav.csv``；
行情统一通过项目既有脚本 ``scripts/quote.py -j`` 以子进程方式获取，
不 import 项目内任何模块，避免与 ``scripts/`` 的内部实现耦合。

常用命令（在项目根目录执行）::

    python3 plan/tools/tracker.py init --capital 1000000
    python3 plan/tools/tracker.py status
    python3 plan/tools/tracker.py buy --code sh601225 --price 28.80 --shares 1100 --stop 27.40 --target 31.50
    python3 plan/tools/tracker.py sell --code sh601225 --price 29.50 --shares 1100
    python3 plan/tools/tracker.py nav
    python3 plan/tools/tracker.py triggers --codes sh000001,sh601225
    python3 plan/tools/tracker.py json-dump

设计约定：只使用 Python 标准库；金额/百分比输出保留 2 位小数；写文件采用
“临时文件 + os.replace”的原子写；行情失败抛 ``QuoteError`` 由上层命令捕获降级。
"""

import argparse
import calendar
import csv
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

# ============================================================ 常量与路径

# plan/tools/tracker.py 的 parents[2] 即项目根目录
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STATE_PATH = ROOT / "plan" / "state.json"
NAV_CSV_PATH = ROOT / "plan" / "nav.csv"
QUOTE_SCRIPT = ROOT / "scripts" / "quote.py"
PX_SCRIPT = ROOT / "plan" / "tools" / "px.py"  # 无缓存实时行情（腾讯直连），优先使用

CODE_PATTERN = re.compile(r"^(sh|sz)\d{6}$")
BUY_LOT = 100             # A 股买入最小单位：1 手 = 100 股
NEAR_STOP_RATIO = 1.02    # 现价距止损价 2% 以内视为“接近止损”
QUOTE_BATCH_LIMIT = 15    # quote.py 单次建议最多 15 个代码
QUOTE_TIMEOUT = 120       # 行情子进程超时（秒）
QUOTE_RETRY_SLEEP = 1     # 行情失败后的重试间隔（秒）

DEFAULT_COMMISSION_RATE = 0.00025
DEFAULT_MIN_COMMISSION = 5.0
DEFAULT_STAMP_TAX_SELL = 0.0005


class TrackerError(Exception):
    """业务错误基类：异常消息会直接展示给用户。"""


class StateError(TrackerError):
    """状态文件或命令行参数校验错误。"""


class QuoteError(TrackerError):
    """行情获取失败（调用方自行捕获以做降级展示）。"""


# ============================================================ 数字与格式化


def round_money(value):
    """按“分”四舍五入（ROUND_HALF_UP），消除二进制浮点误差。"""
    if value is None:
        return 0.0
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def safe_float(value):
    """尽量把值转成 float；无法转换时返回 None（不抛异常）。"""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result:  # NaN 视为无效
        return None
    return result


def fmt_money(value, sign=False, unit=False):
    """金额格式化：千分位 + 2 位小数，可选正号与“元”。"""
    if value is None:
        return "N/A"
    if abs(value) < 0.005:  # 避免出现“-0.00”这种负零展示
        value = 0.0
    text = f"{value:+,.2f}" if sign else f"{value:,.2f}"
    return f"{text} 元" if unit else text


def fmt_pct(value, sign=True):
    """百分比格式化：2 位小数（入参为百分数，如 2.21 表示 2.21%）。"""
    if value is None:
        return "N/A"
    if abs(value) < 0.005:  # 避免出现“-0.00%”这种负零展示
        value = 0.0
    return f"{value:+.2f}%" if sign else f"{value:.2f}%"


def fmt_price(value):
    """价格格式化；无有效价格显示 N/A。"""
    if value is None:
        return "N/A"
    return f"{value:.2f}"


def _display_width(text):
    """计算字符串的终端显示宽度（中文/全角字符按 2 列计）。"""
    width = 0
    for char in str(text):
        if unicodedata.combining(char):
            continue
        width += 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
    return width


def _pad(text, width):
    """按显示宽度右补空格，用于中文表格对齐。"""
    text = str(text)
    return text + " " * max(0, width - _display_width(text))


def _print_table(headers, rows):
    """打印等宽中文表格。"""
    if not rows:
        return
    headers = [str(item) for item in headers]
    body = [[str(cell) for cell in row] for row in rows]
    widths = [_display_width(header) for header in headers]
    for row in body:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], _display_width(cell))

    def render(cells):
        return "  ".join(_pad(cells[index], widths[index]) for index in range(len(widths))).rstrip()

    print(render(headers))
    print("-" * (sum(widths) + 2 * (len(widths) - 1)))
    for row in body:
        print(render(row))


# ============================================================ 日期工具


def today_str():
    """返回今天的 YYYY-MM-DD。"""
    return date.today().isoformat()


def _add_months(current, months):
    """日期加 N 个月（月末自动取当月最后一天）。"""
    year = current.year + (current.month - 1 + months) // 12
    month = (current.month - 1 + months) % 12 + 1
    day = min(current.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def parse_date_arg(text):
    """解析 --date 参数（YYYY-MM-DD），空值返回 None，格式错误抛 StateError。"""
    if not text:
        return None
    try:
        return datetime.strptime(str(text).strip(), "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise StateError(f"日期格式错误：{text!r}，应为 YYYY-MM-DD（如 2026-12-09）")


def normalize_code(raw):
    """校验并规范化股票代码：sh/sz + 6 位数字（统一小写）。"""
    code = str(raw or "").strip().lower()
    if not CODE_PATTERN.match(code):
        raise StateError(f"股票代码格式错误：{raw!r}，应为 sh/sz + 6 位数字（如 sh601225）")
    return code


# ============================================================ 数据结构


@dataclass
class Fees:
    """交易费率配置（默认值即 A 股常见水平）。"""

    commission_rate: float = DEFAULT_COMMISSION_RATE
    min_commission: float = DEFAULT_MIN_COMMISSION
    stamp_tax_sell: float = DEFAULT_STAMP_TAX_SELL

    @classmethod
    def from_state(cls, state):
        """从 state.json 的 fees 字段构造，缺字段时用默认值兜底。"""
        raw = state.get("fees") or {}
        if not isinstance(raw, dict):
            raw = {}

        def pick(key, default):
            value = safe_float(raw.get(key))
            return default if value is None else value

        return cls(
            commission_rate=pick("commission_rate", DEFAULT_COMMISSION_RATE),
            min_commission=pick("min_commission", DEFAULT_MIN_COMMISSION),
            stamp_tax_sell=pick("stamp_tax_sell", DEFAULT_STAMP_TAX_SELL),
        )

    def commission(self, amount):
        """佣金：max(最低佣金, 成交额 × 佣金率)，买卖双向收取。"""
        return round_money(max(self.min_commission, amount * self.commission_rate))

    def sell_fee(self, amount):
        """卖出费用：返回 (佣金, 印花税, 合计)；印花税仅卖出收取。"""
        commission = self.commission(amount)
        stamp_tax = round_money(amount * self.stamp_tax_sell)
        return commission, stamp_tax, round_money(commission + stamp_tax)


@dataclass
class Position:
    """持仓记录（对应 state.json 的 positions[] 元素）。"""

    code: str
    name: str = ""
    shares: int = 0
    cost: float = 0.0
    stop: float = None
    target: float = None
    opened: str = ""
    note: str = ""

    @classmethod
    def from_dict(cls, data):
        """由 dict 构造，容错处理缺失字段。"""
        data = data or {}
        stop = safe_float(data.get("stop"))
        target = safe_float(data.get("target"))
        return cls(
            code=str(data.get("code") or ""),
            name=str(data.get("name") or ""),
            shares=int(safe_float(data.get("shares")) or 0),
            cost=round_money(safe_float(data.get("cost")) or 0.0),
            stop=round_money(stop) if stop and stop > 0 else None,
            target=round_money(target) if target and target > 0 else None,
            opened=str(data.get("opened") or ""),
            note=str(data.get("note") or ""),
        )

    def to_dict(self):
        """序列化为 state.json 使用的 dict（保持 schema 字段顺序）。"""
        return {
            "code": self.code,
            "name": self.name,
            "shares": int(self.shares),
            "cost": round_money(self.cost),
            "stop": self.stop,
            "target": self.target,
            "opened": self.opened,
            "note": self.note,
        }


# ============================================================ 状态文件读写


def resolve_state_path(arg):
    """解析 --state 参数；未传时使用默认的 plan/state.json。"""
    if arg:
        return Path(arg).expanduser().resolve()
    return DEFAULT_STATE_PATH


def _display_path(path):
    """输出用路径：尽量显示为相对项目根的路径。"""
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def atomic_write_text(path, content):
    """原子写文本：同目录临时文件 → os.replace，避免写一半损坏文件。"""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
        )
    except OSError as exc:
        raise StateError(f"无法创建临时文件（目录 {path.parent}）：{exc}")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except OSError as exc:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise StateError(f"写入文件失败：{_display_path(path)}（{exc}）")


def new_state(capital):
    """构造一份全新的账户状态。"""
    today = date.today()
    return {
        "version": 1,
        "initial_capital": round_money(capital),
        "start_date": today.isoformat(),
        "end_date": _add_months(today, 2).isoformat(),
        "cash": round_money(capital),
        "fees": {
            "commission_rate": DEFAULT_COMMISSION_RATE,
            "min_commission": DEFAULT_MIN_COMMISSION,
            "stamp_tax_sell": DEFAULT_STAMP_TAX_SELL,
        },
        "positions": [],
        "trades": [],
        "nav_history": [],
    }


def _read_json(path):
    """读取并解析 JSON 文件（失败给出中文提示）。"""
    path = Path(path)
    if not path.exists():
        raise StateError(
            f"状态文件不存在：{_display_path(path)}\n"
            f"请先运行：python3 plan/tools/tracker.py init --state {path}"
        )
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StateError(f"状态文件不是合法 JSON：{_display_path(path)}（{exc}）")
    except OSError as exc:
        raise StateError(f"读取状态文件失败：{_display_path(path)}（{exc}）")


def load_state(path):
    """读取状态文件并补齐缺省字段（兼容旧版状态）。"""
    raw = _read_json(path)
    if not isinstance(raw, dict):
        raise StateError(f"状态文件结构异常（应为 JSON 对象）：{_display_path(path)}")
    raw.setdefault("version", 1)
    raw.setdefault("initial_capital", 1_000_000.0)
    raw.setdefault("cash", raw["initial_capital"])
    raw.setdefault("fees", {})
    raw.setdefault("positions", [])
    raw.setdefault("trades", [])
    raw.setdefault("nav_history", [])
    if not raw.get("positions"):
        raw["positions"] = []
    if not raw.get("trades"):
        raw["trades"] = []
    if not raw.get("nav_history"):
        raw["nav_history"] = []
    if not raw.get("start_date"):
        raw["start_date"] = today_str()
    if not raw.get("end_date"):
        raw["end_date"] = _add_months(date.today(), 2).isoformat()
    return raw


def save_state(path, state):
    """原子写状态文件（JSON：ensure_ascii=False, indent=2）。"""
    atomic_write_text(path, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def _state_cash(state):
    """读取现金余额（缺失或非法时报错）。"""
    cash = safe_float(state.get("cash"))
    if cash is None:
        raise StateError("状态文件缺少 cash 字段或不是数字，请检查 plan/state.json")
    return round_money(cash)


def _append_trade(state, *, code, name, side, price, shares, amount, fee, note, trade_date):
    """记录一笔成交（time 使用当前时间）。"""
    state.setdefault("trades", []).append(
        {
            "date": trade_date,
            "time": datetime.now().strftime("%H:%M:%S"),
            "code": code,
            "name": name,
            "side": side,
            "price": round_money(price),
            "shares": int(shares),
            "amount": round_money(amount),
            "fee": round_money(fee),
            "note": note or "",
        }
    )


# ============================================================ 行情获取（子进程）


def _extract_json_array(text):
    """从 quote.py 的混合输出中截取 JSON 数组，忽略前置日志行。

    优先从第一个 '[' 截取到最后一个 ']'；若日志里恰好含方括号，
    则依次尝试后续 '['，直到解析成功。
    """
    if not text:
        return None
    end = text.rfind("]")
    if end < 0:
        return None
    start = text.find("[")
    while 0 <= start < end:
        try:
            data = json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            return data
        start = text.find("[", start + 1)
    return None


def _extract_error_hint(text):
    """从 quote.py 输出中提取错误提示（错误 JSON 的 error 字段或最后一行日志）。"""
    match = re.search(r'"error"\s*:\s*"((?:[^"\\]|\\.)*)"', text or "")
    if match:
        try:
            return json.loads(f'"{match.group(1)}"')
        except json.JSONDecodeError:
            pass
    for line in reversed([item.strip() for item in (text or "").splitlines() if item.strip()]):
        if not line.startswith("{"):
            return line[:200]
    return "（无详细错误信息）"


def _run_px_script(codes, timeout):
    """调用 plan/tools/px.py --json 拉无缓存实时行情，返回 quote.py 兼容的 dict 列表。

    px.py 直连腾讯行情、绕开 quote.py 的磁盘缓存，盘中/盘前不会拿到过期价。
    """
    if not PX_SCRIPT.exists():
        raise QuoteError(f"px 脚本不存在：{_display_path(PX_SCRIPT)}")
    command = [sys.executable, "plan/tools/px.py", "--json", ",".join(codes)]
    try:
        completed = subprocess.run(
            command,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=min(timeout, 30),
        )
    except subprocess.TimeoutExpired:
        raise QuoteError("px 行情脚本执行超时")
    except OSError as exc:
        raise QuoteError(f"无法启动 px 行情脚本：{exc}")
    rows = _extract_json_array(completed.stdout or "")
    if rows is None:
        detail = _extract_error_hint((completed.stdout or "") + "\n" + (completed.stderr or ""))
        raise QuoteError(f"px 行情脚本未返回有效 JSON：{detail}")
    mapped = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("code"):
            continue
        mapped.append({
            "code": str(row.get("code", "")).strip().lower(),
            "name": row.get("name") or "",
            "price": row.get("price"),
            "change_pct": row.get("change_pct"),
            "prev_close": row.get("prev_close"),
            "open": row.get("open"),
            "high": row.get("high"),
            "low": row.get("low"),
            "fetch_time": row.get("time"),
            "source": "tencent_px",
            "is_realtime": row.get("is_trading"),
        })
    if not mapped:
        raise QuoteError("px 行情返回为空")
    return mapped


def _run_quote_script(codes, timeout):
    """拉一次行情，返回 dict 列表（失败抛 QuoteError）。

    优先走 plan/tools/px.py（无缓存直连）；失败时回退 scripts/quote.py。
    """
    try:
        return _run_px_script(codes, timeout)
    except QuoteError:
        pass
    if not QUOTE_SCRIPT.exists():
        raise QuoteError(f"行情脚本不存在：{_display_path(QUOTE_SCRIPT)}")
    command = [sys.executable, "scripts/quote.py", "-j", ",".join(codes)]
    try:
        completed = subprocess.run(
            command,
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise QuoteError(f"行情脚本执行超时（>{timeout} 秒）")
    except OSError as exc:
        raise QuoteError(f"无法启动行情脚本：{exc}")

    rows = _extract_json_array(completed.stdout or "")
    if rows is None:
        detail = _extract_error_hint((completed.stdout or "") + "\n" + (completed.stderr or ""))
        raise QuoteError(f"行情脚本未返回有效 JSON 数组：{detail}")
    return [row for row in rows if isinstance(row, dict)]


def _fetch_quote_chunk(codes, timeout):
    """拉取一批代码（失败重试 1 次，间隔 1 秒），返回 {code: quote}。"""
    last_error = "未知错误"
    for attempt in range(2):
        try:
            rows = _run_quote_script(codes, timeout)
            if not rows:
                raise QuoteError("行情返回为空")
            quotes = {}
            for row in rows:
                code = str(row.get("code") or "").strip().lower()
                if code:
                    quotes[code] = row
            if not quotes:
                raise QuoteError("行情返回中没有可用数据")
            return quotes
        except QuoteError as exc:
            last_error = str(exc)
            if attempt == 0:
                time.sleep(QUOTE_RETRY_SLEEP)
    raise QuoteError(f"获取行情失败（已重试 1 次）：{last_error}")


def fetch_quotes(codes, timeout=QUOTE_TIMEOUT):
    """批量拉取行情，返回 {code: quote_dict}。

    - 自动去重，并按 quote.py 建议每批最多 15 个代码分批请求；
    - 单批失败重试 1 次（间隔 1 秒）；
    - 全部批次失败才抛 QuoteError；部分批次失败时返回已取得的部分行情，
      由调用方按“行情缺失”降级展示。
    """
    unique = []
    for code in codes:
        text = str(code or "").strip().lower()
        if text and text not in unique:
            unique.append(text)
    if not unique:
        return {}

    quotes = {}
    failures = []
    for start in range(0, len(unique), QUOTE_BATCH_LIMIT):
        chunk = unique[start : start + QUOTE_BATCH_LIMIT]
        try:
            quotes.update(_fetch_quote_chunk(chunk, timeout))
        except QuoteError as exc:
            failures.append(str(exc))
    if not quotes and failures:
        raise QuoteError(failures[0])
    return quotes


def lookup_name(code):
    """尽力从行情获取股票名称；失败返回空字符串（不阻断交易）。"""
    try:
        quotes = fetch_quotes([code], timeout=30)
    except TrackerError:
        return ""
    row = quotes.get(code) or {}
    return str(row.get("name") or "").strip()


def _quote_price(quote):
    """从行情记录取有效现价（缺失/非正数返回 None）。"""
    price = safe_float((quote or {}).get("price"))
    if price is None or price <= 0:
        return None
    return price


# ============================================================ 状态判定与明细


def position_status(pos, price):
    """根据现价给出持仓状态：正常 / 接近止损 / ⚠️触及止损 / 🎯触及目标。"""
    if pos.stop is not None and price <= pos.stop + 1e-9:
        return "⚠️触及止损"
    if pos.target is not None and price >= pos.target - 1e-9:
        return "🎯触及目标"
    if pos.stop is not None and price <= pos.stop * NEAR_STOP_RATIO:
        return "接近止损"
    return "正常"


def _position_row(pos, quote, quotes_available):
    """计算单只持仓的展示数据（行情缺失时按成本价估算市值）。"""
    price = _quote_price(quote) if quotes_available else None
    change_pct = safe_float((quote or {}).get("change_pct")) if quotes_available else None
    quote_name = str((quote or {}).get("name") or "").strip() if quotes_available else ""
    missing = price is None
    if missing:
        market_value = round_money(pos.cost * pos.shares)
        pnl = None
        pnl_pct = None
    else:
        market_value = round_money(price * pos.shares)
        pnl = round_money((price - pos.cost) * pos.shares)
        cost_amount = pos.cost * pos.shares
        pnl_pct = (pnl / cost_amount * 100) if cost_amount > 0 else None
    return {
        "code": pos.code,
        "name": pos.name or quote_name or pos.code,
        "shares": pos.shares,
        "cost": pos.cost,
        "price": price,
        "change_pct": change_pct,
        "pnl": pnl,
        "pnl_pct": pnl_pct,
        "market_value": market_value,
        "stop": pos.stop,
        "target": pos.target,
        "missing": missing,
        "status": "行情缺失" if missing else position_status(pos, price),
        "weight": None,  # 占总资产比例，汇总时回填
    }


def _row_table_cells(row):
    """持仓明细的表格/CSV 单元格（顺序与表头一致）。"""
    return [
        row["code"],
        row["name"],
        f"{row['shares']:,}",
        f"{row['cost']:.2f}",
        fmt_price(row["price"]),
        fmt_pct(row["change_pct"]) if row["change_pct"] is not None else "N/A",
        fmt_money(row["pnl"], sign=True) if row["pnl"] is not None else "N/A",
        fmt_pct(row["pnl_pct"]) if row["pnl_pct"] is not None else "N/A",
        fmt_pct(row["weight"], sign=False),
        fmt_price(row["stop"]) if row["stop"] is not None else "-",
        fmt_price(row["target"]) if row["target"] is not None else "-",
        row["status"],
    ]


POSITION_HEADERS = [
    "代码",
    "名称",
    "持仓量",
    "成本价",
    "现价",
    "当日涨跌%",
    "浮动盈亏",
    "浮盈%",
    "占总资产%",
    "止损价",
    "目标价",
    "状态",
]


# ============================================================ 子命令：init


def cmd_init(args):
    """初始化账户状态文件。"""
    path = resolve_state_path(args.state)
    if path.exists() and not args.force:
        raise StateError(
            f"状态文件已存在：{_display_path(path)}\n"
            f"如需重新初始化请加 --force（会清空现有持仓、交易与净值记录）"
        )
    capital = safe_float(args.capital)
    if capital is None or capital <= 0:
        raise StateError(f"初始资金必须为正数：{args.capital!r}")
    state = new_state(capital)
    save_state(path, state)

    print("✅ 账户已初始化")
    print(f"  状态文件：{_display_path(path)}")
    print(f"  初始资金：{fmt_money(state['initial_capital'], unit=True)}")
    print(f"  计划期间：{state['start_date']} ~ {state['end_date']}")
    print(
        "  费率设置：佣金率 "
        f"{state['fees']['commission_rate']:g}"
        f"（最低 {state['fees']['min_commission']:.2f} 元）"
        f"；卖出印花税 {state['fees']['stamp_tax_sell']:g}"
    )
    if args.force and path.exists():
        print("  （已覆盖原状态文件）")
    return 0


# ============================================================ 子命令：status


def cmd_status(args):
    """查看持仓明细与账户汇总（行情缺失时降级为成本价估算）。"""
    state_path = resolve_state_path(args.state)
    state = load_state(state_path)
    positions = [Position.from_dict(item) for item in state.get("positions") or []]

    quotes = {}
    quote_error = ""
    if positions:
        try:
            quotes = fetch_quotes([pos.code for pos in positions])
        except QuoteError as exc:
            quote_error = str(exc)
            quotes = {}

    cash = _state_cash(state)
    initial = safe_float(state.get("initial_capital")) or 0.0
    rows = []
    for pos in positions:
        quote = quotes.get(pos.code) or {}
        rows.append(_position_row(pos, quote, bool(quotes) or not quote_error))

    total_market_value = round_money(sum(row["market_value"] for row in rows))
    total_assets = round_money(cash + total_market_value)
    missing_codes = [row["code"] for row in rows if row["missing"]]
    for row in rows:
        row["weight"] = (
            row["market_value"] / total_assets * 100 if total_assets > 0 else 0.0
        )

    total_pnl = None
    if rows and not missing_codes:
        total_pnl = round_money(sum(row["pnl"] for row in rows if row["pnl"] is not None))
    return_pct = None
    if initial > 0:
        return_pct = (total_assets - initial) / initial * 100
    position_ratio = total_market_value / total_assets * 100 if total_assets > 0 else 0.0

    # ---------- CSV 模式：只输出明细，警告走 stderr 以免污染 CSV ----------
    if args.csv:
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(POSITION_HEADERS)
        for row in rows:
            writer.writerow(_row_table_cells(row))
        sys.stdout.write(buffer.getvalue())
        for warning in _status_warnings(quote_error, missing_codes):
            print(warning, file=sys.stderr)
        return 0

    # ---------- 表格模式 ----------
    print(
        f"📊 持仓明细（{len(rows)} 只）  "
        f"统计时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )
    print(f"   计划期间：{state.get('start_date')} ~ {state.get('end_date')}")
    if rows:
        _print_table(POSITION_HEADERS, [_row_table_cells(row) for row in rows])
    else:
        print("当前无持仓。")

    print()
    print("─" * 52)
    summary = [
        (
            "总资产",
            fmt_money(total_assets, unit=True) + ("（含成本价估算）" if missing_codes else ""),
        ),
        ("现金", fmt_money(cash, unit=True)),
        ("持仓市值", fmt_money(total_market_value, unit=True)),
        (
            "浮动盈亏",
            fmt_money(total_pnl, sign=True, unit=True)
            if total_pnl is not None
            else ("N/A（行情缺失）" if rows else fmt_money(0.0, sign=True, unit=True)),
        ),
        ("累计收益率", fmt_pct(return_pct)),
        ("仓位", fmt_pct(position_ratio, sign=False)),
        ("初始资金", fmt_money(initial, unit=True)),
    ]
    label_width = max(_display_width(label) for label, _ in summary) + 2
    for label, value in summary:
        print(f"  {_pad(label + '：', label_width)}{value}")

    warnings = _status_warnings(quote_error, missing_codes)
    end_date = str(state.get("end_date") or "")
    if end_date and today_str() > end_date:
        warnings.append(f"⚠️ 当前日期已超过计划结束日期（{end_date}），请注意是否继续跟踪。")
    if warnings:
        print()
        for warning in warnings:
            print(warning)
    return 0


def _status_warnings(quote_error, missing_codes):
    """生成行情降级提示（CSV 模式也用它，统一文案）。"""
    warnings = []
    if quote_error:
        warnings.append(f"⚠️ 行情不可用：{quote_error}")
    elif missing_codes:
        warnings.append(f"⚠️ 行情缺失：{', '.join(missing_codes)}")
    if missing_codes:
        warnings.append(
            "   相关持仓现价显示 N/A，持仓市值/总资产/收益率按成本价估算，仅供参考。"
        )
    return warnings


# ============================================================ 子命令：buy


def cmd_buy(args):
    """买入/加仓：校验参数 → 计算费用 → 更新现金与持仓 → 记录成交。"""
    # 先做纯参数校验，避免无效请求触达文件
    code = normalize_code(args.code)
    price = round_money(args.price)
    if price <= 0:
        raise StateError(f"买入价格必须大于 0：{args.price!r}")
    shares = int(args.shares)
    if shares <= 0:
        raise StateError(f"买入数量必须大于 0：{shares}")
    if shares % BUY_LOT != 0:
        raise StateError(f"买入数量必须是 {BUY_LOT} 股的整数倍（A 股整手），当前为 {shares} 股")
    stop = round_money(args.stop) if args.stop is not None else None
    target = round_money(args.target) if args.target is not None else None
    if stop is not None and stop <= 0:
        raise StateError(f"止损价必须大于 0：{args.stop!r}")
    if target is not None and target <= 0:
        raise StateError(f"目标价必须大于 0：{args.target!r}")
    trade_date = parse_date_arg(args.date) or today_str()

    state_path = resolve_state_path(args.state)
    state = load_state(state_path)
    cash = _state_cash(state)
    fees = Fees.from_state(state)

    amount = round_money(price * shares)
    commission = fees.commission(amount)  # 买入佣金 = max(最低佣金, 成交额×佣金率)
    total_cost = round_money(amount + commission)
    if total_cost > cash + 1e-6:
        raise StateError(
            f"现金不足：本次需 {fmt_money(total_cost, unit=True)}"
            f"（成交额 {fmt_money(amount, unit=True)} + 佣金 {fmt_money(commission, unit=True)}），"
            f"可用现金 {fmt_money(cash, unit=True)}"
        )

    positions = state.setdefault("positions", [])
    index = next(
        (
            idx
            for idx, item in enumerate(positions)
            if str((item or {}).get("code") or "").strip().lower() == code
        ),
        None,
    )
    note = str(args.note or "").strip()
    merged = index is not None

    if index is None:
        # 新建仓：名称优先用 --name，其次尽力从行情获取，最后退回代码
        name = str(args.name or "").strip() or lookup_name(code) or code
        position = Position(
            code=code,
            name=name,
            shares=shares,
            cost=price,
            stop=stop,
            target=target,
            opened=trade_date,
            note=note,
        )
        positions.append(position.to_dict())
        previous_shares = 0
    else:
        # 已有持仓：数量累加、成本按加权平均合并；stop/target 不传则保留原值
        position = Position.from_dict(positions[index])
        previous_shares = position.shares
        new_shares = position.shares + shares
        position.cost = round_money((position.cost * position.shares + amount) / new_shares)
        position.shares = new_shares
        if stop is not None:
            position.stop = stop
        if target is not None:
            position.target = target
        if str(args.name or "").strip():
            position.name = str(args.name).strip()
        elif not position.name:
            position.name = lookup_name(code) or code
        if note:
            position.note = f"{position.note}；{note}" if position.note else note
        positions[index] = position.to_dict()

    state["cash"] = round_money(cash - total_cost)
    _append_trade(
        state,
        code=code,
        name=position.name,
        side="buy",
        price=price,
        shares=shares,
        amount=amount,
        fee=commission,
        note=note,
        trade_date=trade_date,
    )
    save_state(state_path, state)

    print("✅ 买入成交")
    print(f"  代码：{code}    名称：{position.name}")
    print(f"  价格：{fmt_money(price)} 元 × {shares:,} 股 = {fmt_money(amount)} 元")
    print(f"  佣金：{fmt_money(commission)} 元    本次支出：{fmt_money(total_cost)} 元")
    print(f"  现金余额：{fmt_money(state['cash'])} 元")
    if merged:
        print(
            f"  持仓：{position.shares:,} 股，成本价 {fmt_price(position.cost)} 元"
            f"（加权合并，本次买入前 {previous_shares:,} 股）"
        )
    else:
        print(f"  持仓：{position.shares:,} 股，成本价 {fmt_price(position.cost)} 元（新建仓）")
    extras = []
    if position.stop is not None:
        extras.append(f"止损 {fmt_price(position.stop)} 元")
    if position.target is not None:
        extras.append(f"目标 {fmt_price(position.target)} 元")
    if extras:
        print("  " + "    ".join(extras))
    print(f"  状态文件：{_display_path(state_path)}")
    return 0


# ============================================================ 子命令：sell


def cmd_sell(args):
    """卖出/减仓：校验持仓 → 计算费用（佣金 + 印花税）→ 更新现金与持仓。"""
    code = normalize_code(args.code)
    price = round_money(args.price)
    if price <= 0:
        raise StateError(f"卖出价格必须大于 0：{args.price!r}")
    shares = int(args.shares)
    if shares <= 0:
        raise StateError(f"卖出数量必须大于 0：{shares}")
    trade_date = parse_date_arg(args.date) or today_str()

    state_path = resolve_state_path(args.state)
    state = load_state(state_path)
    positions = state.setdefault("positions", [])
    index = next(
        (
            idx
            for idx, item in enumerate(positions)
            if str((item or {}).get("code") or "").strip().lower() == code
        ),
        None,
    )
    if index is None:
        raise StateError(f"没有该股票的持仓：{code}")
    position = Position.from_dict(positions[index])
    if shares > position.shares:
        raise StateError(f"持仓不足：{code} 当前持有 {position.shares:,} 股，无法卖出 {shares:,} 股")
    # 零股规则：不足 100 股的零股只能一次性全部卖出；部分卖出须为 100 股整数倍
    if shares < position.shares and shares % BUY_LOT != 0:
        raise StateError(
            f"部分卖出数量须为 {BUY_LOT} 股的整数倍（当前 {shares} 股）；"
            f"不足 100 股的零股只能一次性全部卖出"
        )

    cash = _state_cash(state)
    fees = Fees.from_state(state)
    amount = round_money(price * shares)
    commission, stamp_tax, total_fee = fees.sell_fee(amount)
    proceeds = round_money(amount - total_fee)          # 卖出净收入
    realized_pnl = round_money((price - position.cost) * shares - total_fee)  # 已实现盈亏
    state["cash"] = round_money(cash + proceeds)

    if shares == position.shares:
        positions.pop(index)
        remaining = 0
    else:
        position.shares -= shares
        positions[index] = position.to_dict()
        remaining = position.shares

    _append_trade(
        state,
        code=code,
        name=position.name,
        side="sell",
        price=price,
        shares=shares,
        amount=amount,
        fee=total_fee,
        note=str(args.note or "").strip(),
        trade_date=trade_date,
    )
    save_state(state_path, state)

    print("✅ 卖出成交")
    print(f"  代码：{code}    名称：{position.name}")
    print(f"  价格：{fmt_money(price)} 元 × {shares:,} 股 = {fmt_money(amount)} 元")
    print(
        f"  佣金：{fmt_money(commission)} 元"
        f"    印花税：{fmt_money(stamp_tax)} 元"
        f"    费用合计：{fmt_money(total_fee)} 元"
    )
    print(f"  净收入：{fmt_money(proceeds)} 元")
    print(
        f"  已实现盈亏：{fmt_money(realized_pnl, sign=True)} 元"
        f"（({fmt_price(price)} - {fmt_price(position.cost)}) × {shares:,} 股 - 卖出费用 {fmt_money(total_fee)}）"
    )
    print(f"  现金余额：{fmt_money(state['cash'])} 元")
    if remaining:
        print(f"  剩余持仓：{remaining:,} 股（成本价 {fmt_price(position.cost)} 元）")
    else:
        print("  剩余持仓：已清仓")
    print(f"  状态文件：{_display_path(state_path)}")
    return 0


# ============================================================ 子命令：nav


def cmd_nav(args):
    """记录当日净值：拉行情算总资产 → 追加/覆盖 nav_history → 重写 plan/nav.csv。"""
    state_path = resolve_state_path(args.state)
    state = load_state(state_path)
    nav_date = parse_date_arg(args.date) or today_str()
    positions = [Position.from_dict(item) for item in state.get("positions") or []]
    cash = _state_cash(state)
    initial = safe_float(state.get("initial_capital")) or 0.0

    quotes = {}
    if positions:
        try:
            quotes = fetch_quotes([pos.code for pos in positions])
        except QuoteError as exc:
            raise StateError(
                f"行情不可用，无法计算持仓市值：{exc}\n"
                f"   已取消本次净值记录（未写入 nav_history / nav.csv，可稍后重试）"
            )

    market_value = 0.0
    missing = []
    for pos in positions:
        price = _quote_price(quotes.get(pos.code) or {})
        if price is None:
            missing.append(pos.code)
            price = pos.cost  # 行情缺失时降级用成本价估算市值
        market_value += price * pos.shares
    market_value = round_money(market_value)
    total_assets = round_money(cash + market_value)

    entry = {
        "date": nav_date,
        "nav": total_assets,
        "cash": cash,
        "market_value": market_value,
    }
    history = state.setdefault("nav_history", [])
    replaced = False
    for idx, item in enumerate(history):
        if str((item or {}).get("date") or "") == nav_date:
            history[idx] = entry
            replaced = True
            break
    if not replaced:
        history.append(entry)
    history.sort(key=lambda item: str((item or {}).get("date") or ""))
    save_state(state_path, state)
    write_nav_csv(state)

    return_pct = (total_assets - initial) / initial * 100 if initial > 0 else None
    print("✅ 净值已记录")
    print(f"  日期：{nav_date}")
    print(f"  现金：{fmt_money(cash)} 元")
    print(f"  持仓市值：{fmt_money(market_value)} 元")
    print(f"  总资产：{fmt_money(total_assets)} 元")
    print(f"  累计收益率：{fmt_pct(return_pct)}")
    print(f"  净值记录：{len(history)} 条   已写入：{_display_path(NAV_CSV_PATH)}"
          + ("（同日覆盖）" if replaced else ""))
    if missing:
        print(f"⚠️ 行情缺失：{', '.join(missing)}，已按成本价估算持仓市值，仅供参考。")
    if nav_date != today_str():
        print("  说明：该日期为补记，市值使用当前最新行情快照计算。")
    return 0


def write_nav_csv(state):
    """按 nav_history 重写 plan/nav.csv（同日期覆盖已在写入前完成）。"""
    initial = safe_float(state.get("initial_capital")) or 0.0
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["date", "cash", "market_value", "nav", "return_pct"])
    for item in state.get("nav_history") or []:
        item = item or {}
        nav = safe_float(item.get("nav")) or 0.0
        return_pct = (nav - initial) / initial * 100 if initial > 0 else 0.0
        writer.writerow(
            [
                str(item.get("date") or ""),
                f"{safe_float(item.get('cash')) or 0.0:.2f}",
                f"{safe_float(item.get('market_value')) or 0.0:.2f}",
                f"{nav:.2f}",
                f"{return_pct:.2f}",
            ]
        )
    atomic_write_text(NAV_CSV_PATH, buffer.getvalue())
    return NAV_CSV_PATH


# ============================================================ 子命令：triggers


def cmd_triggers(args):
    """观察池行情：只输出 代码/名称/现价/涨跌% 一张表（不依赖账户状态）。"""
    raw_codes = [part.strip() for part in str(args.codes or "").split(",") if part.strip()]
    if not raw_codes:
        raise StateError("请通过 --codes 提供至少一个代码，例如：--codes sh000001,sh601225")
    codes = []
    for raw in raw_codes:
        code = normalize_code(raw)
        if code not in codes:
            codes.append(code)

    quotes = {}
    try:
        quotes = fetch_quotes(codes)
    except QuoteError as exc:
        print(f"⚠️ 行情不可用：{exc}", file=sys.stderr)

    rows = []
    for code in codes:
        quote = quotes.get(code) or {}
        name = str(quote.get("name") or "").strip() or "N/A"
        price = _quote_price(quote)
        change_pct = safe_float(quote.get("change_pct"))
        rows.append(
            [
                code,
                name,
                fmt_price(price),
                fmt_pct(change_pct) if change_pct is not None else "N/A",
            ]
        )
    _print_table(["代码", "名称", "现价", "涨跌%"], rows)
    return 0


# ============================================================ 子命令：json-dump


def cmd_json_dump(args):
    """打印 state.json 内容（调试用）。"""
    path = resolve_state_path(args.state)
    data = _read_json(path)
    print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0


# ============================================================ 参数解析与入口


def _arg_float(text):
    """argparse 浮点参数（错误提示中文化）。"""
    try:
        return float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"不是有效数字：{text!r}")


def _arg_int(text):
    """argparse 整数参数（错误提示中文化）。"""
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"不是有效整数：{text!r}")


def build_parser():
    """构建 argparse 子命令解析器。"""
    parser = argparse.ArgumentParser(
        prog="tracker.py",
        description="A 股模拟账户跟踪工具（默认 100 万初始资金）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python3 plan/tools/tracker.py init --capital 1000000\n"
            "  python3 plan/tools/tracker.py buy --code sh601225 --price 28.80 --shares 1100 "
            "--stop 27.40 --target 31.50\n"
            "  python3 plan/tools/tracker.py status --csv\n"
            "  python3 plan/tools/tracker.py nav\n"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", metavar="命令")

    # init
    p_init = subparsers.add_parser("init", help="初始化账户状态文件")
    p_init.add_argument("--capital", type=_arg_float, default=1_000_000.0, help="初始资金（元），默认 1000000")
    p_init.add_argument("--force", action="store_true", help="状态文件已存在时强制重建")
    p_init.add_argument("--state", default=None, help="状态文件路径，默认 plan/state.json")
    p_init.set_defaults(func=cmd_init)

    # status
    p_status = subparsers.add_parser("status", help="查看持仓明细与账户汇总")
    p_status.add_argument("--state", default=None, help="状态文件路径，默认 plan/state.json")
    p_status.add_argument("--csv", action="store_true", help="以 CSV 输出持仓明细（便于粘贴）")
    p_status.set_defaults(func=cmd_status)

    # buy
    p_buy = subparsers.add_parser("buy", help="买入/加仓")
    p_buy.add_argument("--code", required=True, help="股票代码（sh/sz + 6 位数字）")
    p_buy.add_argument("--price", required=True, type=_arg_float, help="买入价格（元）")
    p_buy.add_argument("--shares", required=True, type=_arg_int, help="买入数量（股，100 的整数倍）")
    p_buy.add_argument("--stop", type=_arg_float, default=None, help="止损价（元，可选）")
    p_buy.add_argument("--target", type=_arg_float, default=None, help="目标价（元，可选）")
    p_buy.add_argument("--note", default="", help="备注（合并持仓时追加）")
    p_buy.add_argument("--name", default="", help="股票名称（可选，默认自动从行情获取，失败时用代码）")
    p_buy.add_argument("--state", default=None, help="状态文件路径，默认 plan/state.json")
    p_buy.add_argument("--date", default=None, help="交易日期 YYYY-MM-DD，默认今天")
    p_buy.set_defaults(func=cmd_buy)

    # sell
    p_sell = subparsers.add_parser("sell", help="卖出/减仓")
    p_sell.add_argument("--code", required=True, help="股票代码（sh/sz + 6 位数字）")
    p_sell.add_argument("--price", required=True, type=_arg_float, help="卖出价格（元）")
    p_sell.add_argument("--shares", required=True, type=_arg_int, help="卖出数量（股，全部卖出可为零股）")
    p_sell.add_argument("--note", default="", help="备注")
    p_sell.add_argument("--state", default=None, help="状态文件路径，默认 plan/state.json")
    p_sell.add_argument("--date", default=None, help="交易日期 YYYY-MM-DD，默认今天")
    p_sell.set_defaults(func=cmd_sell)

    # nav
    p_nav = subparsers.add_parser("nav", help="记录当日净值并更新 plan/nav.csv")
    p_nav.add_argument("--date", default=None, help="净值日期 YYYY-MM-DD，默认今天")
    p_nav.add_argument("--state", default=None, help="状态文件路径，默认 plan/state.json")
    p_nav.set_defaults(func=cmd_nav)

    # triggers
    p_triggers = subparsers.add_parser("triggers", help="观察池行情一览")
    p_triggers.add_argument("--codes", required=True, help="逗号分隔的代码列表，如 sh000001,sh601225")
    p_triggers.add_argument(
        "--state", default=None, help="状态文件路径（该命令不依赖账户状态，仅为接口一致保留）"
    )
    p_triggers.set_defaults(func=cmd_triggers)

    # json-dump
    p_dump = subparsers.add_parser("json-dump", help="打印 state.json 内容（调试）")
    p_dump.add_argument("--state", default=None, help="状态文件路径，默认 plan/state.json")
    p_dump.set_defaults(func=cmd_json_dump)

    return parser


def main(argv=None):
    """命令行入口：统一捕获业务异常，保证不抛裸 traceback。"""
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    try:
        return args.func(args) or 0
    except TrackerError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130
    except BrokenPipeError:
        return 0
    except Exception as exc:  # 兜底：避免向用户抛裸 traceback
        print(f"❌ 未预期的错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
