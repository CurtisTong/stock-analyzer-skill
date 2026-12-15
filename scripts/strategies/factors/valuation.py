"""
估值因子评分：PE、PB、PEG、PS（市销率）。
PS 对亏损但有收入的公司是唯一可用的估值指标。

P1-5（docs/code-review-2026-11-30.md §6.2，2026-11-30 第二轮）：
**"PE 未知"与"真实亏损"必须分开**。旧实现里 ``pe <= 0`` 同时承载两种语义：
- 真实亏损（eps < 0）→ 走亏损股分支（PS / 亏损收窄加分）是正确的；
- PE 未知（累计期不可直接算 PE、口径未知、财务未披露）→ 也被当成亏损股，
  实测累计期 ``valuation_score=5``，而年报口径约 38 分，单因子差 33 分，
  balanced 策略估值权重 0.19 → 综合分被系统性压低。
现在：PE 缺失/不可算（``None`` 或非正且无法证明亏损）→ 返回中性分
``VALUATION_NEUTRAL_SCORE``（50 分，与回测"缺失因子按中性 50 计"、
screener 归一化层的中性口径一致）；只有 ``fin["eps"] < 0`` 的真实亏损
才进入亏损股分支。
"""

from common import to_float, clamp
from strategies.thresholds import get_industry_threshold

# PE 未知（累计期/口径未知/财务未披露）时的估值中性分。
# 取值 50 与全仓"缺失因子按中性 50 计"的口径一致（engine._factor_value /
# screener 归一化层），避免"未知"被当成"疑似亏损"压到 5 分。
VALUATION_NEUTRAL_SCORE = 50.0


def _is_real_loss(fin: dict) -> bool:
    """是否为**真实亏损**（已披露的 EPS < 0）。

    注意：不能只看 ``pe <= 0``——PE 为 0 更常见的来源是"未知/不可算"
    （累计期、口径未知、字段缺失），把它当亏损是 P1-5 的根因。
    只有 fin 里明确给出负 EPS 时才认定为亏损股。
    """
    if not isinstance(fin, dict):
        return False
    eps_raw = fin.get("eps")
    if eps_raw is None:
        return False
    try:
        return float(eps_raw) < 0
    except (TypeError, ValueError):
        return False


