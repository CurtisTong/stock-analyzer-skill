#!/usr/bin/env python3
"""用 Baostock（BSD-3，允许分发）生成 RSI 双池证据快照。

真实行情来自腾讯/东财时不能打包分发；Baostock 的 BSD-3 允许随仓库/制品分发，
因此双池 OOS 快照可以落到 `tests/fixtures/rsi/` 里，clean clone 也能 `--strict` 复核。

用法：
  pip install baostock
  python3 scripts/dev/fetch_rsi_baostock.py --pool core \
    --start 2023-08-14 --end 2026-12-02 \
    --out tests/fixtures/rsi/baostock_core.json.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POOL_FILE = PROJECT_ROOT / "scripts" / "config" / "rsi_pools.json"
SECTOR_FILE = PROJECT_ROOT / "scripts" / "data" / "sector_stocks.json"
INDEX_CODE = "sh000001"
FIELDS = "date,open,high,low,close,volume"


def _bs_code(code: str) -> str:
    """sh600000 -> sh.600000；sh000001 -> sh.000001。"""
    if not code or len(code) < 3 or not code[:2].isalpha():
        return code
    return f"{code[:2]}.{code[2:]}"


def _supported(code: str) -> bool:
    # Baostock 对科创板 688 支持不稳定；双池只用沪深主板/创业板，保证可复现。
    return code.startswith(("sh6", "sz0", "sz3")) and not code.startswith("sh688")


def _load_pool(name: str) -> tuple[list[str], dict[str, tuple[str, str]], set[str]]:
    data = json.loads(POOL_FILE.read_text(encoding="utf-8"))
    entry = data["pools"][name]
    codes = [c for c in entry["stocks"] if _supported(c)]
    delisted = {str(c) for c in (entry.get("delisted") or [])}
    sectors: dict[str, list[str]] = {}
    if SECTOR_FILE.is_file():
        raw = json.loads(SECTOR_FILE.read_text(encoding="utf-8"))
        for sector, values in raw.items():
            if isinstance(values, list):
                for c in values:
                    if isinstance(c, str):
                        sectors.setdefault(c, []).append(str(sector))
    labels: dict[str, tuple[str, str]] = {
        c: (c, sectors.get(c, ["baostock"])[0] if sectors.get(c) else "baostock") for c in codes
    }
    for c, meta in (entry.get("labels") or {}).items():
        if c in labels and isinstance(meta, list) and len(meta) >= 2:
            labels[c] = (str(meta[0]), str(meta[1]))
    # core 用原 POOL 的友好名称；导入失败则退回代码
    try:
        from rsi_event_study import POOL

        for c, n, ind in POOL:
            if c in labels:
                labels[c] = (n, ind)
    except Exception:
        pass
    return codes, labels, delisted


def available_pools() -> list[str]:
    try:
        data = json.loads(POOL_FILE.read_text(encoding="utf-8"))
        pools = data.get("pools")
        if isinstance(pools, dict):
            return sorted(str(k) for k in pools)
    except (OSError, json.JSONDecodeError):
        pass
    return ["core", "extended"]


def _login(bs):
    lg = bs.login()
    if lg.error_code != "0":
        raise RuntimeError(f"Baostock 登录失败：{lg.error_code} {lg.error_msg}")


def _query(bs, code: str, start: str, end: str):
    """查询单只；会话过期（10001001）时重登重试一次。"""
    rs = bs.query_history_k_data_plus(
        _bs_code(code), FIELDS, start_date=start, end_date=end, frequency="d", adjustflag="2"
    )
    if rs.error_code != "0":
        bs.logout()
        _login(bs)
        rs = bs.query_history_k_data_plus(
            _bs_code(code), FIELDS, start_date=start, end_date=end, frequency="d", adjustflag="2"
        )
    return rs


def fetch(pool_name: str, start: str, end: str, codes_override: list[str] | None = None) -> dict:
    import baostock as bs

    _login(bs)
    codes, labels, delisted = _load_pool(pool_name)
    if codes_override:
        codes = [c for c in codes_override if _supported(c)]
        labels = {c: labels.get(c, (c, "baostock")) for c in codes}
    bars: dict[str, dict] = {}
    try:
        for i, code in enumerate([*codes, INDEX_CODE]):
            # Baostock 会话会过期（10001001），每 8 只主动重登一次；单只再兜底重试。
            if i and i % 8 == 0:
                bs.logout()
                _login(bs)
            name, ind = labels.get(code, ("上证指数", "INDEX"))
            rs = _query(bs, code, start, end)
            rows: list[dict] = []
            while rs.error_code == "0" and rs.next():
                d = dict(zip(rs.fields, rs.get_row_data()))
                try:
                    close = float(d["close"])
                    open_ = float(d["open"])
                except (KeyError, TypeError, ValueError):
                    continue
                if close <= 0 or open_ <= 0:
                    continue
                rows.append(
                    {
                        "day": d["date"],
                        "open": open_,
                        "close": close,
                        "high": float(d["high"] or close),
                        "low": float(d["low"] or close),
                        "volume": float(d["volume"] or 0),
                    }
                )
            if len(rows) < 100:
                print(f"[warn] {code} 仅 {len(rows)} 根，跳过（{rs.error_code} {rs.error_msg}）", file=sys.stderr)
                continue
            meta: dict[str, object] = {"name": name, "ind": ind, "source": "baostock", "adjust": "qfq", "rows": rows}
            if code in delisted:
                meta["delisted"] = True
            bars[code] = meta
            print(f"{code}: {len(rows)} 根（{rows[0]['day']}→{rows[-1]['day']}）", file=sys.stderr)
    finally:
        bs.logout()
    return bars


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Baostock RSI 证据池快照生成")
    parser.add_argument("--pool", choices=available_pools(), required=True)
    parser.add_argument("--start", default=None, help="起始日（默认取池配置 window.start，否则 2023-08-14）")
    parser.add_argument("--end", default=None, help="结束日（默认取池配置 window.end，否则 2026-12-02）")
    parser.add_argument("--out", required=True)
    parser.add_argument("--codes", default="", help="逗号分隔的代码覆盖（并行分片用；仍会追加指数）")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if not out.is_absolute():
        out = PROJECT_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    override = [c.strip() for c in args.codes.split(",") if c.strip()] if args.codes else None
    cfg = json.loads(POOL_FILE.read_text(encoding="utf-8"))
    win = (cfg.get("pools", {}).get(args.pool) or {}).get("window") or {}
    start = args.start or str(win.get("start") or "2023-08-14")
    end = args.end or str(win.get("end") or "2026-12-02")
    bars = fetch(args.pool, start, end, override)
    if INDEX_CODE not in bars:
        print(f"[error] 缺少指数 {INDEX_CODE}", file=sys.stderr)
        return 2
    raw = json.dumps(bars, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    with open(out, "wb") as fh:
        with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
            gz.write(raw)
    print(
        f"已生成：{out}（{len(bars)} 标的，{out.stat().st_size} bytes；{datetime.now().isoformat(timespec='seconds')}）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
