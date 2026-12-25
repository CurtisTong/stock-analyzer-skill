"""
质量因子评分：ROE、净利增速、营收增速、毛利率、负债率、经营现金流。
支持多期财务数据的 ROE 趋势判断。

2026 更新：新增 ESG/治理维度——分红记录、大股东减持、违规处罚、审计意见。
"""

from common import to_float, clamp
from strategies.thresholds import get_industry_threshold


def _cumulative_scale(fin: dict) -> float:
    """累计口径 → 年度口径缩放系数（P1-6 修复）。

    季报的 EPS/ROE 是年初至今**累计**值（三季报 = 前 9 个月）；与年度行业
    阈值（roe_excellent 等）比较前必须按报告期折算，否则累计 ROE 与年度
    基准比较会系统性偏低——同一家公司三季报分数显著低于年报分数。
    年报（12 月）返回 1.0；日期无法解析时保守返回 1.0（不缩放）。
    """
    report_date = str(fin.get("report_date", "") or "")
    if len(report_date) >= 7 and report_date[5:7].isdigit():
        month = int(report_date[5:7])
        if 1 <= month <= 11:
            return 12.0 / month
    return 1.0


def _first_present(fin: dict, *keys):
    """返回第一个非 None 的字段值（全缺返回 None）。

    dict.get(key, fallback) 在 key 存在但值为 None 时不回退，
    这里显式逐键探测（2026-11-02 审查修复）。
    """
    for k in keys:
        v = fin.get(k)
        if v is not None:
            return v
    return None


