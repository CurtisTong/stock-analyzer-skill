"""
机构派评分函数 v2.1.2。

v2.1.0：骨架实现
v2.1.1：明确 TODO 标注
v2.1.2：实现"长期主义 + 深度尽调代理"完整版

人设：深度尽调 + 长期持有 + 集中持仓。
核心逻辑：
- 基本面权重最高（50%）：ROE + 现金流质量 + 营收可持续性
- 估值次之：低 PE + PEG < 1（成长可消化估值）
- 安全边际：高 FCF/股 + 低负债率
- 技术/情绪降权（机构不在乎短期波动）
"""

from typing import Dict

from ._utils import _safe_float, is_financial_industry
from ._technical import technical_snapshot


def score(stock_data: dict) -> Dict[str, float]:
    """机构派专属评分。

    维度：基本面（深度尽调）+ 估值（PEG 视角）+ 安全边际（FCF）。
    """
    fin = stock_data.get("finance") or {}
    quote = stock_data.get("quote") or {}

    # ── 基本面：深度尽调（ROE + 净利增速 + 毛利率）──
    roe = _safe_float(fin.get("ROEJQ") or fin.get("roe"))
    profit_yoy = _safe_float(fin.get("PARENTNETPROFITTZ") or fin.get("net_profit_yoy"))
    gross_margin = _safe_float(fin.get("XSMLL") or fin.get("gross_margin"))

    # ROE 是机构最看重的指标
    # （v1.26.0）金融业豁免：银行 ROE 约 7% 是监管资本约束下的常态，
    # 通用门槛（<10% → 15 分）会把所有银行判成"不达机构门槛"。
    financial = is_financial_industry(stock_data)
    if financial:
        if roe >= 11:
            institution_fundamental = 100
        elif roe >= 9:
            institution_fundamental = 90
        elif roe >= 6:
            institution_fundamental = 70
        else:
            institution_fundamental = 45
    elif roe >= 25:
        institution_fundamental = 100
    elif roe >= 20:
        institution_fundamental = 90
    elif roe >= 15:
        institution_fundamental = 70
    elif roe >= 10:
        institution_fundamental = 45
    else:
        institution_fundamental = 15  # 不达机构门槛

    # 净利增速调整（高 ROE + 持续高增速 = 真龙头）
    if financial:
        if profit_yoy >= 10 and roe >= 8:
            institution_fundamental = min(100, institution_fundamental + 10)
        elif profit_yoy < 0 and roe >= 8:
            institution_fundamental = max(0, institution_fundamental - 15)
    elif profit_yoy >= 20 and roe >= 15:
        institution_fundamental = min(100, institution_fundamental + 10)
    elif profit_yoy < 0 and roe >= 15:
        institution_fundamental = max(0, institution_fundamental - 15)  # 增收不增利警示

    # 毛利率调整（高毛利 = 商业模式优秀）
    if gross_margin >= 50:
        institution_fundamental = min(100, institution_fundamental + 5)

    # ── 估值：PEG 视角（机构偏好 PEG<1）──
    pe = _safe_float(quote.get("pe"))
    if pe > 0 and profit_yoy > 0:
        peg = pe / profit_yoy
        if peg < 0.5:
            institution_valuation = 95  # 严重低估
        elif peg < 1.0:
            institution_valuation = 80  # 合理
        elif peg < 1.5:
            institution_valuation = 60
        elif peg < 2.5:
            institution_valuation = 35
        else:
            institution_valuation = 15
    else:
        # 亏损股机构一般不投
        institution_valuation = 25

    # ── 技术面：趋势方向（institution.md §九：上升->60，下降->0）──
    snap = technical_snapshot(stock_data)
    if snap.get("available"):
        trend = snap["trend"]
    else:
        kline_features = stock_data.get("kline_features") or {}
        trend = _safe_float(kline_features.get("trend"))
    if trend > 0:
        institution_tech = 60
    elif trend < 0:
        institution_tech = 0
    else:
        institution_tech = 30  # 横盘

    # ── 情绪：机构持仓环比（institution.md §九：+5%->100，-5%->0）──
    # 读 quote.inst_holding_change（机构持仓环比%）；缺数据回退中性 50。
    inst_chg = _safe_float(quote.get("inst_holding_change"))
    if inst_chg != 0.0 and quote.get("inst_holding_change") is not None:
        if inst_chg >= 5:
            institution_sentiment = 100
        elif inst_chg >= 0:
            institution_sentiment = 70
        elif inst_chg <= -5:
            institution_sentiment = 0
        else:
            institution_sentiment = 30
    else:
        institution_sentiment = 50  # 缺数据，回退中性

    # ── 安全边际：FCF/股 + 低负债 ──
    # （v1.26.0）金融业豁免：银行负债率 92% 是监管资本约束下的常态，
    # 通用阈值（<30/<50）会把所有银行打成"高杠杆 + 弱现金流"（15 分）。
    fcf_per_share = _safe_float(fin.get("MGJYXJJE") or fin.get("ocf_per_share"))
    debt = _safe_float(fin.get("ZCFZL") or fin.get("debt_ratio"), 50)
    debt_ok = (debt <= 92.0) if financial else (debt < 50)

    if fcf_per_share > 0 and (debt <= 30 if not financial else debt <= 92.0):
        margin_of_safety = 90
    elif fcf_per_share > 0 and debt_ok:
        margin_of_safety = 70
    elif fcf_per_share > 0:
        margin_of_safety = 50
    elif debt < 30:
        margin_of_safety = 40  # 低杠杆但现金流弱
    else:
        margin_of_safety = 15  # 高杠杆 + 弱现金流

    return {
        "基本面": institution_fundamental,
        "估值": institution_valuation,
        "技术面": institution_tech,
        "情绪": institution_sentiment,
        "安全边际": margin_of_safety,
    }


def score_with_reasoning(stock_data: dict) -> Dict[str, object]:
    """机构派评分（含推理链）。

    v2.2.0 起统一使用 generic_score_with_reasoning 模板。
    """
    from experts.registry import EXPERT_REGISTRY
    from ._utils import generic_score_with_reasoning

    profile = EXPERT_REGISTRY["institution"]
    return generic_score_with_reasoning(profile, score, stock_data)
