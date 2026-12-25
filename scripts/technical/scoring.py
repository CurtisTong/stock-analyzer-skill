"""
综合评分引擎和市场环境检测。
依赖: common (to_float, clamp), signals (_generate_signals)
"""

from common import clamp, to_float
from common.exceptions.silent_fallback import log_silent_fallback
from config.loader import safe_get
from config.rsi import get_rsi_config

from .signals import _generate_signals


def _scoring_config(key: str = None, default=None):
    """获取评分配置，安全回退。"""
    if key is None:
        return safe_get("scoring.yaml")
    return safe_get("scoring.yaml", key, default)


# 各子评分函数的理论上限（用于归一化到 [0,100]）。
# 提取为模块级常量，便于发现和维护。可通过 scoring.yaml 的 score_max 覆盖。
# 这些值必须与 _score_* 函数的实际满分（clamp 上限）保持同步。
_SCORE_MAX_DEFAULT: dict[str, float] = {
    "ma": 30,  # _score_ma: ma_base(20) × type_w(1.3 蓝筹) × adj(1.4 牛市) ≈ 36 → clamp 30
    "macd": 20,  # _score_macd: clamp(macd_score, 0, 20)
    "kdj": 15,  # _score_kdj: clamp(kdj_score, 0, 15)
    "boll": 15,  # _score_boll: clamp 0-15
    "rsi": 15,  # _score_rsi: clamp 0-15
    "volume": 20,  # _score_volume: clamp 0-20
    "pattern": 25,  # _score_patterns: 累加多种形态，上限 ~25
    "chan": 15,  # _score_chan: clamp -10~15（卖点/顶背驰扣分）
    "local": 10,  # _score_local: clamp 0-10（允许负分，见 _SCORE_LOCAL_MIN/MAX）
    "limit": 15,  # _score_limit: 涨跌停/连板信号，clamp 0-15
    "chip": 10,  # chip 允许负分（下限 -5），归一化时特殊处理
    "valuation": 100,  # 估值因子（PE/PB/PEG/PS），满分 100
}

# P1: _score_local 允许负分（看跌形态如三阳一阴），归一化按 chip 同口径处理。
# 原实现 clamp(0,10) 会吞掉负分，导致纯看跌形态对评分无惩罚。
_SCORE_LOCAL_MIN = -5
_SCORE_LOCAL_MAX = 10

# v1.27.0：可正可负子项的**负向下限**（绝对值）。
# 归一化改用以 raw=0 为中性锚点的分段线性映射（见 composite_score），
# 消除"真实利好（limit 首板 / chip 融资净买入）得分低于完全无信号"的倒挂。
_SCORE_NEGATIVE_MIN = {
    "local": 5,  # _SCORE_LOCAL_MIN = -5
    "limit": 3,  # limit 量程 [-3, 15]
    "chip": 5,  # chip 量程 [-5, 10]
    "chan": 10,  # chan 量程 [-10, 15]（卖点/顶背驰扣分）
}

# H2: 可选子评分模块（chan/local/limit/chip）"无信号"（raw == 0）时，
# 归一化直接给中性 50，而不是 0/16.7/33.3 的地板分。
# 原实现把"未计算/数据不足/无信号"当作看空信号：
#   - 两条消费路径（technical.py 完整 / stock_analysis.py 稀疏）对同一
#     股票评分不一致（稀疏路径缺 chan/limit/local/chip 四项 → 永远踩地板分）；
#   - 全中性股票被系统性压低至"中性(偏空)"（实测 35.9 vs 中性基线约 46.5）。
_NEUTRAL_KEYS = ("chan", "local", "limit", "chip")


def _get_score_max() -> dict:
    """获取子评分上限配置（scoring.yaml 可覆盖，默认 _SCORE_MAX_DEFAULT）。"""
    cfg = _scoring_config("score_max") or {}
    merged = dict(_SCORE_MAX_DEFAULT)
    for k, v in cfg.items():
        if k in merged:
            try:
                merged[k] = float(v)
            except (TypeError, ValueError):
                pass
    return merged


# 个股类型 × 指标权重矩阵（YAML 默认值，行为与历史硬编码版本完全一致）
_STOCK_TYPE_WEIGHTS_DEFAULT = {
    "题材股": {
        "ma": 0.6,
        "macd": 0.5,
        "kdj": 0.5,
        "boll": 0.8,
        "rsi": 1.0,
        "volume": 1.3,
        "pattern": 1.5,
        "limit": 1.5,
        "chan": 0.5,
        "chip": 0.8,
        "valuation": 0.3,  # 题材股估值权重低，以情绪/技术为主
        "local": 1.0,  # L2: 本土战法形态默认等权；题材股可上调、蓝筹可下调
    },
    "蓝筹股": {
        "ma": 1.3,
        "macd": 1.1,
        "kdj": 0.4,
        "boll": 1.2,
        "rsi": 0.9,
        "volume": 0.8,
        "pattern": 0.7,
        "limit": 0.3,
        "chan": 0.8,
        "chip": 1.3,
        "valuation": 1.5,  # 蓝筹股估值权重高，PE/PB/股息率是核心
        "local": 1.0,
    },
    "强成长股": {
        "ma": 0.9,
        "macd": 1.3,
        "kdj": 0.4,
        "boll": 1.2,
        "rsi": 0.9,
        "volume": 1.2,
        "pattern": 0.8,
        "limit": 0.5,
        "chan": 0.7,
        "chip": 1.0,
        "valuation": 0.8,  # 成长股用 PEG 而非绝对 PE，权重适中
        "local": 1.0,
    },
    "周期股": {
        "ma": 0.6,
        "macd": 1.3,
        "kdj": 1.2,
        "boll": 1.0,
        "rsi": 0.9,
        "volume": 0.9,
        "pattern": 0.7,
        "limit": 0.4,
        "chan": 1.3,
        "chip": 1.1,
        "valuation": 1.0,  # 周期股用 PB/商品价格，权重中等
        "local": 1.0,
    },
    "稳成长股": {
        "ma": 1.2,
        "macd": 1.1,
        "kdj": 0.5,
        "boll": 1.0,
        "rsi": 1.0,
        "volume": 0.9,
        "pattern": 1.0,
        "limit": 0.3,
        "chan": 0.8,
        "chip": 1.2,
        "valuation": 1.3,  # 稳成长股估值是重要参考
        "local": 1.0,
    },
    "防御股": {
        "ma": 0.8,
        "macd": 0.9,
        "kdj": 0.6,
        "boll": 1.1,
        "rsi": 1.1,
        "volume": 0.7,
        "pattern": 0.7,
        "limit": 0.3,
        "chan": 0.9,
        "chip": 1.0,
        "valuation": 1.4,  # 防御股估值+股息率是核心
        "local": 1.0,
    },
    "普通股": {
        "ma": 1.0,
        "macd": 1.0,
        "kdj": 1.0,
        "boll": 1.0,
        "rsi": 1.0,
        "volume": 1.0,
        "pattern": 1.0,
        "limit": 1.0,
        "chan": 1.0,
        "chip": 1.0,
        "valuation": 1.0,  # 普通股估值等权
        "local": 1.0,
    },
}


