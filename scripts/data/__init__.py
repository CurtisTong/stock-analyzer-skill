"""
统一数据获取 API。

用法:
    from data import get_quote, get_kline, get_finance

    quote = get_quote("sh600989")
    quotes = get_quotes(["sh600989", "sz000807"])
    bars = get_kline("sh600989", scale=240, datalen=30)
    records, meta = get_finance("SH600989")
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

from .types import QUOTE_VALUATION_FIELDS, Quote, QuoteBatch, QuoteEvidence, KlineBar, FinanceRecord, FinanceMeta
from .config import get_config


def _now_iso() -> str:
    """获取当前时间的 ISO 格式字符串（**北京时间墙上钟**）。

    时区口径与 ``dev.clock.market_now`` / ``is_trading_hours`` 统一
    （2026-11-30 review §13.5-2 P2-6）：海外/CI 主机（UTC）上 ``datetime.now()``
    会给出错日时间，而 ``fetch_time`` 是 ``data_quality`` 判陈旧、判"收盘后仍
    读到盘中价"的唯一依据。输出保持 naive ISO 字符串（不带 +08:00），
    向后兼容既有缓存与消费方。
    """
    try:
        from dev.clock import market_now

        return market_now().replace(tzinfo=None).isoformat()
    except Exception:
        return datetime.now().isoformat()


def _stamp_fetch_time(result):
    """把**取数时刻**固化进 fetcher 原始 dict / dict 列表（P1，2026-11-27 review §4.3）。

    为什么必须在写缓存前打戳：
    `_dict_to_quote` / `_dict_to_kline_bar` / `_dict_to_finance` 全部用
    ``d.get("fetch_time") or _now_iso()`` 兜底，而 ``scripts/fetchers/`` 全目录
    **没有任何 fetcher 写 fetch_time**，缓存里存的又是 fetcher 原始 dict —— 于是
    **缓存命中时数据时间被重置为"读取时刻"**，``data_quality`` 的
    ``staleness_seconds ≈ 0``、``stale`` 判级永不触发（``/stock`` 的 JSON ``data_time``
    与「缓存命中旧价不再渲染成 ok」的承诺一起空转）。

    注意约束：仍然缓存 fetcher 原始 dict，这里只是**追加一个键**，不改用
    ``to_dict()``（:146-151 记录过"缓存 to_dict() 再读回会双重归一化：
    市值/成交额 ×10000"的坑），归一化链路完全不变。

    单次请求拿到的一批记录共用一个时间戳：同一批数据的取数时刻本来就相同。
    """
    stamp = _now_iso()
    if isinstance(result, dict):
        return {**result, "fetch_time": stamp}
    if isinstance(result, list):
        return [{**r, "fetch_time": stamp} if isinstance(r, dict) else r for r in result]
    return result


# v1.3.1: 缓存已迁入 common.cache，此处仅作兼容 shim（见 data.cache）
from common import cache

_helpers_cache = None


def _get_common_helpers():
    """延迟导入 common，避免 common.py ↔ data/__init__.py 循环导入。

    首次调用后缓存到模块级 _helpers_cache，后续直接返回。
    """
    global _helpers_cache
    if _helpers_cache is None:
        from common import to_float, to_int

        _helpers_cache = (to_float, to_int)
    return _helpers_cache


# 延迟导入 fetchers（避免循环导入），线程安全
_fetchers_lock = threading.Lock()
_fetchers_loaded = False
_quote_manager = None
_kline_manager = None
_finance_manager = None


def _load_fetchers():
    global _fetchers_loaded, _quote_manager, _kline_manager, _finance_manager
    if _fetchers_loaded:
        return
    with _fetchers_lock:
        if _fetchers_loaded:
            return
        from fetchers import get_quote_manager, get_kline_manager, get_finance_manager

        _quote_manager = get_quote_manager()
        _kline_manager = get_kline_manager()
        _finance_manager = get_finance_manager()
        _fetchers_loaded = True


def _reset_fetchers():
    """重置 fetcher 全局状态（仅用于测试隔离）。

    清空已加载的 manager 单例，使下次 get_quote/get_kline/get_finance
    调用重新触发 _load_fetchers，便于单元测试在干净状态下运行。
    """
    global _fetchers_loaded, _quote_manager, _kline_manager, _finance_manager
    with _fetchers_lock:
        _fetchers_loaded = False
        _quote_manager = None
        _kline_manager = None
        _finance_manager = None


def get_last_fallback_chain(domain: str = "quote", code: str | None = None) -> list:
    """最近一次 fetch 的降级事件链（数据血缘，v1.24.0）。

    domain: quote/kline/finance。空链 = 本轮无降级（主源直连）。
    用于输出尾部展示"谁失败、为什么切"，比单纯最终源名更可追溯。

    code: 指定标的时返回**该标的**的链（v1.24.0 复审修复）。不传则返回
    该域最近一次 fetch 的链（兼容旧行为）。

    这里只提供管理器历史。报价请求（包括缓存、批量）以 Quote.evidence 为准。
    """
    try:
        _load_fetchers()
        manager = {"quote": _quote_manager, "kline": _kline_manager, "finance": _finance_manager}.get(domain)
        if manager is not None:
            if code:
                return manager.fallback_chain(code)
            return manager.last_fallback_chain
    except Exception as exc:
        log_silent_fallback("__init__.get_last_fallback_chain", exc)
        pass
    return []


def get_last_success_provider(domain: str = "quote", code: str | None = None) -> str | None:
    """最近一次成功供数的 provider（v1.34 数据血缘补齐）。

    降级链只回答"谁失败、为什么切"，本函数回答"最后是谁供的数"，
    供 data_quality.sources 与报告首行展示真实数据源。
    缓存和批量请求不刷新此历史，报价来源以 Quote.evidence 为准。
    """
    try:
        _load_fetchers()
        manager = {"quote": _quote_manager, "kline": _kline_manager, "finance": _finance_manager}.get(domain)
        if manager is not None:
            return manager.success_provider(code)
    except Exception as exc:
        from common.exceptions import log_silent_fallback

        log_silent_fallback("__init.get_last_success_provider", exc)
    return None


def get_quote(code: str, use_cache: bool = True) -> Optional[Quote]:
    """获取单只股票行情。"""
    return _get_quote_with_failures(code, use_cache)[0]


def _get_quote_with_failures(code: str, use_cache: bool) -> tuple[Quote | None, list[dict]]:
    """批量请求即使没有可返回的 Quote 也能保留失败链。"""
    _load_fetchers()
    assert _quote_manager is not None
    get_config()
    from common import normalize_quote_code

    code = normalize_quote_code(code)  # 归一化缓存键，避免 SH/sh/无前缀产生多份缓存
    key = cache.cache_key_for_stock("quote", code)

    if use_cache:
        from .config import get_quote_cache_ttl

        cached = cache.get_json(key, get_quote_cache_ttl())
        # P1-2：同财务主 key，用 is not None 区分未命中与缓存空内容。
        if cached is not None:
            # 缓存的是 fetcher 原始 dict（未归一化），走 _dict_to_quote 统一归一化。
            # 若缓存 to_dict()（已归一化）再读回会双重归一化：total_cap 1696.94 亿
            # -> /1e8 -> 1.7e-5 亿，amount 1.72e9 元 -> ×10000 -> 1.72e13 元。
            # 见 get_finance() 同款模式（缓存 result 而非 to_dict()）。
            # P1-3：请求侧代码是权威身份，缓存命中也必须透传（否则 sh000001
            # 会被缓存里的裸代码归一化成 sz000001）。
            quote = _dict_to_quote(cached, code)
            quote.fetch_time = cached.get("fetch_time") or ""
            cached_chain = cached.get("_fallback_chain")
            chain = cached_chain if isinstance(cached_chain, list) else None
            quote.evidence = QuoteEvidence(quote.source, chain, cache_hit=True)
            return quote, []

    result, provider, chain = _quote_manager.fetch_with_evidence(code)
    if not isinstance(result, dict):
        return None, chain

    # 行业补全只在“真实取数成功”时做一次并随结果落缓存；
    # _dict_to_quote 保持纯转换（缓存命中不再触发 akshare 联网）。
    result = _attach_industry(result, code)

    # P1（2026-11-27 review §4.3）：取数时刻在**进入缓存之前**固化。
    # 直连路径（use_cache=False）与缓存写盘共用同一份 dict，保证两条路径的
    # fetch_time 都是"数据取回时刻"，而不是"解析/读取时刻"。
    result = _stamp_fetch_time(result)
    result["source"] = result.get("source") or provider or ""
    result["_fallback_chain"] = chain

    # P1-3：以请求侧归一化代码为身份，fetcher 回包 code 只做校验/日志。
    quote = _dict_to_quote(result, code)
    quote.evidence = QuoteEvidence(quote.source, chain)

    if use_cache and quote.has_basic_data():
        # 缓存 fetcher 原始 dict（未归一化），读取时由 _dict_to_quote 单次归一化，
        # 避免 to_dict() 已归一化值被二次 ×100/×10000/÷1e8。
        # P1（§4.3）：result 已由 _stamp_fetch_time() 带上取数时刻，缓存命中时
        # fetch_time 才不会被 _dict_to_quote 的 `or _now_iso()` 兜底成读取时刻。
        cache.set_json(key, result)

    return quote, []


# 批量行情阈值：小于该数量走逐只并行（简单、已缓存），大于等于走腾讯批量
_TENCENT_BATCH_THRESHOLD = 200


def _get_quotes_tencent_batch(codes: list, use_cache: bool = True) -> dict:
    """腾讯批量取行情，返回 {**请求侧归一化 code**: Quote}；失败返回已有缓存/空 dict。

    批量路径与逐只路径共享同一套保护：
    - 通过 ``invoke_fetcher_with_guards`` 接入熔断器 / RateLimiter / 风控面冷却 /
      MetricsCollector（旧实现直接 ``TencentQuoteFetcher().fetch_many`` 完全旁路）；
    - 使用 manager 中的 tencent_quote 实例（带 YAML 配置的 timeout/breaker）；
    - ``use_cache=True`` 时复用已带 fetch_time 的有效单只缓存，新取回结果同样回写缓存；
    - P1-3（2026-11-30 review §13.5-2）：``fetch_many`` 的回包按**裸 6 位代码**索引，
      且同一 6 位代码在沪深二义（sh000001 上证指数 / sz000001 平安银行）。这里必须
      用“请求侧归一化代码”回填 key 与 Quote.code。
    """
    from common import normalize_quote_code, plain_code
    from common.fetcher_base import invoke_fetcher_with_guards
    from common.exceptions.silent_fallback import log_silent_fallback

    out: dict = {}
    try:
        normalized = [normalize_quote_code(c) for c in codes]
        pending: list[str] = []
        if use_cache:
            ttl = get_config().quote_cache_ttl
            try:
                from .config import get_quote_cache_ttl

                ttl = get_quote_cache_ttl()
            except Exception as exc:
                log_silent_fallback("data._get_quotes_tencent_batch.cache_ttl", exc)
            for requested in normalized:
                key = cache.cache_key_for_stock("quote", requested)
                cached = cache.get_json(key, ttl)
                # 旧缓存无 fetch_time 时不可信（不能把读取时刻当取数时刻），批量重新取数
                if isinstance(cached, dict) and cached.get("fetch_time"):
                    try:
                        stamped_cached = {**cached, "source": cached.get("source") or "tencent"}
                        quote = _dict_to_quote(stamped_cached, requested)
                        quote.fetch_time = cached.get("fetch_time") or quote.fetch_time
                        cached_chain = cached.get("_fallback_chain")
                        chain = cached_chain if isinstance(cached_chain, list) else None
                        quote.evidence = QuoteEvidence(quote.source, chain, cache_hit=True)
                        out[requested] = quote
                        continue
                    except Exception as exc:
                        log_silent_fallback("data._get_quotes_tencent_batch.cache_convert", exc)
                pending.append(requested)
        else:
            pending = list(normalized)

        if not pending:
            return out

        # 复用 manager 里的 tencent_quote 实例（带 YAML 配置与共享熔断器）
        _load_fetchers()
        fetcher = None
        if _quote_manager is not None:
            fetcher = next(
                (f for f in _quote_manager.fetchers if getattr(f, "name", "") == "tencent_quote"),
                None,
            )
        if fetcher is None:
            from fetchers.quote.tencent_quote import TencentQuoteFetcher

            fetcher = TencentQuoteFetcher()

        # 裸代码 -> 请求侧归一化代码（同一批内以首次出现为准；指数与个股混批时
        # 6 位代码可能撞车，属于调用方输入错误，不在这里静默纠正）
        requested_by_plain: dict[str, str] = {}
        for requested in pending:
            requested_by_plain.setdefault(plain_code(requested), requested)

        raw = invoke_fetcher_with_guards(fetcher, getattr(fetcher, "fetch_many"), pending, treat_empty=True)
        if not isinstance(raw, dict):
            return out
    except Exception as exc:
        log_silent_fallback("data._get_quotes_tencent_batch", exc)
        return out

    for raw_code, d in raw.items():
        if not isinstance(d, dict):
            continue
        requested = requested_by_plain.get(plain_code(raw_code)) or raw_code
        try:
            # 行业补全仅在真实取数后执行并随结果落缓存（_dict_to_quote 保持纯转换）
            enriched = _attach_industry(d, requested)
            # P1（§4.3）：批量路径同样固化取数时刻，缓存命中时不会被重置为读取时刻。
            stamped = _stamp_fetch_time(enriched)
            stamped["source"] = "tencent"
            stamped["_fallback_chain"] = []
            quote = _dict_to_quote(stamped, requested)
            quote.evidence = QuoteEvidence(quote.source, [])
            normalized_code = normalize_quote_code(requested)
            out[normalized_code] = quote
            if use_cache and quote.has_basic_data():
                key = cache.cache_key_for_stock("quote", normalized_code)
                cache.set_json(key, stamped)
        except Exception as exc:
            log_silent_fallback("data._get_quotes_tencent_batch.convert", exc)
    return out


def _get_quotes_tencent_batch_compat(normalized: list, use_cache: bool) -> dict:
    """兼容测试/外部 monkeypatch 的 ``_get_quotes_tencent_batch(codes)`` 单参签名。"""
    import inspect

    fn = _get_quotes_tencent_batch
    try:
        params: dict = dict(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        params = {}
    if "use_cache" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(normalized, use_cache=use_cache)
    return fn(normalized)


def get_quotes(codes: list, use_cache: bool = True) -> list:
    """批量获取行情。

    T17: 超时按 codes 数量动态调整，避免全市场 5000+ 只时部分结果丢失。
    基准 30 秒 + 每 500 只追加 10 秒，上限 120 秒。

    v1.34（P1）：数量 ≥ _TENCENT_BATCH_THRESHOLD 时先用腾讯批量接口（60 只/请求）
    预取，缺失的代码再回退逐只并行——全市场 5000+ 只逐只请求实测 15 分钟无产出。
    """
    from common import parallel_map, normalize_quote_code

    normalized = [normalize_quote_code(c) for c in codes]
    batch = _get_quotes_tencent_batch_compat(normalized, use_cache) if len(codes) >= _TENCENT_BATCH_THRESHOLD else {}
    missing = [c for c in normalized if c not in batch]
    failures = {}
    if missing:
        timeout = min(30 + (len(missing) // 500) * 10, 120)
        results = parallel_map(lambda c: _get_quote_with_failures(c, use_cache), missing, timeout=timeout)
        for code, result in results.items():
            quote, chain = result or (None, [])
            if quote is None:
                failures[code] = chain
            else:
                batch[code] = quote
    return QuoteBatch(batch.values(), failures)


# ---------- P2-3/P2-7：收盘后"当日盘中 K 线"缓存穿透 ----------
#
# 背景（2026-11-30 review §14.5-1 / P2-3 / P2-7）：日 K 缓存 TTL 1 小时，
# 14:00 跑批写入的当日半根 bar 在 15:05 仍命中缓存 → 收盘价/最高低/成交量缺
# 最后 60 分钟（含 14:57-15:00 集合竞价）却被当完整日 K 喂给跑批。
# 修复：命中缓存时若「北京时间 >= 15:00 + 当日交易日 + 缓存 fetch_time 为当日
# < 15:00」→ 视为未收线缓存，穿透重拉一次（不是仅标 stale）；盘中/非交易日/
# 已收线缓存不触发。同进程短时间防抖（默认 120s），避免源故障时反复重拉。
_KLINE_MARKET_CLOSE_MINUTE = 15 * 60  # 北京时间 15:00 收盘（与 is_trading_hours 同口径）
_AFTER_CLOSE_REFETCH_DEBOUNCE_S = 120.0
_after_close_refetch_guard: dict[str, float] = {}
_after_close_refetch_guard_lock = threading.Lock()
_BEIJING_TZ = timezone(timedelta(hours=8), "Asia/Shanghai")


def _parse_market_wall_time(raw: Any) -> datetime | None:
    """把 fetch_time 解析成**北京时间墙上钟**（naive）。

    兼容三种历史数据：naive 北京时间 ISO（当前 ``_now_iso`` 口径）、带 +08:00
    的 aware ISO（旧版/未来迁移）、以及无法解析的空值（返回 None，不穿透）。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_BEIJING_TZ).replace(tzinfo=None)
    return parsed