def quality_score(fin: dict, industry: str = "默认") -> float:
    """质量因子评分（行业差异化）。满分 100。
    fin 可包含多期数据（roe_trend 列表），用于 ROE 趋势判断。
    """
    # 支持标准化字段名（data层）和原始东财字段名（兼容）
    # 缺失语义（2026-11-02 审查修复）：字段缺失按子维度中性分计，
    # 不再按 0 参与打分——0 值让"负债率未知"拿满分 12（debt 越低越好）
    roe_raw = _first_present(fin, "roe", "ROEJQ")
    profit_raw = _first_present(fin, "net_profit_yoy", "PARENTNETPROFITTZ")
    revenue_raw = _first_present(fin, "revenue_yoy", "TOTALOPERATEREVETZ")
    margin_raw = _first_present(fin, "gross_margin", "XSMLL")
    debt_raw = _first_present(fin, "debt_ratio", "ZCFZL")
    roe = to_float(roe_raw) if roe_raw is not None else 0.0
    profit_growth = to_float(profit_raw) if profit_raw is not None else 0.0
    revenue_growth = to_float(revenue_raw) if revenue_raw is not None else 0.0
    gross_margin = to_float(margin_raw) if margin_raw is not None else 0.0
    debt = to_float(debt_raw) if debt_raw is not None else 0.0
    eps = to_float(fin.get("eps", fin.get("EPSJB")))
    cashflow = to_float(fin.get("ocf_per_share", fin.get("MGJYXJJE")))

    # 行业差异化 ROE 基准
    roe_excellent = get_industry_threshold(industry, "roe_excellent", 20)
    gross_margin_min = get_industry_threshold(industry, "gross_margin_min", 20)
    debt_max = get_industry_threshold(industry, "debt_ratio_max", 60)

    # 财务数据整体缺失（fin={}）时返回中性 50——原实现各字段 to_float(0)
    # 导致负债率 0 被当最优（+12 满分），缺失股票静默拿 12 分参与加权
    if not fin:
        return 50.0

    score = 0.0
    # ROE：相对于行业优秀值评分（累计口径按报告期缩放到年度）；缺失 → 中性 14
    roe_scale = _cumulative_scale(fin)
    if roe_raw is not None:
        score += clamp(roe * roe_scale / roe_excellent * 28, 0, 28)
    else:
        score += 14.0

    # ROE 趋势：review#4 修复
    # 旧逻辑要求全序列严格单调（单期波动即打破），改为"下降期占比"
    roe_trend = fin.get("roe_trend", [])
    if len(roe_trend) >= 3:
        diffs = [roe_trend[i] - roe_trend[i - 1] for i in range(1, len(roe_trend))]
        decline_ratio = sum(1 for d in diffs if d < 0) / len(diffs)
        rise_ratio = sum(1 for d in diffs if d > 0) / len(diffs)
        if decline_ratio >= 0.6:  # 60% 以上期下降
            score -= 8  # 基本面恶化
        elif rise_ratio >= 0.6:  # 60% 以上期上升
            score += 5  # 基本面改善

    profit_growth_base = get_industry_threshold(industry, "profit_growth_excellent", 40)
    if profit_raw is not None:
        score += clamp(profit_growth / profit_growth_base * 22, 0, 22) if profit_growth_base > 0 else 0
    else:
        score += 11.0  # 缺失 → 中性
    revenue_growth_base = get_industry_threshold(industry, "revenue_growth_excellent", 30)
    if revenue_raw is not None:
        score += clamp(revenue_growth / revenue_growth_base * 16, 0, 16) if revenue_growth_base > 0 else 0
    else:
        score += 8.0  # 缺失 → 中性
    # 毛利率：相对于行业最低值评分；缺失 → 中性
    if margin_raw is None:
        score += 8.0
    elif gross_margin_min > 0:
        score += clamp(gross_margin / (gross_margin_min * 2) * 16, 0, 16)
    else:
        score += clamp(gross_margin / 40 * 16, 0, 16)
    # 负债率：相对于行业上限评分；缺失不再当 0 拿满分
    if debt_raw is not None:
        score += clamp((debt_max + 10 - debt) / (debt_max + 10) * 12, 0, 12)
    else:
        score += 6.0  # 缺失 → 中性
    if eps > 0 and cashflow > 0:
        score += clamp((cashflow / eps) * 6, 0, 6)

    # 盈利质量子维度（2026 新增）：区分高质量/低质量盈利
    score += _earnings_quality_score(fin, eps)

    # ESG/治理维度：合计 ±12 分（2026新增）
    score += _esg_score(fin)

    # A 股排雷维度：合计 ±10 分（v2.4.0 新增）
    score += _a_stock_red_flag_score(fin)

    # P1-7：原始分上限约 100(基础)+5(ROE趋势)+6(盈利质量)+6(ESG)+2(排雷)=119，
    # 直接 clamp(0,100) 会让高成长/高 ROE 股票大量封顶 100，归一化并列后集体落回 50。
    # 50 分以下保持线性；50 以上压缩映射到 [50,100]，保持严格单调、避免封顶。
    if score < 0:
        score = 0.0
    elif score > 50:
        score = 50.0 + min(score - 50.0, 69.0) * 50.0 / 69.0
    return clamp(score)