def _get_stock_type_weights(stock_type: str) -> dict:
    """从 YAML 读取个股类型权重；缺失时回退硬编码默认。"""
    cfg = _scoring_config("stock_type_weights") or {}
    if stock_type in cfg:
        row = dict(cfg[stock_type])
        # 补全可能缺失的 chip / valuation / local 字段（向后兼容旧 YAML）。
        # Bug 2 修复：原仅补 chip，valuation 缺失时 type_w.get("valuation") 返回 None，
        # 导致 valuation 权重默认 1.0 进分子却不进分母（total_weight），
        # 评分被异常放大。现与 chip 同等补全。
        # L2: local 同样需要回填，避免"分子权重 1.0、分母无 local"的不对称。
        defaults = _STOCK_TYPE_WEIGHTS_DEFAULT.get(stock_type, _STOCK_TYPE_WEIGHTS_DEFAULT["普通股"])
        for field in ("chip", "valuation", "local"):
            if field not in row:
                row[field] = defaults.get(field, 1.0)
        return row
    return _STOCK_TYPE_WEIGHTS_DEFAULT.get(stock_type, _STOCK_TYPE_WEIGHTS_DEFAULT["普通股"])


def _score_ma(alignment: str, type_w: dict, adj: dict, alignment_scores: dict) -> float:
    """均线评分（上限 30）。"""
    ma_base = alignment_scores.get(alignment, 7)
    ma_score = ma_base * type_w["ma"] * (adj.get("trend_following", 1.0) if alignment == "多头排列" else 1.0)
    return clamp(ma_score, 0, 30)


def _score_macd(macd: dict, type_w: dict, adj: dict) -> float:
    """MACD 评分（上限 20）。"""
    macd_signal = macd.get("signal", 0)
    bar_trend = macd.get("bar_trend", "")
    divergence = macd.get("divergence", "")
    # 从 scoring.yaml 读取评分档位，支持配置热更新
    scores = _scoring_config("macd_scores") or {}
    macd_base = scores.get("中性", 7)
    if macd_signal == 1 and "放大" in bar_trend:
        macd_base = scores.get("金叉放大", 15)
    elif macd_signal == 1:
        macd_base = scores.get("金叉", 10)
    elif macd_signal == -1:
        macd_base = scores.get("死叉", 3)
    macd_score = macd_base * type_w["macd"]
    if divergence == "底背离(看涨)":
        macd_score += 8 * adj.get("divergence_bottom", 1.0)
    elif divergence == "顶背离(看跌)":
        macd_score -= 8 * adj.get("overbought", 1.0)
    return clamp(macd_score, 0, 20)


def _score_kdj(kdj: dict, type_w: dict, adj: dict, vol_signal: int = 0) -> float:
    """KDJ 评分（上限 15）。辅助信号：仅在震荡市/盘整时生效，其他市场降权。

    Args:
        vol_signal: 量价信号（-1=放量下跌, 0=中性, 1=放量上涨），用于下跌趋势降权
    """
    market_state_for_kdj = adj.get("trend_following", 1.0)
    kdj_active = market_state_for_kdj < 1.0  # 震荡/熊市时 KDJ 更有效
    kdj_weight = 5 if kdj.get("钝化") else (10 if kdj_active else 5)
    kdj_sig = kdj.get("signal", "")

    # 下跌趋势降权：放量下跌时，超卖信号不可靠
    trend_penalty = 0.5 if vol_signal == -1 else 1.0

    # 钝化降权：钝化时超买/超卖档位信号减半（与报告"钝化中超买超卖暂停参考"一致）
    dunhua_penalty = 0.5 if kdj.get("钝化") else 1.0

    # 按关键词匹配评分（支持组合信号如"金叉+超卖"、"死叉+超买"等）
    # P1（2026-11-27 审查 §4.8）：分支链缺"金叉+超买"档——高位金叉（K>80）
    # 原先落进下面的通用"金叉"分支拿 kdj_weight*0.8，与普通金叉完全相同
    # （实测 _score_kdj("金叉+超买")=8.00），而 kdj.py:99-102 明确"带超买的分支
    # 只给 *0.3"——评分偏多、信号层却按超买只报卖出，自相矛盾。
    # 必须在通用金叉分支之前截获，按超买档位 *0.3 并叠加钝化惩罚。
    if "金叉" in kdj_sig and "超买" in kdj_sig:
        kdj_base = kdj_weight * 0.3 * dunhua_penalty
    elif "金叉" in kdj_sig and "超卖" in kdj_sig:
        kdj_base = kdj_weight * trend_penalty * dunhua_penalty  # 下跌趋势中超卖金叉降权
    elif "金叉" in kdj_sig:
        kdj_base = kdj_weight * 0.8
    elif "死叉" in kdj_sig and "超买" in kdj_sig:
        kdj_base = kdj_weight * 0.1 * dunhua_penalty
    elif "死叉" in kdj_sig:
        kdj_base = kdj_weight * 0.2
    elif "超卖" in kdj_sig:
        kdj_base = kdj_weight * 0.6 * trend_penalty * dunhua_penalty  # 下跌趋势中超卖降权
    elif "超买" in kdj_sig:
        kdj_base = kdj_weight * 0.3 * dunhua_penalty
    else:
        kdj_base = kdj_weight * 0.45
    kdj_score = kdj_base * type_w["kdj"]
    return clamp(kdj_score, 0, 15)


