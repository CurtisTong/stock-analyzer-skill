#!/usr/bin/env python3
"""
A 股个股类型分类器。
根据财务数据、行情数据和 K 线走势特征，自动判定 7 种类型。
可被 technical.py 或其他模块 import 使用。
"""

from common import to_float, board_type
from common.exceptions.silent_fallback import log_silent_fallback
from common.industry_taxonomy import (
    KNOWN_BROKER_NAMES,
    SHENWAN_LEVEL1,
    canonical_industry,  # noqa: F401 - re-export
)

# ── 类型 → 推荐指标映射 ──

TYPE_INDICATOR_MAP = {
    "题材股": {
        "priority": ["K线形态", "涨停分析", "量比", "RSI"],
        "deprioritized": ["MACD", "KDJ"],
    },
    "蓝筹股": {
        "priority": ["均线系统", "BOLL", "MACD背离", "箱体"],
        "deprioritized": ["KDJ"],
    },
    "强成长股": {
        "priority": ["MACD趋势", "BOLL上轨", "量比", "RSI"],
        "deprioritized": ["KDJ"],
    },
    "周期股": {
        "priority": ["MACD背离", "KDJ钝化", "缠论背驰", "BOLL"],
        "deprioritized": ["简单均线"],
    },
    "稳成长股": {
        "priority": ["均线排列", "MACD", "BOLL", "RSI", "老鸭头"],
        "deprioritized": ["KDJ"],
    },
    "防御股": {
        "priority": ["BOLL", "RSI", "均线粘合", "箱体"],
        "deprioritized": ["KDJ"],
    },
    "普通股": {
        "priority": ["均线", "MACD", "KDJ", "BOLL", "RSI", "量价"],
        "deprioritized": [],
    },
}


