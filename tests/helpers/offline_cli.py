"""在独立解释器中固定市场时点与取数边界，运行真实 CLI。"""

from __future__ import annotations

import datetime as dt
import math
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
AS_OF = dt.datetime(2026, 12, 11, 16)
STOCKS = ("sh600519", "sh600989", "sh600036", "sh601318", "sz000858", "sz000333")
SYMBOLS = STOCKS + ("sh000001", "sh000300", "sh000905")


def run_offline_cli(script: str, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as tmp:
        cp = subprocess.run(
            [sys.executable, "-I", "-B", __file__, str(ROOT / "scripts" / script), *args],
            cwd=ROOT,
            env={**os.environ, "HOME": tmp, "STOCK_CACHE_DIR": tmp, "TZ": "Asia/Shanghai"},
            text=True,
            capture_output=True,
            timeout=timeout,
        )
    if cp.returncode == 97:
        raise AssertionError(cp.stderr)
    return cp


def _deny_network(event, args):
    # 业务层可能吞掉异常并降级为 no_data，必须让父进程识别到违规访问。
    if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto", "subprocess.Popen"}:
        import traceback

        traceback.print_stack()
        print(f"离线 CLI 禁止联网或启动外部进程 {event}", file=sys.stderr, flush=True)
        os._exit(97)


class _FixedDatetime(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return AS_OF if tz is None else AS_OF.replace(tzinfo=dt.timezone(dt.timedelta(hours=8))).astimezone(tz)


def fixture_kline(code, scale=240, datalen=240, **kwargs):
    from data.config import is_trading_day
    from data.types import KlineBar

    if code not in SYMBOLS:
        return []
    # 按距收盘日的交易日数生成，不同请求长度对应同一段价格历史。
    seed = SYMBOLS.index(code)
    day = AS_OF.date()
    bars = []
    while len(bars) < datalen:
        if is_trading_day(day):
            n = len(bars)
            close = round(100 + seed * 5 - n * (seed + 1) * 0.02 + 2 * math.sin(n / 5 + seed), 2)
            volume = 2_000_000 + n * 1000
            bars.append(
                KlineBar(
                    day=day.isoformat(),
                    open=close - 0.1,
                    high=close + 1,
                    low=close - 1,
                    close=close,
                    volume=volume,
                    amount=volume * close,
                    adjust="qfq",
                    source="fixture",
                    fetch_time=AS_OF.isoformat(),
                )
            )
        day -= dt.timedelta(days=1)
    return bars[::-1]


def _quote(code, **kwargs):
    from data.types import Quote

    if code not in SYMBOLS:
        return None
    previous, last = fixture_kline(code, datalen=2)
    return Quote(
        code=code,
        name="测试行情",
        price=last.close,
        prev_close=previous.close,
        open=last.open,
        high=last.high,
        low=last.low,
        volume=last.volume,
        amount=last.amount,
        change_pct=round((last.close / previous.close - 1) * 100, 2),
        turnover=1.5,
        pe=20,
        pb=3,
        total_cap=1500,
        circulating_cap=1200,
        source="fixture",
        fetch_time=AS_OF.isoformat(),
    )


def fixture_quotes(codes, **kwargs):
    return [q for code in codes if (q := _quote(code))]


def _finance(code, use_cache=True, periods=4):
    from data.types import FinanceMeta, FinanceRecord

    rows = []
    if code.lower() in STOCKS:
        seed = STOCKS.index(code.lower())
        for day in (
            "2026-09-30",
            "2026-06-30",
            "2026-03-31",
            "2025-12-31",
            "2025-09-30",
            "2025-06-30",
            "2025-03-31",
            "2024-12-31",
        )[:periods]:
            rows.append(
                FinanceRecord(
                    report_date=day,
                    period_type={"03": "quarterly", "12": "annual"}.get(day[5:7], "cumulative"),
                    eps=3 + seed,
                    bps=20,
                    roe=15 + seed,
                    revenue_yoy=10 + seed,
                    net_profit_yoy=12 + seed,
                    gross_margin=40,
                    net_margin=20,
                    debt_ratio=30,
                    ocf_per_share=5,
                    source="fixture",
                    fetch_time=AS_OF.isoformat(),
                )
            )
    return rows, FinanceMeta(requested_periods=periods, actual_periods=len(rows), source="fixture")


def _install_sources(script):
    import data

    data.get_kline = fixture_kline
    data.get_quote = _quote
    data.get_quotes = fixture_quotes
    data.get_finance = _finance
    data.get_last_fallback_chain = lambda domain, code=None: [{"event": "empty"}] if code == "sh999999" else []

    if script == "announcements.py":
        import common

        common.http_get = lambda *a, **kw: b'{"rc":0,"data":{"list":[]}}'
    elif script == "market_breadth.py":
        import common.http
        from technical.sentiment import MarketDataFetcher

        common.http.http_get = lambda *a, **kw: (
            b'{"rc":0,"data":{"diff":[{"f104":1200,"f105":800,"f106":20},{"f104":1800,"f105":1200,"f106":30}]}}'
        )
        MarketDataFetcher.get_limit_data = lambda self: {
            "limit_up_count": 60,
            "limit_down_count": 12,
            "continuous_limit_height": 4,
            "broken_limit_rate": 0.25,
        }
    elif script in ("cb.py", "block_trade.py"):
        import common

        common.fetch_with_breaker = lambda *a, **kw: None
    elif script in ("chip.py", "backtest.py", "factor_ic.py", "multi_stock_backtest.py"):
        from data import chip

        chip.fetch_with_breaker = lambda *a, **kw: None
    elif script == "chip_dist.py":
        from fetchers.kline.sina_kline import SinaKlineFetcher

        SinaKlineFetcher.fetch = lambda *a, **kw: []
    elif script == "events.py":
        from data import event

        event.fetch_with_breaker = lambda req, *a, **kw: {
            "type": event._FETCHER_TYPES.get(req.name, req.name),
            "items": [],
        }


if __name__ == "__main__":
    sys.addaudithook(_deny_network)
    sys.argv = sys.argv[1:]
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
    from dev import clock

    clock.freeze(AS_OF)
    script = Path(sys.argv[0]).name
    _install_sources(script)
    if script in ("backtest.py", "factor_ic.py", "multi_stock_backtest.py"):
        from backtest import engine, metrics, cli, walk_forward
        from data import sentiment_panel
        from strategies.factor import ic

        engine.datetime = metrics.datetime = cli.datetime = walk_forward.datetime = _FixedDatetime
        sentiment_panel.load_snapshots = lambda: {}
        ic.IC_FILE = Path.home() / "factor_ic.json"
    runpy.run_path(sys.argv[0], run_name="__main__")