def _score_boll(boll: dict, type_w: dict) -> float:
    """布林带评分（上限 15）。

    回测落地：低波动股极度收窄无变盘放大（§5.2），低波动收窄不给加分档。
    """
    pos = boll.get("position", 0.5)
    bw = boll.get("bandwidth_desc", "")
    boll_base = 7
    if pos < 0.3:
        # 低波动收窄视为普通位置（变盘参考弱），按 6 分而非 10 分
        boll_base = 10 if ("收窄" in bw and not boll.get("low_vol_squeeze")) else 6
    elif 0.3 <= pos <= 0.7:
        boll_base = 7
    elif pos > 0.7:
        boll_base = 4
    return clamp(boll_base * type_w["boll"], 0, 15)


def _score_rsi(
    rsi_data: dict,
    type_w: dict,
    vol_signal: int = 0,
    *,
    market_state: str | None = None,
    ma_alignment: str = "",
    macd_bottom_divergence: bool = False,
) -> float:
    """RSI 评分（上限 15，clamp 截断）。

    Args:
        vol_signal: 量价信号（-1=放量下跌, 0=中性, 1=放量上涨），用于下跌趋势降权
        market_state: 市场环境（强势/弱势/震荡/冰点/亢奋），P2 门槛用
        ma_alignment: 均线排列（多头排列/空头排列/…），P2 门槛用
        macd_bottom_divergence: MACD 是否已给底背离加分（避免与 RSI 背离重复计分）

    P0（2026-11-29）：分段阈值改读 config/rsi.yaml，默认值与历史一致。
    P2（2026-11-29）：`rsi.scoring.enabled=true` 时启用 E1 门槛
    （低波/强势市超卖归零、下跌趋势降权、背离/趋势回调加分）。
    当前默认 `enabled=false`（opt-in）：2026-11-30 修复"关"臂后重跑显示门槛开启反而
    劣化收益/回撤、评分相关 0.964–0.976（低于 0.98 验收线），故已回滚默认。
    下方顺序修复（先归中性再零化、极端区不加 bonus）虽已实现，但仅在显式
    `enabled=true` 时生效；默认路径保持旧行为，重新通过验收后再开启。
    """
    cfg = get_rsi_config()
    zones = cfg["zones"]
    rsi = rsi_data.get("rsi", 50)

    # 下跌趋势降权：放量下跌时，超卖信号不可靠
    trend_penalty = 0.6 if vol_signal == -1 else 1.0

    rsi_base: float = 7
    if rsi < zones["extreme_oversold"]:
        rsi_base = 12 * trend_penalty  # 极度超卖（<20），反弹概率最高
    elif rsi < zones["oversold"]:
        rsi_base = 10 * trend_penalty  # 深度超卖，反弹概率较高
    elif rsi <= zones["weak"]:
        rsi_base = 8 * trend_penalty  # 超卖区，反弹机会较好
    elif rsi <= zones["neutral_high"]:
        rsi_base = 7
    elif rsi <= zones["strong"]:
        rsi_base = 5
    else:
        rsi_base = 3

    gates = cfg.get("scoring") or {}
    if not gates.get("enabled"):
        return clamp(rsi_base * type_w["rsi"], 0, 15)

    # ── P2 门槛（E1 证据）──
    in_oversold = rsi < zones["oversold"]
    # 门槛 6 先做：极端阈值（<20 / >80）双段不稳 → 先归中性，再由下面有证据的门槛覆盖。
    # 旧实现把"归中性"放在零化门槛之后，会把低波/强势归零又抬回 7 分（低波超卖是最强负超额案例）。
    in_extreme = rsi < zones["extreme_oversold"] or rsi > zones["overbought"]
    if in_extreme:
        rsi_base = 7
    if gates.get("low_vol_zero", True) and rsi_data.get("volatility_bucket") == "low" and in_oversold:
        rsi_base = 0  # 低波股超卖是阴跌陷阱（E1：−12.6pp）
    if gates.get("strong_env_zero", True) and market_state in ("强势", "亢奋") and in_oversold:
        rsi_base = 0  # 强势市抄底负超额（E1：−22.5pp）
    if ma_alignment and "空头" in str(ma_alignment):
        rsi_base *= float(gates.get("downtrend_penalty", 0.6))
    if rsi > zones["strong"] and market_state not in ("强势", "亢奋"):
        rsi_base = 0  # 超买不再给正向贡献

    bonus = 0.0
    # 极端区不额外加减（§7.3 门槛 6）：背离/回调加分只在非极端区生效。
    if not in_extreme:
        # 与 MACD 背离合计封顶：MACD 已给底背离加分时，RSI 侧不再重复加（§7.3）
        if rsi_data.get("divergence") == "底背离(看涨)" and not macd_bottom_divergence:
            bonus += float(gates.get("divergence_bonus", 2.0))
        if rsi_data.get("trend_pullback"):
            bonus += float(gates.get("trend_pullback_bonus", 2.0))
    bonus = min(bonus, float(gates.get("divergence_cap", 8.0)))
    return clamp((rsi_base + bonus) * type_w["rsi"], 0, 15)


def _score_volume(vol: dict, type_w: dict) -> float:
    """成交量评分（上限 20）。"""
    vp_signal = vol.get("volume_price_signal", 0)
    vr = vol.get("volume_ratio", 1)
    vol_base = 7
    if vp_signal == 1:
        vol_base = 12
    elif vp_signal == -1:
        vol_base = 3
    vol_score = vol_base * type_w["volume"]
    # 极低量仅在量价中性或看涨时加分（放量下跌时不加分）
    # Bug 4 修复：加分项需乘 type_w，与基础分保持口径一致，避免对低权重类型
    # （如蓝筹股 volume=0.8）地量加分相对占比被放大。
    if vr < 0.3 and vp_signal >= 0:
        vol_score += 3 * type_w["volume"]
    return clamp(vol_score, 0, 20)


