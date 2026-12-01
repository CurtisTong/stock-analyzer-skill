"""
买卖信号汇总。
依赖 config（RSI 阈值，唯一事实源）。
"""

from config.rsi import get_rsi_config

_LIMIT_UP_RETREAT = 20  # 涨停家数<20 判为退潮
_LIMIT_DOWN_FREEZING = 50  # 跌停>50 判为冰点
_CONTINUOUS_HEIGHT_LOW = 2  # 连板高度<=2 判为接力生态恶化


def _signal_limit_up_down(limit_up, limit_down):
    """涨停家数/跌停家数信号。

    Returns:
        dict: {signal_name: signal_desc} 或空 dict
    """
    signals = {}
    # 退潮期信号（徐翔建议：涨停家数<20家）
    if limit_up < _LIMIT_UP_RETREAT and limit_up > 0:
        signals["退潮"] = f"市场退潮(涨停{limit_up}家<20)"
    # 冰点期信号（养家建议：跌停>50家）
    if limit_down > _LIMIT_DOWN_FREEZING:
        signals["冰点"] = f"市场冰点(跌停{limit_down}家)"
    return signals


def _signal_continuous_height(continuous_height):
    """连板高度信号。

    Returns:
        dict: {signal_name: signal_desc} 或空 dict
    """
    signals = {}
    # 接力生态恶化（赵老哥建议：连板高度<2板）
    if continuous_height <= _CONTINUOUS_HEIGHT_LOW and continuous_height > 0:
        signals["接力恶化"] = f"接力生态恶化(连板{continuous_height}板)"
    return signals


def _signal_advance_decline(up_ratio):
    """涨跌比信号。

    Returns:
        dict: {signal_name: signal_desc} 或空 dict
    """
    signals = {}
    if up_ratio > 2:
        signals["普涨"] = f"市场普涨(涨跌比{up_ratio})"
    return signals