def _cache_fetch_time(cached: list) -> str:
    """取缓存记录的 fetch_time（同一批数据共用取数时刻，取末条即可）。"""
    for record in reversed(cached):
        if isinstance(record, dict) and record.get("fetch_time"):
            return str(record["fetch_time"])
    return ""


def _should_refetch_intraday_kline(cached: list, scale: int) -> bool:
    """缓存是否为「当日盘中取回的日 K」且当前已收盘（P2-3/P2-7）。

    触发条件全部满足才穿透：
    1. scale == 240（日 K；分钟级有独立 TTL，不在本单范围）；
    2. 缓存记录带 fetch_time（旧缓存无戳时宁可不穿透，避免每次重拉）；
    3. 当前北京时间 >= 15:00 且当天是交易日（盘中/非交易日不触发）；
    4. fetch_time 与当前同为当日，且 fetch_time < 15:00（已是收盘后取的缓存不触发）。
    """
    if scale != 240 or not cached:
        return False
    fetch_dt = _parse_market_wall_time(_cache_fetch_time(cached))
    if fetch_dt is None:
        return False
    try:
        from dev.clock import market_now

        now = market_now().replace(tzinfo=None)
    except Exception as exc:  # noqa: BLE001 - 时钟不可用时保守不穿透
        from common.exceptions.silent_fallback import log_silent_fallback

        log_silent_fallback("data._should_refetch_intraday_kline", exc)
        return False
    now_minutes = now.hour * 60 + now.minute
    if now_minutes < _KLINE_MARKET_CLOSE_MINUTE:
        return False
    from .config import is_trading_day

    if not is_trading_day(now.date()):
        return False
    fetch_minutes = fetch_dt.hour * 60 + fetch_dt.minute
    return fetch_dt.date() == now.date() and fetch_minutes < _KLINE_MARKET_CLOSE_MINUTE


