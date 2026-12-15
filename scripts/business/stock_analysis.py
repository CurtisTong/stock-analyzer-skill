"""
个股分析业务流程 (Business 层)。

聚合技术分析、财务分析、缠论分析等模块，提供统一的分析入口。

StockAnalysisService 基本无状态（仅 min_kline_days 常量），
现提供模块级 analyze() 快捷入口，无需实例化即可调用。
StockAnalysisService 类保留向后兼容，内部委托给模块函数。
"""

import logging
from typing import Dict, Any

from common import data_quality as dq, get_shared_executor, normalize_finance_code, normalize_quote_code, to_float
from common.exceptions import ValidationError
from common.validators import normalize_code, validate_code
from data import get_quote, get_kline, get_finance
from data.types import QUOTE_VALUATION_FIELDS
from classifier import profile_stock
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)


def _attach_fallback_details(result: dict, domain: str, code: str | None = None) -> None:
    """拼接降级事件链到血缘行（v1.24.0 数据血缘增强）。

    主源直连时链为空（无附加）；有降级时以
    "（sina 429 → xueqiu 无数据）"形式附在域源名后，
    让"切了哪个源、为什么切"可追溯（对标 OpenBB 凭证级 fallback
    之上的运行时降级可视）。

    v1.24.0 复审修复：
    - 按 code 取链：个股行情与指数行情并发共用同一 manager 时，
      不按标的取会把指数的降级事件贴到个股行上（血缘不可信）。
    - 用 provider + detail 渲染：原实现用 fetcher 名 + 事件码，
      输出 "sina quote 429 → xueqiu quote empty"，与承诺的
      "sina 429 → xueqiu 无数据"不符（detail 采集了却从不渲染）。
    """
    try:
        from data import get_last_fallback_chain

        chain = get_last_fallback_chain(domain, code=code)
        if chain:
            parts = []
            for c in chain:
                provider = c.get("provider") or c.get("name", "")
                detail = c.get("detail") or ""
                if detail and detail != c.get("event"):
                    parts.append(f"{provider} {detail}")
                else:
                    parts.append(f"{provider} {c.get('event', '')}")
            parts = [p.strip() for p in parts if p.strip()]
            if parts and result["data_sources"]:
                result["data_sources"][-1] += "（降级链: " + " → ".join(parts) + "）"
    except Exception:
        pass


# 缠论分析最少需要 30 根 K 线
_MIN_KLINE_DAYS = 30
MIN_TECHNICAL_BARS = 10
_FINANCE_METRICS = ("eps", "roe", "net_profit_yoy", "revenue_yoy", "gross_margin", "debt_ratio")


def with_data_quality(result: dict, code: str, reported_sources: dict | None = None) -> dict:
    """业务层与命令行共用的判断，缺失或降级时清除嵌套的方向信号。"""
    failed = [
        domain
        for domain, label in (("quote", "行情"), ("kline", "K线"), ("finance", "财务"))
        if label in (result.get("data_failed") or [])
    ]
    degraded = [
        domain
        for domain, label in (("quote", "行情"), ("kline", "K线"), ("finance", "财务"))
        if label in (result.get("data_degraded") or [])
    ]
    data, invalid = dq.clean_quote(result)
    if not dq.usable_price(data["price"]):
        failed.append("quote")
    elif invalid or data.get("quote_degraded"):
        degraded.append("quote")
    if (dq.finite_number(data.get("kline_count")) or 0) < MIN_TECHNICAL_BARS:
        failed.append("kline")
    elif data.get("kline_degraded") or (data.get("technical") or {}).get("_technical_error"):
        degraded.append("kline")

    finance = dict(data["finance"]) if isinstance(data.get("finance"), dict) else {}
    for key in _FINANCE_METRICS:
        if finance.get(key) is not None:
            finance[key] = dq.finite_number(finance[key])
            if finance[key] is None:
                invalid.append(f"finance.{key}")
                data["finance_degraded"] = True
    if not any(finance.get(key) is not None for key in _FINANCE_METRICS):
        failed.append("finance")
    else:
        data["finance"] = finance
        if data.get("finance_degraded"):
            degraded.append("finance")

    out = dq.envelope(
        data,
        required=("quote", "kline", "finance"),
        field_map={"quote": ("price", "change_pct"), "kline": ("kline_count",), "finance": ("finance",)},
        conclusion_keys=("score", "technical", "chan", "advice", "buy_signals", "sell_signals", "position_advice"),
        degraded=degraded,
        failed=failed,
        reported_sources=reported_sources,
        code=code,
    )
    fields = out["data_quality"]["degraded_fields"]
    fields.extend(key for key in invalid if key not in fields)
    return out