def classify_stock(fin_record=None, quote_record=None, kline_records=None):
    """
    判定 A 股个股类型。

    Args:
        fin_record: 单期财务数据 dict（finance.py 返回的 records[0]）
                   字段: roe, net_profit_yoy, gross_margin, debt_ratio 等
                   [review P1-18] 旧 schema 名 ROEJQ/PARENTNETPROFITTZ/XSMLL/ZCFZL
                   仅作向后兼容 fallback；缺失字段按 None 处理，不参与分类判断。
        quote_record: 实时行情 dict（quote.py 返回）
                     字段: circulating_cap, total_cap, turnover, pe 等
        kline_records: K 线数据 list

    Returns:
        {
            "type": "强成长股"|...|"普通股",
            "confidence": "高"|"中"|"低",
            "reasons": [...],
            "priority_indicators": [...],
            "deprioritized": [...],
        }
    """
    reasons = []
    # confidence 在规则分类前统一初始化为"低"（见下方 ── 规则分类 ──）

    # 提取行情特征
    circulating_cap = to_float(quote_record.get("circulating_cap")) if quote_record else 0
    turnover = to_float(quote_record.get("turnover")) if quote_record else 0

    # 提取财务特征 [review P1-18]
    # 调用方（classifier.py CLI 与 technical/analyzer.py）传入的是
    # FinanceRecord.to_dict()，标准字段为 roe/net_profit_yoy/gross_margin/debt_ratio。
    # None-aware：未披露（None/""/"-"）返回 None，不参与分类比较，
    # 避免把"未知"当 0 误判为防御股/周期股等。
    has_finance = bool(fin_record) and isinstance(fin_record, dict)

    def _fin_float(standard_key: str, legacy_key: str):
        if not has_finance:
            return None
        # 标准字段优先；旧 schema 名仅作向后兼容 fallback
        for key in (standard_key, legacy_key):
            value = fin_record.get(key)
            parsed = to_float(value, default=None)
            if parsed is not None:
                return parsed
        return None

    roe = _fin_float("roe", "ROEJQ")
    profit_growth = _fin_float("net_profit_yoy", "PARENTNETPROFITTZ")
    gross_margin = _fin_float("gross_margin", "XSMLL")
    debt = _fin_float("debt_ratio", "ZCFZL")

    # 连板检测
    has_limit_streak = False
    if kline_records and len(kline_records) >= 10:
        code = quote_record.get("code", "") if quote_record else ""
        bd = board_type(code)
        limit_ratio = {"主板": 9.5, "创业板": 19.5, "科创板": 19.5, "北交所": 29.5}.get(bd, 9.5)
        for i in range(len(kline_records) - 1, max(len(kline_records) - 5, 0), -1):
            r = kline_records[i]
            prev = kline_records[i - 1] if i > 0 else r
            chg = (
                (to_float(r.get("close")) - to_float(prev.get("close"))) / max(to_float(prev.get("close")), 0.01) * 100
            )
            if chg >= limit_ratio * 0.95:
                has_limit_streak = True
                break

    # ── 规则分类（优先级从高到低） ──
    stock_type = "普通股"
    confidence = "低"

    # 1. 题材股
    if circulating_cap > 0 and circulating_cap < 100 and (has_limit_streak or turnover > 10):
        stock_type = "题材股"
        reasons.append(f"流通市值{circulating_cap:.0f}亿(小盘)")
        if has_limit_streak:
            reasons.append("近期有连板记录")
        if turnover > 10:
            reasons.append(f"换手率{turnover:.1f}%(高活跃度)")
        confidence = "高" if has_limit_streak else "中"

    # 2. 蓝筹股 [review P1-18] ROE 未披露(None)时退化为纯市值判断，等同无财务数据
    elif circulating_cap > 1000 and (roe is None or roe > 10):
        stock_type = "蓝筹股"
        reasons.append(f"流通市值{circulating_cap:.0f}亿(大盘)")
        if roe is not None and roe > 10:
            reasons.append(f"ROE {roe:.1f}%")
            confidence = "高"
        else:
            confidence = "中"

    # 有财务数据时的精确分类（[review P1-18] 每个规则先确认所需字段已披露）
    elif has_finance:
        # 3. 强成长股
        if roe is not None and profit_growth is not None and profit_growth > 30 and roe > 15 and circulating_cap < 500:
            stock_type = "强成长股"
            reasons.append(f"净利增速{profit_growth:.0f}%")
            reasons.append(f"ROE {roe:.1f}%")
            reasons.append(f"流通市值{circulating_cap:.0f}亿")
            confidence = "高"

        # 4. 周期股（增速波动大+毛利偏低）
        elif (
            profit_growth is not None and gross_margin is not None and abs(profit_growth) > 50 and 0 < gross_margin < 25
        ):
            stock_type = "周期股"
            reasons.append(f"净利增速波动大({profit_growth:.0f}%)")
            reasons.append(f"毛利率{gross_margin:.1f}%(偏低)")
            confidence = "中"

        # 5. 稳成长股
        elif roe is not None and profit_growth is not None and 15 <= profit_growth <= 30 and roe > 12:
            stock_type = "稳成长股"
            reasons.append(f"净利增速{profit_growth:.0f}%")
            reasons.append(f"ROE {roe:.1f}%")
            confidence = "高"

        # 6. 防御股
        elif profit_growth is not None and debt is not None and abs(profit_growth) < 20 and 0 < debt < 50:
            stock_type = "防御股"
            reasons.append(f"增速稳定({profit_growth:.0f}%)")
            reasons.append(f"负债率{debt:.1f}%(低)")
            confidence = "中"

        else:
            stock_type = "普通股"
            reasons.append("不满足以上特定类型条件")
            confidence = "低"
    else:
        # 无财务数据，退化为市值分类
        if circulating_cap > 500:
            stock_type = "蓝筹股"
            reasons.append(f"流通市值{circulating_cap:.0f}亿(推测大盘)")
            confidence = "低"
        elif circulating_cap < 100 and turnover > 5:
            stock_type = "题材股"
            reasons.append(f"流通市值{circulating_cap:.0f}亿(小盘)+高换手")
            confidence = "低"
        else:
            stock_type = "普通股"
            reasons.append("无财务数据，无法精确分类")
            confidence = "低"

    # ── 返回指标建议 ──
    indicator_map = TYPE_INDICATOR_MAP.get(stock_type, TYPE_INDICATOR_MAP["普通股"])

    result = {
        "type": stock_type,
        "confidence": confidence,
        "reasons": reasons,
        "priority_indicators": indicator_map["priority"],
        "deprioritized": indicator_map["deprioritized"],
    }

    # ── 附加交易特征标签（不参与分类链，独立特征识别）──
    # 容量票 + 庄股识别（基于行情+K线，不影响主分类）
    _code = quote_record.get("code", "") if quote_record else ""
    _attach_feature_tags(result, quote_record, kline_records, _code)

    return result


