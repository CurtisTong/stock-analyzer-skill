#!/usr/bin/env python3
"""
热度榜（活跃 Top N）。

「热度」代理指标：成交额（元）× log(1+换手率%）
  - 成交额是市场关注度的硬指标（大资金必须有成交）
  - 换手率体现「换手活跃度」（过滤冷门大市值蓝筹的伪高成交）
  - log 抑制极端值影响，避免单只巨无霸霸榜

支持两种模式：
  - 单日榜：实时成交额 × 换手率（默认）
  - 多日榜：--days N，按近 N 个交易日累计成交额排序

跨日合并：--merge N 合并最近 N 个交易日的快照
          输出在 N 日中重复出现 ≥ K 次的股票（K 默认 ⌊N/2⌋+1）

输出到 stdout + 快照文件（data/snapshots/hot_rank/YYYY-MM-DD/）。
"""

import argparse
import json
import logging
import math
import sys
from datetime import datetime
from pathlib import Path

# [review P3] sys.path.insert 必须先于项目内 import（原导入挤在 docstring 之前）
sys.path.insert(0, str(Path(__file__).resolve().parent))

from common.cli_base import create_parser, emit_error, handle_errors  # noqa: E402
from common import DATA_DIR, parallel_map, atomic_write_json  # noqa: E402
from common.exceptions.silent_fallback import log_silent_fallback  # noqa: E402
from data import get_quote, get_kline
from snapshots import list_snapshots, load_snapshot

logger = logging.getLogger(__name__)

HOT_RANK_DIR = Path(DATA_DIR) / "snapshots" / "hot_rank"

# §16.5-1 第五轮：换手率缺失时的**中性代理值**。
# Quote.turnover 缺失时属性仍是 0.0（兼容全仓），若直接代入
# ``log1p(turnover)`` 会得 0 → 热门票 hot_score 被当成"零换手"直接归零/垫底。
# 用 1.0 作中性代理（与多日榜既有 ``max(turnover, 1)`` 口径一致），并在输出里
# 通过 missing_fields/turnover_missing 显式披露"该票换手率缺失"。
_NEUTRAL_TURNOVER = 1.0


def _quote_missing(q, field_name: str) -> bool:
    """Quote 字段是否缺失（缺失 ≠ 真实 0；§16.5-1）。"""
    checker = getattr(q, "is_missing", None)
    return bool(checker(field_name)) if callable(checker) else False


def _load_all_stocks() -> list:
    """加载全市场股票池（all_stocks.json），排除北交所。

    缺文件时抛 FileNotFoundError（而非 SystemExit），由 main() 统一转成
    「JSON error + exit 1」——§13.5 第 1 条要求 -j 失败时 stdout 仍是合法 JSON。
    """
    path = Path(DATA_DIR) / "all_stocks.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} 不存在，请先运行: python3 scripts/init_pool.py --full-market")
    data = json.loads(path.read_text(encoding="utf-8"))
    codes = []
    for key in ("主板沪", "主板深", "创业板", "科创板"):
        codes.extend(data.get(key, []))
    return codes


def _filter_eligible(quotes: list) -> list:
    """过滤 ST/停牌/无成交/北交所。

    §16.5-1：换手率**缺失**（``quote.is_missing("turnover")``，属性仍是 0.0 占位）
    不等于"零换手无成交"——此时只要求成交额 > 0 即可入选（缺失换手率不参与
    剔除判定）；真实换手率 0（非缺失）仍按无成交剔除。
    """
    out = []
    for q in quotes:
        name = q.name or ""
        if "ST" in name or "退" in name:
            continue
        if q.price <= 0 or q.amount <= 0:
            continue
        if not _quote_missing(q, "turnover") and q.turnover <= 0:
            continue
        out.append(q)
    return out


def _hot_score(amount: float, turnover: float | None, *, turnover_missing: bool = False) -> float:
    """综合热度分 = amount × log(1 + turnover)。

    §16.5-1：turnover 缺失时不得用 0（``log1p(0)=0`` → 热度直接归零/垫底），
    改用中性代理 ``_NEUTRAL_TURNOVER``，让"未知换手"不影响成交额这个主信号的排序。
    """
    if turnover_missing or turnover is None:
        turnover = _NEUTRAL_TURNOVER
    return amount * math.log1p(max(turnover, 0))