def _pattern_rank(pattern: dict) -> tuple:
    """形态的新鲜度排序键：(结束日期, 形态跨度)。

    detect_candle_patterns 的输出顺序是"单根(T-2,T-1,T-0) → A股(T-0) →
    双根(T-1~0) → 三根(T-2~0)"，与时间先后不完全对应——"最后一条胜出"
    既不等价于"最新信号胜出"，换个顺序结果就变。
    这里改用显式排序：结束日期越晚越新；同日则跨度大的完整形态更可靠
    （同一根 K 线上的三根早晨之星比单根锤子线信号更强）。
    """
    pos = str(pattern.get("position", ""))
    span = 1
    if "~" in pos:
        try:
            span = int(pos.split("~")[0].split("-")[1]) + 1
        except (IndexError, ValueError):
            span = 1
    return (str(pattern.get("date", "")), span)


def _score_patterns(patterns: list, type_w: dict, adj: dict) -> float:
    """K线形态评分（上限 25）。

    v1.27.0 修复：判定依据从"列表顺序"改为"最新形态"——
    原实现用 max/min 遍历，同一组形态换个顺序结果就变
    （[早晨之星, 黄昏之星] → 3.0；[黄昏之星, 早晨之星] → 13.0，
     综合分相差 3.3 分）。现在按 (结束日期, 跨度) 取最新的看涨/看跌形态，
    再比两者谁更新；同日同跨度则取**看跌**（保守，同市场环境判定的
    fail-safe 原则一致：宁可误判熊市，不可误判牛市）。
    """
    bullish_patterns = ["早晨之星", "阳包阴", "锤子线", "红三兵", "假阴真阳"]
    bearish_patterns = ["黄昏之星", "阴包阳", "倒锤子", "三只乌鸦", "假阳真阴"]
    best_bull = None
    best_bear = None
    for p in patterns:
        ptype = p.get("type", "")
        rank = _pattern_rank(p)
        if any(b in ptype for b in bullish_patterns):
            if best_bull is None or rank > best_bull[0]:
                best_bull = (rank, ptype)
        if any(b in ptype for b in bearish_patterns):
            if best_bear is None or rank > best_bear[0]:
                best_bear = (rank, ptype)

    pattern_score = 7
    if best_bull and best_bear:
        if best_bull[0] > best_bear[0]:
            pattern_score = 13
        elif best_bear[0] > best_bull[0]:
            pattern_score = 3
        else:
            pattern_score = 3  # 同新鲜度 → 保守取看跌
    elif best_bull:
        pattern_score = 13
    elif best_bear:
        pattern_score = 3
    return clamp(pattern_score * type_w["pattern"] * adj.get("bullish_bias", 1.0), 0, 25)


def _score_chan(chan_data: dict, type_w: dict, adj: dict) -> float:
    """缠论加减分项（量程 -10~15，卖点/顶背驰扣分）。

    问题 5 修复：补乘 type_w["chan"]，与其他子评分口径一致，
    让缠论评分的动态范围随股票类型权重缩放（周期股 chan=1.3 vs 题材股 chan=0.5）。

    v1.27.0 修复：背驰方向改用结构化字段判定，不再依赖 summary 字符串匹配。
    原实现 `if summary.startswith("检测到底背驰") or "盘整背驰" in summary`
    把**任何**盘整背驰（含看跌）都算成看涨加分——看跌的盘整背驰被反向解读
    成底背驰，既加 8 分又污染买入信号，同时顶背驰的卖出信号被挤掉。
    """
    chan_bonus = 0
    if chan_data.get("valid"):
        maidain = chan_data.get("maidian", {})
        buy_points = maidain.get("buy_points", [])
        for bp in buy_points:
            bpt = bp.get("type", "")
            if bpt == "一买":
                chan_bonus += 10 * adj.get("buy_point_1", 1.0)
            elif bpt == "二买":
                chan_bonus += 5
            elif bpt == "三买":
                chan_bonus += 8 * adj.get("buy_point_3", 1.0)
        sell_points = maidain.get("sell_points", [])
        for sp in sell_points:
            spt = sp.get("type", "")
            if spt == "一卖":
                chan_bonus -= 10
            elif spt == "二卖":
                chan_bonus -= 5
            elif spt == "三卖":
                chan_bonus -= 8
        beichi = chan_data.get("beichi", {})
        # 趋势背驰：结构化字段精确判定（底背驰加分，顶背驰扣分）
        if beichi.get("trend_beichi") == "底背驰(看涨)":
            chan_bonus += 8 * adj.get("divergence_bottom", 1.0)
        elif beichi.get("trend_beichi") == "顶背驰(看跌)":
            chan_bonus -= 8
        # 盘整背驰：按方向分别计入——看涨加分，看跌扣分
        for rb in beichi.get("range_beichi", []):
            rbt = rb.get("type", "")
            if "看涨" in rbt:
                chan_bonus += 8 * adj.get("divergence_bottom", 1.0)
            elif "看跌" in rbt:
                chan_bonus -= 6
    chan_score = chan_bonus * type_w.get("chan", 1.0)
    return clamp(chan_score, -10, 15)