class StockAnalysisService:
    """个股分析服务。

    该类基本无状态，min_kline_days 已提升为模块常量。
    保留类以兼容现有调用方（stock.py 实例化使用），推荐新代码直接用
    模块级 ``analyze()`` 入口。
    """

    def __init__(self):
        self.min_kline_days = _MIN_KLINE_DAYS

    def analyze(
        self,
        code: str,
        include_technical: bool = True,
        include_finance: bool = True,
        include_chan: bool = True,
        finance_periods: int = 4,
    ) -> Dict[str, Any]:
        """完整分析一只股票（委托模块级 _analyze）。

        Args:
            finance_periods: 财务数据期数（默认 4；full/debate 模式传 8 以覆盖累计同比 vs
                单季度同比的累计/单季口径差异）。
        """
        return _analyze(
            code,
            include_technical=include_technical,
            include_finance=include_finance,
            include_chan=include_chan,
            finance_periods=finance_periods,
        )


def _normalize_code(code: str) -> str:
    """标准化股票代码。"""
    if not validate_code(code):
        raise ValidationError("code", code, "格式无效")
    return normalize_code(code)


def _analyze(
    code: str,
    include_technical: bool = True,
    include_finance: bool = True,
    include_chan: bool = True,
    finance_periods: int = 4,
) -> Dict[str, Any]:
    """完整分析一只股票。

    Args:
        code: 股票代码
        include_technical: 是否包含技术分析
        include_finance: 是否包含财务分析
        include_chan: 是否包含缠论分析
        finance_periods: 财务期数（4 = 最近四季；8 = full/debate 推荐）

    Returns:
        分析结果字典
    """
    # 验证输入
    code = _normalize_code(code)

    reported_sources = {}
    result: dict[str, Any] = {
        "code": code,
        "name": "",
        "price": None,
        "change_pct": None,
        "data_warnings": [],
        # 数据来源元信息（供 stock.py footer 使用，避免回退 now_str/硬编码源名）
        "data_sources": [],
        "data_failed": [],
        # P2（2026-11-27 审查 §4.9）：有值但不可信的域（如字段残缺/财报过期的财务），
        # 与 data_failed（整域缺失）区分开，供 stock.py 的 data_quality 信封降级。
        "data_degraded": [],
        "data_time": "",
    }

    # 1. 并行获取三类数据 + 大盘指数行情（无依赖关系，可同时拉取）
    ex = get_shared_executor()
    f_quote = ex.submit(get_quote, code)
    f_kline = ex.submit(get_kline, code, 240, 240)
    f_finance = ex.submit(get_finance, code, periods=finance_periods) if include_finance else None
    # 并行拉取上证指数行情，用于 detect_market_environment
    f_index = ex.submit(get_quote, "sh000001")

    try:
        quote = f_quote.result(timeout=15)
    except Exception as e:
        logger.warning("获取行情失败 %s: %s", code, e)
        result["data_warnings"].append(f"⚠ 行情数据获取失败（{type(e).__name__}），以下分析可能不完整")
        result["data_failed"].append("行情")
        quote = None
    else:
        if quote and (not dq.usable_price(quote.price) or normalize_quote_code(str(quote.code or "")) != code):
            result["data_warnings"].append("行情代码不匹配或价格无效，已忽略该报价")
            quote = None
        if quote:
            src = getattr(quote, "source", "")
            reported_sources["quote"] = src
            result["data_sources"].append(f"行情[{src}]" if src else "行情")
            # v1.24.0 数据血缘：拼降级事件链（谁失败、为什么切）
            _attach_fallback_details(result, "quote", code=code)
    try:
        kline = f_kline.result(timeout=30)
    except Exception as e:
        logger.warning("获取K线失败 %s: %s", code, e)
        result["data_warnings"].append(f"⚠ K线数据获取失败（{type(e).__name__}），技术面分析将跳过")
        result["data_failed"].append("K线")
        kline = None
    else:
        received = len(kline or [])
        kline = _valid_kline_bars(kline or [])
        if len(kline) < received:
            result["kline_degraded"] = True
            result["data_warnings"].append(f"已剔除 {received - len(kline)}/{received} 根无效K线，暂停综合评分")
        if kline:
            src = getattr(kline[-1], "source", "")
            reported_sources["kline"] = src
            result["data_sources"].append(f"K线[{src}]" if src else "K线")
            _attach_fallback_details(result, "kline", code=code)
    finance_meta = None
    try:
        # (2026-07-21): get_finance 返回 (records, FinanceMeta) tuple
        # P2（2026-11-27 审查 §4.9）：原实现解包后丢弃 meta，财务字段残缺
        # （is_degraded/degraded_fields）与财报过期信息在业务层蒸发，
        # 导致 stock.py 的 data_quality 信封恒 status=ok / conclusions_allowed=true，
        # 同一份财报在 screener 会降级、在 stock 不会。
        finance_result = f_finance.result(timeout=45) if f_finance else None
        if isinstance(finance_result, tuple) and len(finance_result) == 2:
            finance, finance_meta = finance_result
            requested = getattr(finance_meta, "requested_periods", 0) or 0
            # 缓存命中时接口只返回期数，未重新设置截断标志。
            if getattr(finance_meta, "is_periods_truncated", False) or len(finance or []) < requested:
                result["finance_degraded"] = True
                result["data_warnings"].append(f"财务数据期数不足（返回 {len(finance or [])} 期），暂停综合评分")
            if any(getattr(finance_meta, key, False) for key in ("is_degraded", "is_stale", "fallback_source")):
                result["finance_degraded"] = True
        else:
            finance = finance_result or []
    except Exception as e:
        logger.warning("获取财务数据失败 %s: %s", code, e)
        result["data_warnings"].append(f"⚠ 财务数据获取失败（{type(e).__name__}），基本面分析将跳过")
        result["data_failed"].append("财务")
        finance = None
        finance_meta = None
    else:
        if finance:
            # 透传财务数据源名
            src = getattr(finance[0], "source", "")
            reported_sources["finance"] = (
                src or getattr(finance_meta, "fallback_source", "") or getattr(finance_meta, "source", "")
            )
            result["data_sources"].append(f"财务[{src}]" if src else "财务")
            _attach_fallback_details(result, "finance", code=normalize_finance_code(code))
    # 大盘指数行情（不再用个股 quote 当指数 quote）
    index_quote = None
    try:
        index_quote = f_index.result(timeout=15)
    except Exception as e:
        logger.debug("获取大盘指数行情失败: %s", e)

    # 提取数据时间戳（优先用 quote.fetch_time，无则用 K线最后一根 day）
    if quote and getattr(quote, "fetch_time", ""):
        result["data_time"] = quote.fetch_time
    elif kline and len(kline) > 0:
        last_day = getattr(kline[-1], "day", "")
        if last_day:
            result["data_time"] = last_day

    # 2. 行情和画像
    if quote:
        quote_dict, invalid = dq.clean_quote(quote.to_dict())
        result["name"] = quote.name
        if quote_dict.get("is_minimal"):
            result["is_minimal"] = True
        if quote_dict.get("is_realtime") is False:
            result["is_realtime"] = False
        if result.get("is_minimal") or result.get("is_realtime") is False:
            result["data_warnings"].append("行情来自精简或非实时数据源，暂停综合评分")
        if invalid:
            result["quote_degraded"] = True
            result["data_warnings"].append("行情字段无效：" + "、".join(invalid))
        result["price"] = quote_dict["price"]
        result["change_pct"] = quote_dict.get("change_pct")
        result["profile"] = profile_stock(
            quote_dict,
            fetcher_industry=getattr(quote, "industry", "") or "",
        )

    # 3. K线分析
    kline = kline or []
    if len(kline) < MIN_TECHNICAL_BARS:
        logger.warning(f"K线数据不足: {code}")
        result["warning"] = "K线数据不足"
        result["data_warnings"].append(
            f"⚠ K线数据不足（有效{len(kline)}根，需≥{MIN_TECHNICAL_BARS}根），技术面分析将跳过"
        )
    else:
        result["kline_count"] = len(kline)

        if include_technical:
            # P1（2026-11-27 审查 §4.11）：把行情与代码一并传入，用于计算
            # 涨跌停/连板与本土战法（见 _analyze_technical）。
            result["technical"] = _analyze_technical(
                kline,
                quote_dict=quote_dict if quote else {},
                code=code,
            )
            if result["technical"].get("_technical_error"):
                result["data_warnings"].append("⚠ 技术面分析失败，暂停综合评分")

        if include_chan and len(kline) >= _MIN_KLINE_DAYS:
            result["chan"] = _analyze_chan([b.to_dict() for b in kline])

    # 4. 财务数据
    if finance:
        result["finance"] = _extract_finance_summary(finance[0].to_dict())
        # P2（2026-11-27 审查 §4.9）：透传 FinanceMeta + 财报时效判定，
        # 让"字段残缺/财报过期"在输出层可降级（stock.py 的 data_quality 信封消费）。
        result["finance_meta"] = _finance_meta_summary(finance_meta, result["finance"], code)
        fin_meta = result["finance_meta"]
        if fin_meta["is_stale"]:
            result["data_warnings"].append(f"⚠ {fin_meta['stale_reason']}，财务字段可能不是最新披露期，结论强度下调")
            result["data_degraded"].append("财务")
        elif fin_meta["is_degraded"]:
            detail = "、".join(fin_meta["degraded_fields"]) or fin_meta["fallback_source"] or "数据源降级"
            result["data_warnings"].append(f"⚠ 财务数据降级（{detail}），结论强度下调")
            result["data_degraded"].append("财务")
    elif include_finance:
        result["data_warnings"].append("⚠ 财务数据不可用，基本面分析将跳过")

    # 5. 先判质量，避免业务层直接调用者拿到降级数据算出的买卖信号。
    result = with_data_quality(result, code, reported_sources)
    if dq.conclusions_allowed(result["data_quality"]) and result.get("technical") and quote:
        result["score"] = _calculate_composite_score(result, quote_dict, index_quote=index_quote)

    return result