def _fetch_quotes_batched(codes: list, batch: int = 600, per_timeout: int = 180) -> list:
    """分批并行拉 quote，每批用更长的 timeout 避免大池子超时。"""

    all_quotes = []
    total = len(codes)
    for i in range(0, total, batch):
        sub = codes[i : i + batch]
        results = parallel_map(lambda c: get_quote(c, use_cache=True), sub, timeout=per_timeout)
        all_quotes.extend([q for q in results.values() if q is not None])
        print(
            f"  · {min(i + batch, total)}/{total} ({sum(1 for v in results.values() if v is not None)} 成功)",
            flush=True,
        )
    return all_quotes


def rank_today(codes: list, top: int = 100) -> list:
    """单日热度榜：实时成交额 × 换手率。"""
    print(
        f"📡 拉取 {len(codes)} 只股票实时行情（分批 600，timeout 180s/批）...",
        flush=True,
    )
    all_quotes = _fetch_quotes_batched(codes)
    eligible = _filter_eligible(all_quotes)
    print(f"✅ 有效样本: {len(eligible)} 只（已过滤 ST/停牌/无成交）", flush=True)

    for q in eligible:
        # §16.5-1：换手率缺失 → 中性代理，不把 0 当"零换手"（JSON 里 turnover 由
        # Quote.to_dict() 输出 None + missing_fields 披露缺失）。
        q.hot_score = _hot_score(q.amount, q.turnover, turnover_missing=_quote_missing(q, "turnover"))

    eligible.sort(key=lambda q: q.hot_score, reverse=True)
    return eligible[:top]


def _recent_amount_from_bars(bars: list) -> tuple[float | None, bool]:
    """近 N 日累计成交额；amount 缺失时按 volume×均价估算并显式标记（P2-1）。

    P2-1（2026-11-30 review §14.5-1）：多日榜原先 ``sum((b.amount or 0) ...)``，
    新浪/akshare 源 amount 全 0 → recent_amount=0、hot_score=0，排序失效且看起来
    像"没成交"。现在：
    - amount 可用（amount_missing=False 且 > 0）：直接用真实成交额；
    - amount 缺失但 volume/价格可用：按 ``volume × 均价`` 估算（与
      ``rank_historical`` 既有口径一致），并返回 estimated=True 供输出披露；
    - 两者都不可用：返回 (None, False)——不写 0，调用方输出 hot_score=null 排末尾。

    Returns:
        (累计成交额或 None, 是否含估算值)
    """
    total = 0.0
    found = False
    estimated = False
    for bar in bars:
        amount = getattr(bar, "amount", 0.0) or 0.0
        if not getattr(bar, "amount_missing", False) and float(amount) > 0:
            total += float(amount)
            found = True
            continue
        volume = float(getattr(bar, "volume", 0) or 0)
        high = float(getattr(bar, "high", 0) or 0)
        low = float(getattr(bar, "low", 0) or 0)
        close = float(getattr(bar, "close", 0) or 0)
        avg_price = (high + low) / 2 if high > 0 and low > 0 else close
        if volume > 0 and avg_price > 0:
            total += volume * avg_price
            found = True
            estimated = True
    if not found:
        return None, False
    return total, estimated


def rank_recent_days(codes: list, days: int, top: int = 100) -> list:
    """多日热度榜：粗筛 + 拉 K 线 + 近 N 日累计成交额排序。"""
    print(
        f"📊 多日榜模式: 先用单日成交额粗筛 Top {top * 3}，再算近 {days} 日累计",
        flush=True,
    )
    rough = rank_today(codes, top=top * 3)
    target_codes = [q.code for q in rough]

    print(f"📡 拉取 {len(target_codes)} 只的近 {days} 日 K 线...", flush=True)
    kline_map = parallel_map(
        lambda c: get_kline(c, scale=240, datalen=days + 2),
        target_codes,
        timeout=60,
    )

    rows = []
    for q in rough:
        bars = kline_map.get(q.code) or []
        bars = bars[-days:] if len(bars) > days else bars
        # P2-1：amount 缺失不得当 0（会让多日榜排序失效且看起来"全无成交"）。
        # 缺失时用 volume×均价估算并披露；两者都不可用 → hot_score=None 排末尾。
        recent_amount, amount_estimated = _recent_amount_from_bars(bars)
        # 退而用：单日换手率作 turnover 代理（K线无 turnover 字段）。
        # §16.5-1：换手率缺失时显式用中性代理，不用 0（log1p(0)=0 会让热度归零）。
        turnover_missing = _quote_missing(q, "turnover")
        turnover_proxy = _NEUTRAL_TURNOVER if turnover_missing else max(q.turnover, 1)
        hot = recent_amount * math.log1p(turnover_proxy) if recent_amount is not None else None
        rows.append(
            {
                "code": q.code,
                "name": q.name,
                "price": q.price,
                "change_pct": q.change_pct,
                "amount_1d": q.amount,
                "amount_recent": recent_amount,
                "amount_recent_estimated": amount_estimated,
                # §16.5-1：缺失换手率显式标记（展示层据此标注"换手未知"）。
                "turnover_missing": turnover_missing,
                "hot_score": hot,
            }
        )

    # None（成交额不可用）不得参与排序当 0，统一排到末尾
    rows.sort(key=lambda r: (r["hot_score"] is None, -(r["hot_score"] or 0.0)))
    return rows[:top]


