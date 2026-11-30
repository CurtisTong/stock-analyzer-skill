"""事件日历数据获取入口。

用法:
    from data.event import get_events

    events = get_events("sh600519", days=30)

内部遍历 5 个 event fetcher（earnings/lockup/dividend/shareholder/violation），
按子类型聚合返回。不走 DataFetcherManager——event 域的 5 个 fetcher 返回的是
不同类型的数据，不是同数据多源故障转移场景。
"""

import logging
import sys
from pathlib import Path

# 直接运行本脚本时补齐 scripts/ 到 import 路径（供 common / fetchers 等同级包）
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common import fetch_with_breaker, LazyFetcherRegistry
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)


def _get_event_fetchers_import():
    """fetcher 导入工厂函数。"""
    from fetchers import get_event_fetchers

    return get_event_fetchers()


_registry = LazyFetcherRegistry(_get_event_fetchers_import)


def _code_has_quote(code: str) -> bool | None:
    """轻量标的校验：行情接口能否返回基础数据。

    P1-15（2026-11-30 审查）：事件 fetcher 对无效代码（如 sh999999）不会抛错，
    只会返回空 items——单看"全部为空"无法区分「标的无效」与「标的有效但近期
    确实无事件」。这里用一次行情探测做判别。

    Returns:
        True: 标的存在；False: 标的不存在/无行情；None: 探测不可用（网络异常），
        调用方不得据此判失败。
    """
    try:
        from data import get_quotes

        quotes = get_quotes([code], use_cache=True)
    except Exception as e:
        log_silent_fallback("event._code_has_quote", e)
        return None
    if not quotes:
        return False
    for q in quotes:
        checker = getattr(q, "has_basic_data", None)
        if callable(checker) and checker():
            return True
        if getattr(q, "price", None):
            return True
    return False


# fetch_with_breaker 把异常吞成 None（熔断/限流/网络错误都返回 None），
# 因此"失败"与"确实没数据"在返回值上不可区分。以下两个探针用调用前后的
# 全局指标/熔断器计数差值恢复这一信息（fetch_with_breaker 会记录 outcome）。
_FAILURE_OUTCOMES = ("rate_limited", "http_4xx", "http_5xx", "timeout", "network", "error")


def _provider_failure_snapshot(fetcher) -> int | None:
    """当前 provider 的失败类 outcome 累计次数；不可观测返回 None。"""
    try:
        from common.metrics import get_collector

        provider = str(getattr(fetcher, "provider", "") or "")
        if not provider:
            return None
        row = (get_collector().snapshot() or {}).get(provider) or {}
        outcomes = row.get("outcomes") or {}
        return sum(int(outcomes.get(key, 0) or 0) for key in _FAILURE_OUTCOMES)
    except Exception as e:  # pragma: no cover - 观测失败不影响业务
        log_silent_fallback("event._provider_failure_snapshot", e)
        return None


def _breaker_failure_count(fetcher) -> int | None:
    """fetcher 熔断器失败计数；无熔断器返回 None。"""
    breaker = getattr(fetcher, "circuit_breaker", None)
    if breaker is None:
        return None
    try:
        return int(getattr(breaker, "failure_count", 0))
    except (TypeError, ValueError):
        return None


def _fetcher_skipped(fetcher) -> bool:
    """fetcher 是否因熔断/限流/风控冷却而被跳过（跳过=本次取数失败）。"""
    try:
        if not fetcher.is_available():
            return True
    except Exception as e:
        log_silent_fallback("event._fetcher_skipped", e)
    provider = str(getattr(fetcher, "provider", "") or "")
    if provider:
        try:
            from common.rate_limiter import is_provider_disabled

            if is_provider_disabled(provider):
                return True
        except Exception as e:  # pragma: no cover - 观测失败不影响业务
            log_silent_fallback("event._fetcher_skipped", e)
        try:
            from common.risk_group import is_cooling_down

            if is_cooling_down(provider):
                return True
        except Exception as e:  # pragma: no cover
            log_silent_fallback("event._fetcher_skipped", e)
    return False


def _fetch_event_domain(fetcher, code: str, days: int) -> tuple[dict | None, bool]:
    """取单个事件域，返回 (data, failed)。

    failed 判定依据（任一）：
    - fetcher 因熔断/限流/风控冷却被跳过；
    - 调用期间 provider 的失败类 outcome 计数增加（异常/429/HTTP/网络）；
    - fetcher 熔断器 failure_count 增加。
    连接成功但无数据（outcome=empty）不算失败。
    """
    name = getattr(fetcher, "name", None) or fetcher.__class__.__name__
    if _fetcher_skipped(fetcher):
        logger.debug("事件 fetcher %s 被熔断/限流/冷却跳过 %s", name, code)
        return None, True

    before_fail = _provider_failure_snapshot(fetcher)
    before_breaker = _breaker_failure_count(fetcher)
    try:
        data = fetch_with_breaker(fetcher, code, days=days)
    except Exception as e:  # 防御：fetch_with_breaker 正常不抛
        log_silent_fallback("event.get_events", e)
        logger.debug("事件 fetcher %s 失败 %s: %s", name, code, e)
        return None, True

    failed = False
    after_fail = _provider_failure_snapshot(fetcher)
    if before_fail is not None and after_fail is not None and after_fail > before_fail:
        failed = True
    after_breaker = _breaker_failure_count(fetcher)
    if before_breaker is not None and after_breaker is not None and after_breaker > before_breaker:
        failed = True
    if failed:
        logger.debug("事件 fetcher %s 取数失败 %s（指标/熔断器计数增加）", name, code)
        return None, True
    if not isinstance(data, dict):
        return None, False
    return data, False


