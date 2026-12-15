"""
RSI 事件提醒 CLI（P3 生产入口）。

把 `technical.rsi.rsi_events` 的边沿事件（含 cooldown）转成提醒，默认只打印，
加 `--send` 才经 NotificationManager 推送到已配置通道（Bark / 企微 / 钉钉）。
事件口径与 /stock-technical 报告完全同源，不会出现"报告有、提醒无"。
首次运行没有水位线，会推送回看窗口内全部事件；之后只推新事件（`--all` 可重发）。

用法：
    python3 scripts/rsi_alert.py sh600989                 # 打印提醒（dry-run）
    python3 scripts/rsi_alert.py sh600989 sz300750 -j     # JSON（skills 统一用 -j）
    python3 scripts/rsi_alert.py sh600989 --send          # 只推新事件（水位线默认 scripts/data/rsi_alert_state.json）
    python3 scripts/rsi_alert.py sh600989 --send --all    # 显式重发全部历史事件
    python3 scripts/rsi_alert.py sh600989 --reset-state   # 清除该代码的水位线
    python3 scripts/rsi_alert.py sh600989 --days 500      # 指定回看根数
    python3 scripts/rsi_alert.py sh688981 --board 科创板  # 显式板块（失真判定用）
    python3 scripts/rsi_alert.py sh600989 --st            # ST 标的（涨跌停阈值不同）

退出码：0 成功；1 部分标的失败；2 全部失败/参数错误。
"""

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# 添加scripts目录到pythonpath
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 项目根（experts/*.py 包位于仓库根）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import normalize_quote_code  # noqa: E402
from common.exceptions.silent_fallback import log_silent_fallback  # noqa: E402
from data import get_kline  # noqa: E402
from monitor import NotificationManager  # noqa: E402
from monitor.rsi_alerts import build_rsi_alerts, format_rsi_alert, send_rsi_alerts  # noqa: E402
from technical.rsi import rsi_events  # noqa: E402
from config.rsi import get_rsi_config  # noqa: E402


def _closes_of(records) -> list:
    """从 KlineBar / dict 记录中取收盘价序列。"""
    closes = []
    for r in records or []:
        close = r.get("close") if isinstance(r, dict) else getattr(r, "close", None)
        if close is not None and close > 0:
            closes.append(float(close))
    return closes


def _warmup_bars() -> int:
    """RSI 预热根数（低于该根数的事件默认不推，避免"数据降级"噪音）。"""
    try:
        return int(get_rsi_config().get("warmup_warn_bars", 120))
    except (TypeError, ValueError):
        return 120


def filter_warmup_events(events: list, warmup: int) -> list:
    """过滤掉确认日仍在预热期（index < warmup）的事件。"""
    if warmup <= 0:
        return list(events)
    return [ev for ev in events if int(ev.get("confirmed_at", ev.get("index", 0)) or 0) >= warmup]


DEFAULT_STATE_PATH = Path(__file__).resolve().parent / "data" / "rsi_alert_state.json"
STATE_VERSION = 1


def load_alert_state(path: str | Path) -> dict:
    """读取推送水位线；缺失/损坏返回空状态（不阻塞提醒）。"""
    p = Path(path)
    if not p.is_file():
        return {"version": STATE_VERSION, "codes": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": STATE_VERSION, "codes": {}}
    if not isinstance(data, dict) or not isinstance(data.get("codes"), dict):
        return {"version": STATE_VERSION, "codes": {}}
    data.setdefault("version", STATE_VERSION)
    return data


def save_alert_state(path: str | Path, state: dict) -> None:
    """原子写水位线（避免半写 JSON 让下一次提醒全量重发）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    state["version"] = STATE_VERSION
    state["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(p)


def filter_new_events(events: list, last_confirmed: int) -> list:
    """只保留 confirmed_at > 水位线的事件；无 confirmed_at 时回退 index。"""
    if last_confirmed <= 0:
        return list(events)
    out = []
    for ev in events:
        ts = int(ev.get("confirmed_at", ev.get("index", 0)) or 0)
        if ts > last_confirmed:
            out.append(ev)
    return out


def max_confirmed_at(events: list) -> int:
    return max((int(ev.get("confirmed_at", ev.get("index", 0)) or 0) for ev in events), default=0)


def _infer_board(code: str) -> str:
    """按代码前缀推断板块（与 technical.rsi._board_limit_ratio 同一口径）。

    仅用于提醒侧失真判定；显式 --board 优先，--st 由调用方指定（代码无法可靠识别 ST）。
    """
    c = (code or "").lower()
    if c.startswith(("sh688", "sh689")):
        return "科创板"
    if c.startswith(("sz300", "sz301")):
        return "创业板"
    if c.startswith("bj") or c.startswith(("sz4", "sz8")) or "920" in c:
        return "北交所"
    return "主板"


def scan_one(
    code: str,
    days: int = 250,
    *,
    board: str = "",
    is_st: bool = False,
    include_warmup: bool = False,
    since: int = 0,
) -> dict:
    """扫描单只标的的 RSI 边沿事件（返回 closes 供 --send 复用，输出前再剔除）。

    include_warmup=False（默认）会过滤确认日 < warmup_warn_bars 的事件：
    这些事件发生在统计预热期，质量字段必然为 warmup_insufficient，提醒价值低且
    会造成"数据降级"噪音；需要查看历史事件时显式传 True。
    """
    code = normalize_quote_code(code)
    records = get_kline(code, scale=240, datalen=days, adjust="qfq")
    closes = _closes_of(records)
    if not closes:
        raise ValueError(f"{code}: 无有效 K 线")
    board = board or _infer_board(code)
    # 事件与技术报告同源：带上 code/board/is_st/bars 后，每个事件含失真/质量标记，
    # 连续涨跌停或 RSI 极端会在提醒文案里显式警示，而不是照发"超卖可买"。
    events = rsi_events(closes, code=code, board=board, is_st=is_st, bars=records)
    warmup = _warmup_bars()
    raw_n = len(events)
    if not include_warmup:
        events = filter_warmup_events(events, warmup)
    available = events
    last_confirmed = max_confirmed_at(available)
    if since:
        events = filter_new_events(events, since)
    alerts = build_rsi_alerts(code, closes, events=events, board=board, is_st=is_st, bars=records)
    return {
        "code": code,
        "bars": len(closes),
        "warmup": warmup,
        "filtered_warmup": raw_n - len(available),
        "filtered_since": len(available) - len(events),
        "last_confirmed": last_confirmed,
        "since": since,
        "events": events,
        "alerts": alerts,
        "closes": closes,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RSI 事件提醒（边沿触发，默认 dry-run）")
    parser.add_argument("codes", nargs="+", help="股票代码，如 sh600989 sz300750")
    parser.add_argument("-j", "--json", action="store_true", help="输出 JSON")
    parser.add_argument("--days", type=int, default=250, help="回看日线根数（默认 250）")
    parser.add_argument(
        "--board",
        choices=["", "主板", "创业板", "科创板", "北交所"],
        default="",
        help="板块（默认按代码前缀推断；影响涨跌停失真判定）",
    )
    parser.add_argument("--st", action="store_true", help="标记为 ST 标的（代码无法识别，需手动指定）")
    parser.add_argument("--send", action="store_true", help="经 NotificationManager 推送（默认只发新事件）")
    parser.add_argument(
        "--state",
        default=str(DEFAULT_STATE_PATH),
        help="推送水位线文件（默认 scripts/data/rsi_alert_state.json）",
    )
    parser.add_argument("--only-new", action="store_true", help="dry-run 也只显示水位线之后的新事件")
    parser.add_argument("--all", action="store_true", help="忽略水位线，重发全部历史事件（默认关闭）")
    parser.add_argument("--reset-state", action="store_true", help="清除给定代码的水位线后退出")
    parser.add_argument(
        "--include-warmup",
        action="store_true",
        help="包含预热期（前 warmup_warn_bars 根）事件（默认过滤，减少数据降级噪音）",
    )
    args = parser.parse_args(argv)

    state = load_alert_state(args.state)
    if args.reset_state:
        for raw_code in args.codes:
            state.get("codes", {}).pop(normalize_quote_code(raw_code), None)
        save_alert_state(args.state, state)
        print(f"已清除水位线：{', '.join(normalize_quote_code(c) for c in args.codes)} -> {args.state}")
        return 0

    only_new = bool((args.send or args.only_new) and not args.all)
    results, errors = [], []
    manager = NotificationManager() if args.send else None
    state_dirty = False
    for raw_code in args.codes:
        try:
            code = normalize_quote_code(raw_code)
            last = 0
            if only_new:
                last = int((state.get("codes", {}).get(code) or {}).get("last_confirmed_at", 0) or 0)
            item = scan_one(
                raw_code,
                args.days,
                board=args.board,
                is_st=args.st,
                include_warmup=args.include_warmup,
                since=last,
            )
            if manager is not None:
                item["sent"] = send_rsi_alerts(
                    manager, item["code"], item["closes"], name=item["code"], events=item["events"]
                )
                if item["sent"] and only_new:
                    state.setdefault("codes", {})[item["code"]] = {
                        "last_confirmed_at": item["last_confirmed"],
                        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    }
                    state_dirty = True
            item.pop("closes", None)
            item["n_events"] = len(item.pop("events"))
            results.append(item)
        except Exception as exc:  # 单只失败不阻断其余标的
            log_silent_fallback("rsi_alert.scan_one", exc)
            errors.append({"code": raw_code, "error": f"{type(exc).__name__}: {exc}"})
    if manager is not None and state_dirty:
        save_alert_state(args.state, state)

    if args.json:
        print(json.dumps({"results": results, "errors": errors}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            title, content = format_rsi_alert(item["alerts"], name=item["code"])
            if not title:
                extra = f"，已过滤 {item.get('filtered_since', 0)} 条旧事件" if item.get("filtered_since") else ""
                print(f"{item['code']}: 无新 RSI 事件（{item['bars']} 根{extra}）")
                continue
            print(f"\n{title}")
            print(content)
            if "sent" in item:
                print(f"  已推送：{item['sent']} 条")
        for err in errors:
            print(f"[warn] {err['code']} 扫描失败：{err['error']}", file=sys.stderr)

    if errors and not results:
        return 2
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