def rank_historical(codes: list, date_str: str, top: int = 100) -> list:
    """历史某日热度榜：用 K 线 amount 排序模拟「那天」的热度榜。

    Args:
        date_str: YYYY-MM-DD 格式
    """
    target_date = datetime.strptime(date_str, "%Y-%m-%d")
    # K 线 datalen 需要足够覆盖到 date_str
    days_back = (datetime.now() - target_date).days + 5
    if days_back < 10:
        days_back = 10

    print(f"📅 历史日榜模式: {date_str} (回溯 {days_back} 个交易日)", flush=True)
    # 粗筛：先按当日成交额筛 Top 300
    rough = rank_today(codes, top=top * 3)
    target_codes = [q.code for q in rough]

    print(
        f"📡 拉取 {len(target_codes)} 只的 K 线（直调 sina fetcher 绕开 manager）...",
        flush=True,
    )
    from fetchers.kline.sina_kline import SinaKlineFetcher
    import time as _t

    fetcher = SinaKlineFetcher()
    kline_map = {}
    succ_count = 0
    for idx, code in enumerate(target_codes, 1):
        bars = None
        for attempt in range(3):
            try:
                bars = fetcher.fetch(code, scale=240, datalen=days_back + 2)
            except Exception as e:
                # v1.16.0 MEDIUM: 显式记录静默降级，便于 grep
                from common.exceptions import log_silent_fallback

                log_silent_fallback(
                    location="scripts.hot_rank.fetch_kline",
                    exception=e,
                    fallback_reason="K线获取连续失败 → bars=None 跳过后续",
                )
                bars = None
            if bars:
                break
            _t.sleep(0.3)
        if bars:
            kline_map[code] = bars
            succ_count += 1
        if idx % 10 == 0 or idx == len(target_codes):
            print(f"  · {idx}/{len(target_codes)} ({succ_count} 成功)", flush=True)

    rows = []
    for q in rough:
        bars = kline_map.get(q.code) or []
        # 新浪 fetcher 返回的是 dict，不是 KlineBar 对象，需用键访问
        bar = next((b for b in bars if b.get("day", "") == date_str), None)
        if not bar or float(bar.get("volume", 0) or 0) <= 0:
            continue
        # 新浪 K 线 volume 单位 = 股，amount 字段为空 → 用 volume × avg_price 估算（元）
        high = float(bar.get("high", 0) or 0)
        low = float(bar.get("low", 0) or 0)
        close = float(bar.get("close", 0) or 0)
        volume = float(bar.get("volume", 0) or 0)
        avg_price = (high + low) / 2 if (high and low) else (close or q.price)
        amount_est = volume * avg_price
        # turnover = 成交额 / 流通市值（历史日只能用当前流通市值近似）。
        # §16.5-1：流通市值缺失时属性是 0.0 占位，原先静默落 1 会被当真实换手；
        # 现在显式用中性代理并标注依据，不把缺失伪装成"零换手/小市值"。
        cir_missing = _quote_missing(q, "circulating_cap")
        if not cir_missing and q.circulating_cap > 0:
            turnover = amount_est / (q.circulating_cap * 1e8) * 100
            turnover_basis = "流通市值"
        else:
            turnover = _NEUTRAL_TURNOVER
            turnover_basis = "中性代理(流通市值缺失)"
        rows.append(
            {
                "code": q.code,
                "name": q.name,
                "price": close or q.price,
                "change_pct": float(bar.get("pct_chg", 0) or 0),
                "amount_1d": round(amount_est, 0),
                "turnover_est": round(turnover, 2),
                "turnover_est_basis": turnover_basis,
                "hot_score": _hot_score(amount_est, turnover),
            }
        )

    rows.sort(key=lambda r: r["hot_score"], reverse=True)
    return rows[:top]


