"""情绪面板数据层（v1.26 情绪因子的数据来源）。

职责：
1. 拉取东财 push2ex 的涨停池（`getTopicZTPool`）与炸板池（`getTopicZBPool`），
   聚合成每日快照（个股明细 + 板块分布 + 市场级计数）；
2. 落盘历史快照（`sentiment_snapshots.json`，保留最近 60 个交易日），
   供晋级率与板块 5 日轮动等**需要历史**的口径计算；
3. 提供按标的查询的只读接口（`get_stock_sentiment` / `get_sector_heat`）。

设计要点（见 docs/design/sentiment-factor-design.md）：
- 快照只读不写副作用：拉取与落盘是显式的两个动作（`refresh_panel` / `save_snapshot`），
  因子计算只读文件；
- 缺��语义严格：无法计算的字段留 `None`（不伪装成 0——0 会被读成"零晋级""零封单"）；
- 全市场口径只取 2 次 HTTP（涨停池 + 炸板池），与股票池规模无关。
"""

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

# 快照保留天数（交易日）——足够算 5 日 / 20 日轮动，文件大小可控
MAX_SNAPSHOT_DAYS = 60

# 涨停池/炸板池缓存（秒）：日内复用，避免因子逐股重复拉取
# §4.1 P2(2026-11-21): 缓存按 date 为 key，但旧实现共用一个 _cache_ts——
# 拉新日期会刷新全局时间戳，让早已过期的旧日期缓存被无限续期；且读写无锁。
# 现在每个条目自带写入时间戳，TTL 逐条判定；_cache_ts 仅作"最后一次写入"的
# 快速过期预检（保留旧字段以兼容测试/外部重置），并用锁保护读写。
_CACHE_TTL = 300
_cache: dict[str, tuple[dict, float]] = {}
_cache_ts: float = 0.0
_cache_lock = threading.Lock()


def _snapshot_path() -> Path:
    """快照文件路径（scripts/data/sentiment_snapshots.json）。"""
    return Path(__file__).resolve().parent / "sentiment_snapshots.json"


# ──────────────────────────── 池数据拉取 ────────────────────────────


def _fetch_pool(endpoint: str, date: str) -> tuple[list[dict], bool]:
    """拉取东财 push2ex 池数据（涨停/炸板）。

    review P1（2026-11-27 §4.2）：返回 ``(pool, ok)`` 而不是裸 list。
    原实现 ``except Exception: return []`` 让"拉取失败"与"接口正常但今日无该池数据"
    得到同一个值，于是炸板池单边失败时 ``broken_count=0`` → 消费端
    ``sentiment_overlay.market_sentiment_metrics`` 算出 ``seal_rate=1.0``（封板率
    100%），既丢掉 ``ice`` 判据，又会把 100% 写进 ``sentiment_snapshots.json``
    （回测/IC 的数据源，污染会被固化进历史）。同文件对 ``limit_down_count``
    已用 None 表示缺失，说明设计上能区分"0"与"未知"，这里补齐。

    Args:
        endpoint: "getTopicZTPool"（涨停）或 "getTopicZBPool"（炸板）
        date: YYYYMMDD

    Returns:
        (pool 列表, ok)。ok=False 表示**拉取失败/异常**（pool 为空不代表真无数据）；
        ok=True 且 pool 为空才是"今日确实没有该池数据"。
    """
    try:
        from technical.sentiment import MarketDataFetcher, _http_get_json

        ut = os.getenv("EASTMONEY_UT_TOKEN", "") or MarketDataFetcher._PUBLIC_UT
        url = f"https://push2ex.eastmoney.com/{endpoint}"
        params = {
            "ut": ut,
            "dpt": "wz.ztzt",
            "Pageindex": "0",
            "pagesize": "10000",
            "sort": "fbt:asc",
            "date": date,
        }
        data = _http_get_json(url, params=params)
        return (data.get("data") or {}).get("pool") or [], True
    except Exception as e:
        log_silent_fallback("sentiment_panel._fetch_pool", e)
        logger.debug("拉取 %s 失败: %s", endpoint, e)
        return [], False


