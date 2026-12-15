"""东方财富事件日历数据源（财报披露、解禁、分红、增减持、违规）。"""

import json
from dataclasses import dataclass
from datetime import timedelta

from dev.clock import now

from common import BaseFetcher, http_get, to_float, strip_prefix
from common.exceptions import ParseError, RateLimitError
from common.exceptions.silent_fallback import log_silent_fallback

# 单次抓取最大页数（防失控，pageSize=50，理论上限 1000 条记录）
MAX_PAGES = 20

# 财报披露日历 API（pageNumber 由分页循环注入）
EARNINGS_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?sortColumns=SECURITY_CODE&sortTypes=1&pageSize=50&pageNumber={page}&reportName=RPT_PUBLIC_OP_NEWDATE&columns=SECURITY_CODE,SECURITY_NAME_ABBR,REPORT_DATE,OP_DATE,OP_CHANGE,PREPLAN_DATE&filter=(OP_DATE>='{start_date}')(OP_DATE<='{end_date}')"

# 限售解禁日历 API（pageNumber 由分页循环注入）
LOCKUP_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?sortColumns=FREE_DATE&sortTypes=1&pageSize=50&pageNumber={page}&reportName=RPT_LIFT_STAGE&columns=SECURITY_CODE,SECURITY_NAME_ABBR,FREE_DATE,LIFT_NUM,LIFT_MARKET_CAP,NEW_PRICE&filter=(FREE_DATE>='{start_date}')(FREE_DATE<='{end_date}')"

# 分红日历 API（pageNumber 由分页循环注入）
DIVIDEND_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?sortColumns=EX_DIVIDEND_DATE&sortTypes=1&pageSize=50&pageNumber={page}&reportName=RPT_SHAREBONUS_DET&columns=SECURITY_CODE,SECURITY_NAME_ABBR,EX_DIVIDEND_DATE,PRETAX_BONUS_RMB,PLAN_NOTICE_DATE,REG_DATE&filter=(EX_DIVIDEND_DATE>='{start_date}')(EX_DIVIDEND_DATE<='{end_date}')"

# 大股东增减持 API（东董监高及持股变动，pageNumber 由分页循环注入）
SHAREHOLDER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?sortColumns=END_DATE&sortTypes=-1&pageSize=50&pageNumber={page}&reportName=RPT_SHARE_HOLDER_INCREASE&columns=SECURITY_CODE,SECURITY_NAME_ABBR,END_DATE,HOLDER_NAME,CHANGE_NUM,CHANGE_RATIO,AVERAGE_PRICE,CHANGE_SHARES_AFTER&filter=(SECURITY_CODE='{code}')"

# 监管处罚/违规记录 API（pageNumber 由分页循环注入）
VIOLATION_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get?sortColumns=PUNISH_DATE&sortTypes=-1&pageSize=50&pageNumber={page}&reportName=RPT_PUNISH_DETAIL&columns=SECURITY_CODE,SECURITY_NAME_ABBR,PUNISH_DATE,PUNISH_CONTENT,PUNISH_REASON,REGULATOR&filter=(SECURITY_CODE='{code}')"


@dataclass
class _EventPages:
    records: list[dict]
    truncated: bool = False
    error: str | None = None

    def result(self, kind, items, include_empty):
        # 单独调用 fetch 时保留原有空结果接口，聚合查询需要显式的成功空响应。
        if not self.records and not include_empty:
            return None
        result = {"type": kind, "items": items, "truncated": self.truncated}
        if self.error:
            result["error"] = self.error
        return result


def _parse_page(raw, *, forecast):
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ParseError("", "event", "响应不是有效 JSON") from exc
    # 预告接口可能省略 success，但显式失败仍须拦截。
    if not isinstance(data, dict) or data.get("success", forecast) is not True:
        raise ParseError("", "event", "接口未返回成功状态")
    result = data.get("result")
    if not isinstance(result, dict) or not isinstance(result.get("data"), list):
        raise ParseError("", "event", "缺少有效的 result.data")
    records = result["data"]
    pages = result.get("pages", 1)
    if type(pages) is not int or pages < 0 or (pages == 0 and records):
        raise ParseError("", "event", "无效的分页信息")
    count = result.get("count")
    if count is not None and (type(count) is not int or count < 0 or (count > 0 and not records)):
        raise ParseError("", "event", "记录总数与响应不符")
    for row in records:
        code = row.get("SECURITY_CODE") if isinstance(row, dict) else None
        if not isinstance(code, str) or not code.isdigit():
            raise ParseError("", "event", "事件记录缺少有效证券代码")
    return records, pages, count


