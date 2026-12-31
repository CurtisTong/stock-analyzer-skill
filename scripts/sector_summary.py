#!/usr/bin/env python3
"""板块涨跌幅汇总 CLI（v1.20.1 新增）。

背景:
    market / sector skill 此前只能用 sector_etf.csv 内的 15 个 ETF + quote.py 拼装,
    覆盖度低且不是真实板块榜;且 WebFetch 解析 push2 JSON 时会把百分号单位
    (`f3=6.95`) 错解读为绝对值。

设计:
    优先级 (auto 模式):
      1. akshare 同花顺板块汇总 (stock_board_industry_summary_ths) —— 主路径,
         字段全(净流入/领涨股/上涨家数等),百分号字段已正确缩放
      2. 东方财富 push2 clist 接口 —— 备选,部分网络被风控时降级
      3. 失败时 data_quality.degraded_fields 标记 ["source"],不阻断

输出 schema:
    {
      "as_of": "2026-08-11T08:00:00",
      "source": "ths" | "eastmoney" | "none",
      "items": [
        {"rank": 1, "code": "BK...", "name": "医疗服务",
         "change_pct": 4.59, "lead_stock": "毕得医药", "lead_change_pct": 20.00,
         "turnover_yi": 708.44, "net_inflow_yi": 7.50,
         "up_count": 53, "down_count": 3},
        ...
      ],
      "data_quality": {"degraded_fields": [], "source": "ths"}
    }

用法:
    python3 scripts/sector_summary.py -j
    python3 scripts/sector_summary.py -j --top 30 --source ths
    python3 scripts/sector_summary.py -j --sector 医疗服务
"""

import argparse
from common.cli_base import create_parser, handle_errors
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from common.exceptions.silent_fallback import log_silent_fallback

# 允许直接 `python3 scripts/sector_summary.py` 跑（无需 PYTHONPATH）
sys.path.insert(0, str(Path(__file__).resolve().parent))

EASTMONEY_PUSH2 = "https://push2.eastmoney.com/api/qt/clist/get"
DEFAULT_TIMEOUT = 15  # 单次 HTTP 兜底秒


def _normalize_ths_row(rank: int, row) -> dict:
    """akshare 同花顺行 → 统一 schema."""
    return {
        "rank": rank,
        "code": "",  # ths 接口不暴露 BK 代码
        "name": str(row.get("板块", "")),
        "change_pct": _to_float(row.get("涨跌幅")),
        "lead_stock": str(row.get("领涨股", "")),
        "lead_change_pct": _to_float(row.get("领涨股-涨跌幅")),
        "turnover_yi": _to_float(row.get("总成交额")),
        "net_inflow_yi": _to_float(row.get("净流入")),
        "up_count": (int(row.get("上涨家数", 0) or 0) if _finite(row.get("上涨家数")) else 0),
        "down_count": (int(row.get("下跌家数", 0) or 0) if _finite(row.get("下跌家数")) else 0),
    }


def _finite(v) -> bool:
    """数值可用性判断（NaN/None 视为不可用）。"""
    try:
        return float(v) == float(v)  # NaN != NaN
    except (TypeError, ValueError):
        return False


def _clist_rows(diff) -> list:
    """东财 clist 的 diff 归一化。

    2026-11 起 push2 clist 的 `data.diff` 由 list 改为 {"0": {...}, ...}
    字典（按序号键），旧代码 `rows[:top]` 在字典上抛
    `TypeError: unhashable type: 'slice'`，导致东财备选路径整条不可用。
    这里统一成按序号排序的 list；无法识别的结构返回空 list。
    """
    if isinstance(diff, list):
        return diff
    if isinstance(diff, dict):

        def _key(k):
            try:
                return int(k)
            except (TypeError, ValueError):
                return 1 << 60

        return [diff[k] for k in sorted(diff, key=_key)]
    return []