def _attach_feature_tags(result, quote_record, kline_records, code):
    """附加容量票/庄股特征标签（容错，失败不影响主分类）。"""
    if not quote_record or not kline_records:
        result["capacity"] = None
        result["dealer"] = None
        return

    # 从 kline_records 提取价格序列（兼容 KlineBar 对象和 dict）
    closes, highs, lows, records = [], [], [], []
    for b in kline_records:
        if hasattr(b, "close"):
            # KlineBar 对象
            c = b.close
            o = b.open
            h = b.high
            low = b.low
            v = b.volume
            day = getattr(b, "day", "")
        else:
            # dict
            c = to_float(b.get("close"))
            o = to_float(b.get("open"))
            h = to_float(b.get("high"))
            low = to_float(b.get("low"))
            v = to_float(b.get("volume"))
            day = b.get("day", "")
        if c > 0 and v > 0:
            closes.append(c)
            highs.append(h)
            lows.append(low)
            records.append({"day": day, "open": o, "high": h, "low": low, "close": c, "volume": v})

    # 容量票识别
    try:
        from strategies.factors.capacity import detect_capacity_stock

        result["capacity"] = detect_capacity_stock(quote_record, closes, highs, lows)
    except Exception as exc:
        log_silent_fallback("classifier._attach_feature_tags", exc)
        result["capacity"] = None

    # 庄股识别（需要网络请求 compute_beta，容错处理）
    try:
        from strategies.factors.dealer import detect_dealer_stock

        result["dealer"] = detect_dealer_stock(code, quote_record, records, closes, highs, lows)
    except Exception as exc:
        log_silent_fallback("classifier._attach_feature_tags", exc)
        result["dealer"] = None


# ── 行业推断 ──


def infer_industry(name: str, code: str = "", fetcher_industry: str = "") -> str:
    """根据股票名称和代码推断行业分类（关键词匹配 + 代码段推断）。

    review#13 修复：优先使用 fetcher 返回的行业字段（东方财富 API 提供），
    避免名称推断失败时（如"中国平安"不含"保险"二字）落入"默认"。

    优先级：
      1. fetcher_industry（非空时直接返回）
      2. 名称关键词匹配
      3. 代码段推断（688→科技）
      4. "默认"
    """
    if fetcher_industry and fetcher_industry.strip():
        return fetcher_industry.strip()
    name = name.upper()
    # 券商概念常见简称（不含"证券/券商"字样的上市主体/控股平台）；
    # 精确名单避免把普通公司误判为券商（不影响"中国平安→默认"等既有行为）
    if name.strip() in KNOWN_BROKER_NAMES:
        return "券商"
    # 科创板（688开头）默认归类为科技
    if code.startswith("688") or code.startswith("sh688"):
        return "科技"
    # 金融子类：银行、券商
    if any(kw in name for kw in ["银行"]):
        return "银行"
    if any(kw in name for kw in ["证券", "券商"]):
        return "券商"
    # 金融（保险、信托等）
    if any(kw in name for kw in ["保险", "信托", "金融", "资管", "期货"]):
        return "金融"
    # 地产
    if any(
        kw in name
        for kw in [
            "地产",
            "置业",
            "置地",
            "房产",
            "万科",
            "保利",
            "碧桂园",
            "融创",
            "恒大",
            "绿地",
            "华润置地",
        ]
    ):
        return "地产"
    # 医药
    if any(
        kw in name
        for kw in [
            "医药",
            "药业",
            "制药",
            "生物",
            "疫苗",
            "医疗",
            "器械",
            "基因",
            "诊断",
            "CRO",
            "创新药",
        ]
    ):
        return "医药"
    # 科技子类：半导体、软件
    if any(kw in name for kw in ["半导体", "芯片", "晶圆", "封测", "存储", "EDA"]):
        return "半导体"
    if any(
        kw in name
        for kw in [
            "软件",
            "信息",
            "数据",
            "云计算",
            "人工智能",
            "物联网",
            "网络",
            "SaaS",
            "数字",
        ]
    ):
        return "软件"
    # 科技（其他）
    if any(
        kw in name
        for kw in [
            "科技",
            "智能",
            "电子",
            "通信",
            "计算",
            "技术",
            "威视",
            "光电",
            "机器人",
            "安防",
            "集成",
            "激光",
            "光学",
            "显示",
            "面板",
        ]
    ):
        return "科技"
    # 消费
    if any(
        kw in name
        for kw in [
            "白酒",
            "食品",
            "饮料",
            "乳业",
            "调味",
            "啤酒",
            "茅台",
            "五粮液",
            "海天",
            "伊利",
            "牧原",
            "家电",
            "美的",
            "格力",
            "海尔",
        ]
    ):
        return "消费"
    # 能源
    if any(
        kw in name
        for kw in [
            "石油",
            "煤炭",
            "天然气",
            "能源",
            "石化",
            "燃气",
            "中石油",
            "中石化",
            "中海油",
        ]
    ):
        return "能源"
    # 周期
    if any(
        kw in name
        for kw in [
            "钢铁",
            "有色",
            "铜",
            "铝",
            "锌",
            "黄金",
            "矿业",
            "化工",
            "化纤",
            "水泥",
            "稀土",
            "锂",
            "宝钢",
            "鞍钢",
            "首钢",
            "马钢",
            "化学",
            "聚氨酯",
            "钛白",
        ]
    ):
        # 周期细分子类：先按主营金属/品种细分，无法细分则回退粗类"周期"。
        # 原先一律返回"周期"，导致 _INDUSTRY_RAW_MATERIAL 仅命中"周期"->rebar，
        # 铝企（云铝股份）误用螺纹钢价做成本代理。细分后铝/铜/钢/化工可各自映射原料。
        if any(kw in name for kw in ["铝"]):
            return "铝"
        if any(kw in name for kw in ["铜"]):
            return "铜"
        if any(kw in name for kw in ["钢铁", "钢", "宝钢", "鞍钢", "首钢", "马钢"]):
            return "钢铁"
        if any(kw in name for kw in ["化工", "化学", "化纤", "聚氨酯", "钛白"]):
            return "基础化工"
        return "周期"
    # 制造
    if any(
        kw in name
        for kw in [
            "汽车",
            "机械",
            "制造",
            "装备",
            "新能源",
            "电池",
            "光伏",
            "风电",
            "宁德",
            "比亚迪",
        ]
    ):
        return "制造"
    # 军工（"航空"移至交运，军工航空用"航天"/"航发"/"中航"等区分）
    if any(kw in name for kw in ["军工", "航天", "航发", "中航", "兵器", "船舶", "电科"]):
        return "军工"
    # 交运
    if any(kw in name for kw in ["航空", "国航", "航运", "港口", "铁路", "高速", "物流"]):
        return "交运"
    return "默认"