def _claim_after_close_refetch(key: str) -> bool:
    """为一次穿透重拉"占位"：防抖窗口内已重拉过则返回 False（P2-3/P2-7）。

    检查与记录在同一次锁内完成，避免 screener 等并行拉 K 线的线程在同一缓存键上
    同时穿透（否则 N 个线程会几乎同时重拉同一个未收线缓存）。顺手清理过期条目，
    避免进程长期运行后字典无限增长。
    """
    now = time.monotonic()
    with _after_close_refetch_guard_lock:
        last = _after_close_refetch_guard.get(key)
        if last is not None and (now - last) < _AFTER_CLOSE_REFETCH_DEBOUNCE_S:
            return False
        stale_keys = [
            stale_key
            for stale_key, ts in _after_close_refetch_guard.items()
            if now - ts >= _AFTER_CLOSE_REFETCH_DEBOUNCE_S
        ]
        for stale_key in stale_keys:
            _after_close_refetch_guard.pop(stale_key, None)
        _after_close_refetch_guard[key] = now
        return True


def get_kline(
    code: str,
    scale: int = 240,
    datalen: int = 30,
    use_cache: bool = True,
    require_date: str | None = None,
    adjust: str = "",
    strict_adjust: bool = False,
) -> list:
    """获取 K 线数据。

    Args:
        code: 股票代码
        scale: K线周期（1/5/15/30/60/240/1440）
        datalen: 数据长度
        use_cache: 是否使用缓存
        require_date: 要求末根日期为该值（'YYYY-MM-DD'，与 KlineBar.day 同格式）。
            - 命中缓存但末根不符 → 视为缓存无效，穿透重拉；
            - 重拉后仍不符 → **抛 DataNotReadyError 且不写缓存**（否则旧数据被固化，
              重试永远过不去）；
            - 为空仍是「无数据」（停牌/退市/新股），不抛异常。
        adjust: 要求的复权口径（"qfq"/"hfq"/"none"）；默认 "" = 任意口径（向后兼容）。
            P0-2：非空时编入缓存键，保证前复权与不复权数据不共用同一缓存桶。
        strict_adjust: 请求口径与实际返回口径不一致时是否抛异常。
            False（默认）：**返回数据但打 WARNING**，并在 bars 的 adjust 字段透出真实口径
            （修复前只打 debug 日志，调用方无法察觉）——2026-11-30 review §5 P0-4。
            True：抛 ``KlineAdjustMismatchError``，供需要强口径保证的调用方显式接管。

    Raises:
        DataNotReadyError: 数据源尚未刷新到 require_date（上层应重试）
        KlineAdjustMismatchError: strict_adjust=True 且请求口径与实际口径不一致
    """
    _load_fetchers()
    assert _kline_manager is not None
    cfg = get_config()
    from common import normalize_quote_code

    code = normalize_quote_code(code)  # 归一化缓存键

    # 根据周期选择合适的 TTL
    if scale == 1:
        cache_ttl = cfg.kline_1m_cache_ttl
    elif scale == 240:
        cache_ttl = cfg.kline_240m_cache_ttl
    else:
        cache_ttl = cfg.kline_cache_ttl

    # P0-2：显式要求复权口径时把它编入缓存键，前复权/不复权互不污染。
    # 默认 adjust="" 保持旧键语义（不破坏既有缓存与调用方）。
    requested_adjust = (adjust or "").strip().lower()
    key_params: dict[str, int | str] = {"scale": scale, "datalen": datalen}
    if requested_adjust:
        key_params["adjust"] = requested_adjust
    key = cache.cache_key_for_stock("kline", code, **key_params)

    cached_bars: list = []
    force_refetch_after_close = False
    if use_cache:
        cached = cache.get_json(key, cache_ttl)
        if cached:
            # 缓存的是 fetcher 原始 dict（未归一化），走 _dict_to_kline_bar 统一归一化。
            # 同 get_quote()：缓存 to_dict() 会致缓存命中时双重归一化。
            cached_bars = [_dict_to_kline_bar(bar, code) for bar in cached]
            # 防御旧缓存（键里没有口径维度）：口径冲突时当未命中，重拉而非返回错口径数据。
            cached_adjust = cached_bars[0].adjust if cached_bars else ""
            # 2026-11-30 review §5 P0-4：显式要求口径时，缓存口径**必须相等**才命中。
            # 修复前把"口径未知（空串）"当万能匹配，旧缓存/未知源数据会被当作 qfq 返回。
            if not requested_adjust or cached_adjust == requested_adjust:
                # P2-3/P2-7（2026-11-30 review §14.5-1）：日 K 缓存命中，但当前已是
                # 收盘后而缓存仍是**当日盘中**取回的（fetch_time < 15:00）→ 末根 bar
                # 缺最后一段（含 14:57-15:00 集合竞价），不能当收盘 K 线返回，穿透重拉。
                # 盘中/非交易日/已收线缓存不触发；同进程短时间防抖，避免反复重拉。
                intraday_stale = _should_refetch_intraday_kline(cached, scale)
                if intraday_stale:
                    claimed = _claim_after_close_refetch(key)
                    if require_date is not None:
                        # 2026-12-01 第六轮实测缺陷：防抖窗口内把盘中半根 bar 交给
                        # require_date 调用方（末根日期==require_date 所以"日期命中"），
                        # 但它是 14:30 取的半根 K 线，收盘价/量都不完整。
                        # 显式要求"已收线末根"的调用方必须穿透，防抖不能挡。
                        force_refetch_after_close = True
                        if claimed:
                            logger.warning(
                                "收盘后缓存仍是当日盘中 K 线（fetch_time=%s），require_date 穿透重拉: %s scale=%s",
                                _cache_fetch_time(cached),
                                code,
                                scale,
                            )
                        else:
                            logger.debug(
                                "require_date 调用穿透盘中缓存（忽略防抖，确保末根已收线）: %s scale=%s",
                                code,
                                scale,
                            )
                    elif claimed:
                        force_refetch_after_close = True
                        logger.warning(
                            "收盘后缓存仍是当日盘中 K 线（fetch_time=%s），穿透重拉: %s scale=%s",
                            _cache_fetch_time(cached),
                            code,
                            scale,
                        )
                    else:
                        logger.debug(
                            "收盘后盘中 K 线缓存刚穿透重拉过，防抖期内沿用缓存: %s scale=%s",
                            code,
                            scale,
                        )
                if not force_refetch_after_close:
                    if require_date is None:
                        return cached_bars
                    # 缓存命中也要比对末根日期：TTL 内可能是不完整的当日数据，
                    # 不比对就会把盘中/旧数据静默喂给跑批。
                    if cached_bars and cached_bars[-1].day == require_date:
                        return cached_bars

    records = _kline_manager.fetch(code, scale=scale, datalen=datalen)
    if not records or not isinstance(records, list):
        if force_refetch_after_close and cached_bars:
            if require_date is not None:
                # 显式要求已收线末根：重拉失败时不能把盘中缓存当收盘数据返回，
                # 抛可重试错误让调用方（screener/backtest）走重试或剔除。
                from common.exceptions import DataNotReadyError

                logger.warning(
                    "收盘后穿透重拉失败且缓存未收线，require_date 调用不可用: %s scale=%s require_date=%s",
                    code,
                    scale,
                    require_date,
                )
                raise DataNotReadyError(
                    code=code,
                    scale=scale,
                    require_date=require_date,
                    actual_date=str(cached_bars[-1].day if cached_bars else ""),
                    source="cached_intraday",
                    reason="缓存为当日盘中半根且穿透重拉失败，末根未收线",
                )
            # 穿透重拉失败（全源不可用）：回退缓存里的当日盘中 bar 并留 warning，
            # 比直接返回 []（伪装成"无数据"）更诚实；防抖避免反复重拉打爆源。
            logger.warning("收盘后穿透重拉失败，回退当日盘中 K 线缓存（数据未收线）: %s scale=%s", code, scale)
            return cached_bars
        return []

    # P1（2026-11-27 review §4.3）：取数时刻在转换/写缓存前固化。
    # K 线缓存 TTL 内命中很常见（日 K 3600s），不固化就会把"上次取数时间"
    # 变成"这次读取时间"，data_quality 判不出旧 K 线。
    records = _stamp_fetch_time(records)

    bars = [_dict_to_kline_bar(r, code) for r in records if isinstance(r, dict)]

    if require_date is not None:
        actual_date = bars[-1].day if bars else None
        if actual_date != require_date:
            from common.exceptions import DataNotReadyError

            # 不匹配时禁止写缓存：写下去就把旧数据固化了，重试永远过不去
            raise DataNotReadyError(
                code=code,
                scale=scale,
                require_date=require_date,
                actual_date=actual_date,
                source=str(getattr(bars[-1], "source", "") if bars else ""),
            )

    # 2026-11-30 review §5 P0-4：显式要求口径却拿到另一口径（前复权源全挂、
    # 兜底到 sina 不复权）必须**可见**——修复前只 logger.debug 后照常返回。
    actual_adjust = bars[0].adjust if bars else ""
    adjust_mismatch = bool(requested_adjust and bars and actual_adjust != requested_adjust)
    if adjust_mismatch:
        source = str(getattr(bars[0], "source", "") or "")
        message = (
            f"K线复权口径不匹配: code={code} 请求={requested_adjust} "
            f"实际={actual_adjust or '未知'} 源={source or '未知'}（降级链未提供请求口径）"
        )
        if strict_adjust:
            from common.exceptions import KlineAdjustMismatchError

            raise KlineAdjustMismatchError(code, requested_adjust, actual_adjust, source)
        logger.warning(message)

    if use_cache and bars:
        # 缓存 fetcher 原始 records（未归一化），读取时单次归一化。
        # P0-2：把推断出的复权口径写进每条缓存记录，缓存自身即可自证口径；
        # 不修改调用方拿到的 bars（adjust 已作为 KlineBar 字段透出）。
        if adjust_mismatch:
            # 不写入该口径缓存桶，避免错口径数据被后续请求读到。
            logger.debug(
                "K线口径不匹配，跳过写缓存: 请求=%s 实际=%s code=%s",
                requested_adjust,
                actual_adjust,
                code,
            )
        else:
            # P1（§4.3）：records 已由 _stamp_fetch_time() 带上取数时刻，这里只追加
            # 复权口径，缓存命中时 _dict_to_kline_bar 不再用读取时刻兜底 fetch_time。
            cache_records = [{**r, "adjust": _infer_kline_adjust(r)} if isinstance(r, dict) else r for r in records]
            cache.set_json(key, cache_records)

    return bars