def _normalize_eastmoney_row(rank: int, item: dict) -> dict:
    """东方财富 push2 行 → 统一 schema."""
    return {
        "rank": rank,
        "code": str(item.get("f12", "")),
        "name": str(item.get("f14", "")),
        # fltt=2 已加（v1.31），f3 为原值百分比（6.95 = 6.95%），与 concept.py/pool.py 同口径
        "change_pct": _to_float(item.get("f3")) if item.get("f3") else 0.0,
        "lead_stock": str(item.get("f104", "") or ""),
        "lead_change_pct": _to_float(item.get("f105")) if item.get("f105") else 0.0,
        "turnover_yi": _to_float(item.get("f6")) / 1e8,
        "net_inflow_yi": 0.0,  # push2 不直接给板块净流入，需二次 fetch
        "up_count": 0,
        "down_count": 0,
    }


def _to_float(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def fetch_ths_summary(top: int = 30) -> dict:
    """主路径: akshare 同花顺板块汇总."""
    import akshare as ak  # 延迟导入,避免无 akshare 时阻塞

    df = ak.stock_board_industry_summary_ths()
    # 按涨跌幅降序排序
    df_sorted = df.sort_values("涨跌幅", ascending=False).head(top)
    items = [_normalize_ths_row(i + 1, row) for i, (_, row) in enumerate(df_sorted.iterrows())]
    return {
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "ths",
        "items": items,
        "data_quality": {"degraded_fields": [], "source": "ths"},
    }


def fetch_eastmoney_summary(top: int = 30) -> dict:
    """备选路径: 东方财富 push2 clist (行业板块 m:90+t:2)."""
    socket.setdefaulttimeout(DEFAULT_TIMEOUT)
    # fltt=2（v1.31 对齐 concept.py/pool.py 的 clist 约定）：服务端返回原值
    # 百分比（6.95 表示 6.95%），不再需要 /100 还原——此前无 fltt 时按
    # ×100 整数处理属推断口径，且 f105（领涨幅）与 f3 用了同一套转换，
    # 与全仓库其他 clist 调用（均 fltt=2、无 /100）保持唯一口径
    params = (
        f"fid=f3&po=1&pz={top}&pn=1&fltt=2&invt=2" f"&fs=m:90+t:2" f"&fields=f1,f2,f3,f4,f5,f6,f12,f14,f104,f105,f128"
    )
    url = f"{EASTMONEY_PUSH2}?{params}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            "Referer": "https://quote.eastmoney.com/center/gridlist.html",
            "Accept": "application/json,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    diff = data.get("data") or {}
    rows = _clist_rows(diff if isinstance(diff, list) else diff.get("diff", []))
    items = [_normalize_eastmoney_row(i + 1, r) for i, r in enumerate(rows[:top]) if isinstance(r, dict)]
    return {
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "eastmoney",
        "items": items,
        "data_quality": {"degraded_fields": [], "source": "eastmoney"},
    }


def fetch_sector_summary(source: str = "auto", top: int = 30) -> dict:
    """入口函数: 按 source 参数返回板块数据."""
    sources_tried: list[str] = []
    errors: dict[str, str] = {}

    order = ["ths", "eastmoney"] if source == "auto" else [source]

    for src in order:
        if src == "ths":
            try:
                return fetch_ths_summary(top)
            except Exception as e:
                log_silent_fallback("sector_summary.fetch_sector_summary", e)
                errors["ths"] = f"{type(e).__name__}: {e}"
                sources_tried.append("ths")
                continue
        if src == "eastmoney":
            try:
                return fetch_eastmoney_summary(top)
            except (
                urllib.error.URLError,
                socket.timeout,
                json.JSONDecodeError,
                OSError,
                AttributeError,
                TypeError,
            ) as e:
                errors["eastmoney"] = f"{type(e).__name__}: {e}"
                sources_tried.append("eastmoney")
                continue

    # 全部失败
    return {
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "none",
        "items": [],
        "data_quality": {
            "degraded_fields": ["source"],
            "source": "none",
            "tried": sources_tried,
            "errors": errors,
        },
    }


def filter_by_name(items: list, sector_name: str) -> list:
    """按板块名模糊匹配（中文包含匹配）。"""
    if not sector_name:
        return items
    return [it for it in items if sector_name in it.get("name", "")]


def main():
    parser = create_parser(description="板块涨跌幅汇总")
    parser.add_argument(
        "--source",
        choices=["auto", "ths", "eastmoney"],
        default="auto",
        help="数据源优先级（默认 auto: ths → eastmoney）",
    )
    parser.add_argument("--top", type=int, default=30, help="输出 Top N（默认 30）")
    parser.add_argument(
        "--sector",
        default="",
        help="按板块名过滤（模糊匹配；启用时拉取全榜再过滤，不受 --top 截断影响）",
    )
    parser.add_argument(
        "--multi-horizon",
        action="store_true",
        help="输出板块多周期强度（1/5/10/20 日涨幅、相对沪深 300 超额与启动/主升/退潮判定）",
    )
    parser.add_argument(
        "--sectors",
        default="",
        help="配合 --multi-horizon 使用的板块列表，逗号分隔（留空用内置核心行业）",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=45,
        help="配合 --multi-horizon 使用的回溯自然日（默认 45）",
    )
    args = parser.parse_args()

    # [review P3] main 未接 handle_errors：抓取/渲染异常时直接抛 traceback，
    # 统一走基座错误三明治 + 非 0 退出码。
    with handle_errors():
        if args.multi_horizon:
            from business.theme_strength import analyze_theme_strength, render_theme_strength_markdown

            sector_list = [s.strip() for s in args.sectors.split(",") if s.strip()] if args.sectors else None
            if not sector_list and args.sector:
                sector_list = [args.sector.strip()]
            report = analyze_theme_strength(sector_list, days=args.days)
            if args.json_output:
                print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
            else:
                print(render_theme_strength_markdown(report))
            return

        # --sector 必须在截断前过滤：目标板块可能不在 Top N 内，
        # 先 head(top) 再过滤会静默返回空列表（2026-11-02 skill 审查 P1）
        fetch_top = max(args.top, 500) if args.sector else args.top
        result = fetch_sector_summary(source=args.source, top=fetch_top)
        if args.sector:
            board_size = len(result["items"])
            result["items"] = filter_by_name(result["items"], args.sector)
            # 重排 rank
            for i, it in enumerate(result["items"], start=1):
                it["rank"] = i
            # 机器可读的过滤元信息：空结果不再无解释
            result["filter"] = {
                "sector": args.sector,
                "matched": len(result["items"]),
                "board_size": board_size,
            }

        if args.json_output:
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return

        # 文本表格输出
        print(f"📊 板块涨跌幅榜 ({result['as_of']})  来源: {result['source']}")
        if args.sector and not result["items"]:
            print(
                f"⚠️ 板块「{args.sector}」模糊匹配无命中（全榜 {result.get('filter', {}).get('board_size', 0)} 个板块）"
            )
        if result["data_quality"].get("degraded_fields"):
            print(
                f"⚠️ 数据降级: {result['data_quality']['degraded_fields']} "
                f"(尝试 {result['data_quality'].get('tried', [])})"
            )
        print(
            f"{'#':<3} {'名称':<10} {'涨跌幅%':>8} {'领涨股':<10} "
            f"{'领涨幅%':>8} {'成交(亿)':>10} {'净流入(亿)':>10} {'涨/跌':>8}"
        )
        print("-" * 80)
        for it in result["items"]:
            print(
                f"{it['rank']:<3} {it['name'][:9]:<10} {it['change_pct']:>+8.2f} "
                f"{it['lead_stock'][:9]:<10} {it['lead_change_pct']:>+8.2f} "
                f"{it['turnover_yi']:>10.1f} {it['net_inflow_yi']:>+10.1f} "
                f"{it['up_count']:>3}/{it['down_count']:<3}"
            )


if __name__ == "__main__":
    main()
