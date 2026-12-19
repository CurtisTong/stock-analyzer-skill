"""
红利因子评分：股息率、分红连续性、分红率稳定性。
2026年 A 股市场红利因子有效性显著提升（保险/养老金增量资金偏好）。
支持行业差异化阈值。
"""

from common import to_float, clamp


def dividend_score(quote: dict, fin: dict = None, industry: str = "默认") -> float | None:
    """红利因子评分（0-100；缺少真实分红数据时返回 None，不再用 PE 代理）。

    三个维度：
    - 股息率（60分）：优先使用真实股息率字段（%），缺失时用 DPS/价格计算
    - 分红连续性（24分）：连续分红年限；缺失按中性 8 分
    - 分红率稳定性（16分）：分红率在合理区间且稳定；缺失按中性 8 分

    真实数据缺失（无 dividend_yield 且无有效 dps）时返回 ``None``，由上层按
    因子缺失处理（中性 50 参与加权/归一化），禁止用 ``1/PE × 行业默认分红率``
    估算股息率冒充红利因子。
    """
    price = to_float(quote.get("price", 0))
    if not fin:
        return None

    # ---- 1. 股息率评分（60分）----
    raw_yield = fin.get("dividend_yield")
    dividend_yield = to_float(raw_yield) if raw_yield is not None else None
    if dividend_yield is None or dividend_yield <= 0:
        raw_dps = fin.get("dps")
        if raw_dps is None:
            raw_dps = fin.get("MGJXFH")
        dps = to_float(raw_dps) if raw_dps is not None else None
        if dps is not None and dps > 0 and price > 0:
            dividend_yield = dps / price * 100.0
        elif dividend_yield is None:
            # 既无股息率也无 DPS：真实分红数据缺失，因子不可得
            return None
    yield_score = _score_dividend_yield(max(0.0, dividend_yield), industry)

    # ---- 2. 分红连续性评分（24分）----
    dividend_years = _count_dividend_years(fin)
    if dividend_years is None:
        continuity_score = 8.0  # 缺失 → 中性，约 1/3 满分
    else:
        continuity_score = _score_continuity(dividend_years)

    # ---- 3. 分红率稳定性评分（16分）----
    payout_ratio = _calc_payout_ratio(fin)
    years_for_stability = dividend_years if dividend_years is not None else None
    stability_score = _score_stability(payout_ratio, years_for_stability)

    total = yield_score + continuity_score + stability_score
    return clamp(total)

# 行业默认分红率（无 DPS 数据时用于估算股息率）
# 银行/公用事业高分红，科技/成长股低分红
_INDUSTRY_PAYOUT_RATIOS = {
    "银行": 0.30,
    "金融": 0.30,
    "保险": 0.30,
    "证券": 0.25,
    "公用事业": 0.35,
    "电力": 0.35,
    "交通运输": 0.30,
    "消费": 0.40,
    "食品饮料": 0.40,
    "医药": 0.20,
    "科技": 0.15,
    "电子": 0.15,
    "计算机": 0.15,
    "通信": 0.20,
    "周期": 0.25,
    "钢铁": 0.25,
    "煤炭": 0.30,
    "有色金属": 0.20,
    "地产": 0.20,
    "建筑": 0.20,
    "军工": 0.10,
    "新能源": 0.10,
    "汽车": 0.15,
}


def _get_industry_payout_ratio(industry: str) -> float:
    """获取行业默认分红率。模糊匹配，未匹配返回 0.25（保守中值）。"""
    if not industry:
        return 0.25
    industry_lower = industry.lower()
    for key, ratio in _INDUSTRY_PAYOUT_RATIOS.items():
        if key.lower() in industry_lower or industry_lower in key.lower():
            return ratio
    return 0.25  # 未匹配行业用保守中值


def _score_dividend_yield(yield_pct: float, industry: str) -> float:
    """股息率评分（60分满分）。"""
    from strategies.thresholds import get_industry_threshold

    excellent = get_industry_threshold(industry, "dividend_yield_excellent", 3)
    good = get_industry_threshold(industry, "dividend_yield_good", 1.5)
    fair = get_industry_threshold(industry, "dividend_yield_fair", 0.8)

    if yield_pct >= excellent:
        return 60.0
    elif yield_pct >= good:
        ratio = (yield_pct - good) / (excellent - good) if excellent > good else 0
        return 30.0 + ratio * 30.0
    elif yield_pct >= fair:
        ratio = (yield_pct - fair) / (good - fair) if good > fair else 0
        return 10.0 + ratio * 20.0
    elif yield_pct > 0:
        ratio = yield_pct / fair if fair > 0 else 0
        return ratio * 10.0
    else:
        return 0.0


def _count_dividend_years(fin: dict | None):
    """估算连续分红年数。返回 0-10 或 None（数据缺失）。

    None 表示"数据未采集/未披露"（调用方中性处理），0 表示"确认连续 0 年"。
    """
    if not fin:
        return None
    if "consecutive_dividend_years" not in fin:
        return None
    raw = fin.get("consecutive_dividend_years")
    if raw is None:
        return None
    try:
        consecutive_years = max(0, int(raw))
    except (TypeError, ValueError):
        return None
    return min(consecutive_years, 10)


def _score_continuity(years: int) -> float:
    """分红连续性评分（24分满分）。"""
    if years >= 10:
        return 24.0
    elif years >= 5:
        return 18.0 + (years - 5) * 1.2  # 18-24
    elif years >= 3:
        return 10.0 + (years - 3) * 4.0  # 10-18
    elif years >= 1:
        return 5.0 + years * 5.0  # 5-10
    else:
        return -12.0  # 连续不分红扣分


def _calc_payout_ratio(fin: dict | None) -> float | None:
    """计算分红率 = 每股分红 / EPS (0-1)；缺数据返回 None。"""
    if not fin:
        return None
    raw_eps = fin.get("eps")
    if raw_eps is None:
        raw_eps = fin.get("EPSJB")
    raw_dps = fin.get("dps")
    if raw_dps is None:
        raw_dps = fin.get("MGJXFH")
    if raw_eps is None or raw_dps is None:
        return None
    eps = to_float(raw_eps)
    dps = to_float(raw_dps)
    if eps > 0 and dps >= 0:
        return min(dps / eps, 1.0)
    return None


def _score_stability(payout_ratio: float | None, years: int | None) -> float:
    """分红率稳定性评分（16分满分）。缺失分红率或连续年数时按中性 8 分。"""
    if payout_ratio is None or years is None:
        return 8.0
    if years < 1:
        return 0.0
    if payout_ratio <= 0:
        return 0.0

    if 0.3 <= payout_ratio <= 0.6:
        return 16.0  # 最优区间
    elif 0.2 <= payout_ratio < 0.3:
        return 12.0
    elif 0.6 < payout_ratio <= 0.8:
        return 10.0
    elif 0.1 <= payout_ratio < 0.2:
        return 6.0
    elif payout_ratio > 0.8:
        return 4.0  # 过高不可持续
    else:
        return 2.0