def _valid_kline_bars(kline: list) -> list:
    """与 technical.pipeline.compute_indicators 同口径过滤 K 线（M3，v1.31 补口）。

    五字段（close/open/high/low/volume）全 > 0 才保留，确保本函数内
    closes/highs/lows 数组与 compute_indicators 的 K 线条数一致——
    原实现只过滤 close/volume 两字段，存在 open/high/low 为零的 K 线时
    RSI/MACD/量能（pipeline 口径）与 MA/KDJ/BOLL/形态（本函数口径）
    错位一根。
    """

    def valid(bar) -> bool:
        for field in ("close", "open", "high", "low", "volume"):
            value = getattr(bar, field, None)
            if not isinstance(value, (int, float)) or not dq.usable_price(value):
                return False
        return True

    return [bar for bar in kline if valid(bar)]


def _analyze_technical(kline: list, quote_dict: dict | None = None, code: str = "") -> dict:
    """技术分析（接收 KlineBar 对象列表）。

    M6: 外层 try/except 兜底。当 K 线刚好 ≥10 根（line 186 阈值）但内部分析
    模块（ma_system / kdj / boll / bamboo / ma_stop_buy）在数据临界状态
    下可能抛异常（MA 序列长度不足、KDJ 索引错位等）。整体失败时返回带
    "_technical_error" 的最小 dict，让 SKILL 渲染层识别为"技术面数据不足"
    而非崩溃。

    P1（2026-11-27 审查 §4.11）：额外计算 limit_analysis（涨跌停/连板）与
    local_patterns（本土战法）。二者只依赖已取的 K 线，无额外网络请求；
    原先 /stock 路径不产出这两项，scoring 把它们归一成中性 50，与
    /stock-technical 完整路径评分相差 13.8 分且跨档。
    """
    from technical.pipeline import compute_indicators
    from technical import ma_system, kdj_full, bollinger, detect_candle_patterns
    from technical.astock import limit_analysis
    from technical.bamboo import bamboo_node
    from technical.ma_stop import ma_stop_buy

    result = {}
    try:
        indicators = compute_indicators(kline, code=code)
        # 与 compute_indicators 同口径过滤（见 _valid_kline_bars），
        # 确保 closes/highs/lows 数组对齐；形态识别也使用同一批 valid_kline
        valid_kline = _valid_kline_bars(kline)
        closes = [b.close for b in valid_kline]
        highs = [b.high for b in valid_kline]
        lows = [b.low for b in valid_kline]
        volumes = [b.volume for b in valid_kline]
        records = [b.to_dict() for b in valid_kline]

        ma = ma_system(closes)
        result["ma"] = ma.get("alignment", "数据不足")
        result["macd_signal"] = indicators.get("macd_signal", 0)
        # H3: 透传 bar_trend，供 _calculate_composite_score 的 _score_macd
        # 识别"金叉+红柱放大"（15 分），与 technical.py 完整路径口径一致
        result["macd_divergence"] = indicators.get("macd_divergence", "")
        result["macd_bar_trend"] = indicators.get("macd_bar_trend", "")

        kdj = kdj_full(closes, highs, lows) or {}
        result["kdj"] = kdj.get("signal", "")

        boll = bollinger(closes, highs=highs, lows=lows)
        result["boll_position"] = boll.get("position", 0.5)
        result["rsi"] = indicators.get("rsi", 50)
        result["rsi_data"] = indicators.get("rsi_data")
        result["volume_signal"] = indicators.get("vol_price_signal", 0)

        patterns = detect_candle_patterns(records)
        result["patterns"] = patterns[:5] if patterns else []

        # 竹节法卖点 + 均线止跌买点（与 technical.py 完整路径口径一致）
        result["bamboo"] = bamboo_node(highs, lows, closes) or {}
        result["ma_stop_buy"] = ma_stop_buy(closes, highs, lows, ma) or {}

        # 涨跌停/连板（与 technical.analyzer 同一实现；无 quote 时按无涨跌停价降级）
        try:
            from common import board_type

            result["limit_analysis"] = limit_analysis(records, board_type(code), quote_dict or {})
        except Exception as e:
            log_silent_fallback("stock_analysis._analyze_technical.limit", e)
            result["limit_analysis"] = None

        # 本土战法（与 technical.analyzer 同一实现）
        try:
            from strategies.patterns import PatternInput, detect_all_local_patterns
            from technical.moving_average import incremental_ma

            mas = {f"ma{p}": incremental_ma(closes, p) for p in (5, 10, 20, 60)}
            result["local_patterns"] = detect_all_local_patterns(
                PatternInput(
                    records=records,
                    closes=closes,
                    highs=highs,
                    lows=lows,
                    volumes=volumes,
                    mas=mas,
                    code=code,
                )
            )
        except Exception as e:
            log_silent_fallback("stock_analysis._analyze_technical.local_patterns", e)
            result["local_patterns"] = {"patterns": [], "summary": "本土战法计算失败", "count": 0}
    except Exception as e:
        # K 线临界状态（≥10 根但内部分析失败）兜底：返回最小 dict
        # 调用方可识别 _technical_error 字段并降级渲染
        return {"_technical_error": str(e), "ma": "数据不足", "patterns": []}
    return result