# 财务降级/无效结果的短缓存 TTL（秒）：避免重复打源，又不长期固化坏数据。
# 与空结果 zero_key 共用同一策略；有效财务主缓存仍使用 cfg.finance_cache_ttl（6h）。
_FINANCE_SHORT_CACHE_TTL = 300

# 核心字段集：判定 FinanceRecord 是否"有效数据"（非空 + 至少 1 个非零）。
# 旧逻辑仅看 eps/roe 两个字段，在 0.01 元/股的微利股或盈亏平衡股上误判。
# (2026-07-21): 加入 revenue_yoy / net_profit_yoy / gross_margin 多字段判定。
_CORE_VALID_FIELDS = ("eps", "roe", "revenue_yoy", "net_profit_yoy", "gross_margin")


def _is_valid_records(records) -> bool:
    """基于多字段判定 FinanceRecord 列表是否"有效数据"。

    旧实现 `all(eps==0 and roe==0)` 把微利股/盈亏平衡股误判为"无效数据"，
    触发 5 分钟 zero_key 短缓存，阻断 akshare 切源。
    新实现：5 个核心字段中至少 1 个非 None 且非 0 → 视为有效。
    """
    for r in records:
        for f in _CORE_VALID_FIELDS:
            v = getattr(r, f, None)
            if v is not None and v != 0:
                return True
    return False