def _save_snapshot(rows: list, mode: str, days: int) -> str:
    """保存快照到 data/snapshots/hot_rank/YYYY-MM-DD/HHMMSS-<mode>.json。"""
    now = datetime.now()
    date_dir = HOT_RANK_DIR / now.strftime("%Y-%m-%d")
    date_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"{mode}_d{days}" if days > 1 else mode
    path = date_dir / f"{now.strftime('%H%M%S')}-{suffix}.json"
    out_rows = []
    for r in rows:
        d = r.to_dict() if hasattr(r, "to_dict") else dict(r)
        if "hot_score" not in d:
            d["hot_score"] = r.hot_score if hasattr(r, "hot_score") else 0
        out_rows.append(d)
    payload = {
        "snapshot_type": "hot_rank",
        "mode": mode,
        "days": days,
        "generated_at": now.isoformat(timespec="seconds"),
        "rows": out_rows,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, payload)
    return str(path)


def _load_window_snapshots(n_days: int) -> dict:
    """加载最近 N 个交易日所有 hot_rank 快照。返回 {code: [出现次数, 最新得分]}。"""
    counter: dict[str, dict] = {}
    paths = list_snapshots(strategy="hot_rank", limit=500)
    # 收集所有日期，倒序保留最近 n_days
    dates = sorted({Path(p).parent.name for p in paths}, reverse=True)[:n_days]
    date_set = set(dates)
    for p in paths:
        if Path(p).parent.name not in date_set:
            continue
        try:
            data = load_snapshot(Path(p))
        except Exception as e:
            log_silent_fallback("hot_rank._load_window_snapshots", e)
            logger.debug("load_snapshot 失败 %s: %s", p, e)
            continue
        for row in data.get("rows", []):
            code = row.get("code")
            if not code:
                continue
            entry = counter.setdefault(code, {"count": 0, "name": row.get("name", ""), "latest_score": 0})
            entry["count"] += 1
            # P2-1：hot_score 可能是 None（成交额不可用），不得参与 max() 比较
            score = row.get("hot_score")
            if score is not None:
                entry["latest_score"] = max(entry["latest_score"], score)
    return counter