def _earnings_quality_score(fin: dict, eps: float) -> float:
    """盈利质量子维度（±8 分）。

    维度：
    - 经营现金流/净利润比（+0~+4）：>0.8 利润含金量高
    - 应收账款/营收比（-2~+2）：<30% 收入质量好
    - 非经常性损益/净利润（-2~0）：<20% 利润真实
    """
    if not fin or eps <= 0:
        return 0

    eq_score = 0.0

    # 1. 经营现金流/净利润比（+0~+4）
    ocf = to_float(fin.get("ocf_per_share", fin.get("MGJYXJJE", 0)))
    if eps > 0 and ocf > 0:
        ocf_eps_ratio = ocf / eps
        if ocf_eps_ratio >= 1.2:
            eq_score += 4.0
        elif ocf_eps_ratio >= 0.8:
            eq_score += 3.0
        elif ocf_eps_ratio >= 0.5:
            eq_score += 1.5
        # <0.5 不加分

    # 2. 应收账款/营收比（-2~+2）
    # 使用标准化绝对营收 total_revenue（亿）；不得用 TOTALOPERATEREVETZ（同比%）冒充。
    revenue = to_float(fin.get("total_revenue", fin.get("revenue", 0)))
    receivable = to_float(fin.get("accounts_receivable", fin.get("ACCOUNTS_RECE", 0)))
    if revenue > 0 and receivable > 0:
        ar_ratio = receivable / revenue * 100
        if ar_ratio < 15:
            eq_score += 2.0
        elif ar_ratio < 30:
            eq_score += 1.0
        elif ar_ratio > 60:
            eq_score -= 2.0
        elif ar_ratio > 45:
            eq_score -= 1.0

    # 3. 非经常性损益/归母净利润（-2~0）：<20% 利润真实
    # 非经常性损益 = 归母净利润 - 扣非净利润（两字段均在标准化 dict 中，单位亿元，
    # 比值无量纲问题）。此前读不存在的 non_recurring_gain/DEDUCT_PARENTNETPROFIT
    # 且把扣非净利润当非经常损益——扣非越高扣分越重的语义取反（2026-11-02 审查 P1）
    net_profit = _first_present(fin, "net_profit", "parent_net_profit", "PARENTNETPROFIT")
    deducted = _first_present(fin, "deducted_net_profit", "DEDUCT_PARENTNETPROFIT")
    if net_profit is not None and deducted is not None:
        net_profit = to_float(net_profit)
        if net_profit > 0:
            non_recurring = net_profit - to_float(deducted)
            nr_ratio = abs(non_recurring) / net_profit * 100
            if nr_ratio > 50:
                eq_score -= 2.0
            elif nr_ratio > 20:
                eq_score -= 1.0

    return clamp(eq_score, -8, 8)


def _esg_score(fin: dict) -> float:
    """ESG/治理维度评分（±12 分）。

    维度：
    - 分红记录（+0~+4）：连续分红 3/5/10 年分别加分
    - 大股东减持（-6~0）：近期大股东减持扣分
    - 违规处罚（-6~0）：近期被监管处罚扣分
    - 审计意见（-3~+2）：标准无保留意见加分，非标意见扣分
    """
    if not fin:
        return 0

    esg_score = 0.0

    # 1. 分红记录（+0~+4）
    consecutive_dividend = to_float(fin.get("consecutive_dividend_years", 0))
    if consecutive_dividend >= 10:
        esg_score += 4.0
    elif consecutive_dividend >= 5:
        esg_score += 2.5
    elif consecutive_dividend >= 3:
        esg_score += 1.0

    # 2. 大股东减持记录（-6~0）
    major_reduction = to_float(fin.get("major_shareholder_reduction", 0))
    if major_reduction > 5:  # 大股东减持超过 5%
        esg_score -= 6.0
    elif major_reduction > 2:  # 减持 2%-5%
        esg_score -= 3.0
    elif major_reduction > 0:  # 有小幅减持
        esg_score -= 1.0

    # 3. 违规处罚记录（-6~0）
    violation_penalty = to_float(fin.get("violation_penalty", 0))
    if violation_penalty >= 3:  # 3 次及以上违规
        esg_score -= 6.0
    elif violation_penalty >= 1:  # 1-2 次违规
        esg_score -= 3.0

    # 4. 审计意见（-3~+2）
    audit_opinion = str(fin.get("audit_opinion", "") or fin.get("AUDIT_OPINION", ""))
    if "标准无保留" in audit_opinion or "无保留" in audit_opinion:
        esg_score += 2.0
    elif "保留意见" in audit_opinion:
        esg_score -= 1.5
    elif "否定意见" in audit_opinion or "无法表示意见" in audit_opinion:
        esg_score -= 3.0

    return clamp(esg_score, -12, 12)