def get_events(code: str, days: int = 30, *, probe_invalid_code: bool = False) -> dict:
    """获取指定股票的近期事件。

    Args:
        code: 股票代码（如 sh600519）
        days: 查询天数（默认 30）
        probe_invalid_code: 无任何事件时是否用行情接口校验标的是否存在。
            CLI 入口传 True，以区分「取数失败/标的无效」与「确实无事件」；
            批量内部调用方（如事件因子）保持 False，避免逐票额外探测。

    Returns:
        {"code":..., "query_days":..., "earnings":[], "lockup":[],
         "dividend":[], "shareholder":[], "violation":[], "summary": str,
         "data_quality": {"status": "ok|degraded|failed",
                          "failed_domains": [...], "total_fetchers": int,
                          "failed_count": int, "conclusions_allowed": bool}}
    """
    result = {
        "code": code,
        "query_days": days,
        "earnings": [],
        "lockup": [],
        "dividend": [],
        "shareholder": [],
        "violation": [],
        "forecast": [],  # (#10) 业绩预告
    }

    fetchers = _registry.get_all()
    total = len(fetchers)
    failed_domains: list = []
    # 全部 fetcher 都接受 **kwargs，calendar 类用 days，个股类忽略
    for fetcher in fetchers:
        data, failed = _fetch_event_domain(fetcher, code, days)
        if failed:
            failed_domains.append(getattr(fetcher, "name", None) or fetcher.__class__.__name__)
            continue
        if data and data.get("items"):
            result[data["type"]] = data["items"]

    # 取数状态：全失败 → failed；部分失败 → degraded；全成功 → ok。
    # 注意：空 items 的 fetcher 不算失败（真没事件也是合法结果）。
    if total == 0:
        status = "failed"
        failed_domains.append("event.no_fetchers")
    elif len(failed_domains) >= total:
        status = "failed"
    elif failed_domains:
        status = "degraded"
    else:
        status = "ok"

    # 生成摘要
    summary_parts = []
    if result["earnings"]:
        nearest = result["earnings"][0]
        summary_parts.append(f"📊 财报披露: {nearest.get('disclosure_date', '?')}")
    if result["lockup"]:
        nearest = result["lockup"][0]
        summary_parts.append(f"🔓 解禁: {nearest.get('free_date', '?')}")
    if result["dividend"]:
        nearest = result["dividend"][0]
        summary_parts.append(f"💰 分红: {nearest.get('ex_date', '?')}")
    if result["shareholder"]:
        nearest = result["shareholder"][0]
        # P1（2026-11-27 review §4.2/P1-11）：fetcher 端已按四分支返回
        # increase/decrease/unchanged/unknown（见 fetchers/event/eastmoney_event.py
        # 的 `direction` 赋值，其中 unchanged 注释明确写"真实 0：不变，不能误判减持"），
        # 而这里原实现是 `"增持" if direction == "increase" else "减持"` 的二分——
        # 把"持股不变"与"方向未知"都渲染成"大股东减持"，制造了不存在方向性结论。
        # 现在四分支渲染；unknown/缺失只报"方向未知"，不下任何增减持结论。
        direction = str(nearest.get("direction") or "").strip().lower()
        if direction == "increase":
            action = "增持"
        elif direction == "decrease":
            action = "减持"
        elif direction == "unchanged":
            action = "持股不变"
        else:
            action = "方向未知"
        summary_parts.append(f"👤 大股东{action}: {nearest.get('end_date', '?')}")
    if result["violation"]:
        nearest = result["violation"][0]
        summary_parts.append(f"⚠️ 违规: {nearest.get('punish_date', '?')}")
    if result["forecast"]:
        nearest = result["forecast"][0]
        ftype = nearest.get("forecast_type_raw", "") or nearest.get("forecast_type", "")
        summary_parts.append(f"📋 业绩预告({ftype}): {nearest.get('notice_date', '?')}")

    # 无事件时按需校验标的是否存在：无效代码（如 sh999999）不得被写成"无重大事件"。
    if not summary_parts and status == "ok" and probe_invalid_code:
        exists = _code_has_quote(code)
        if exists is False:
            status = "failed"
            failed_domains.append("event.invalid_code")

    if summary_parts:
        result["summary"] = " | ".join(summary_parts)
        if status != "ok":
            # mypy: result 是 dict[str, object]，不能直接 += str，先收敛类型。
            result["summary"] = str(result["summary"]) + "（部分事件域取数失败，结论不完整）"
    elif status == "failed":
        result["summary"] = f"事件取数失败（{len(failed_domains)} 个数据域失败），无法判断是否有重大事件"
    elif status == "degraded":
        result["summary"] = "部分事件数据域取数失败，无法判断是否有重大事件"
    else:
        result["summary"] = f"近 {days} 日无重大事件"

    result["data_quality"] = {
        "status": status,
        "failed_domains": failed_domains,
        "total_fetchers": total,
        "failed_count": len(failed_domains),
        "conclusions_allowed": status == "ok",
    }

    return result
