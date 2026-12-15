"""组合各入口共用的单次报价与逐标的质量。"""

from collections.abc import Mapping

from common import data_quality as dq
from common.exceptions.silent_fallback import log_silent_fallback
from common.utils import normalize_quote_code
from data.types import QuoteBatch
from portfolio.review_data import degraded_quote, field


def _quote_rows(quotes):
    """保留 Quote.to_dict() 携带的本次来源证据，兼容旧版价格映射。"""
    items = quotes.items() if isinstance(quotes, Mapping) else ((None, q) for q in quotes or [])
    for key, value in items:
        if value is None or str(key).startswith("__"):
            continue
        if hasattr(value, "to_dict"):
            value = value.to_dict()
        elif not isinstance(value, Mapping) and hasattr(value, "price"):
            value = vars(value)
        code = str(key or field(value, "code") or "").strip()
        if not code:
            continue
        if not isinstance(value, Mapping):
            yield {"code": code, "price": value}
            continue
        if value.get("code") and normalize_quote_code(str(value["code"])) != normalize_quote_code(code):
            continue
        if not value.get("code"):
            value = {**value, "code": code}
        if "price" not in value and "current_price" in value:
            value = {**value, "price": value["current_price"]}
        yield value


class QuoteSnapshot(dict):
    """一次批量校验，保留按代码访问报价的旧接口。"""

    def __init__(self, quotes, codes):
        from data.config import get_quote_cache_ttl

        # 手工价格映射没有本批失败记录，不能借用管理器中上次请求的链。
        rows = QuoteBatch(_quote_rows(quotes), getattr(quotes, "failures", {}))
        batch = dq.envelope_rows(rows, expected_codes=codes, staleness_ttl=get_quote_cache_ttl())
        self.quality = batch["data_quality"]
        self.as_of = quotes.get("__as_of__") if isinstance(quotes, Mapping) else None
        degraded = set(self.quality["degraded_codes"])
        super().__init__()
        for row in batch["rows"]:
            code = row["code"]
            self[code] = {**row, "is_degraded": True} if code in degraded else row

    @classmethod
    def fetch(cls, codes, *, use_cache=True):
        from data import get_quotes

        requested = list(dict.fromkeys(normalize_quote_code(str(code)) for code in codes if code))
        if not requested:
            return cls([], requested)
        try:
            rows = get_quotes(requested) if use_cache else get_quotes(requested, use_cache=False)
        except Exception as exc:
            log_silent_fallback("portfolio.get_quotes", exc)
            rows = []
        return cls(rows, requested)

    def coverage(self, entries):
        codes = list(dict.fromkeys(normalize_quote_code(str(p["code"])) for p in entries if p.get("code")))
        missing = [code for code in codes if not dq.usable_price(self.get(code, {}).get("price"))]
        degraded = [code for code in codes if code not in missing and degraded_quote(self[code])]
        return {
            "requested_codes": codes,
            "missing_codes": missing,
            "degraded_codes": degraded,
            "unknown_chain_codes": [code for code in self.quality.get("unknown_chain_codes", []) if code in codes],
            **{
                key: {code: by_code[code] for code in codes if code in by_code}
                for key, by_code in self.quality.items()
                if key.endswith("_by_code")
            },
        }


def watchlist_quote_note(report):
    coverage = report.get("watchlist_quote_quality", {})
    issues = []
    for key, label in (("missing_codes", "缺失"), ("degraded_codes", "降级")):
        if coverage.get(key):
            issues.append(f"{label}（{'、'.join(coverage[key])}）")
    return "自选行情" + "，".join(issues) + "，相关价位待核实。" if issues else ""