def _analyze_chan(kline: list) -> dict:
    """缠论分析。"""
    from chan import chan_full_analysis

    try:
        return chan_full_analysis(kline)
    except (ValueError, KeyError, RuntimeError, TypeError) as e:
        logger.warning(f"缠论分析失败: {e}")
        return {"error": str(e)}


# period_type -> 中文口径标签（2026-07-23 宝丰能源 PE 口径修正）
_PERIOD_LABEL_MAP = {
    "annual": "年报",
    "cumulative": "累计",
    "quarterly": "单季",
}


def _eps_caliber_label(period_type: str, report_date: str) -> str:
    """生成 EPS 口径标签，供渲染层直接显示。

    如 "单季 2026-03-31" / "年报 2025-12-31" / "未知"。
    渲染层看到 [单季] 即知不可直接做 price/eps 算 PE。
    """
    label = _PERIOD_LABEL_MAP.get(period_type, "未知")
    return f"{label} {report_date}".strip()


def _finance_meta_summary(meta, summary: dict, code: str) -> dict:
    """把 FinanceMeta + 财报时效判定收口成可序列化 dict（P2，2026-11-27 审查 §4.9）。

    meta 为 ``get_finance`` 返回的 FinanceMeta（不可用时为 None）。时效判定复用
    ``business.finance_freshness.check_finance_freshness``（与 screener 硬过滤同源），
    避免"同一份财报在 screener 降级、在 stock 不降级"的双口径。
    """
    info = {
        "source": str(getattr(meta, "source", "") or ""),
        "fallback_source": str(getattr(meta, "fallback_source", "") or ""),
        "requested_periods": getattr(meta, "requested_periods", 0) or 0,
        "actual_periods": getattr(meta, "actual_periods", 0) or 0,
        "is_periods_truncated": bool(getattr(meta, "is_periods_truncated", False)),
        "is_degraded": bool(getattr(meta, "is_degraded", False)),
        "degraded_fields": list(getattr(meta, "degraded_fields", []) or []),
        "cache_hit": bool(getattr(meta, "cache_hit", False)),
        # 财报时效：FinanceMeta.is_stale 是预留位（恒 False），实际由
        # finance_freshness 按板块披露 deadline 现算。
        "is_stale": False,
        "stale_reason": "",
    }
    try:
        from business.finance_freshness import check_finance_freshness

        is_stale, stale_msg = check_finance_freshness(summary, code=code)
        info["is_stale"] = bool(is_stale)
        info["stale_reason"] = stale_msg or ""
    except Exception as e:
        log_silent_fallback("stock_analysis._finance_meta_summary", e)
    return info