# ── 统一画像入口 ──


def profile_stock(
    quote: dict,
    fin: dict = None,
    kline_records: list = None,
    fetcher_industry: str = "",
) -> dict:
    """统一个股画像：行业 + 类型 + 指标建议。

    Args:
        quote: 行情 dict（含 code, name 等）
        fin: 财务数据 dict（可选）
        kline_records: K 线数据列表（可选）
        fetcher_industry: 数据源返回的行业（如东财 industry 字段），优先级高于 keyword

    Returns:
        {
            "industry": "金融"|...|"默认",
            "type": "蓝筹股"|...|"普通股",
            "confidence": "高"|"中"|"低",
            "reasons": [...],
            "priority_indicators": [...],
            "deprioritized": [...],
        }
    """
    name = quote.get("name", "")
    code = quote.get("code", "")

    # 优先用 fetcher_industry（数据源直接给出），keyword 仅作 fallback
    industry = infer_industry(name, code, fetcher_industry=fetcher_industry)
    classification = classify_stock(fin, quote, kline_records)

    return {
        "industry": industry,
        **classification,
    }


# ── 命令行快速测试 ──
if __name__ == "__main__":
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    import sys
    import json

    if len(sys.argv) < 2:
        print("用法: python3 classifier.py <code>")
        sys.exit(1)

    from common import normalize_quote_code, normalize_finance_code
    from common.cli_base import attach_disclaimer, emit_error
    from quote import fetch_batch
    from kline import fetch as fetch_kline

    code = normalize_quote_code(sys.argv[1])
    try:
        quotes = fetch_batch([code])
        records = fetch_kline(code, 240, 100)
    except Exception as e:
        # §13.5 第 2 条：取数异常必须给合法 JSON + exit 1（本脚本只有 JSON 模式）。
        emit_error(f"分类取数失败 ({code}): {e}", True, code="compute_failed")
    quote = quotes[0] if quotes else {}

    # §13.5 第 2 条：行情/K 线不可用时，classify_stock 会落默认「普通股/低置信」——
    # 这是编造出来的分类结论，不是"分析成功"。改为 JSON error + exit 1。
    # 财务仍为可选增强（缺失只影响理由充分度），不触发失败。
    if not quote or not records:
        missing = []
        if not quote:
            missing.append("行情")
        if not records:
            missing.append("K线")
        emit_error(
            f"分类失败：{code} 的{'/'.join(missing)}数据不可用，无法可靠判定个股类型",
            True,
            code="no_data",
        )

    # 尝试拉取财务数据
    fin_record = None
    try:
        from finance import fetch as fetch_finance

        fn_code = normalize_finance_code(code)
        fin_data = fetch_finance(fn_code)
        fin_record = fin_data[0] if fin_data else None
    except Exception as e:
        log_silent_fallback("classifier.profile_stock", e)
        import logging

        logging.getLogger(__name__).debug("获取财务数据失败 %s: %s", code, e)

    result = classify_stock(fin_record, quote, records)
    # §13.5 第 4 条：JSON 顶层统一带免责声明。
    print(json.dumps(attach_disclaimer(result), ensure_ascii=False, indent=2))
