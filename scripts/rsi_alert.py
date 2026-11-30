"""
RSI 事件提醒 CLI（P3 生产入口）。

把 `technical.rsi.rsi_events` 的边沿事件（含 cooldown）转成提醒，默认只打印，
加 `--send` 才经 NotificationManager 推送到已配置通道（Bark / 企微 / 钉钉）。
事件口径与 /stock-technical 报告完全同源，不会出现"报告有、提醒无"或重复轰炸。

用法：
    python3 scripts/rsi_alert.py sh600989                 # 打印提醒（dry-run）
    python3 scripts/rsi_alert.py sh600989 sz300750 -j     # JSON（skills 统一用 -j）
    python3 scripts/rsi_alert.py sh600989 --send          # 推送到已配置通道
    python3 scripts/rsi_alert.py sh600989 --days 500      # 指定回看根数

退出码：0 成功；1 部分标的失败；2 全部失败/参数错误。
"""

import argparse
import json
import sys
import os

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


def _closes_of(records) -> list:
    """从 KlineBar / dict 记录中取收盘价序列。"""
    closes = []
    for r in records or []:
        close = r.get("close") if isinstance(r, dict) else getattr(r, "close", None)
        if close is not None and close > 0:
            closes.append(float(close))
    return closes


def scan_one(code: str, days: int = 250) -> dict:
    """扫描单只标的的 RSI 边沿事件（返回 closes 供 --send 复用，输出前再剔除）。"""
    code = normalize_quote_code(code)
    records = get_kline(code, scale=240, datalen=days, adjust="qfq")
    closes = _closes_of(records)
    if not closes:
        raise ValueError(f"{code}: 无有效 K 线")
    events = rsi_events(closes)
    alerts = build_rsi_alerts(code, closes, events=events)
    return {"code": code, "bars": len(closes), "events": events, "alerts": alerts, "closes": closes}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="RSI 事件提醒（边沿触发，默认 dry-run）")
    parser.add_argument("codes", nargs="+", help="股票代码，如 sh600989 sz300750")
    parser.add_argument("-j", "--json", action="store_true", help="输出 JSON")
    parser.add_argument("--days", type=int, default=250, help="回看日线根数（默认 250）")
    parser.add_argument("--send", action="store_true", help="经 NotificationManager 推送")
    args = parser.parse_args(argv)

    results, errors = [], []
    manager = NotificationManager() if args.send else None
    for raw_code in args.codes:
        try:
            item = scan_one(raw_code, args.days)
            if manager is not None:
                item["sent"] = send_rsi_alerts(
                    manager, item["code"], item["closes"], name=item["code"], events=item["events"]
                )
            item.pop("closes", None)
            item["n_events"] = len(item.pop("events"))
            results.append(item)
        except Exception as exc:  # 单只失败不阻断其余标的
            log_silent_fallback("rsi_alert.scan_one", exc)
            errors.append({"code": raw_code, "error": f"{type(exc).__name__}: {exc}"})

    if args.json:
        print(json.dumps({"results": results, "errors": errors}, ensure_ascii=False, indent=2))
    else:
        for item in results:
            title, content = format_rsi_alert(item["alerts"], name=item["code"])
            if not title:
                print(f"{item['code']}: 无 RSI 事件（{item['bars']} 根）")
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