def _score_limit(limit_data: dict, type_w: dict, adj: dict) -> float:
    """涨跌停/连板信号评分（上限 15）。

    Bug 1 修复：原 type_w 含 limit 权重但 raw/normalized 缺 limit 子项，
    导致权重只进分母不进分子（题材股评分被稀释 16.7%）。
    本函数将 features["limit_analysis"] 纳入评分，让 limit 真正参与分子。

    M5 修复：封涨停/翘板/封跌停/炸板等状态不再单独乘 adj，adj.breakout
    仅在末尾应用一次，避免封涨停的 adj 被平方（牛市 3×1.3² vs 3×1.3）。

    评分逻辑：
    - 连板数越高越强（首板5、二板8、高位板10、妖股12），缩量加速额外加分
    - 封涨停/翘板为正，封跌停/炸板为负
    - 趋势跟随市场（牛市）加权，亢奋市场降权（警惕反转）
    - 无连板且正常交易 → raw 0（由 composite_score 归一化为中性 50，H2）
    """
    if not limit_data or not isinstance(limit_data, dict):
        return 0.0

    limit_bonus = 0.0
    streak_type = limit_data.get("streak_type", "无连板")
    board_status = limit_data.get("board_status", "正常交易")
    streak_volume = limit_data.get("streak_volume", "")

    # 连板加分：连板数越高，趋势延续信号越强
    if "首板" in streak_type:
        limit_bonus += 5
    elif "二板" in streak_type:
        limit_bonus += 8
    elif "高位" in streak_type:
        limit_bonus += 10
    elif "妖股" in streak_type:
        limit_bonus += 12  # 高位妖股趋势极强但风险也高

    # 连板量能配合：缩量加速（惜售）加分，放量分歧（换手加大）减分
    if "缩量加速" in streak_volume:
        limit_bonus += 3
    elif "放量分歧" in streak_volume:
        limit_bonus -= 2

    # 涨跌停状态（M5：不再单独乘 adj，统一在末尾应用一次）
    if "封涨停" in board_status:
        limit_bonus += 3
    elif "翘板" in board_status:  # 跌停打开，反转信号
        # 修复：去掉内层 divergence_bottom adj（M5 已统一在末尾应用一次 breakout，
        # 残留 inner adj 导致翘板被双重缩放，弱势市信号被弱化）
        limit_bonus += 2
    elif "封跌停" in board_status:
        limit_bonus -= 3
    elif "炸板" in board_status:  # 涨停打开，弱势信号
        limit_bonus -= 2

    # 亢奋市场对连板降权（警惕高位反转）— 仅应用一次（M5）
    limit_bonus *= adj.get("breakout", 1.0)

    limit_score = limit_bonus * type_w.get("limit", 1.0)
    # 允许小幅负分（封跌停/炸板惩罚），但下限 -3 避免过度拖累总分
    return clamp(limit_score, -3, 15)


def _score_local(local_patterns_data: dict) -> float:
    """本土战法加分（上限 10）。

    v2 优化：三阴一阳使用量化指标（量比、跌幅、反弹比例）动态评分。

    v1.27.0 修复：同名形态只取**最近一次**触发，与 signals 层口径对齐。
    原实现把同名形态的历次触发全部累加（老鸭头触发 3 次 → 8+8+8），
    而 signals 层按 name 去重只报最近一次——同一份数据两条消费路径
    给出不同结论，且几个月前的老鸭头仍按当前信号计满分。
    patterns 已按 idx 升序（最新在后），dict 覆盖天然保留最后一例。
    """
    local_bonus: float = 0
    # 同名形态只取最近一次（与 signals 层 dedup 口径一致）
    latest: dict = {}
    for lp in local_patterns_data.get("patterns", []):
        latest[lp.get("name", "")] = lp

    for pname, lp in latest.items():
        pconf = lp.get("confidence", "中")
        metrics = lp.get("metrics", {})
        bonus: float = 0

        if pname == "老鸭头":
            bonus = 8
        elif pname == "美人肩":
            bonus = 6
        elif pname == "三阴一阳":
            # 基础分
            bonus = 5
            # 量比加分（核心因子，回测验证胜率提升显著）
            vol_ratio = metrics.get("vol_ratio", 0)
            if vol_ratio >= 1.5:
                bonus += 2
            elif vol_ratio >= 1.2:
                bonus += 1
            # 跌幅控制加分（小幅下跌后反弹更可靠）
            total_decline = abs(metrics.get("total_decline", 0))
            if total_decline < 3:
                bonus += 1
            # 反弹比例加分（中等反弹最佳）
            rebound = metrics.get("rebound_ratio", 0)
            if 20 <= rebound <= 50:
                bonus += 1
        elif pname == "三阳一阴":
            # 看跌信号扣分
            vol_ratio = metrics.get("vol_ratio", 0)
            bonus = -5 if vol_ratio >= 1.5 else -3
        elif pname == "涨停双响炮":
            bonus = 7
        elif pname == "断板反包":
            # 涨停->断板回调->再涨停反包，强势延续信号
            bonus = 7
            # 放量反包加分（量价配合确认有效）
            if metrics.get("vol_expansion"):
                bonus += 2
            # 反包创新高加分（突破确认）
            if metrics.get("breakout_new_high"):
                bonus += 1
        elif pname == "底部首板":
            bonus = 6
        elif pname == "双针探底":
            bonus = 5
        elif pname == "海龟突破":
            # v1.27.0 补齐：海龟突破此前无对应分支 → _score_local 恒 0，
            # 而 signals 层照常输出"海龟突破"买入信号（评分认不出该形态）。
            # strength 由检测器给出（放量 2x+ → 5，否则 3），是顶层字段。
            bonus = float(lp.get("strength", 0) or 0) or 3
        elif pname == "回踩年线":
            bonus = 4
        elif pname == "海龟通道跌破":
            bonus = -4

        # 置信度调整
        if pconf == "高":
            bonus *= 1.2
        elif pconf == "低":
            bonus *= 0.5

        local_bonus += bonus

    # Bug 3 修复：原 clamp(0,10) 会吞掉看跌形态（三阳一阴）的负分，
    # 导致纯看跌场景对评分无惩罚。现允许负分（下限 _SCORE_LOCAL_MIN=-5），
    # 归一化时按 chip 同口径 (val - min) / (max - min) * 100 处理。
    return clamp(local_bonus, _SCORE_LOCAL_MIN, _SCORE_LOCAL_MAX)


def _score_chip(chip_data: dict, type_w: dict) -> float:
    """资金面加分项（上限 +10，下限 -5）。"""
    chip_bonus = 0

    # 融资融券信号（上限 3 分）
    margin = chip_data.get("margin") or {}
    if margin.get("rzjme_5d", 0) > 0:  # 近5日融资净买入为正
        chip_bonus += 2
        if margin.get("rzjme_trend", "") == "连续增加":
            chip_bonus += 1
    elif margin.get("rzjme_5d", 0) < 0:
        chip_bonus -= 1  # 允许负分

    # 股东户数信号（上限 3 分）
    holders = chip_data.get("holders") or {}
    if holders.get("concentration", "") == "持续集中":
        chip_bonus += 3
    elif holders.get("concentration", "") == "提升":
        chip_bonus += 2
    elif holders.get("concentration", "") == "分散":
        chip_bonus -= 1  # 允许负分

    chip_score = chip_bonus * type_w.get("chip", 1.0)
    # 资金面允许负分惩罚，故下限为 -5 而非 0
    return clamp(chip_score, -5, 10)