def _extract_finance_summary(fin: dict) -> dict:
    """提取财务摘要。

    缺数据字段保持 None（不再默认 0），让下游明确感知"未披露"。
    stock.py 等渲染层有 _f2 / _f_brief 守卫处理 None。

    2026-07-23: 透传 period_type / report_date 并附 eps_caliber 口径标签；
    单季 EPS 追加年化提示与警告，防下游 LLM 把单季 eps 当全年算 PE（宝丰能源 47 倍误算根因）。
    """
    period_type = fin.get("period_type", "")
    report_date = fin.get("report_date", "")
    summary = {
        **{key: fin.get(key) for key in _FINANCE_METRICS},
        # 口径标注（防线3）：下游算 PE 前必看
        "period_type": period_type,
        "report_date": report_date,
        "eps_caliber": _eps_caliber_label(period_type, report_date),
    }
    # 单季 EPS：追加年化提示与警告，阻止 LLM 直接 price/eps
    eps = dq.finite_number(fin.get("eps"))
    if period_type == "quarterly" and eps is not None and eps != 0:
        summary["eps_annualized_hint"] = dq.finite_number(round(eps * 4, 2))
        summary["warning"] = "⚠ 当前 EPS 为单季值，不可直接算 PE；建议配合 TTM 或年化×4"
    return summary


