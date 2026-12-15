"""
个股分析业务流程 (Business 层)。

聚合技术分析、财务分析、缠论分析等模块，提供统一的分析入口。

StockAnalysisService 基本无状态（仅 min_kline_days 常量），
现提供模块级 analyze() 快捷入口，无需实例化即可调用。
StockAnalysisService 类保留向后兼容，内部委托给模块函数。
"""

import logging
from typing import Dict, Any

from common import data_quality as dq, get_shared_executor, normalize_finance_code, normalize_quote_code
from common.exceptions import ValidationError
from common.validators import normalize_code, validate_code
from data import get_quote, get_kline, get_finance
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
    degraded = []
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
            result["technical"] = _analyze_technical(kline)
            if result["technical"].get("_technical_error"):
                result["data_warnings"].append("⚠ 技术面分析失败，暂停综合评分")

        if include_chan and len(kline) >= _MIN_KLINE_DAYS:
            result["chan"] = _analyze_chan([b.to_dict() for b in kline])

    # 4. 财务数据
    if finance:
        result["finance"] = _extract_finance_summary(finance[0].to_dict())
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


def _analyze_technical(kline: list) -> dict:
    """技术分析（接收 KlineBar 对象列表）。

    M6: 外层 try/except 兜底。当 K 线刚好 ≥10 根（line 186 阈值）但内部分析
    模块（ma_system / kdj / boll / bamboo / ma_stop_buy）在数据临界状态
    下可能抛异常（MA 序列长度不足、KDJ 索引错位等）。整体失败时返回带
    "_technical_error" 的最小 dict，让 SKILL 渲染层识别为"技术面数据不足"
    而非崩溃。
    """
    from technical.pipeline import compute_indicators
    from technical import ma_system, kdj_full, bollinger, detect_candle_patterns
    from technical.bamboo import bamboo_node
    from technical.ma_stop import ma_stop_buy

    result = {}
    try:
        indicators = compute_indicators(kline)
        # 与 compute_indicators 同口径过滤（见 _valid_kline_bars），
        # 确保 closes/highs/lows 数组对齐；形态识别也使用同一批 valid_kline
        valid_kline = _valid_kline_bars(kline)
        closes = [b.close for b in valid_kline]
        highs = [b.high for b in valid_kline]
        lows = [b.low for b in valid_kline]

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
        result["volume_signal"] = indicators.get("vol_price_signal", 0)

        patterns = detect_candle_patterns([b.to_dict() for b in valid_kline])
        result["patterns"] = patterns[:5] if patterns else []

        # 竹节法卖点 + 均线止跌买点（与 technical.py 完整路径口径一致）
        result["bamboo"] = bamboo_node(highs, lows, closes) or {}
        result["ma_stop_buy"] = ma_stop_buy(closes, highs, lows, ma) or {}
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
        "rsi": {"rsi": tech.get("rsi", 50)},
        "volume": {"volume_price_signal": tech.get("volume_signal", 0)},
        "patterns": tech.get("patterns", []),
        "bamboo": tech.get("bamboo") or {},
        "ma_stop_buy": tech.get("ma_stop_buy") or {},
    }

    # 估值数据注入（反追涨杀跌）
    if quote_dict:
        from strategies.factors.score_utils import pe_percentile
        from strategies.factors.valuation import valuation_score

        pe = to_float(quote_dict.get("pe"))
        pb = to_float(quote_dict.get("pb"))
        industry = profile.get("industry", "默认")
        pe_pct = pe_percentile(pe, industry)
        # PEG：用净利同比增速（net_profit_yoy）。
        # 注：FinanceRecord 暂无 3 年 CAGR 字段（多期绝对值未采集），
        # 故用单期 yoy 近似；未来补全多期数据后再升级为 3 年 CAGR。
        # net_profit_yoy 可能为 None（缺数据）—— to_float 会安全返回 0.0
        growth = to_float(fin.get("net_profit_yoy"))
        peg = (pe / growth) if (pe > 0 and growth is not None and growth > 0) else 0
        features["valuation"] = {
            "pe": pe,
            "pb": pb,
            "pe_percentile": round(pe_pct, 1),
            "peg": round(peg, 2),
        }
        # 估值因子评分纳入综合评分（v2.3.0 修正：估值不再与技术面脱节）
        features["valuation_score"] = valuation_score(quote_dict, fin, industry)

    # 检测市场环境：复用已获取的大盘行情，避免重复请求
    market_state = "震荡"
    try:
        if index_quote is None:
            index_quote = get_quote("sh000001")
        if index_quote:
            env = detect_market_environment(index_quote.to_dict())
            market_state = env.get("state", "震荡")
            logger.debug("市场环境: %s (置信度: %s)", market_state, env.get("confidence"))
    except Exception as e:
        log_silent_fallback("stock_analysis._calculate_composite_score", e)
        logger.debug("获取大盘行情失败，使用默认市场环境: %s", e)

    stock_type = profile.get("type", "普通股")
    score_result = composite_score(features, stock_type=stock_type, market_state=market_state)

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
