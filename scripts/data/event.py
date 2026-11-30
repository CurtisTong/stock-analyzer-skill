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


def get_events(code: str, days: int = 30) -> dict:
    """获取指定股票的近期事件。

    Args:
        code: 股票代码（如 sh600519）
        days: 查询天数（默认 30）

    Returns:
        {"code":..., "query_days":..., "earnings":[], "lockup":[],
         "dividend":[], "shareholder":[], "violation":[], "summary": str}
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
    # 全部 fetcher 都接受 **kwargs，calendar 类用 days，个股类忽略
    for fetcher in fetchers:
        try:
            data = fetch_with_breaker(fetcher, code, days=days)
            if data and data.get("items"):
                result[data["type"]] = data["items"]
        except Exception as e:
            log_silent_fallback("event.get_events", e)
            logger.debug(
                "事件 fetcher %s 失败 %s: %s",
                fetcher.__class__.__name__,
                code,
                e,
            )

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

    if summary_parts:
        result["summary"] = " | ".join(summary_parts)
    else:
        result["summary"] = f"近 {days} 日无重大事件"

    return result
