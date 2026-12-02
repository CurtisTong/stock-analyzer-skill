#!/usr/bin/env python3
"""生成 RSI 自我迭代闭环的确定性合成快照（CI fixture，不依赖网络）。

真实行情快照受数据源协议限制不能随仓库分发（见 docs/data-source-license.md）；
本 fixture 只用于证明「同一条命令、同一份输入 → 同一份决策」的工程闭环，
不代表任何真实市场结论。

用法：
  python3 scripts/dev/gen_rsi_synthetic_fixture.py
  python3 scripts/dev/gen_rsi_synthetic_fixture.py --out tests/fixtures/rsi/synthetic_bars.json.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = PROJECT_ROOT / "tests" / "fixtures" / "rsi" / "synthetic_bars.json.gz"
N_BARS = 800
START = date(2023, 1, 2)
SYMBOLS = 16


def _weekdays(n: int) -> list[str]:
    out: list[str] = []
    d = START
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _series(seed: int, dates: list[str], *, base: float, vol: float, drift_amp: float, phase: float) -> list[dict]:
    rng = random.Random(seed)
    prices = [base]
    for t in range(1, len(dates)):
        drift = drift_amp * math.sin(2 * math.pi * t / 55 + phase) + drift_amp * 0.6 * math.sin(
            2 * math.pi * t / 19 + phase * 1.7
        )
        ret = drift + rng.gauss(0, vol)
        prices.append(max(1.0, prices[-1] * (1 + ret)))
    rows: list[dict] = []
    prev = prices[0]
    for t, price in enumerate(prices):
        gap = rng.gauss(0, vol * 0.35)
        open_ = prev * (1 + gap) if t > 0 else price
        high = max(open_, price) * (1 + abs(rng.gauss(0, vol * 0.5)))
        low = min(open_, price) * (1 - abs(rng.gauss(0, vol * 0.5)))
        rows.append(
            {
                "day": dates[t],
                "open": round(open_, 3),
                "close": round(price, 3),
                "high": round(high, 3),
                "low": round(low, 3),
                "volume": rng.randint(100_000, 5_000_000),
            }
        )
        prev = price
    return rows


def generate() -> dict[str, dict]:
    dates = _weekdays(N_BARS)
    bars: dict[str, dict] = {
        "sh000001": {
            "name": "合成指数",
            "ind": "INDEX",
            "rows": _series(999, dates, base=3000.0, vol=0.008, drift_amp=0.0008, phase=0.0),
        }
    }
    for i in range(SYMBOLS):
        code = f"sh60{i:04d}"
        bars[code] = {
            "name": f"合成标的{i:02d}",
            "ind": "TEST",
            "rows": _series(
                1000 + i,
                dates,
                base=10 + i * 2,
                vol=0.014 + 0.002 * (i % 4),
                drift_amp=0.0010 + 0.0004 * (i % 3),
                phase=i * 0.7,
            ),
        }
    return bars


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 RSI 合成证据 fixture")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    out = Path(args.out)
    if not out.is_absolute():
        out = PROJECT_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = generate()
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    with open(out, "wb") as fh:
        with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
            gz.write(raw)
    print(f"已生成：{out}（{len(payload)} 标的 × {N_BARS} 根，{out.stat().st_size} bytes）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