def valuation_score(quote: dict, fin: dict, industry: str = "默认") -> float:
    """估值因子评分（行业差异化）。满分 100。

    兼容两种 fin 格式：FinanceRecord.to_dict()（标准化键 revenue_yoy/net_profit_yoy）
    或 fetcher 原始东财键（TOTALOPERATEREVETZ/PARENTNETPROFITTZ，双格式回退）。

    PE 语义（P1-5，2026-11-30 第二轮）：
    - ``quote["pe"]`` 为 ``None``（回测累计期/口径未知/财务未披露）→ **中性 50 分**
      （``VALUATION_NEUTRAL_SCORE``），不进入亏损股分支、也不做 PB/PEG 加分；
    - ``quote["pe"]`` 非正但 ``fin["eps"] >= 0``/缺失（数据异常）→ 同样按未知处理；
    - 仅 ``fin["eps"] < 0``（真实亏损）→ 走亏损股分支（PS + 亏损收窄加分）。
    """
    raw_pe = quote.get("pe") if isinstance(quote, dict) else None
    pe_unknown = raw_pe is None
    pe = to_float(raw_pe)
    pb = to_float(quote.get("pb"))
    # 缺数据 → to_float 返回 0.0，max 不会再 TypeError
    # P2-H6: 3 年 CAGR 优先，无则用单期净利同比（兼容原始东财键回退）
    cagr_3y = to_float(fin.get("net_profit_cagr_3y"))
    growth = max(
        (cagr_3y if cagr_3y > 0 else to_float(fin.get("net_profit_yoy", fin.get("PARENTNETPROFITTZ")))),
        0,
    )

    # 亏损股评分用到的字段
    total_cap = to_float(quote.get("total_cap"))  # 亿（Quote.to_dict 已归一化）
    revenue_yoy = to_float(fin.get("revenue_yoy", fin.get("TOTALOPERATEREVETZ")))  # 营收同比(%)

    # 行业差异化 PE 阈值
    pe_undervalued = get_industry_threshold(industry, "pe_undervalued", 15)
    pe_reasonable = get_industry_threshold(industry, "pe_reasonable", 25)
    pe_expensive = get_industry_threshold(industry, "pe_expensive", 40)
    peg_undervalued = get_industry_threshold(industry, "peg_undervalued", 0.8)
    peg_reasonable = get_industry_threshold(industry, "peg_reasonable", 1.5)

    # PE 极端值截断：超过行业 expensive 阈值 2 倍时，PE 评分为 0
    pe_cap = pe_expensive * 2

    score = 0
    # 真实亏损（eps < 0）才走亏损股分支；PE 未知/异常 → 中性分（P1-5）
    if _is_real_loss(fin):
        # 亏损股评分：不重复计算 PB（PB 在下方通用段评分）
        # 亏损收窄加分（净利润同比为正 = 亏损在收窄）
        if growth > 0:
            score += 12
        # PS 评分：用营收增速作为市销率 proxy
        # 逻辑：高增速亏损公司（如科创板早期）PS 视角可接受
        # 低增速亏损公司（传统行业）PS 估值无意义
        if revenue_yoy > 0:
            if revenue_yoy > 30:
                score += 20  # 高增长亏损，PS 视角可接受
            elif revenue_yoy > 10:
                score += 12  # 中等增长
            else:
                score += 5  # 低增长，给基础分
        # 大市值亏损惩罚：大公司亏损通常意味着基本面恶化
        if total_cap > 100 and revenue_yoy <= 0:
            score -= 8
    elif pe_unknown or pe <= 0:
        # PE 未知/不可算（累计期、口径未知、财务未披露、数据异常）→ 中性分。
        # 明确不进入亏损股分支，也不叠加 PB/PEG：估值主指标缺失时给"未知"
        # 一个中性值，而不是用其它维度拼出一个看似精确的分数。
        return VALUATION_NEUTRAL_SCORE
    elif pe > pe_cap:
        # PE 超过极端阈值，PE 评分为 0
        # 高 PE 成长股补充：用 PS（市销率）评分
        # P2-H6: 优先用真实 PS = 总市值 / 营业总收入（total_cap 与 total_revenue
        # 均可得），营收缺失时退回 PE × 净利率近似
        if revenue_yoy > 20:
            ps = None
            total_revenue = to_float(fin.get("total_revenue"))  # 亿
            if total_cap > 0 and total_revenue > 0:
                ps = total_cap / total_revenue
            else:
                net_margin = to_float(fin.get("net_margin", 0))
                if net_margin > 0:
                    ps = pe * net_margin / 100
            if ps is not None:
                if ps < 3:
                    score += 15  # PS 低估
                elif ps < 6:
                    score += 10  # PS 合理
                elif ps < 10:
                    score += 5  # PS 偏高
    elif 0 < pe <= pe_undervalued:
        score += 38
    elif pe_undervalued < pe <= pe_reasonable:
        score += 38 - (pe - pe_undervalued) / (pe_reasonable - pe_undervalued) * 18
    elif pe_reasonable < pe <= pe_expensive:
        score += 20 - (pe - pe_reasonable) / (pe_expensive - pe_reasonable) * 10

    # PB 评分
    if 0 < pb <= 2:
        score += 24
    elif 2 < pb <= 5:
        score += 24 - (pb - 2) / 3 * 14

    # PEG 评分（仅盈利股，且 PE 未超极端阈值）
    # 注：FinanceRecord 暂无 3 年 CAGR 字段，直接用单期净利同比增速。
    # 未来补全多期财务数据后，可在此优先使用 3 年 CAGR 以避免基数效应扭曲。
    if 0 < pe <= pe_cap and growth > 0:
        peg_growth = growth
        if peg_growth > 0:
            peg = pe / peg_growth
            if peg <= peg_undervalued:
                score += 28
            elif peg <= peg_reasonable:
                score += 22
            elif peg <= peg_reasonable * 1.5:
                score += 12

    return clamp(score)