def composite_score(features, stock_type="普通股", market_state=None, market_breadth=None):
    """自适应多指标共振评分 0-100，按个股类型和市场环境调整权重。

    采用加权平均法：各子评分先归一化到 [0, 100]，再按类型权重加权平均，
    确保总分严格在 0-100 范围内，无需 clamp 截断。

    Args:
        features: 技术指标特征
        stock_type: 股票类型
        market_state: 市场状态（牛市/熊市/震荡/冰点/亢奋）
        market_breadth: 市场宽度数据（可选）
    """
    type_w = _get_stock_type_weights(stock_type)
    adj = _market_weight_adjustments(market_state or "震荡")

    alignment_scores = _scoring_config("alignment_scores") or _ALIGNMENT_SCORES_DEFAULT

    ma = features.get("ma_system", {})
    macd = features.get("macd") or {}
    kdj = features.get("kdj") or {}
    boll = features.get("bollinger") or {}
    # 修复：rsi_features 在 K 线 < 15 根时返回 None，`or {}` 守卫与其余指标一致，
    # 避免 _score_rsi(None) AttributeError（其余指标均有 or {} 守卫，唯独 rsi 漏）。
    rsi_data = features.get("rsi") or {}
    vol = features.get("volume") or {}
    patterns = features.get("patterns", [])

    # 获取量价信号，用于下跌趋势降权
    vol_signal = vol.get("volume_price_signal", 0)

    # 各子评分的理论上限（用于归一化）
    # 提取为模块级 _SCORE_MAX_DEFAULT，可通过 scoring.yaml 的 score_max 覆盖。
    # 若 _score_* 的评分逻辑变更（如新增 pattern 扣分项），需同步更新 _SCORE_MAX_DEFAULT
    # 或在 scoring.yaml 的 score_max 中覆盖，否则归一化会饱和或欠饱和。
    _SCORE_MAX = _get_score_max()

    # 计算各子评分原始值
    raw = {
        "ma": _score_ma(ma.get("alignment", ""), type_w, adj, alignment_scores),
        "macd": _score_macd(macd, type_w, adj),
        "kdj": _score_kdj(kdj, type_w, adj, vol_signal),
        "boll": _score_boll(boll, type_w),
        "rsi": _score_rsi(
            rsi_data,
            type_w,
            vol_signal,
            market_state=market_state,
            ma_alignment=ma.get("alignment", ""),
            macd_bottom_divergence=macd.get("divergence") == "底背离(看涨)",
        ),
        "volume": _score_volume(vol, type_w),
        "pattern": _score_patterns(patterns, type_w, adj),
        "chan": _score_chan(features.get("chan_theory") or {}, type_w, adj),
        "local": _score_local(features.get("local_patterns") or {}),
        "limit": _score_limit(features.get("limit_analysis"), type_w, adj),
        "chip": _score_chip(features.get("chip") or {}, type_w),
        # 估值因子评分（0-100），None 时用中性 50（与下游 max_val=100 兼容）。
        # 修复：原 `or 50` 会把真实 0 分（高估值/亏损无增长股）误当缺数据抬成中性。
        "valuation": (features.get("valuation_score") if features.get("valuation_score") is not None else 50),
    }

    # 市场宽度惩罚（徐翔、赵老哥、养家建议）
    breadth_penalty = 0
    if market_breadth:
        limit_up = market_breadth.get("limit_up_count", 0)
        limit_down = market_breadth.get("limit_down_count", 0)
        continuous_height = market_breadth.get("continuous_limit_height", 0)

        # 退潮期惩罚：涨停家数<20家
        if limit_up < 20 and limit_up > 0:
            breadth_penalty += 5

        # 冰点期惩罚：跌停>50家
        if limit_down > 50:
            breadth_penalty += 10

        # 接力生态恶化惩罚：连板高度<2板
        if continuous_height <= 2 and continuous_height > 0:
            breadth_penalty += 3

    # 归一化各子评分到 [0, 100]
    # chip / local / limit 允许负分，按 (val - min) / (max - min) * 100 归一化
    normalized = {}
    for key, val in raw.items():
        max_val = _SCORE_MAX[key]
        if key in ("local", "limit", "chip", "chan"):
            # v1.27.0 修复：可正可负的子项用**以 raw=0 为中性锚点**的分段线性映射，
            # 消除"真实利好反而低于无信号"的倒挂。
            # 原实现：raw==0 走"无信号=中性 50"特例，raw>0 走连续映射
            # (val-min)/(max-min)*100——两套口径的中性点不一致：
            #   limit 量程 [-3,15]：raw=5(首板) → 44.4 < 无信号 50
            #   chip  量程 [-5,10]：raw=2(融资净买入) → 46.7 < 无信号 50
            # 即"明确利好"让综合分低于"完全没信号"的股票。
            # 现在：负半区 [min,0] → [0,50]，正半区 [0,max] → [50,100]，
            # raw=0 恒为 50（与无信号特例一致），且整条曲线单调。
            neg_span = _SCORE_NEGATIVE_MIN.get(key, 0)  # 负向下限的绝对值
            if neg_span > 0:
                if val <= 0:
                    normalized[key] = clamp(50.0 + val / neg_span * 50.0, 0, 100)
                else:
                    normalized[key] = clamp(50.0 + val / max_val * 50.0, 0, 100)
            else:
                normalized[key] = clamp(50.0 + val / max_val * 50.0, 0, 100)
        elif key in _NEUTRAL_KEYS and val == 0:
            # H2: 可选模块"无信号"（未计算/数据不足/无信号）→ 中性 50，
            # 避免缺失被当作看空信号（原 0/16.7/33.3 地板分）。
            normalized[key] = 50.0
        else:
            normalized[key] = clamp(val / max_val * 100, 0, 100) if max_val > 0 else 0

    # 加权平均：score = sum(normalized_i × weight_i) / sum(weight_i)
    total_weight = sum(type_w.values())
    if total_weight > 0:
        score = sum(normalized[k] * type_w.get(k, 1.0) for k in normalized) / total_weight
    else:
        score = sum(normalized.values()) / len(normalized)

    # 应用市场宽度惩罚（按比例扣分，保持 0-100 范围）
    score = clamp(score - breadth_penalty, 0, 100)

    if score >= 80:
        grade = "强烈看多"
    elif score >= 75:
        grade = "偏多(强)"  # 模糊区间：75-80
    elif score >= 60:
        grade = "偏多"
    elif score >= 55:
        grade = "中性(偏多)"  # 模糊区间：55-65
    elif score >= 40:
        grade = "中性"
    elif score >= 35:
        grade = "中性(偏空)"  # 模糊区间：35-45
    elif score >= 20:
        grade = "偏空"
    elif score >= 15:
        grade = "偏空(强)"  # 模糊区间：15-25
    else:
        grade = "强烈看空"

    buy_signals, sell_signals, structured_signals = _generate_signals(features, market_breadth)

    return {
        "score": round(score, 1),
        "grade": grade,
        "buy_signals": buy_signals,
        "sell_signals": sell_signals,
        "structured_signals": structured_signals,
    }