def _fetch_all_pages(url, timeout, retry, *, get, max_pages, forecast=False):
    """首屏失败抛给熔断器，后续失败保留前页并明确标记不完整。"""
    result = _EventPages([])
    for page in range(1, max_pages + 1):
        try:
            raw = get(url.format(page=page), timeout=timeout, max_retries=retry)
            records, pages, count = _parse_page(raw, forecast=forecast)
            if page == 1:
                total_pages, total_count = pages, count
            if pages != total_pages or (not records and total_pages > 1):
                raise ParseError("", "event", "分页不完整")
        except Exception as exc:
            if not result.records:
                raise
            log_silent_fallback("eastmoney_event.partial_page", exc, extra_context={"page": page})
            result.error = event_error_reason(exc)
            return result
        result.records.extend(records)
        if page >= total_pages:
            if total_count is not None and len(result.records) != total_count:
                result.error = "parse_error"
            return result
    result.truncated = True
    return result


def event_error_reason(exc):
    if isinstance(exc, RateLimitError):
        return "rate_limited"
    if isinstance(exc, ParseError):
        return "parse_error"
    return "fetch_failed"


class EarningsCalendarFetcher(BaseFetcher):
    """财报披露日历数据源。"""

    def __init__(self):
        # review 3.1-P1-6：显式 provider 对齐 event_sources.eastmoney
        super().__init__("earnings_calendar", priority=5, provider="eastmoney")

    def fetch(self, code: str = "", **kwargs) -> dict | None:
        """获取财报披露日历。code 为空时返回近期全部。"""
        days = kwargs.get("days", 30)
        end_date = (now() + timedelta(days=days)).strftime("%Y-%m-%d")
        start_date = now().strftime("%Y-%m-%d")

        url = EARNINGS_URL.format(start_date=start_date, end_date=end_date, page="{page}")
        pages = _fetch_all_pages(url, self.timeout, self.retry, get=http_get, max_pages=MAX_PAGES)

        items = []
        for r in pages.records:
            item = {
                "code": r.get("SECURITY_CODE", ""),
                "name": r.get("SECURITY_NAME_ABBR", ""),
                "report_date": (r.get("REPORT_DATE") or "")[:10],
                "disclosure_date": (r.get("OP_DATE") or "")[:10],
                "change": r.get("OP_CHANGE", ""),
            }
            if code and item["code"] != strip_prefix(code):
                continue
            items.append(item)

        return pages.result("earnings", items, kwargs.get("include_empty", False))


class LockupCalendarFetcher(BaseFetcher):
    """限售解禁日历数据源。"""

    def __init__(self):
        # review 3.1-P1-6：显式 provider 对齐 event_sources.eastmoney
        super().__init__("lockup_calendar", priority=5, provider="eastmoney")

    def fetch(self, code: str = "", **kwargs) -> dict | None:
        """获取限售解禁日历。"""
        days = kwargs.get("days", 30)
        end_date = (now() + timedelta(days=days)).strftime("%Y-%m-%d")
        start_date = now().strftime("%Y-%m-%d")

        url = LOCKUP_URL.format(start_date=start_date, end_date=end_date, page="{page}")
        pages = _fetch_all_pages(url, self.timeout, self.retry, get=http_get, max_pages=MAX_PAGES)

        items = []
        for r in pages.records:
            item = {
                "code": r.get("SECURITY_CODE", ""),
                "name": r.get("SECURITY_NAME_ABBR", ""),
                "free_date": (r.get("FREE_DATE") or "")[:10],
                "lift_num": to_float(r.get("LIFT_NUM", 0)),
                "lift_market_cap": to_float(r.get("LIFT_MARKET_CAP", 0)),
                "price": to_float(r.get("NEW_PRICE", 0)),
            }
            if code and item["code"] != strip_prefix(code):
                continue
            items.append(item)

        return pages.result("lockup", items, kwargs.get("include_empty", False))