def _is_missing_quote_field(raw) -> bool:
    """行情字段是否为缺失值（None/空串/"-"）。"""
    if raw is None:
        return True
    if isinstance(raw, str):
        return raw.strip() in ("", "-")
    return False


def _quote_missing_valuation_fields(quote_dict: dict) -> list[str]:
    """估值/PEG 依赖字段的缺失列表（P2-1 残余，§15.5-1 第四轮）。

    数据来源是 ``Quote.to_dict()``：缺失字段已置 None 并带 ``missing_fields``
    列表；这里二者取并集（兼容手工传入的原始 dict），保证"0 占位/字段缺席"
    不会被当作有效 PE/PB/市值/换手率参与估值与 PEG 计算。
    """
    missing: set[str] = set()
    declared = quote_dict.get("missing_fields")
    if isinstance(declared, (list, tuple)):
        missing.update(str(name) for name in declared)
    for name in QUOTE_VALUATION_FIELDS:
        if _is_missing_quote_field(quote_dict.get(name)):
            missing.add(name)
    return [name for name in QUOTE_VALUATION_FIELDS if name in missing]


def _build_valuation_features(quote_dict: dict, fin: dict, industry: str) -> tuple[dict, list[str]]:
    """构造 features["valuation"]，并在估值字段缺失时降级为中性/None。

    修复前（P2-1 残余）：PE/PB/市值/换手率缺失时 Quote 内是 0.0，这里
    ``to_float`` 后继续算 ``peg = pe / growth`` 与 ``pe_percentile(0)``，
    输出看似精确的 ``pe=0/pb=0/peg=0``，把"未知"伪装成"极便宜"。
    现在：PE 缺失 → **省略** pe/pe_percentile/peg 键（不写 0/None），估值评分由
    ``valuation_score`` 按中性 50 处理（见 strategies/factors/valuation.py P1-5
    的 None 语义）；PB 缺失 → 省略 pb 键（PB 子项自然跳过、不误加分）。
    缺失字段列表放进 ``missing`` + ``degraded=True`` 供上层结构化输出。
    """
    from strategies.factors.score_utils import pe_percentile

    missing = _quote_missing_valuation_fields(quote_dict)
    pb_missing = "pb" in missing

    if "pe" in missing:
        # PE 缺失：**省略** pe/pe_percentile/peg 键（而不是写 0/None）。原因：
        # 既有消费方 technical/signals.py 用 ``valuation.get("pe", 0)`` + ``pe > 0``
        # 判估值信号，写 None 会 TypeError、写 0 又等于"把未知当极便宜"；
        # 省略键让 .get 的默认 0 走"无估值信号"分支，等价中性。
        # 结构化缺失由 missing/degraded 键承载（上游可序列化）。
        valuation: dict = {"missing": missing, "degraded": True}
        if not pb_missing:
            valuation["pb"] = to_float(quote_dict.get("pb"))
        return valuation, missing

    pe = to_float(quote_dict.get("pe"))
    # PEG：用净利同比增速（net_profit_yoy）。FinanceRecord 暂无 3 年 CAGR 字段，
    # 故用单期 yoy 近似；net_profit_yoy 可能为 None（缺数据）——to_float 安全返回 0.0。
    growth = to_float(fin.get("net_profit_yoy"))
    peg = (pe / growth) if (pe > 0 and growth is not None and growth > 0) else 0
    valuation = {
        "pe": pe,
        "pe_percentile": round(pe_percentile(pe, industry), 1),
        "peg": round(peg, 2),
    }
    if not pb_missing:
        valuation["pb"] = to_float(quote_dict.get("pb"))
    if missing:  # 仅记录部分缺失（如只有换手率/市值），正常路径不新增键
        valuation["missing"] = missing
    return valuation, missing