def detect_market_environment(index_quote=None, recent_quotes=None, index_kline=None):
    """
    检测当前技术市场环境（强势/弱势/震荡/冰点/亢奋）。

    市场状态判定统一委托 experts.market_detector.detect_market_state（唯一权威），
    词汇映射为技术分析口径（强势/弱势）；保留多日窗口均值 + 换手率补充信号。

    Args:
        index_quote: 大盘指数行情 dict（可选）
        recent_quotes: 近期大盘行情列表（可选，用于多日均值判断）
        index_kline: 大盘 K 线特征 dict（可选，{ma20, volumes}）。
            传入后 detect_market_state 走 MA20/量比判定而非单日涨跌幅
            fallback；无宽度数据时按退化规则（仅 MA20+量比）判定。

    Returns:
        {
            "state": "强势"|"弱势"|"震荡"|"冰点"|"亢奋",
            "confidence": "高"|"中"|"低",
            "signals": [...],
            "weight_adjustments": {...},
            # 仅在 experts 不可导入的降级路径出现：
            "degraded": ["market_detector_import"],
        }
    """
    state = "震荡"
    confidence = "低"
    signals = []

    # P0-1（docs/code-review-2026-11-30.md §5）：市场状态唯一权威实现在项目根
    # `experts/`。以 `python3 scripts/x.py` 启动时 sys.path[0] 只含 scripts/，
    # 入口未注入项目根会让这里 ImportError；旧实现由业务层静默吞掉 → 市场环境
    # 恒回退"震荡"、评分偏移且 data_quality=ok。现在导入失败必须显性降级：
    # 返回 `degraded` 标记 + 可见信号，由调用方写入 data_warnings/data_quality。
    try:
        from experts.market_detector import detect_market_state as _detect
    except ImportError as exc:
        log_silent_fallback("technical.scoring.detect_market_environment", exc)
        signals.append("市场环境判定降级（experts 不可用）")
        return {
            "state": "震荡",
            "confidence": "低",
            "signals": signals,
            "weight_adjustments": _market_weight_adjustments("震荡"),
            "degraded": ["market_detector_import"],
        }

    # M4: 空 dict 或缺失 price 的行情视为无效（不视为"窄幅"，掩盖数据缺失）
    has_quote = bool(index_quote and isinstance(index_quote, dict) and to_float(index_quote.get("price")) > 0)

    # 无行情数据：直接默认（不跑统一判定）
    if not has_quote:
        signals.append("大盘数据缺失，默认震荡")
        adjustments = _market_weight_adjustments("震荡")
        return {
            "state": "震荡",
            "confidence": "低",
            "signals": signals,
            "weight_adjustments": adjustments,
        }

    # 1. 统一判定：委托 market_detector（有 kline 走 MA20/量比，否则涨跌幅 fallback）
    base = _detect(index_quote=index_quote, kline_data=index_kline, allow_price_fallback=True)
    base_state = base["state"]
    signals.append(f"市场状态: {base_state}（{base['reason']}）")

    # 2. 词汇映射到技术口径
    state_map = {
        "牛市": "强势",
        "熊市": "弱势",
        "防御型": "弱势",
        "震荡": "震荡",
        "冰点": "冰点",
        "亢奋": "亢奋",
    }
    state = state_map.get(base_state, "震荡")
    confidence = "高" if base_state in ("冰点", "亢奋") else "中"

    # 3. 多日窗口均值 + 换手率补充信号
    # review §4.3-3（P3）：删除原恒真 if True: 与双重不可达 else
    # （has_quote 为假已在上方 762-773 提前 return），仅保留原 True 分支。
    change_pct = to_float(index_quote.get("change_pct"))
    turnover = to_float(index_quote.get("turnover"))
    has_multi_day = bool(recent_quotes and len(recent_quotes) > 1)

    if has_multi_day:
        recent_changes = [to_float(q.get("change_pct")) for q in recent_quotes]
        # v1.27.0 修复：换手率只按**有值的样本**求均值。
        # 原实现对全部样本（含无换手率的）求均值 → 有值时也被稀释到
        # 阈值以下（0.57%/5 天 → 0.114%），"高换手率/极度缩量"永不触发。
        # 无任何换手率样本时 avg_turnover 保持 0（不参与判定）。
        _to_values = [to_float(q.get("turnover")) for q in recent_quotes]
        _to_values = [v for v in _to_values if v > 0]
        avg_change = sum(recent_changes) / len(recent_changes)
        avg_turnover = sum(_to_values) / len(_to_values) if _to_values else 0.0
        window_days = len(recent_quotes)
        signals.append(f"近{window_days}日均涨跌{avg_change:.2f}%")
        # v1.27.0 修复：多日窗口**不得覆盖** market_detector 的权威判定。
        # market_detector 的判定层级是：市场宽度 > K线 MA20/量比 > 单日涨跌幅。
        # 原实现无条件用多日均值改写 state——指数在 MA20 下方且量能萎缩
        # （权威判定=熊市）时，仅因近 5 日均涨 0.6% 就被翻成"强势"，
        # 权重随之从"弱势"调到"强势"，与判定完全相反；
        # 同时 signals 里两条矛盾结论并存，报告只渲染最终 state，矛盾被隐藏。
        # 现在只在**单日涨跌幅 fallback**（无 kline 数据）这一最弱路径下
        # 用多日窗口修正状态——此时多日均值确实比单日噪声更可信。
        if index_kline:
            # 有 K 线数据：保持 market_detector 的权威判定，仅记录均值信号
            if avg_change > 1.5:
                signals.append(f"持续上涨(均值{avg_change:.1f}%)")
            elif avg_change < -1.5:
                signals.append(f"持续下跌(均值{avg_change:.1f}%)")
            elif avg_change > 0.5:
                signals.append(f"温和上涨(均值{avg_change:.1f}%)")
            elif avg_change < -0.5:
                signals.append(f"温和下跌(均值{avg_change:.1f}%)")
            else:
                signals.append(f"窄幅震荡(均值{avg_change:.1f}%)")
        elif avg_change > 1.5:
            state = "强势"
            confidence = "高" if avg_change > 2.5 else "中"
            signals.append(f"持续上涨(均值{avg_change:.1f}%)")
        elif avg_change < -1.5:
            state = "弱势"
            confidence = "高" if avg_change < -2.5 else "中"
            signals.append(f"持续下跌(均值{avg_change:.1f}%)")
        elif avg_change > 0.5:
            state = "强势"
            confidence = "低"
            signals.append(f"温和上涨(均值{avg_change:.1f}%)")
        elif avg_change < -0.5:
            state = "弱势"
            confidence = "低"
            signals.append(f"温和下跌(均值{avg_change:.1f}%)")
        else:
            signals.append(f"窄幅震荡(均值{avg_change:.1f}%)")
    else:
        avg_turnover = turnover
        if change_pct > 2.5:
            signals.append(f"当日大涨{change_pct:.1f}%（趋势待确认）")
            confidence = "中"
        elif change_pct > 2:
            signals.append(f"当日大涨{change_pct:.1f}%")
            confidence = "中"
        elif change_pct < -2.5:
            signals.append(f"当日大跌{change_pct:.1f}%（趋势待确认）")
            confidence = "中"
        elif change_pct < -2:
            signals.append(f"当日大跌{change_pct:.1f}%")
            confidence = "中"
        elif change_pct > 0.5:
            signals.append(f"温和上涨(均值{change_pct:.1f}%)")
            confidence = "低"
        elif change_pct < -0.5:
            signals.append(f"温和下跌(均值{change_pct:.1f}%)")
            confidence = "低"
        elif -0.5 <= change_pct <= 0.5:
            signals.append(f"窄幅震荡(均值{change_pct:.1f}%)")
            confidence = "低"

    # 换手率信号：仅当有真实数据时判断（避免 0 值误触发冰点）
    if avg_turnover > 0:
        if avg_turnover > 5:
            signals.append("高换手率")
            if state == "强势":
                state = "亢奋"
                signals.append("亢奋信号")
        elif avg_turnover < 0.5:
            signals.append("极度缩量")
            if state in ("弱势", "震荡"):
                state = "冰点"
                signals.append("冰点信号")

    # 市场 -> 信号权重调整
    adjustments = _market_weight_adjustments(state)

    return {
        "state": state,
        "confidence": confidence,
        "signals": signals,
        "weight_adjustments": adjustments,
    }