class DividendCalendarFetcher(BaseFetcher):
    """分红日历数据源。"""

    def __init__(self):
        # review 3.1-P1-6：显式 provider 对齐 event_sources.eastmoney
        super().__init__("dividend_calendar", priority=5, provider="eastmoney")

    def fetch(self, code: str = "", **kwargs) -> dict | None:
        """获取分红日历。"""
        days = kwargs.get("days", 30)
        end_date = (now() + timedelta(days=days)).strftime("%Y-%m-%d")
        start_date = now().strftime("%Y-%m-%d")

        url = DIVIDEND_URL.format(start_date=start_date, end_date=end_date, page="{page}")
        pages = _fetch_all_pages(url, self.timeout, self.retry, get=http_get, max_pages=MAX_PAGES)

        items = []
        for r in pages.records:
            item = {
                "code": r.get("SECURITY_CODE", ""),
                "name": r.get("SECURITY_NAME_ABBR", ""),
                "ex_date": (r.get("EX_DIVIDEND_DATE") or "")[:10],
                "bonus_per_share": to_float(r.get("PRETAX_BONUS_RMB", 0)),
                "notice_date": (r.get("PLAN_NOTICE_DATE") or "")[:10],
                "record_date": (r.get("REG_DATE") or "")[:10],
            }
            if code and item["code"] != strip_prefix(code):
                continue
            items.append(item)

        return pages.result("dividend", items, kwargs.get("include_empty", False))


class ShareholderChangeFetcher(BaseFetcher):
    """大股东增减持数据源。"""

    def __init__(self):
        # review 3.1-P1-6：显式 provider 对齐 event_sources.eastmoney
        super().__init__("shareholder_change", priority=5, provider="eastmoney")

    def fetch(self, code: str = "", **kwargs) -> dict | None:
        """获取大股东增减持数据。需要指定 code。"""
        if not code:
            return None
        clean_code = strip_prefix(code)
        url = SHAREHOLDER_URL.format(code=clean_code, page="{page}")
        pages = _fetch_all_pages(url, self.timeout, self.retry, get=http_get, max_pages=MAX_PAGES)

        items = []
        for r in pages.records:
            # review 3.1-P1-11：default=None 区分"缺失/-"与真实 0，四分支判定方向
            change_num = to_float(r.get("CHANGE_NUM"), default=None)
            if change_num is None:
                direction = "unknown"
            elif change_num > 0:
                direction = "increase"
            elif change_num < 0:
                direction = "decrease"
            else:
                direction = "unchanged"  # 真实 0：不变，不能误判减持
            items.append(
                {
                    "code": r.get("SECURITY_CODE", ""),
                    "name": r.get("SECURITY_NAME_ABBR", ""),
                    "holder_name": r.get("HOLDER_NAME", ""),
                    "end_date": (r.get("END_DATE") or "")[:10],
                    "change_num": change_num,
                    "change_ratio": to_float(r.get("CHANGE_RATIO", 0)),
                    "avg_price": to_float(r.get("AVERAGE_PRICE", 0)),
                    "shares_after": to_float(r.get("CHANGE_SHARES_AFTER", 0)),
                    "direction": direction,
                }
            )

        return pages.result("shareholder", items, kwargs.get("include_empty", False))


class ViolationFetcher(BaseFetcher):
    """监管处罚/违规记录数据源。"""

    def __init__(self):
        # review 3.1-P1-6：显式 provider 对齐 event_sources.eastmoney
        super().__init__("violation", priority=5, provider="eastmoney")

    def fetch(self, code: str = "", **kwargs) -> dict | None:
        """获取监管处罚记录。需要指定 code。"""
        if not code:
            return None
        clean_code = strip_prefix(code)
        url = VIOLATION_URL.format(code=clean_code, page="{page}")
        pages = _fetch_all_pages(url, self.timeout, self.retry, get=http_get, max_pages=MAX_PAGES)

        items = []
        for r in pages.records:
            items.append(
                {
                    "code": r.get("SECURITY_CODE", ""),
                    "name": r.get("SECURITY_NAME_ABBR", ""),
                    "punish_date": (r.get("PUNISH_DATE") or "")[:10],
                    "content": r.get("PUNISH_CONTENT", ""),
                    "reason": r.get("PUNISH_REASON", ""),
                    "regulator": r.get("REGULATOR", ""),
                }
            )

        return pages.result("violation", items, kwargs.get("include_empty", False))


__all__ = [
    "EarningsCalendarFetcher",
    "LockupCalendarFetcher",
    "DividendCalendarFetcher",
    "ShareholderChangeFetcher",
    "ViolationFetcher",
]