def _finance_records(raw: list, periods: int, *, cached: bool) -> tuple[list[FinanceRecord], FinanceMeta]:
    """缓存和直取使用同一套原始单位转换、时点与期数判定。"""
    invalid: set[str] = set()
    records = [_dict_to_finance(row, invalid_fields=invalid) for row in raw if isinstance(row, dict)]
    if len(records) < len(raw):
        invalid.add("record")
    source = str(records[0].source or "") if records else ""
    truncated = len(records) < periods
    fallback = source if truncated and "akshare" in source.lower() else ""
    if not _is_valid_records(records):
        invalid.update(f for f in _CORE_VALID_FIELDS if not any(getattr(r, f, None) for r in records))
    # 没有抓取时间的旧缓存不能用读取时刻冒充取数时间。
    if cached:
        for row, record in zip((item for item in raw if isinstance(item, dict)), records):
            if not row.get("fetch_time"):
                record.fetch_time = ""
    return records, FinanceMeta(
        source=source,
        fallback_source=fallback,
        requested_periods=periods,
        actual_periods=len(records),
        is_periods_truncated=truncated,
        is_degraded=bool(invalid or fallback or not records),
        degraded_fields=sorted(invalid),
        cache_hit=cached,
        fetch_time=records[0].fetch_time if records else "",
    )


def get_finance(code: str, use_cache: bool = True, periods: int = 4) -> tuple[list, "FinanceMeta"]:
    """获取财务数据 + 元信息。

    Args:
        code: 股票代码（如 SH600989）
        use_cache: 是否使用磁盘缓存
        periods: 返回期数（默认 4 季；full/debate 模式可传 8 季）

    Returns:
        (records, meta) 元组
        - records: list[FinanceRecord]
        - meta: FinanceMeta
            - source: 主源名（"eastmoney"/"akshare_finance"）
            - fallback_source: 降级源名（仅切源场景）
            - requested_periods / actual_periods: 请求/实际期数
            - is_periods_truncated: actual < requested → 触发降级告警
            - is_degraded: 任一字段缺失/降级
            - degraded_fields: 缺失字段名列表
            - cache_hit: 缓存命中
            - fetch_time: ISO 时间戳

    改造：缓存有效性判定从 2 字段 → 5 字段（_is_valid_records）
    改造：返回 (records, meta) tuple，原 list 行为已破坏性变更
    """
    from data.types import FinanceMeta  # 局部导入避免循环依赖

    _load_fetchers()
    assert _finance_manager is not None
    cfg = get_config()
    from common import normalize_finance_code

    code = normalize_finance_code(code)  # 归一化缓存键（东财大写前缀）
    periods = max(1, int(periods))  # 防御非法输入
    # 缓存键按 periods 区分（不同期数互不污染，cache_key_for_stock 自动 hash params）
    key = cache.cache_key_for_stock("finance", code, periods=periods)
    zero_key = f"{key}_zero"
    degraded_key = f"{key}_degraded"

    if use_cache:
        cached = cache.get_json(key, cfg.finance_cache_ttl)
        # P1-2 (2026-11-21 review §3.1 #2)：用 is not None 区分“未命中”与“缓存了空列表/空内容”。
        # 原 if cached: 让空列表/falsy 载荷永远穿透，防穿透短缓存与 TTL 全部失效。
        if isinstance(cached, list):
            records, meta = _finance_records(cached, periods, cached=True)
            if _is_valid_records(records):
                return records, meta
        # P1-2：主 key 未命中 **或** 命中但全无效，都要读 zero_key 防穿透短缓存。
        # 原实现把 zero_key 检查嵌在 `if cached:` 内且用 `if zero_cached:` 判空，
        # 而写入的是 []——主 key 未命中（全源失败路径只写 zero_key）时永远不会读，
        # 空列表又 falsy，导致 5 分钟短缓存双重失效，全市场预取放大为雪崩重试。
        zero_cached = cache.get_json(zero_key, _FINANCE_SHORT_CACHE_TTL)
        if isinstance(zero_cached, list):
            records, meta = _finance_records(zero_cached, periods, cached=True)
            meta.is_degraded = True
            return records, meta
        # 降级/无效记录（字段解析失败或核心字段全零）写短 TTL 缓存，避免每次重打源；
        # 仍保留原始结果重算 meta，cache_hit=True 标明来自缓存。
        degraded_cached = cache.get_json(degraded_key, _FINANCE_SHORT_CACHE_TTL)
        if isinstance(degraded_cached, list) and degraded_cached:
            records, meta = _finance_records(degraded_cached, periods, cached=True)
            meta.is_degraded = True
            return records, meta

    result = _finance_manager.fetch(code, periods=periods)
    if not result or not isinstance(result, list):
        # fetch 返回空（所有源无响应）写 zero_key 防穿透
        if use_cache:
            cache.set_json(zero_key, [])
        _, meta = _finance_records([], periods, cached=False)
        meta.last_error = str(_finance_manager.last_error) if _finance_manager.last_error else "all sources empty"
        return [], meta

    # 用 akshare 资产负债表增强存货绝对额（INVENTORY）
    # 东财主源不返回 INVENTORY，akshare 补充；失败时原样返回不阻断
    try:
        from fetchers.finance.akshare_balance import enrich_with_balance_sheet

        result = enrich_with_balance_sheet(result, code, periods=periods)
    except Exception as exc:
        log_silent_fallback("__init__.get_finance", exc)
        pass

    # P1（2026-11-27 review §4.3）：财务缓存 TTL 6 小时，命中率高于行情；
    # 不固化取数时刻，缓存命中时 FinanceRecord.fetch_time 会被 _dict_to_finance
    # 的 `or _now_iso()` 改写成"读取时刻"，财务数据的实际新鲜度不可追溯。
    result = _stamp_fetch_time(result)

    records, meta = _finance_records(result, periods, cached=False)
    if not _is_valid_records(records) or meta.degraded_fields:
        # 降级/无效结果不能进主缓存（长期固化坏数据），但也不能每次穿透重打源：
        # 写 5 分钟短缓存，过期后自动重新尝试恢复。
        if use_cache:
            cache.set_json(degraded_key, result)
        return records, meta

    if use_cache and records:
        # 缓存原始 fetcher 输出（元单位），非 to_dict()（亿元），
        # 否则读取时 _dict_to_finance 会再次 /1e8 导致绝对值归零。
        # P1（§4.3）：result 已带 fetch_time，缓存命中时数据时间不再是读取时刻。
        cache.set_json(key, result)

    return records, meta