def merge_recent(n_days: int, min_appear: int = None) -> list:
    """合并最近 N 个交易日快照：出现次数 ≥ min_appear 的股票。"""
    counter = _load_window_snapshots(n_days)
    threshold = min_appear if min_appear is not None else max(1, n_days // 2 + 1)
    rows = [
        {
            "code": code,
            "name": v["name"],
            "appear_count": v["count"],
            "appear_ratio": round(v["count"] / n_days, 2),
            "latest_score": round(v["latest_score"], 2),
        }
        for code, v in counter.items()
        if v["count"] >= threshold
    ]
    rows.sort(key=lambda r: (r["appear_count"], r["latest_score"]), reverse=True)
    return rows


def _display_row(r) -> dict:
    """把待展示行统一成 dict；Quote 走 ``to_dict()`` 让缺失字段变 None。

    §16.5-1：单日榜的行是 Quote 对象，直接 ``getattr(q, "turnover")`` 会读到 0.0
    占位并把"未知换手"显示成 0.00；``to_dict()`` 已把 missing_fields 置 None。
    动态挂在 Quote 上的 hot_score 不在 asdict 里，需显式补回。
    """
    if isinstance(r, dict):
        return r
    if hasattr(r, "to_dict"):
        row = r.to_dict()
        if hasattr(r, "hot_score"):
            row["hot_score"] = r.hot_score
        return row
    return {}


def _print_table(rows: list, cols: list, headers: list, top: int):
    """打印简洁表格（缺失值显示 N/A，不显示伪 0）。"""
    print()
    print(f"📋 热度 Top {min(len(rows), top)}")
    print(" | ".join(f"{h:>10}" for h in headers))
    print("-" * (14 * len(headers)))
    for i, r in enumerate(rows[:top], 1):
        row = _display_row(r)
        cells = []
        for c in cols:
            v = row.get(c) if row else getattr(r, c, "")
            if v is None:
                # 缺失（换手率/成交额/热度分不可用）→ N/A，不得渲染成 0.00
                cells.append(f"{'N/A':>10}")
            elif isinstance(v, float):
                if v >= 1e8:
                    cells.append(f"{v/1e8:>9.2f}亿")
                elif v >= 1e4:
                    cells.append(f"{v/1e4:>9.2f}万")
                else:
                    cells.append(f"{v:>10.2f}")
            else:
                cells.append(f"{str(v):>10}")
        print(f"{i:>3} | " + " | ".join(cells))
    print()


def main():
    ap = create_parser(description="A 股热度榜（活跃 Top N）")
    ap.add_argument("-v", "--version", action="store_true")
    ap.add_argument("--top", type=int, default=100, help="输出 Top N（默认 100）")
    ap.add_argument("--days", type=int, default=1, help="N 日累计热度（默认 1=单日）")
    ap.add_argument(
        "--merge",
        type=int,
        default=0,
        metavar="N",
        help="合并最近 N 个交易日快照（出现次数≥⌊N/2⌋+1）",
    )
    ap.add_argument("--min-appear", type=int, default=None, help="合并模式下最低出现次数")
    ap.add_argument(
        "--historical",
        metavar="YYYY-MM-DD",
        default=None,
        help="历史某日热度榜（用 K 线回放）",
    )
    args = ap.parse_args()

    if args.version:
        from common import __version__

        print(f"hot_rank {__version__}")
        return

    if args.merge > 0:
        rows = merge_recent(args.merge, args.min_appear)
        if args.json_output:
            print(json.dumps(rows, ensure_ascii=False, indent=2))
            return
        print(f"📅 合并最近 {args.merge} 个交易日快照，出现 ≥ {args.min_appear or (args.merge // 2 + 1)} 次")
        _print_table(
            rows,
            cols=["code", "name", "appear_count", "appear_ratio", "latest_score"],
            headers=["#", "代码", "名称", "出现次数", "出现比例", "最新得分"],
            top=args.top,
        )
        print(f"数据时间: {datetime.now().isoformat(timespec='seconds')}")
        print("数据源: 本地 hot_rank 快照")
        return

    try:
        codes = _load_all_stocks()
    except FileNotFoundError as e:
        emit_error(str(e), args.json_output, code="no_data")
    if args.historical:
        rows = rank_historical(codes, args.historical, args.top)
        path = _save_snapshot(rows, mode=f"hist_{args.historical}", days=1)
    elif args.days > 1:
        rows = rank_recent_days(codes, args.days, args.top)
        path = _save_snapshot(rows, mode="recent", days=args.days)
    else:
        rows = rank_today(codes, args.top)
        path = _save_snapshot(rows, mode="today", days=1)

    if args.json_output:
        out = [r.to_dict() if hasattr(r, "to_dict") else r for r in rows]
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    print(f"💾 快照已保存: {path}")
    if args.historical:
        _print_table(
            rows,
            cols=[
                "code",
                "name",
                "price",
                "change_pct",
                "turnover_est",
                "amount_1d",
                "hot_score",
            ],
            headers=[
                "#",
                "代码",
                "名称",
                "收盘",
                "涨跌%",
                "换手%(估)",
                "成交额(元)",
                "热度分",
            ],
            top=args.top,
        )
    elif args.days > 1:
        _print_table(
            rows,
            cols=["code", "name", "price", "change_pct", "amount_recent", "hot_score"],
            headers=["#", "代码", "名称", "现价", "涨跌%", "近N日累计成交", "热度分"],
            top=args.top,
        )
    else:
        _print_table(
            rows,
            cols=[
                "code",
                "name",
                "price",
                "change_pct",
                "turnover",
                "amount",
                "hot_score",
            ],
            headers=[
                "#",
                "代码",
                "名称",
                "现价",
                "涨跌%",
                "换手%",
                "成交额(元)",
                "热度分",
            ],
            top=args.top,
        )
    print(f"数据时间: {datetime.now().isoformat(timespec='seconds')}")
    print("数据源: 多 fetcher 并行 (tencent/eastmoney/sina) → 实时行情")


if __name__ == "__main__":
    main()