def _normalize_code(raw_code: str) -> str:
    """东财纯数字代码 → sh/sz/bj 前缀格式。

    v1.28.0 修复：补北交所 920 号段（bj920001）。此前只认 8/4 前缀，
    920xxx 原样返回 → 与项目其他位置（backtest/engine 的 bj920001 口径）
    不一致，北交所新号段标的的情绪因子恒为 None（静默缺失）。
    """
    if not raw_code or not raw_code.isdigit():
        return raw_code
    if raw_code.startswith("6"):
        return f"sh{raw_code}"
    if raw_code.startswith("0") or raw_code.startswith("3"):
        return f"sz{raw_code}"
    if raw_code.startswith("8") or raw_code.startswith("4") or raw_code.startswith("92"):
        return f"bj{raw_code}"
    return raw_code


def _opt_float(value: object) -> Optional[float]:
    """可选浮点：空值/异常返回 None（区别于 0）。

    `common.utils.to_float` 的 default 标注为 float（传 None 虽能运行但
    不符合类型契约），这里用独立辅助保持 None 语义且不动公共 API。
    """
    if value is None or value == "" or value == "-":
        return None
    try:
        return float(str(value).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _pool_entry(item: dict, status: str) -> dict:
    """池条目 → 快照个股条目。

    字段缺失一律留 None（不填 0）：`fund` 缺失与"没有封单"是两件事，
    混淆会让缺失数据被当成封不住而扣分（实测约 1/4 样本 fund 缺失）。
    """
    raw_code = str(item.get("c", ""))
    lbc = _opt_float(item.get("lbc"))
    zbc = _opt_float(item.get("zbc"))
    return {
        "code": _normalize_code(raw_code),
        "name": item.get("n", ""),
        "status": status,  # limit_up / broken
        "lbc": int(lbc) if lbc is not None else None,
        "zbc": int(zbc) if zbc is not None else None,
        "fund": _opt_float(item.get("fund")),
        "ltsz": _opt_float(item.get("ltsz")),
        "hs": _opt_float(item.get("hs")),
        "zdp": _opt_float(item.get("zdp")),
        "sector": item.get("hybk") or "",
    }


def refresh_panel(date: str = "") -> Optional[dict]:
    """拉取涨停池 + 炸板池，聚合成当日情绪面板。

    Args:
        date: YYYYMMDD（空 = 当日）

    Returns:
        面板 dict；两个池都为空（或两池都拉取失败）时返回 None（无法构造有效面板）。
        单边失败时仍返回面板，但失败池的计数为 ``None``、``degraded_pools``
        标出该池（review P1 §4.2：失败 ≠ 0）。
    """
    global _cache, _cache_ts

    # P2-6（2026-11-30 review §13.5-2）："今天是哪个交易日"统一用北京时间
    # （dev.clock.market_now），不能用本机墙钟——UTC 主机上北京 00:00-08:00
    # 会取到前一天/后一天的池数据。
    from dev.clock import market_now

    # 缓存语义统一（P2-1）：无论显式 date 还是默认当日，都按 date 为 key
    # 做 TTL 缓存——此前只有 date="" 写缓存，显式历史日走旁路，同一份数据
    # 的缓存行为按参数分叉。
    if not date:
        date = market_now().strftime("%Y%m%d")
    now = time.time()
    with _cache_lock:
        # 最后一次写入都已超过 TTL → 所有条目必然过期，先清空（兼容旧 _cache_ts 语义）
        if _cache_ts and now - _cache_ts >= _CACHE_TTL:
            _cache.clear()
        cached = _cache.get(date)
        if cached is not None and (now - cached[1]) < _CACHE_TTL:
            return cached[0]

    limit_pool, limit_ok = _fetch_pool("getTopicZTPool", date)
    broken_pool, broken_ok = _fetch_pool("getTopicZBPool", date)

    # review P1（2026-11-27 §4.2）：单边失败必须可表达。
    # degraded_pools 记录"哪个池没拉成功"，对应计数置 None（诚实缺失，与
    # limit_down_count 同口径），避免 0 被下游当成"今日无炸板"再算出封板率 100%。
    degraded_pools: list[str] = []
    if not limit_ok:
        degraded_pools.append("limit_up")
    if not broken_ok:
        degraded_pools.append("broken")

    if not limit_pool and not broken_pool and not degraded_pools:
        logger.debug("情绪面板：涨停池与炸板池均为空")
        return None
    if not limit_pool and not broken_pool and degraded_pools:
        # 两池都拉取失败：无任何可用数据，仍按"无法构造有效面板"返回 None
        # （与旧行为一致；调用方不会把一份全空面板写进历史快照）。
        logger.debug("情绪面板：涨停池与炸板池均拉取失败，跳过本次面板")
        return None

    stocks: dict = {}
    for item in limit_pool:
        entry = _pool_entry(item, "limit_up")
        if entry["code"]:
            stocks[entry["code"]] = entry
    for item in broken_pool:
        entry = _pool_entry(item, "broken")
        if entry["code"] and entry["code"] not in stocks:
            stocks[entry["code"]] = entry

    # 板块聚合（hybk = 行业板块）：按涨停/炸板家数分别计
    sectors: dict = {}
    for entry in stocks.values():
        sector = entry.get("sector") or ""
        if not sector:
            continue
        agg = sectors.setdefault(sector, {"limit_up": 0, "broken": 0})
        if entry["status"] == "limit_up":
            agg["limit_up"] += 1
        else:
            agg["broken"] += 1
    for agg in sectors.values():
        agg["count"] = agg["limit_up"] + agg["broken"]

    # 连板高度分布（仅涨停股有 lbc）
    height_distribution: dict = {}
    max_height: int = 0
    for entry in stocks.values():
        lbc = entry.get("lbc")
        if entry["status"] != "limit_up" or not lbc:
            continue
        height_distribution[str(lbc)] = height_distribution.get(str(lbc), 0) + 1
        max_height = max(max_height, lbc)
    # 涨停池拉取失败时连板高度不可知：0 会被读成"今天没有连板"，故留 None（诚实缺失）。
    max_height_out: int | None = None if not limit_ok else max_height

    # review P1（2026-11-27 §4.2）：失败池的计数必须留 None，不能落成 0。
    # 消费端 sentiment_overlay 的封板率 = limit_up / (limit_up + broken)，
    # 炸板池失败被记 0 时 47/47 = 100%，直接丢掉 ice 判据并固化进历史快照。
    # 用 None 而非 0 表达"未知"，与同函数 limit_down_count 的既有口径一致；
    # 本文件内没有任何对这两个计数的加法运算（get_sector_heat 用 `or 0` 兜底），
    # 因此写 None 不会在 panel 层引入 TypeError。
    limit_up_count = sum(1 for e in stocks.values() if e["status"] == "limit_up") if limit_ok else None
    broken_count = sum(1 for e in stocks.values() if e["status"] == "broken") if broken_ok else None

    # 跌停家数（P2-2）：设计文档 §4.2 "赚钱效应"公式引用的字段此前从未采集。
    # 复用 market_breadth 的现成东财跌停池通道；失败/降级时留 None（诚实缺失，
    # 不伪装成 0——0 会被读成"无跌停"的市场状态）。
    #
    # v1.28.0 修复：get_limit_data() 内部用 datetime.now() 取**今天**的跌停池，
    # 回填历史日期的快照时会把"今天的跌停家数"写进历史快照（存档数据被污染，
    # 且该文件是回测/IC 的数据源，后续接上赚钱效应因子即成真前视）。
    # 现在只有采集当日才取该字段；历史回填一律留 None（诚实缺失）。
    # P2-6（2026-11-30 review §13.5-2）："当日"同样按北京时间判定。
    limit_down_count = None
    _today = market_now().strftime("%Y%m%d")
    if date == _today:
        try:
            from market_breadth import get_limit_data

            limit_data = get_limit_data()
            if not limit_data.get("_degraded", False):
                limit_down_count = int(limit_data.get("limit_down_count", 0) or 0)
        except Exception as e:
            log_silent_fallback("sentiment_panel.refresh_panel", e)
            logger.debug("跌停家数获取失败: %s", e)
    else:
        logger.debug("历史快照 %s：不取当日跌停家数（get_limit_data 只有今天的数据）", date)

    chg_values = [e["zdp"] for e in stocks.values() if e.get("zdp") is not None]
    median_chg = None
    if chg_values:
        ordered = sorted(chg_values)
        mid = len(ordered) // 2
        median_chg = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2

    panel = {
        "date": date,
        "limit_up_count": limit_up_count,
        "limit_down_count": limit_down_count,
        "broken_count": broken_count,
        "max_height": max_height_out,
        "height_distribution": height_distribution,
        "median_chg_pct": round(median_chg, 2) if median_chg is not None else None,
        "sectors": sectors,
        "stocks": stocks,
        # review P1（§4.2）：显式标出本次面板里哪些池拉了但失败。
        # 空列表 = 两池都拉成功（计数 0 就是真 0）；非空 = 对应计数为 None，
        # 消费端/落盘方应把它当"降级面板"，不要拿封板率下结论。
        "degraded_pools": degraded_pools,
    }

    with _cache_lock:
        _cache[date] = (panel, time.time())  # 每日期独立时间戳，互不续期
        _cache_ts = time.time()
    return panel


# ──────────────────────────── 快照读写 ────────────────────────────


def load_snapshots() -> dict:
    """读取历史快照（损坏时视为空）。"""
    path = _snapshot_path()
    if not path.exists():
        return {"version": 1, "snapshots": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        logger.debug("情绪快照读取失败: %s", e)
        return {"version": 1, "snapshots": {}}
    if not isinstance(data, dict):
        return {"version": 1, "snapshots": {}}
    data.setdefault("version", 1)
    data.setdefault("snapshots", {})
    return data


def save_snapshot(panel: dict) -> bool:
    """把面板写入历史快照（原子写），并滚动清理超出保留期的快照。

    Args:
        panel: refresh_panel() 的输出

    Returns:
        是否写入成功
    """
    if not panel or not panel.get("date"):
        return False
    data = load_snapshots()
    snapshots = data.setdefault("snapshots", {})
    snapshots[panel["date"]] = panel

    # 滚动清理：只保留最近 MAX_SNAPSHOT_DAYS 个交易日
    if len(snapshots) > MAX_SNAPSHOT_DAYS:
        for old in sorted(snapshots.keys())[: len(snapshots) - MAX_SNAPSHOT_DAYS]:
            snapshots.pop(old, None)

    path = _snapshot_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, str(path))
        except Exception as exc:
            log_silent_fallback("sentiment_panel.save_snapshot", exc)
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as e:
        logger.debug("情绪快照写入失败: %s", e)
        return False
    return True


def refresh_and_save(date: str = "") -> Optional[dict]:
    """拉取面板并落盘（显式写动作；因子计算不调用本函数）。"""
    panel = refresh_panel(date)
    if panel is None:
        return None
    save_snapshot(panel)
    return panel


def get_latest_snapshot() -> Optional[dict]:
    """最近一个交易日的快照（按日期倒序取第一个）。"""
    snapshots = load_snapshots().get("snapshots") or {}
    if not snapshots:
        return None
    latest_key = max(snapshots.keys())
    return snapshots[latest_key]


def get_snapshot(date: str) -> Optional[dict]:
    """取指定日期的快照（YYYYMMDD）。

    回测必须按**历史时点**取快照——用最新快照计算历史因子是未来函数。
    该日期无快照时返回 None（因子缺失）。
    """
    snapshots = load_snapshots().get("snapshots") or {}
    return snapshots.get(date)


def get_history(days: int = 5, as_of: Optional[str] = None) -> list[dict]:
    """最近 N 个交易日的快照列表（按日期升序）。

    Args:
        days: 取最近几个交易日
        as_of: YYYYMMDD —— 只取**不晚于**该日期的快照（回测路径防前视）；
            None 时取全文件最新窗口（实时路径）

    Returns:
        [快照, ...]（升序）；无历史时返回空列表
    """
    snapshots = load_snapshots().get("snapshots") or {}
    if not snapshots:
        return []
    keys = sorted(snapshots.keys())
    if as_of:
        keys = [k for k in keys if k <= as_of]
    keys = keys[-days:]
    return [snapshots[k] for k in keys]


# ──────────────────────────── 查询接口（只读） ────────────────────────────


def get_stock_sentiment(code: str, snapshot: Optional[dict] = None) -> Optional[dict]:
    """取某只股票在最新快照中的情绪条目。

    Args:
        code: 标准化代码（如 sh600519）
        snapshot: 指定快照（None = 最近一个）

    Returns:
        条目 dict；该股不在涨停/炸板池时返回 None（缺失，非 0 分）
    """
    if snapshot is None:
        snapshot = get_latest_snapshot()
    if not snapshot:
        return None
    code = _normalize_code(str(code))
    if not code.isdigit() and "_" not in code:
        # 传入裸代码时补前缀再查
        code = _normalize_code(code)
    return (snapshot.get("stocks") or {}).get(code)


def get_sector_heat(snapshot: Optional[dict] = None) -> dict:
    """取板块热度映射：板块 → 当日涨停家数占比（%）。"""
    if snapshot is None:
        snapshot = get_latest_snapshot()
    if not snapshot:
        return {}
    sectors = snapshot.get("sectors") or {}
    total = snapshot.get("limit_up_count") or 0
    if not total:
        return {}
    return {name: round((agg.get("limit_up", 0) / total) * 100, 2) for name, agg in sectors.items()}


def get_promotion_rate(snapshot: Optional[dict] = None) -> Optional[float]:
    """晋级率 = 昨日涨停股今日涨停的比例。

    Args:
        snapshot: 今日快照（None = 最近一个）

    Returns:
        晋级率 ∈ [0, 1]；昨日快照缺失时返回 None（历史不足，不可算）
    """
    if snapshot is None:
        snapshot = get_latest_snapshot()
    if not snapshot:
        return None
    date = snapshot.get("date", "")
    if not date:
        return None

    snapshots = load_snapshots().get("snapshots") or {}
    if len(snapshots) < 2:
        return None
    prev_keys = [k for k in sorted(snapshots.keys()) if k < date]
    if not prev_keys:
        return None

    prev = snapshots[prev_keys[-1]]
    prev_limit_up = {c for c, e in (prev.get("stocks") or {}).items() if e.get("status") == "limit_up"}
    if not prev_limit_up:
        return None
    today_limit_up = {c for c, e in (snapshot.get("stocks") or {}).items() if e.get("status") == "limit_up"}
    promoted = len(prev_limit_up & today_limit_up)
    return round(promoted / len(prev_limit_up), 4)


__all__ = [
    "MAX_SNAPSHOT_DAYS",
    "refresh_panel",
    "refresh_and_save",
    "load_snapshots",
    "save_snapshot",
    "get_latest_snapshot",
    "get_snapshot",
    "get_history",
    "get_stock_sentiment",
    "get_sector_heat",
    "get_promotion_rate",
]