# ---------- 内部转换函数（使用 common.to_float / common.to_int） ----------


def _attach_industry(d: dict, quote_code: str) -> dict:
    """在真实取数成功后补全行业字段（缺失时查 akshare，60 天缓存），返回新 dict。

    放在 data 层取数路径而非 ``_dict_to_quote``：后者是纯映射函数，
    必须在缓存命中/批量转换时保持无网络副作用。
    """
    if not isinstance(d, dict) or d.get("industry"):
        return d
    industry = _resolve_industry(d, quote_code)
    if not industry:
        return d
    return {**d, "industry": industry}


def _resolve_industry(d: dict, quote_code: str) -> str:
    """从 fetcher 原始 dict 解析 industry 字段。

    优先级：
    1. fetcher 已直接返回 industry（如未来扩展），直接透传
    2. 失败/缺失时返回空串，由下游 classifier.infer_industry 走 keyword 推断兜底
    """
    industry = d.get("industry", "")
    if industry:
        return str(industry)
    # + v1.x 改进：行情 fetcher 均不带 industry，
    # 异步调用 akshare 行业补全 fetcher（单只 60 天缓存）。
    # 失败回退空串，不影响主链路。
    try:
        from fetchers.industry.akshare_industry import fetch_industry

        normalized = _normalize_quote_code(quote_code)
        if normalized.startswith(("sh", "sz", "bj")) and len(normalized) > 6:
            raw_code = normalized[2:]
        else:
            raw_code = normalized
        return fetch_industry(raw_code) or ""
    except Exception as e:  # noqa: BLE001 - 行业补全失败可回退空串，但必须留日志
        from common.exceptions import log_silent_fallback

        log_silent_fallback("data._resolve_industry", e)
        return ""


def _log_quote_code_mismatch(requested_code: str, returned_code: str) -> None:
    """fetcher 回包 code 与请求不一致时留痕（身份仍以请求侧为准，P1-3）。"""
    try:
        requested = _normalize_quote_code(requested_code)
        returned = _normalize_quote_code(returned_code)
    except Exception as e:  # noqa: BLE001 - 仅日志辅助，归一化失败不应影响主流程
        from common.exceptions import log_silent_fallback

        log_silent_fallback("data._log_quote_code_mismatch", e)
        return
    if requested and returned and requested != returned:
        logger.debug("行情 code 与请求不一致（以请求为准）: 请求=%s 返回=%s", requested, returned)


def _is_missing_quote_value(raw: Any) -> bool:
    """估值/换手字段是否"缺失"（P2-1 残余，§15.5-1 第四轮）。

    与 ``_is_missing_amount`` 同口径：None / 空串 / "-" 视为缺失；显式 0
    **不**算缺失——真实 0（如亏损股 PE=0 由上游显式给出）不能被改写成"未知"，
    否则会掩盖数据源真实返回。最小源的 0 占位由 ``_quote_missing_fields``
    按 is_minimal 规则另行判缺失。
    """
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip() in ("", "-")
    return False


def _is_zero_placeholder(raw: Any) -> bool:
    """是否 0 占位（None/""/"0"/0）；无法解析为数字时按缺失处理。"""
    if raw is None or raw == "":
        return True
    try:
        return float(str(raw).replace(",", "")) == 0.0
    except (TypeError, ValueError):
        return True


def _quote_missing_fields(d: dict, is_minimal: bool) -> tuple[str, ...]:
    """计算 Quote.missing_fields（§15.5-1 第四轮）。

    规则（与 ``data_quality.neutralize_minimal_quotes`` 的信封层口径对齐）：
      1. 键缺席 / None / 空串 / "-" → 缺失；
      2. 最小源（is_minimal=True，如 THS K 线端点、新浪行情）的 0 是占位 →
         缺失（不得当真实估值 0）；
      3. 非最小源的显式 0 视为真实值（保持既有 ``test_non_minimal_quote_zero_valuation_preserved``
         契约），不标缺失。
    """
    missing: list[str] = []
    for name in QUOTE_VALUATION_FIELDS:
        if name not in d:
            missing.append(name)
            continue
        raw = d.get(name)
        if _is_missing_quote_value(raw):
            missing.append(name)
            continue
        if is_minimal and _is_zero_placeholder(raw):
            missing.append(name)
    return tuple(missing)


def _dict_to_quote(d: dict, requested_code: str | None = None) -> Quote:
    """将 fetcher 返回的原始 dict 转为 Quote。

    volume/amount 归一化在此统一进行（单一真相源）：各 quote fetcher 保留
    数据源原始单位（手/万元/元等），不自行归一化，避免与此处重复相乘。

    name 字段统一调用 repair_tencent_name() 容错编码错位（GBK→UTF-8
    静默替换导致的乱码）。此层为最后兜底，任何 fetcher 返回的乱码均会被修正。

    Args:
        d: fetcher 原始 dict。
        requested_code: 请求侧代码（P1-3，2026-11-30 review §13.5-2）。非空时以它
            为 Quote 身份：fetcher 回包的 ``code`` 只作校验/日志。修复前用回包裸
            代码再归一化，``sh000001`` 会被数字段猜成 ``sz000001``（与平安银行
            同键）、``sz399001`` 直接丢前缀成 ``399001``。
    """
    from common.parsers import repair_tencent_name  # 延迟导入避免循环依赖

    to_float, to_int = _get_common_helpers()
    source = d.get("source", "")
    raw_code = str(d.get("code") or "")
    if requested_code:
        _log_quote_code_mismatch(str(requested_code), raw_code)
        quote_code = _normalize_quote_code(str(requested_code))
    else:
        quote_code = _normalize_quote_code(raw_code)
    # P1-7：最小数据源标记必须透传，否则 THS 的 0 占位估值会被当真实值。
    # 最小源未显式给 is_realtime 时按非实时处理（K 线端点天然非实时）。
    is_minimal = bool(d.get("is_minimal", False))
    # P2-1 残余（§15.5-1 第四轮）：Quote 对象内的估值/换手缺失语义。
    # 注意必须在同一处只算一次，信封层（data_quality）的 neutralize 规则与此
    # 保持一致，避免"对象内 0、信封层 None"两套口径。
    missing_fields = _quote_missing_fields(d, is_minimal)
    return Quote(
        code=quote_code,
        name=repair_tencent_name(d.get("name", "")),
        price=to_float(d.get("price")),
        prev_close=to_float(d.get("prev_close")),
        open=to_float(d.get("open")),
        high=to_float(d.get("high")),
        low=to_float(d.get("low")),
        change_pct=to_float(d.get("change_pct")),
        change_amt=to_float(d.get("change_amt")),
        volume=_normalize_volume(to_int(d.get("volume")), source, quote_code),
        amount=_normalize_amount(to_float(d.get("amount")), source),
        turnover=to_float(d.get("turnover")),
        pe=to_float(d.get("pe")),
        pe_type=d.get("pe_type", ""),
        pb=to_float(d.get("pb")),
        total_cap=_normalize_cap(to_float(d.get("total_cap")), source, quote_code),
        circulating_cap=_normalize_cap(to_float(d.get("circulating_cap")), source, quote_code),
        source=source,
        # P1（2026-11-27 review §4.3）：fetch_time 由上层 _stamp_fetch_time() 固化；
        # 此处的 `or _now_iso()` 只兜底"未经 data 层取数"的直接构造方（如手工 dict）。
        fetch_time=d.get("fetch_time") or _now_iso(),
        is_suspended=bool(d.get("is_suspended", False)),
        limit_up=to_float(d.get("limit_up")),
        limit_down=to_float(d.get("limit_down")),
        # 纯映射：行业由上层 _attach_industry（取数时）补全并缓存，转换阶段不触网
        industry=str(d.get("industry", "") or ""),
        is_minimal=is_minimal,  # P1-7
        is_realtime=bool(d.get("is_realtime", not is_minimal)),  # P1-7
        missing_fields=missing_fields,  # P2-1 残余：缺失语义（float 字段仍 0.0 占位）
    )


