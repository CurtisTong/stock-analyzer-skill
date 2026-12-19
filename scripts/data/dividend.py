"""真实分红数据接入（东方财富分红明细 + 本地缓存）。

P0-3 背景：``dividend_score`` 原先在缺股息率字段时用 PE 倒数×行业默认分红率
冒充股息率，且 ``consecutive_dividend_years`` 缺失被写成 0，导致红利因子退化
为"低 PE 代理"。本模块提供真实分红快照：

- 从东方财富 ``RPT_SHAREBONUS_DET`` 分红明细按代码拉取历史现金分红；
- 计算近 12 个月已实施现金分红对应 DPS、连续分红年数与分红率；
- 写入本地磁盘缓存（默认 7 天），筛选管线只读缓存、不逐股触网；
- 刷新入口 ``refresh_dividend_snapshots`` 可按需并发拉取并落缓存。

网络失败/无数据时返回空快照，调用方应保持字段缺失（None），不得回退为 PE 代理。
"""

from __future__ import annotations

import json
import logging
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from typing import Any, Iterable

from common import normalize_quote_code, to_float
from common.cache import cache_key_for_stock, get_json, set_json

logger = logging.getLogger(__name__)

_DIVIDEND_URL = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get?"
    "sortColumns=EX_DIVIDEND_DATE&sortTypes=-1&pageSize=50&pageNumber=1"
    "&reportName=RPT_SHAREBONUS_DET&columns=ALL&filter={filter}"
)
_SNAPSHOT_TTL = 7 * 24 * 3600
_FETCH_TIMEOUT = 15


def _bare_code(code: str) -> str:
    code = normalize_quote_code(code or "")
    if code[:2] in ("sh", "sz", "bj"):
        return code[2:]
    return code


def _parse_dividend_records(
    records: Iterable[dict],
    *,
    as_of: date | None = None,
) -> dict[str, Any]:
    """把东财分红明细换算为近 12 个月 DPS 与连续分红年数。

    ``PRETAX_BONUS_RMB`` 是每 10 股税前派息（如 10 派 16.5 元 → 16.5），
    换算为每股 DPS 时除以 10；仅统计已实施分配（``ASSIGN_PROGRESS`` 含"实施"）。
    """
    end = as_of or date.today()
    # 年度分红可能跨年实施/除权，TTM 窗口留出闰年与派息日顺延余量。
    start_ttm = end - timedelta(days=370)
    ttm_dps = 0.0
    latest_ex_date = ""
    latest_fy_by_year: dict[int, float] = {}
    end_iso = end.isoformat()

    for item in records or ():
        if not isinstance(item, dict):
            continue
        progress = str(item.get("ASSIGN_PROGRESS") or "")
        if progress and "实施" not in progress:
            continue
        ex_date = str(item.get("EX_DIVIDEND_DATE") or "")[:10]
        # 无实施状态且无除权日的记录无法确认已实施，跳过；未来除权日不纳入历史/TTM。
        if not progress and not ex_date:
            continue
        if ex_date and ex_date > end_iso:
            continue
        dps10 = to_float(item.get("PRETAX_BONUS_RMB"), 0.0)
        if dps10 <= 0:
            continue
        if ex_date and start_ttm.isoformat() <= ex_date <= end_iso:
            ttm_dps += dps10 / 10.0
            if not latest_ex_date or ex_date > latest_ex_date:
                latest_ex_date = ex_date
        report_date = str(item.get("REPORT_DATE") or "")[:10]
        if len(report_date) >= 4 and report_date[:4].isdigit():
            year = int(report_date[:4])
            latest_fy_by_year[year] = latest_fy_by_year.get(year, 0.0) + dps10 / 10.0

    consecutive_years = 0
    latest_fy = None
    latest_fy_dps = 0.0
    if latest_fy_by_year:
        latest_fy = max(latest_fy_by_year)
        latest_fy_dps = latest_fy_by_year[latest_fy]
        # A 股年报分红通常在次年 5–7 月实施；年初/年中查询上一年度（甚至前一年）
        # 的已实施分红仍属有效连续性证据，不能因 end.year-1 硬截断误清零。
        if latest_fy >= end.year - 2:
            year = latest_fy
            while latest_fy_by_year.get(year, 0.0) > 0:
                consecutive_years += 1
                year -= 1

    return {
        "dps": round(ttm_dps, 4),
        "consecutive_dividend_years": consecutive_years if latest_fy is not None else None,
        "latest_fy": latest_fy,
        "latest_fy_dps": round(latest_fy_dps, 4),
        "latest_ex_date": latest_ex_date,
    }