def _a_stock_red_flag_score(fin: dict) -> float:
    """A 股排雷维度（v2.4.0 新增，针对 A 股常见造假手法）。

    维度（合计 ±10 分）：
    - 商誉/净资产比（-4~0）：>30% 商誉减值风险高
    - 存贷双高（-4~0）：货币资金充裕但短期借款高，需警惕财务造假
    - 关联交易占比（-2~0）：相关收入/总营收 >30% 独立性差
    - 经营现金流/净利润持续背离（-2~+2）：<0.8 持续 2 年以上扣分

    数据字段：
    - goodwill / GOODWILL（商誉）
    - net_assets / TOTAL_EQUITY（净资产）
    - cash_and_equivalents / CASH_AND_EQUIVALENTS（货币资金）
    - short_term_borrowing / SHORT_BORROW（短期借款）
    - related_party_revenue / RELATED_REVENUE（关联收入）
    - total_revenue / TOTALOPERATEREVETZ（总营收）
    """
    if not fin:
        return 0

    flag_score = 0.0

    # 1. 商誉/净资产比（-4~0）
    goodwill = to_float(fin.get("goodwill", fin.get("GOODWILL", 0)))
    net_assets = to_float(fin.get("net_assets", fin.get("TOTAL_EQUITY", 0)))
    if net_assets > 0 and goodwill > 0:
        gw_ratio = goodwill / net_assets * 100
        if gw_ratio > 50:  # 商誉 > 净资产 50%
            flag_score -= 4.0
        elif gw_ratio > 30:
            flag_score -= 2.0

    # 2. 存贷双高（-4~0）
    # 货币资金与短期/有息借款同时处于高位 → 财务造假或资金受限信号（如康美药业、康得新）
    # 注意：原实现用 cash / short_borrow > 2.0 方向写反，反而重罚现金充裕、借款极少的优质蓝筹。
    cash = to_float(_first_present(fin, "cash_and_equivalents", "CASH_AND_EQUIVALENTS"))
    short_borrow = to_float(_first_present(fin, "short_term_borrowing", "SHORT_BORROW"))
    total_assets = to_float(_first_present(fin, "total_assets", "TOTAL_ASSETS"))
    if cash > 0 and short_borrow > 0:
        if total_assets > 0:
            cash_ratio = cash / total_assets
            borrow_ratio = short_borrow / total_assets
            if cash_ratio > 0.25 and borrow_ratio > 0.20:
                flag_score -= 4.0
            elif cash_ratio > 0.20 and borrow_ratio > 0.15:
                flag_score -= 1.5
        else:
            # 缺少总资产时，以“借款规模接近或超过货币资金”判定双高，并兼容亿元与元两种量纲
            borrow_to_cash = short_borrow / cash
            cash_yi = cash / 1e8 if cash > 1e5 else cash
            if borrow_to_cash >= 0.7 and cash_yi >= 5.0:
                flag_score -= 4.0
            elif borrow_to_cash >= 0.5 and cash_yi >= 5.0:
                flag_score -= 1.5

    # 3. 关联交易占比（-2~0）
    related_rev = to_float(fin.get("related_party_revenue", fin.get("RELATED_REVENUE", 0)))
    total_rev = to_float(fin.get("total_revenue", fin.get("revenue", 0)))
    if total_rev > 0 and related_rev > 0:
        related_pct = related_rev / total_rev * 100
        if related_pct > 50:
            flag_score -= 2.0
        elif related_pct > 30:
            flag_score -= 1.0

    # 4. 经营现金流/净利润背离（-2~+2）
    ocf_raw = _first_present(fin, "ocf_per_share", "MGJYXJJE")
    has_ocf = ocf_raw is not None
    ocf = to_float(ocf_raw)
    eps = to_float(_first_present(fin, "eps", "EPSJB"))
    if eps > 0 and has_ocf:
        if ocf <= 0:
            # 账面盈利但经营现金流为负：典型纸面利润/回款恶化信号
            flag_score -= 2.0
        else:
            ocf_eps = ocf / eps
            if ocf_eps >= 1.0:
                flag_score += 2.0
            elif ocf_eps >= 0.7:
                flag_score += 0.5
            elif ocf_eps < 0.3:  # 现金流远低于净利润
                flag_score -= 2.0
            elif ocf_eps < 0.5:
                flag_score -= 1.0

    return clamp(flag_score, -10, 10)