def _normalize_volume(raw_volume: int, source: str, code: str = "") -> int:
    """将 volume 统一归一化为"股"。

    委托给 common.normalize_volume，保持单一真相源。
    code 用于腾讯科创板(688/689)的单位特判。
    """
    from common import normalize_volume

    return normalize_volume(raw_volume, source, code)


def _normalize_amount(raw_amount: float, source: str) -> float:
    """将 amount 统一归一化为"元"。

    委托给 common.normalize_amount，保持单一真相源。
    """
    from common import normalize_amount

    return normalize_amount(raw_amount, source)


def _normalize_cap(raw_cap: float, source: str, code: str = "") -> float:
    """将 total_cap/circulating_cap 归一化为"亿"（人民币）。

    所有 A 股 fetcher 返回原始元值，统一在此归一化（除以 1e8）。
    yfinance（美股/港股）的 marketCap 单位是计价货币元（USD/HKD），非人民币元，
    直接 /1e8 会导致货币口径错位。跨市场代码保持原值并标注 source。

    Args:
        raw_cap: 原始市值
        source: 数据源标识
        code: 股票代码（用于判断是否跨市场）
    """
    if not raw_cap:
        return 0.0
    # yfinance 跨市场市值不做归一化（货币口径不同），保持原值
    if source == "yfinance":
        return raw_cap
    return raw_cap / 1e8


def _normalize_quote_code(code: str) -> str:
    """将 quote 中的 code 归一化为 sh/sz/bj 前缀格式。"""
    from common import normalize_quote_code

    try:
        return normalize_quote_code(code)
    except Exception as e:
        # v1.16.0 MEDIUM: 显式记录静默降级，便于 grep
        from common.exceptions import log_silent_fallback

        log_silent_fallback(
            location="scripts.data.__init__.normalize_code",
            exception=e,
            fallback_reason="股票代码标准化失败 → 返回原始输入",
        )
        return code


def _infer_kline_adjust(d: dict) -> str:
    """推断 K 线复权口径（P0-2，2026-11-21 review §2）。

    优先用 fetcher 显式写入的 ``adjust``；否则按 source 推断：
    sina=不复权；eastmoney/tencent=前复权；akshare/baostock 的请求显式带前复权参数
    （akshare ``adjust="qfq"``、baostock ``adjustflag="2"``）=前复权；其余=未知（空串）。

    2026-11-30 review §5 P0-4：修复前 akshare/baostock 也返回空串，导致"实际是前复权
    但无法自证"，缓存命中判定与降级提示都失灵。
    """
    explicit = str(d.get("adjust") or "").strip().lower()
    if explicit in ("qfq", "hfq", "none"):
        return explicit
    source = str(d.get("source") or "").strip().lower()
    if source == "sina":
        return "none"
    if source in ("eastmoney", "tencent", "akshare", "baostock"):
        return "qfq"
    return ""


def _is_missing_amount(raw: Any) -> bool:
    """成交额是否缺失（P2-1，2026-11-30 review §14.5-1）。

    None / 空串 / "-" 视为缺失；显式 0（含 "0"）**不**算缺失——停牌日成交额
    确实可能为 0，把它改写成"缺失"会掩盖真实值。键完全缺席（新浪/akshare 等
    不返回 amount 的源）也按缺失处理。
    """
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip() in ("", "-")
    return False


def _dict_to_kline_bar(d: dict, code: str = "") -> KlineBar:
    to_float, to_int = _get_common_helpers()
    source = d.get("source", "")
    raw_volume = to_int(d.get("volume"))
    # P2-1：amount 缺失（源不返回 / 显式 None / 旧缓存无该键）→ 落 0.0 占位 +
    # amount_missing=True；下游不得把该 0 当真实成交额（见 types.KlineBar）。
    raw_amount = d.get("amount")
    amount_missing = _is_missing_amount(raw_amount)
    # #11: 部分数据源返回 "date" 而非 "day"，兼容两种键名
    day = d.get("day", "") or d.get("date", "") or d.get("day_str", "")
    return KlineBar(
        day=day,
        open=to_float(d.get("open")),
        high=to_float(d.get("high")),
        low=to_float(d.get("low")),
        close=to_float(d.get("close")),
        volume=_normalize_volume(raw_volume, source, code),
        amount=_normalize_amount(0.0 if amount_missing else to_float(raw_amount), source),
        pct_chg=to_float(d.get("pct_chg")),
        source=source,
        # P1（§4.3）：同 _dict_to_quote，取数时刻由 get_kline() 里的
        # _stamp_fetch_time() 固化，此处仅兜底未经 data 层的直接构造。
        fetch_time=d.get("fetch_time") or _now_iso(),
        adjust=_infer_kline_adjust(d),  # P0-2：复权口径随 bar 落盘，下游可识别
        amount_missing=amount_missing,  # P2-1：显式缺失语义
    )


# 财务字段映射表（迁入 data/mappers.py，此处 re-export 保持向后兼容）
from data.mappers import FINANCE_FIELD_MAP as _FINANCE_FIELD_MAP  # noqa: F401

# 东财 REPORT_TYPE 中文值 -> 标准化英文枚举（2026-07-23 宝丰能源 PE 口径修正）
# 一季报 = 单季 Q1；中报/三季报 = 累计 H1/Q3；年报 = 全年
# 不可用 report_date 末尾日期推断：-06-30 无法区分"累计中报"与"单季 Q2"
_PERIOD_TYPE_MAP = {
    "一季报": "quarterly",
    "中报": "cumulative",
    "三季报": "cumulative",
    "年报": "annual",
}


def _normalize_period_type(raw: str) -> str:
    """东财 REPORT_TYPE 中文值 -> 标准化英文枚举。

    - 一季报 -> quarterly（单季）
    - 中报/三季报 -> cumulative（累计）
    - 年报 -> annual（全年）
    - 空/未知 -> ""（akshare 不返回 REPORT_TYPE，下游用 "" 兜底）
    """
    return _PERIOD_TYPE_MAP.get(raw.strip(), "")