def _yield_pct(snapshot: dict[str, Any], price: float) -> float | None:
    price = to_float(price)
    if price <= 0:
        return None
    return round(to_float(snapshot.get("dps"), 0.0) / price * 100.0, 4)


def _snapshot_key(code: str) -> str:
    return cache_key_for_stock("dividend", normalize_quote_code(code))


def get_cached_dividend_snapshot(code: str, *, price: float | None = None) -> dict[str, Any] | None:
    """只读本地缓存的分红快照；未命中或缓存损坏返回 None。"""
    try:
        snapshot = get_json(_snapshot_key(code), _SNAPSHOT_TTL)
    except Exception as e:  # noqa: BLE001 - 缓存损坏不应阻断选股
        logger.warning("分红缓存读取失败 %s: %s", code, e)
        return None
    if not isinstance(snapshot, dict):
        return None
    out = dict(snapshot)
    if price is not None:
        y = _yield_pct(out, price)
        out["dividend_yield"] = y
    return out


def fetch_dividend_snapshot(code: str, *, timeout: int = _FETCH_TIMEOUT) -> dict[str, Any] | None:
    """从东方财富拉取单只股票分红快照并写入缓存；失败返回 None。"""
    bare = _bare_code(code)
    if not bare:
        return None
    filter_expr = f'(SECURITY_CODE="{bare}")'
    url = _DIVIDEND_URL.format(filter=urllib.parse.quote(filter_expr))
    try:
        from common import http_get

        raw = http_get(url, timeout=timeout, max_retries=0)
        payload = json.loads(raw)
        records = ((payload.get("result") or {}).get("data") or []) if isinstance(payload, dict) else []
    except Exception as e:  # noqa: BLE001 - 分红是可选增强数据
        logger.warning("分红数据获取失败 %s: %s", code, e)
        return None
    snapshot = _parse_dividend_records(records)
    snapshot["fetched_at"] = int(time.time())
    try:
        set_json(_snapshot_key(code), snapshot)
    except Exception as e:  # noqa: BLE001
        logger.warning("分红缓存写入失败 %s: %s", code, e)
    return snapshot


def refresh_dividend_snapshots(codes: Iterable[str], *, max_workers: int = 4) -> dict[str, dict[str, Any]]:
    """并发刷新多只股票分红快照（CLI 预处理/研究用；筛选管线不隐式调用）。"""
    normalized = list(dict.fromkeys(normalize_quote_code(c) for c in codes if c))
    result: dict[str, dict[str, Any]] = {}
    if not normalized:
        return result
    with ThreadPoolExecutor(max_workers=max(1, min(max_workers, 8))) as ex:
        futures = {ex.submit(fetch_dividend_snapshot, code): code for code in normalized}
        for future in as_completed(futures):
            code = futures[future]
            try:
                snapshot = future.result()
            except Exception as e:  # noqa: BLE001 - 单票失败跳过并留日志
                logger.warning("分红快照刷新失败 %s: %s", code, e)
                snapshot = None
            if snapshot is not None:
                result[code] = snapshot
    return result


def enrich_finance_with_dividend(
    code: str,
    quote: dict,
    fin: dict,
    *,
    allow_network: bool = False,
) -> dict:
    """把真实分红字段补进财务 dict（不覆盖已有字段，缺失才补）。

    筛选管线使用 ``allow_network=False``：仅消费本地缓存，保证全市场筛选零额外
    网络等待；显式刷新用 ``refresh_dividend_snapshots``。
    """
    if not isinstance(fin, dict):
        return fin
    if all(fin.get(k) is not None for k in ("dividend_yield", "consecutive_dividend_years")):
        return fin
    price = to_float(quote.get("price"))
    snapshot = get_cached_dividend_snapshot(code, price=price)
    if snapshot is None and allow_network:
        snapshot = fetch_dividend_snapshot(code)
        if snapshot is not None:
            snapshot["dividend_yield"] = _yield_pct(snapshot, price)
    if not snapshot:
        return fin
    enriched = dict(fin)
    if enriched.get("dps") is None and snapshot.get("dps") is not None:
        enriched["dps"] = snapshot.get("dps")
    if enriched.get("dividend_yield") is None and snapshot.get("dividend_yield") is not None:
        enriched["dividend_yield"] = snapshot.get("dividend_yield")
    if enriched.get("consecutive_dividend_years") is None and snapshot.get("consecutive_dividend_years") is not None:
        enriched["consecutive_dividend_years"] = snapshot.get("consecutive_dividend_years")
    return enriched