def _market_weight_adjustments(state):
    """市场环境 → 信号权重因子。v1.3.2：从 config/scoring.yaml::market_weights 加载。"""
    cfg = _scoring_config("market_weights") or {}
    if state in cfg:
        return cfg[state]
    return _MARKET_WEIGHT_ADJUSTMENTS_DEFAULT.get(state, _MARKET_WEIGHT_ADJUSTMENTS_DEFAULT["震荡"])


_ALIGNMENT_SCORES_DEFAULT = {
    "多头排列": 20,
    "交叉震荡": 12,
    "空头排列": 3,
    "数据不足": 7,
}


_MARKET_WEIGHT_ADJUSTMENTS_DEFAULT = {
    "强势": {
        "bullish_bias": 1.3,
        "trend_following": 1.4,
        "breakout": 1.3,
        "divergence_bottom": 0.5,
        "buy_point_1": 0.5,
        "buy_point_3": 1.3,
        "overbought": 0.8,
        "desc": "强势：趋势跟随加权，底背离/一买降权",
    },
    "弱势": {
        "bullish_bias": 1.5,
        "trend_following": 0.6,
        "breakout": 0.6,
        "divergence_bottom": 1.5,
        "buy_point_1": 1.5,
        "buy_point_3": 0.5,
        "overbought": 1.3,
        "desc": "弱势：反转信号加权，追涨信号降权",
    },
    "震荡": {
        "bullish_bias": 1.0,
        "trend_following": 0.8,
        "breakout": 0.8,
        "divergence_bottom": 1.2,
        "buy_point_1": 1.1,
        "buy_point_3": 1.2,
        "overbought": 1.0,
        "desc": "震荡：反转+区间交易加权，趋势信号降权",
    },
    "冰点": {
        "bullish_bias": 1.8,
        "trend_following": 0.3,
        "breakout": 0.4,
        "divergence_bottom": 1.8,
        "buy_point_1": 2.0,
        "buy_point_3": 0.3,
        "overbought": 1.5,
        "desc": "冰点：极度超卖反转加权，趋势信号大幅降权",
    },
    "亢奋": {
        "bullish_bias": 0.6,
        "trend_following": 0.5,
        "breakout": 0.5,
        "divergence_bottom": 0.4,
        "buy_point_1": 0.3,
        "buy_point_3": 0.5,
        "overbought": 0.3,
        "desc": "亢奋：全面保守，警惕反转",
    },
}