def _dict_to_finance(d: dict, *, invalid_fields: set[str] | None = None) -> FinanceRecord:
    """将 fetcher 返回的 dict 转为 FinanceRecord，支持东财原始字段名映射。

    (2026-07-21): 数值字段在 fetcher 缺数据时返回 None（不再 0.0），
    区分"未披露/字段映射失败"和"真为 0"。
    业务层须 None-aware：见 business/、strategies/factors/ 等消费方。
    """
    from common.data_quality import finite_number

    FIELD_MAP = _FINANCE_FIELD_MAP

    def _find(candidates, default=""):
        for k in candidates:
            if k in d and d[k] not in (None, "", "-"):
                return d[k]
        return default

    def _maybe_float(field: str) -> float | None:
        """None 透传：缺数据/字段映射失败时返回 None，不再 0.0。

        与 to_float(default=0.0) 的关键区别：None 不会被静默还原为 0.0。
        """
        v = _find(FIELD_MAP[field])
        if v in (None, "", "-"):
            return None
        number = finite_number(v.replace(",", "") if isinstance(v, str) else v)
        if number is None and invalid_fields is not None:
            invalid_fields.add(field)
        return float(number) if number is not None else None

    # 绝对值字段：东财返回"元"，/1e8 转亿元（保留 2 位）；缺数据 → None
    _YI = 1e8

    def _yi(field: str) -> float | None:
        raw = _maybe_float(field)
        return None if raw is None else round(raw / _YI, 2)

    total_revenue = _yi("total_revenue")
    accounts_receivable = _yi("accounts_receivable")
    cash_and_equivalents = _yi("cash_and_equivalents")
    short_term_borrowing = _yi("short_term_borrowing")
    related_party_revenue = _yi("related_party_revenue")
    parent_net_profit = _yi("parent_net_profit")
    deducted_net_profit = _yi("deducted_net_profit")
    total_liability = _yi("total_liability")
    inventory = _yi("inventory")  # 存货（元->亿）
    debt_ratio = _maybe_float("debt_ratio")

    # 计算字段：会计恒等式 资产=负债+权益，无需总股本
    # 边界保护：debt_ratio 缺失/<=0/>100 时不推导，避免除零或负净资产
    total_assets: float | None = None
    net_assets: float | None = None
    if total_liability is not None and total_liability > 0 and debt_ratio is not None and 0 < debt_ratio <= 100:
        total_assets = round(total_liability / (debt_ratio / 100.0), 2)
        net_assets = round(total_assets - total_liability, 2)

    # 同一行可能有多个披露日期，按较晚日期保守处理。无效日期不回落到更早的法定截止日。
    disclosures = []
    for key in FIELD_MAP["disclosure_date"]:
        raw = d.get(key)
        if raw in (None, "", "-"):
            continue
        try:
            disclosures.append(datetime.fromisoformat(str(raw)).date().isoformat())
        except ValueError:
            if invalid_fields is not None:
                invalid_fields.add("disclosure_date")
            disclosures = ["invalid"]
            break

    return FinanceRecord(
        report_date=str(_find(FIELD_MAP["report_date"]))[:10],
        disclosure_date=max(disclosures, default=""),
        period_type=_normalize_period_type(str(_find(FIELD_MAP["period_type"]))),
        eps=_maybe_float("eps"),
        roe=_maybe_float("roe"),
        revenue_yoy=_maybe_float("revenue_yoy"),
        net_profit_yoy=_maybe_float("net_profit_yoy"),
        gross_margin=_maybe_float("gross_margin"),
        net_margin=_maybe_float("net_margin"),
        debt_ratio=debt_ratio,
        bps=_maybe_float("bps"),
        ocf_per_share=_maybe_float("ocf_per_share"),
        goodwill=_maybe_float("goodwill"),
        pledge_ratio=_maybe_float("pledge_ratio"),
        goodwill_ratio=_maybe_float("goodwill_ratio"),
        consecutive_dividend_years=(int(v) if (v := _maybe_float("consecutive_dividend_years")) is not None else None),
        dividend_yield=_maybe_float("dividend_yield"),
        dps=_maybe_float("dps"),
        major_shareholder_reduction=_maybe_float("major_shareholder_reduction"),
        violation_penalty=_maybe_float("violation_penalty"),
        audit_opinion=str(_find(FIELD_MAP["audit_opinion"])),
        source=d.get("source", ""),
        # P1（§4.3）：财务同样由 get_finance() 的 _stamp_fetch_time() 固化取数时刻，
        # 此处仅兜底未经 data 层的直接构造。
        fetch_time=d.get("fetch_time") or _now_iso(),
        # 绝对值 + 计算字段
        total_revenue=total_revenue,
        accounts_receivable=accounts_receivable,
        cash_and_equivalents=cash_and_equivalents,
        short_term_borrowing=short_term_borrowing,
        related_party_revenue=related_party_revenue,
        parent_net_profit=parent_net_profit,
        deducted_net_profit=deducted_net_profit,
        total_liability=total_liability,
        total_assets=total_assets,
        net_assets=net_assets,
        # 偿债能力 + 季度环比（保留 2 位小数，与绝对值精度一致）
        quick_ratio=(None if (v := _maybe_float("quick_ratio")) is None else round(v, 2)),
        current_ratio=(None if (v := _maybe_float("current_ratio")) is None else round(v, 2)),
        deducted_np_yoy=(None if (v := _maybe_float("deducted_np_yoy")) is None else round(v, 2)),
        deducted_np_q_yoy=(None if (v := _maybe_float("deducted_np_q_yoy")) is None else round(v, 2)),
        revenue_qoq=(None if (v := _maybe_float("revenue_qoq")) is None else round(v, 2)),
        profit_qoq=(None if (v := _maybe_float("profit_qoq")) is None else round(v, 2)),
        # 存货/营运能力
        inventory_turnover=(None if (v := _maybe_float("inventory_turnover")) is None else round(v, 4)),
        inventory_days=(None if (v := _maybe_float("inventory_days")) is None else round(v, 1)),
        inventory=inventory,
    )


# ---------- chip / event / flow / lhb 域统一入口 re-export ----------
# 这 4 个域的 fetcher 返回不同子类型数据，不走 DataFetcherManager 故障转移，
# 而是各自在 data/chip.py、data/event.py、data/flow.py、data/lhb.py 中
# 遍历 fetcher 列表按子类型聚合。这里 re-export 保持与 quote/kline/finance 一致的 API 风格。


def get_chip(code: str, days: int = 20) -> dict:
    """获取指定股票的资金面汇总数据（融资融券 + 股东户数 + 十大流通股东）。

    Args:
        code: 股票代码
        days: 融资融券获取天数（默认 20）

    Returns:
        {"margin": [...], "holders": [...], "top_holders": [...],
         "margin_summary": dict, "holders_summary": dict}
    """
    from data.chip import (
        get_margin,
        get_holders,
        get_top_holders,
        get_margin_summary,
        get_holders_summary,
    )

    return {
        "margin": get_margin(code, days=days),
        "holders": get_holders(code),
        "top_holders": get_top_holders(code),
        "margin_summary": get_margin_summary(code, days=days),
        "holders_summary": get_holders_summary(code),
    }


def get_events(code: str, days: int = 30) -> dict:
    """获取指定股票的近期事件（财报/解禁/分红/增减持/违规）。"""
    from data.event import get_events as _get_events

    return _get_events(code, days)


def get_northbound_flow(code: str, days: int = 20) -> list:
    """获取北向资金近期数据（按日期升序）。"""
    from data.flow import get_northbound_flow as _get_nb

    return _get_nb(code, days=days)


# ---------- lhb 域统一入口 re-export ----------
from data.lhb import get_lhb_detail, get_lhb_seats  # noqa: E402, F401
from common.exceptions.silent_fallback import log_silent_fallback

__all__ = [
    "Quote",
    "KlineBar",
    "FinanceRecord",
    "get_quote",
    "get_quotes",
    "get_kline",
    "get_finance",
    "get_chip",
    "get_events",
    "get_northbound_flow",
    "get_lhb_detail",
    "get_lhb_seats",
]
