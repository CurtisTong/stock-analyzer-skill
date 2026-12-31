"""数据层原始字典 → 标准数据对象转换与归一化（从 data/__init__.py 抽离，C2）。

集中承载 Quote / KlineBar / FinanceRecord 的字段映射、单位归一化、
缺失语义（None / missing_fields / amount_missing）与复权口径推断。
``scripts/data/__init__.py`` 完整 re-export 本模块符号，保持向后兼容。
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from typing import Any

from data.mappers import FINANCE_FIELD_MAP as _FINANCE_FIELD_MAP
from data.types import QUOTE_VALUATION_FIELDS, FinanceRecord, KlineBar, Quote

logger = logging.getLogger(__name__)

_helpers_cache: tuple[Any, Any] | None = None

_PERIOD_TYPE_MAP = {
    "一季报": "quarterly",
    "中报": "cumulative",
    "三季报": "cumulative",
    "年报": "annual",
}


def _get_common_helpers():
    """延迟导入 common，避免循环导入。"""
    global _helpers_cache
    if _helpers_cache is None:
        from common import to_float, to_int

        _helpers_cache = (to_float, to_int)
    return _helpers_cache


def _current_now_iso() -> str:
    """优先调用 data._now_iso（兼容测试 monkeypatch），否则直接计算北京时间。"""
    data_mod = sys.modules.get("data")
    fn = getattr(data_mod, "_now_iso", None) if data_mod is not None else None
    if callable(fn):
        return str(fn())
    try:
        from dev.clock import market_now

        return market_now().replace(tzinfo=None).isoformat()
    except ImportError:
        return datetime.now().isoformat()


def _log_quote_code_mismatch(requested_code: str, returned_code: str) -> None:
    """fetcher 回包 code 与请求不一致时留痕（身份仍以请求侧为准，P1-3）。"""
    try:
        requested = _normalize_quote_code(requested_code)
        returned = _normalize_quote_code(returned_code)
    except Exception as e:  # noqa: BLE001
        from common.exceptions import log_silent_fallback

        log_silent_fallback("data._log_quote_code_mismatch", e)
        return
    if requested and returned and requested != returned:
        logger.debug("行情 code 与请求不一致（以请求为准）: 请求=%s 返回=%s", requested, returned)


def _is_missing_quote_value(raw: Any) -> bool:
    """估值/换手字段是否缺失：None / 空串 / '-' 视为缺失；显式 0 不算缺失。"""
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip() in ("", "-")
    return False


def _is_zero_placeholder(raw: Any) -> bool:
    """是否 0 占位（None/''/'0'/0）；无法解析为数字时按缺失处理。"""
    if raw is None or raw == "":
        return True
    try:
        return float(str(raw).replace(",", "")) == 0.0
    except (TypeError, ValueError):
        return True


def _quote_missing_fields(d: dict, is_minimal: bool) -> tuple[str, ...]:
    """计算 Quote.missing_fields（与 data_quality.neutralize_minimal_quotes 对齐）。"""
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


def _parse_optional_float(value: Any) -> float | None:
    """将可选浮点字段解析为 float；空值或非法值返回 None（不用 0 占位）。"""
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num else None


def _normalize_volume(raw_volume: int, source: str, code: str = "") -> int:
    """将 volume 统一归一化为股（委托给 common.normalize_volume）。"""
    from common import normalize_volume

    return normalize_volume(raw_volume, source, code)


def _normalize_amount(raw_amount: float, source: str) -> float:
    """将 amount 统一归一化为元（委托给 common.normalize_amount）。"""
    from common import normalize_amount

    return normalize_amount(raw_amount, source)


def _normalize_cap(raw_cap: float, source: str, code: str = "") -> float:
    """将 total_cap/circulating_cap 归一化为亿元（yfinance 跨市场保持原值）。"""
    if not raw_cap:
        return 0.0
    if source == "yfinance":
        return raw_cap
    return raw_cap / 1e8


def _normalize_quote_code(code: str) -> str:
    """将 quote 中的 code 归一化为 sh/sz/bj 前缀格式。"""
    from common import normalize_quote_code

    try:
        return normalize_quote_code(code)
    except Exception as e:
        from common.exceptions import log_silent_fallback

        log_silent_fallback(
            location="scripts.data.__init__.normalize_code",
            exception=e,
            fallback_reason="股票代码标准化失败 → 返回原始输入",
        )
        return code


def _dict_to_quote(d: dict, requested_code: str | None = None) -> Quote:
    """将 fetcher 返回的原始 dict 转为 Quote（单一归一化真相源）。"""
    from common.parsers import repair_tencent_name

    to_float, to_int = _get_common_helpers()
    source = d.get("source", "")
    raw_code = str(d.get("code") or "")
    if requested_code:
        _log_quote_code_mismatch(str(requested_code), raw_code)
        quote_code = _normalize_quote_code(str(requested_code))
    else:
        quote_code = _normalize_quote_code(raw_code)
    is_minimal = bool(d.get("is_minimal", False))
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
        fetch_time=d.get("fetch_time") or _current_now_iso(),
        quote_time=str(d.get("quote_time") or ""),
        volume_ratio=_parse_optional_float(d.get("volume_ratio")),
        is_suspended=bool(d.get("is_suspended", False)),
        limit_up=to_float(d.get("limit_up")),
        limit_down=to_float(d.get("limit_down")),
        industry=str(d.get("industry", "") or ""),
        is_minimal=is_minimal,
        is_realtime=bool(d.get("is_realtime", not is_minimal)),
        missing_fields=missing_fields,
    )


def _infer_kline_adjust(d: dict) -> str:
    """推断 K 线复权口径：优先用显式 adjust，其次按 source 推断。"""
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
    """成交额是否缺失：None / 空串 / '-' 视为缺失；显式 0 不算缺失。"""
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip() in ("", "-")
    return False


def _dict_to_kline_bar(d: dict, code: str = "") -> KlineBar:
    to_float, to_int = _get_common_helpers()
    source = d.get("source", "")
    raw_volume = to_int(d.get("volume"))
    raw_amount = d.get("amount")
    amount_missing = _is_missing_amount(raw_amount)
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
        fetch_time=d.get("fetch_time") or _current_now_iso(),
        adjust=_infer_kline_adjust(d),
        amount_missing=amount_missing,
    )


def _normalize_period_type(raw: str) -> str:
    """东财 REPORT_TYPE 中文值 → 标准化英文枚举。"""
    return _PERIOD_TYPE_MAP.get(raw.strip(), "")


def _dict_to_finance(d: dict, *, invalid_fields: set[str] | None = None) -> FinanceRecord:
    """将 fetcher 返回的 dict 转为 FinanceRecord（缺数据保持 None，不落 0.0）。"""
    from common.data_quality import finite_number

    FIELD_MAP = _FINANCE_FIELD_MAP

    def _find(candidates, default=""):
        for k in candidates:
            if k in d and d[k] not in (None, "", "-"):
                return d[k]
        return default

    def _maybe_float(field: str) -> float | None:
        v = _find(FIELD_MAP[field])
        if v in (None, "", "-"):
            return None
        number = finite_number(v.replace(",", "") if isinstance(v, str) else v)
        if number is None and invalid_fields is not None:
            invalid_fields.add(field)
        return float(number) if number is not None else None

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
    inventory = _yi("inventory")
    debt_ratio = _maybe_float("debt_ratio")

    total_assets: float | None = None
    net_assets: float | None = None
    if total_liability is not None and total_liability > 0 and debt_ratio is not None and 0 < debt_ratio <= 100:
        total_assets = round(total_liability / (debt_ratio / 100.0), 2)
        net_assets = round(total_assets - total_liability, 2)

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
        goodwill=_yi("goodwill"),
        pledge_ratio=_maybe_float("pledge_ratio"),
        goodwill_ratio=_maybe_float("goodwill_ratio"),
        consecutive_dividend_years=(int(v) if (v := _maybe_float("consecutive_dividend_years")) is not None else None),
        dividend_yield=_maybe_float("dividend_yield"),
        dps=_maybe_float("dps"),
        major_shareholder_reduction=_maybe_float("major_shareholder_reduction"),
        violation_penalty=_maybe_float("violation_penalty"),
        audit_opinion=str(_find(FIELD_MAP["audit_opinion"])),
        source=d.get("source", ""),
        fetch_time=d.get("fetch_time") or _current_now_iso(),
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
        quick_ratio=(None if (v := _maybe_float("quick_ratio")) is None else round(v, 2)),
        current_ratio=(None if (v := _maybe_float("current_ratio")) is None else round(v, 2)),
        deducted_np_yoy=(None if (v := _maybe_float("deducted_np_yoy")) is None else round(v, 2)),
        deducted_np_q_yoy=(None if (v := _maybe_float("deducted_np_q_yoy")) is None else round(v, 2)),
        revenue_qoq=(None if (v := _maybe_float("revenue_qoq")) is None else round(v, 2)),
        profit_qoq=(None if (v := _maybe_float("profit_qoq")) is None else round(v, 2)),
        inventory_turnover=(None if (v := _maybe_float("inventory_turnover")) is None else round(v, 4)),
        inventory_days=(None if (v := _maybe_float("inventory_days")) is None else round(v, 1)),
        inventory=inventory,
    )