def _calculate_composite_score(result: dict, quote_dict: dict = None, index_quote=None) -> dict:
    """计算综合评分（注入市场环境状态）。"""
    from technical import composite_score
    from technical.scoring import detect_market_environment
    from common import to_float

    tech = result.get("technical", {})
    profile = result.get("profile", {})
    fin = result.get("finance", {})

    features = {
        "ma_system": {"alignment": tech.get("ma", "数据不足")},
        "macd": {
            "signal": tech.get("macd_signal", 0),
            # H3: 补齐 bar_trend，与 technical.py 完整路径一致
            # （金叉+红柱放大 15 分 vs 仅金叉 10 分）
            "bar_trend": tech.get("macd_bar_trend", ""),
            "divergence": tech.get("macd_divergence", ""),
        },
        "kdj": {"signal": tech.get("kdj", "")},
        "bollinger": {"position": tech.get("boll_position", 0.5)},
        "rsi": tech.get("rsi_data") or {"rsi": tech.get("rsi", 50)},
        "volume": {"volume_price_signal": tech.get("volume_signal", 0)},
        "patterns": tech.get("patterns", []),
        "bamboo": tech.get("bamboo") or {},
        "ma_stop_buy": tech.get("ma_stop_buy") or {},
        # P1（2026-11-27 审查 §4.11）：补齐可选子评分模块，否则 scoring.py 的
        # _NEUTRAL_KEYS=("chan","local","limit","chip") 会把"已算出的信号"归一成
        # 中性 50——同一股票 /stock 与 /stock-technical 评分相差 13.8 分且跨档。
        # 结构严格对齐 scoring 的消费口径：
        #   chan_theory ← result["chan"]（chan_full_analysis 原始输出，含
        #                 valid/maidian.buy_points/beichi）；
        #   limit_analysis ← astock.limit_analysis 输出（streak_type/board_status/
        #                 streak_volume）；
        #   local_patterns ← detect_all_local_patterns 输出（patterns[].name/confidence）。
        # chip 需融资融券/股东户数等额外网络数据，/stock 不取 → 显式省略；
        # _score_chip({}) 返回 0 后归一化中性 50，与 /stock-technical 无 chip 数据时一致。
        "chan_theory": result.get("chan"),
        "limit_analysis": tech.get("limit_analysis"),
        "local_patterns": tech.get("local_patterns"),
    }

    # 估值数据注入（反追涨杀跌）
    if quote_dict:
        from strategies.factors.valuation import valuation_score

        industry = profile.get("industry", "默认")
        # P2-1 残余（§15.5-1 第四轮）：缺失的 PE/PB/市值/换手率不得按 0 参与
        # 估值/PEG 计算（0 会被读成"极度便宜"）；缺失时走中性/None 并显式标记。
        valuation_features, valuation_missing = _build_valuation_features(quote_dict, fin, industry)
        features["valuation"] = valuation_features
        # 估值因子评分纳入综合评分（v2.3.0 修正：估值不再与技术面脱节）。
        # valuation_score 对 pe=None/<=0 已返回中性 50（P1-5），此处直接复用。
        features["valuation_score"] = valuation_score(quote_dict, fin, industry)
        if "pe" in valuation_missing:
            labels = "、".join(valuation_missing)
            result.setdefault("data_warnings", []).append(
                f"⚠ 行情估值字段缺失（{labels}，常见于最小数据源/降级源），估值与 PEG 按中性处理"
            )
            # 最小数据源（新浪/THS 等）取不到估值 → 行情域判降级（与
            # data_quality.neutralize_minimal_quotes 的第三轮口径一致）；
            # 非最小源仅告警，不把整域判 degraded（有实时价仍可用）。
            if quote_dict.get("is_minimal"):
                degraded = result.setdefault("data_degraded", [])
                if "行情" not in degraded:
                    degraded.append("行情")

    # 检测市场环境：复用已获取的大盘行情，避免重复请求
    market_state = "震荡"
    # P0-1（docs/code-review-2026-11-30.md §5）：市场环境层降级必须可见。
    # 旧实现只用 log_silent_fallback 吞掉异常，最终输出 data_quality=ok、
    # 评分按默认"震荡"偏移，用户与 LLM 都无法察觉。
    market_env_degraded: list[str] = []
    try:
        if index_quote is None:
            index_quote = get_quote("sh000001")
        if index_quote:
            env = detect_market_environment(index_quote.to_dict())
            market_state = env.get("state", "震荡")
            market_env_degraded = list(env.get("degraded") or [])
            if market_env_degraded:
                warning = (
                    "⚠ 市场环境判定降级（experts 不可用），评分按默认震荡环境计算，档位/权重可能偏移，结论强度已下调"
                )
                result.setdefault("data_warnings", []).append(warning)
                logger.warning("市场环境判定降级: %s", market_env_degraded)
            logger.debug("市场环境: %s (置信度: %s)", market_state, env.get("confidence"))
    except Exception as e:
        log_silent_fallback("stock_analysis._calculate_composite_score", e)
        market_env_degraded = ["market_state_unavailable"]
        warning = "⚠ 市场环境判定失败（大盘行情/判定不可用），评分按默认震荡环境计算，档位/权重可能偏移，结论强度已下调"
        result.setdefault("data_warnings", []).append(warning)
        logger.debug("获取大盘行情失败，使用默认市场环境: %s", e)

    stock_type = profile.get("type", "普通股")
    score_result = composite_score(features, stock_type=stock_type, market_state=market_state)

    if market_env_degraded:
        # 显式标记：正常路径不新增任何键（输出契约不变），降级路径在
        # score_result 内留下可机读标记（data_quality 之外的第二处证据）。
        score_result["market_state"] = market_state
        score_result["degraded"] = market_env_degraded
        score_result["degradation_scope"] = "market_environment"

    return score_result


# 模块级快捷入口，无需实例化 StockAnalysisService
def analyze(
    code: str,
    include_technical: bool = True,
    include_finance: bool = True,
    include_chan: bool = True,
    finance_periods: int = 4,
) -> Dict[str, Any]:
    """完整分析一只股票（模块级快捷入口，等价于 StockAnalysisService().analyze()）。

    Args:
        finance_periods: 财务数据期数（默认 4；full/debate 模式传 8）
    """
    return _analyze(
        code,
        include_technical=include_technical,
        include_finance=include_finance,
        include_chan=include_chan,
        finance_periods=finance_periods,
    )


__all__ = ["StockAnalysisService", "analyze"]