def _generate_signals(features, market_breadth=None):
    """汇总买卖信号。

    Args:
        features: 技术指标特征
        market_breadth: 市场宽度数据（可选）
    """
    buy, sell = [], []
    ma = features.get("ma_system", {})
    macd = features.get("macd") or {}
    kdj = features.get("kdj") or {}
    boll = features.get("bollinger") or {}
    rsi_data = features.get("rsi") or {}
    rsi_signal_cfg = get_rsi_config()["signal"]
    rsi_buy_threshold = rsi_signal_cfg["buy_candidate"]
    rsi_sell_threshold = rsi_signal_cfg["sell_candidate"]
    rsi_value = rsi_data.get("rsi", 50)
    rsi_bottom_divergence = rsi_data.get("divergence") == "底背离(看涨)"
    rsi_top_divergence = rsi_data.get("divergence") == "顶背离(风险提示)"
    rsi_trend_pullback = bool(rsi_data.get("trend_pullback"))
    rsi_vol_bucket = rsi_data.get("volatility_bucket")
    rsi_low_vol = rsi_vol_bucket == "low"
    rsi_distortion = rsi_data.get("distortion") or {}
    # §5.1/§5.5：连续同向板（persistent）**或** RSI 触 100/0（extreme）都属于情绪极端，
    # 两者都要抑制反转信号。旧实现只消费 persistent，extreme 成了死字段——RSI 极端但
    # 无连板时仍会输出"RSI超卖/超买"反转信号，与技术报告的失真警告自相矛盾。
    rsi_distorted = bool(rsi_distortion.get("persistent")) or bool(rsi_distortion.get("extreme"))
    rsi_quality = rsi_data.get("quality") or {}
    rsi_quality_degraded = list(rsi_quality.get("degraded") or [])
    rsi_oversold_confirmed = rsi_value < rsi_buy_threshold and (rsi_bottom_divergence or rsi_trend_pullback)
    vol = features.get("volume") or {}
    vol_price = vol.get("volume_price", "")
    vol_vp = vol.get("volume_price_signal", 0)
    divergence = macd.get("divergence", "")

    # 趋势判断（用于过滤虚假超卖信号）
    wave = features.get("wave", "")
    ma_alignment = ma.get("alignment", "")
    is_downtrend = "下跌" in wave or ma_alignment == "空头排列" or (vol_vp == -1 and "出货" in vol_price)

    # 缩量信号（作手新一建议：缩量下跌>放量下跌）
    shrink_signal = vol.get("shrink_signal", 0)
    shrink_desc = vol.get("shrink_desc", "")

    # 市场宽度信号（徐翔、赵老哥、养家建议）
    # v1.31.0：整体失败时 up_ratio 为 None（不可用），跳过涨跌比信号而非崩溃/误判
    if market_breadth:
        limit_up = market_breadth.get("limit_up_count", 0)
        limit_down = market_breadth.get("limit_down_count", 0)
        continuous_height = market_breadth.get("continuous_limit_height", 0)
        up_ratio = market_breadth.get("up_ratio")

        # 涨停/跌停信号
        for desc in _signal_limit_up_down(limit_up, limit_down).values():
            sell.append(desc)

        # 连板高度信号
        for desc in _signal_continuous_height(continuous_height).values():
            sell.append(desc)

        # 涨跌比信号（None=宽度不可用，无方向信号）
        if up_ratio is not None:
            for desc in _signal_advance_decline(up_ratio).values():
                buy.append(desc)

    # 买入信号
    if macd.get("signal") == 1:
        buy.append("MACD金叉")
    if divergence == "底背离(看涨)":
        buy.append("MACD底背离")
    # KDJ超卖金叉：下跌趋势中降级为"待确认"；钝化时信号暂停参考
    kdj_signal = kdj.get("signal", "")
    if not kdj.get("钝化") and "金叉" in kdj_signal and "超卖" in kdj_signal:
        if is_downtrend:
            buy.append("KDJ超卖区金叉(待确认-下跌趋势)")
        else:
            buy.append("KDJ超卖区金叉")
    # T8-a(P2)：中性区金叉与结构化字段 kdj_golden_cross 语义对齐。
    # 原实现 buy 只认"超卖金叉"，而结构化字段只要"金叉"就为 True，
    # 导致 K 在中性区(20~80)金叉时 buy=[] 但 kdj_golden_cross=True，两层冲突。
    # 保留字段名与返回结构不变，补一条弱参考买点使两层一致；
    # "金叉+超买"不属于中性区，仍由卖出侧按超买口径处理。
    if (not kdj.get("钝化") and "金叉" in kdj_signal
            and "超卖" not in kdj_signal and "超买" not in kdj_signal):
        buy.append("KDJ金叉(中性区,参考弱)")
    if boll.get("position", 0.5) < 0.2 and "收窄" in boll.get("bandwidth_desc", ""):
        # 回测落地：低波动股极度收窄无变盘放大（茅台/招行 3.4% vs 宁德 10.3%），
        # 低波动时降级标注，避免把低波动收窄当强变盘信号
        if boll.get("low_vol_squeeze"):
            buy.append("BOLL下轨+收窄(低波动,变盘参考弱)")
        else:
            buy.append("BOLL下轨+收窄(变盘)")
    # RSI：P1 起不再把"超卖"单独当买入信号——
    # 底背离/趋势回调作为独立确认项；超卖仅作"需确认"候选；顶背离不作卖出。
    if rsi_bottom_divergence:
        buy.append("RSI底背离(辅助确认)")
    if rsi_trend_pullback:
        buy.append("RSI趋势回调(需T+1确认)")
    if rsi_value < rsi_buy_threshold and not rsi_distorted:
        if rsi_low_vol:
            buy.append(f"RSI超卖({rsi_value})-低波不适用反转")
        elif is_downtrend:
            buy.append(f"RSI超卖({rsi_value})-下跌趋势待确认")
        else:
            buy.append(f"RSI超卖({rsi_value},需确认)")
    if vol_vp == 1 and "放量上涨" in vol_price:
        buy.append("放量上涨(资金介入)")
    # 连续缩量信号（作手新一建议）
    if shrink_signal == 1 and "连续缩量" in shrink_desc:
        buy.append("连续缩量(抛压减轻)")
    # 均线止跌买点（第二类买点：不再新低+站上5日线 / 回踩20日线不破）
    ma_stop = features.get("ma_stop_buy") or {}
    if ma_stop.get("signal") == 1:
        buy.append(f"均线止跌({ma_stop.get('type')})")

    # 趋势警告：当存在出货信号时，超卖信号不可靠
    if is_downtrend and (rsi_data.get("rsi", 50) < rsi_buy_threshold or "超卖" in kdj.get("signal", "")):
        sell.append("⚠️下跌趋势中超卖信号失效")

    # 失真/数据质量警告（P1 §5.5：必须显式，不能静默）
    if rsi_distorted:
        streak = max(int(rsi_distortion.get("limit_up_streak", 0)), int(rsi_distortion.get("limit_down_streak", 0)))
        if streak >= 2:
            sell.append(f"⚠️连续涨跌停失真({streak}连板)，RSI 反转信号不可靠")
        else:
            sell.append("⚠️RSI 极端值失真(触及 100/0)，反转信号不可靠")
    if "raw_adjust" in rsi_quality_degraded:
        sell.append("⚠️复权数据降级，RSI 结论可信度下降")
    if "suspension_gap" in rsi_quality_degraded:
        sell.append("⚠️停牌/缺失交易日缺口，RSI 可能含复牌跳空")

    # 缠论买卖点信号
    chan_data = features.get("chan_theory") or {}
    if chan_data.get("valid"):
        maidain = chan_data.get("maidian", {})
        for bp in maidain.get("buy_points", []):
            buy.append(f"缠论{bp['type']}")
        for sp in maidain.get("sell_points", []):
            sell.append(f"缠论{sp['type']}")
        beichi = chan_data.get("beichi", {})
        # v1.27.0 修复：背驰方向改用结构化字段判定，不再依赖 summary 字符串匹配。
        # 原实现 `"盘整背驰" in summary` 会把**看跌**的盘整背驰当作看涨底背驰
        # 输出买入信号，且 elif 分支（顶背驰卖出信号）永远不可达。
        trend_beichi = beichi.get("trend_beichi")
        if trend_beichi == "底背驰(看涨)":
            buy.append("缠论底背驰")
        elif trend_beichi == "顶背驰(看跌)":
            sell.append("缠论顶背驰")
        for rb in beichi.get("range_beichi", []):
            rbt = rb.get("type", "")
            if "看涨" in rbt:
                buy.append("缠论底背驰(盘整)")
            elif "看跌" in rbt:
                sell.append("缠论顶背驰(盘整)")

    # 本土战法信号：同一形态多次触发（不同日期）只报最近一次，避免重复噪音。
    # patterns 已按 idx 升序（最新在后），dict 覆盖天然保留最后一例。
    local_patterns = features.get("local_patterns") or {}
    latest_bullish: dict = {}
    latest_bearish: dict = {}
    for lp in local_patterns.get("patterns", []):
        if lp["type"] == "看涨":
            latest_bullish[lp["name"]] = lp
        elif lp["type"] == "看跌":
            latest_bearish[lp["name"]] = lp
    buy.extend(latest_bullish.keys())
    sell.extend(latest_bearish.keys())

    # 估值信号（反追涨杀跌核心机制）
    valuation = features.get("valuation") or {}
    pe = valuation.get("pe", 0)
    pb = valuation.get("pb", 0)
    pe_pct = valuation.get("pe_percentile", 50)  # PE 行业相对分位（0-100）
    peg = valuation.get("peg", 0)

    if pe > 0:
        # 估值底信号：PE 行业低位 + PB 低位 → 价值区间
        if pe_pct <= 20 and 0 < pb <= 2:
            buy.append(f"估值底(PE行业{pe_pct:.0f}%分位,PB={pb:.1f})")
        elif pe_pct <= 30:
            buy.append(f"估值偏低(PE行业{pe_pct:.0f}%分位)")
        # 估值顶信号：PE 行业高位 → 高估风险
        if pe_pct >= 80:
            sell.append(f"估值顶(PE行业{pe_pct:.0f}%分位)")
        elif pe_pct >= 65 and peg > 2.5:
            sell.append(f"估值偏高(PE行业{pe_pct:.0f}%分位,PEG={peg:.1f})")

    # 卖出信号
    if macd.get("signal") == -1:
        sell.append("MACD死叉")
    if divergence == "顶背离(看跌)":
        sell.append("MACD顶背离")
    # KDJ 死叉/超买：钝化时信号暂停参考（与报告层"钝化中超买超卖暂停"一致）
    if not kdj.get("钝化") and ("死叉" in kdj.get("signal", "") or "超买" in kdj.get("signal", "")):
        sell.append(f"KDJ{kdj.get('signal')}")
    if boll.get("position", 0.5) > 0.8:
        sell.append("BOLL触及上轨")
    # P1：RSI>70 不再进卖出列表（E1 证明中期无效；仅弱势 1 日避险，交报告层提示）
    if vol_vp == -1 and "出货" in vol_price:
        sell.append("放量下跌(主力出货)")
    # 竹节法卖点（最高价未新高->减仓 / 最低价创新低->清仓）
    bamboo = features.get("bamboo") or {}
    if bamboo.get("signal", 0) == -2:
        sell.append("竹节转势(清仓信号)")
    elif bamboo.get("signal", 0) == -1:
        sell.append("竹节走弱(减仓信号)")

    # 结构化信号（与字符串信号并行输出，供程序化消费）
    # 消费者可逐步从字符串子串判断迁移到结构化字段
    # 钝化时 KDJ 信号整体暂停参考，结构化字段与字符串信号保持一致
    kdj_dunhua = bool(kdj.get("钝化"))
    structured = {
        "macd_golden_cross": macd.get("signal") == 1,
        "macd_death_cross": macd.get("signal") == -1,
        "macd_bottom_divergence": divergence == "底背离(看涨)",
        "macd_top_divergence": divergence == "顶背离(看跌)",
        "kdj_golden_cross": not kdj_dunhua and "金叉" in kdj.get("signal", ""),
        "kdj_death_cross": not kdj_dunhua and "死叉" in kdj.get("signal", ""),
        "kdj_oversold": not kdj_dunhua and "超卖" in kdj.get("signal", ""),
        "kdj_overbought": not kdj_dunhua and "超买" in kdj.get("signal", ""),
        "boll_lower_band": boll.get("position", 0.5) < 0.2,
        "boll_upper_band": boll.get("position", 0.5) > 0.8,
        "rsi_oversold": rsi_value < rsi_buy_threshold,
        "rsi_oversold_suppressed": rsi_value < rsi_buy_threshold and rsi_distorted,
        "rsi_overbought": rsi_value > rsi_sell_threshold,
        "rsi_oversold_confirmed": rsi_oversold_confirmed,
        "rsi_bottom_divergence": rsi_bottom_divergence,
        "rsi_top_divergence": rsi_top_divergence,
        "rsi_trend_pullback": rsi_trend_pullback,
        "rsi_volatility_bucket": rsi_vol_bucket,
        # 两个字段分别报告原始标记（诊断用），合并后的抑制结论用 rsi_distorted 表示
        "rsi_distortion_persistent": bool(rsi_distortion.get("persistent")),
        "rsi_distortion_extreme": bool(rsi_distortion.get("extreme")),
        "rsi_distorted": rsi_distorted,
        "rsi_quality_degraded": rsi_quality_degraded,
        "volume_inflow": vol_vp == 1 and "放量上涨" in vol_price,
        "volume_outflow": vol_vp == -1 and "出货" in vol_price,
        "is_downtrend": is_downtrend,
        "ma_stop_buy": (features.get("ma_stop_buy") or {}).get("signal", 0) == 1,
        "bamboo_weak": (features.get("bamboo") or {}).get("signal", 0) == -1,
        "bamboo_reversal": (features.get("bamboo") or {}).get("signal", 0) == -2,
    }

    return buy, sell, structured
