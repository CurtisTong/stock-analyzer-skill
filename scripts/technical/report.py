"""
报告渲染。
"""

from .factions import support_broken


def _fmt(val, default="-"):
    return str(val) if val is not None else default


def _render_header(meta):
    """渲染报告头部。"""
    lines = []
    lines.append("═" * 72)
    lines.append(
        f"  {meta['name']} ({meta['code']})  现价: {meta['price']}  "
        f"涨跌: {meta['change_pct']}%  板块: {meta['board']}  时间: {meta['timestamp']}"
    )
    lines.append("═" * 72)
    return lines


def _support_label(sr, meta):
    level = sr.get("nearest_support")
    if support_broken(level, meta.get("price_num")):
        return f"{level}（已破位，转为阻力）"
    return _fmt(level)


def _render_score_section(features, score, meta):
    """渲染综合评分段落。"""
    sr = features.get("support_resistance") or {}
    lines = []
    lines.append(f"\n## 综合评分: {score['score']}/100 -- {score['grade']}")
    if score["buy_signals"]:
        lines.append(f"  买入信号: {', '.join(score['buy_signals'])}")
    if score["sell_signals"]:
        lines.append(f"  卖出信号: {', '.join(score['sell_signals'])}")
    if sr.get("nearest_support"):
        lines.append(f"  关键支撑: {_support_label(sr, meta)}  关键阻力: {sr.get('nearest_resistance', '-')}")
    return lines


def _render_ma_section(ma):
    """渲染均线段落。"""
    lines = []
    lines.append("\n## 均线系统")
    ma_parts = []
    for p in [5, 10, 20, 60, 120, 250]:
        v = ma.get(f"ma{p}")
        if v is not None:
            ma_parts.append(f"MA{p}: {v}")
    lines.append(f"  {', '.join(ma_parts)}")
    lines.append(f"  排列: {ma.get('alignment', '-')}  |  粘合度: {ma.get('convergence_desc', '-')}")
    return lines


def _render_macd_section(macd):
    """渲染 MACD 段落。"""
    lines = []
    lines.append("\n## MACD")
    lines.append(f"  DIF: {_fmt(macd.get('dif'))}  DEA: {_fmt(macd.get('dea'))}  BAR: {_fmt(macd.get('macd_bar'))}")
    lines.append(f"  信号: {macd.get('signal_desc', '-')}  |  柱趋势: {macd.get('bar_trend', '-')}")
    if macd.get("divergence"):
        lines.append(f"  背离: **{macd['divergence']}**")
    return lines


def _render_kdj_section(kdj):
    """渲染 KDJ 段落。"""
    lines = []
    lines.append("\n## KDJ")
    lines.append(f"  K: {_fmt(kdj.get('k'))}  D: {_fmt(kdj.get('d'))}  J: {_fmt(kdj.get('j'))}")
    lines.append(f"  信号: {kdj.get('signal', '-')}")
    if kdj.get("钝化"):
        lines.append("  ⚠ KDJ钝化中，超买超卖信号暂停参考")
    return lines


def _render_boll_section(boll):
    """渲染 BOLL 段落。"""
    lines = []
    lines.append("\n## BOLL")
    lines.append(f"  上轨: {_fmt(boll.get('upper'))}  中轨: {_fmt(boll.get('mid'))}  下轨: {_fmt(boll.get('lower'))}")
    lines.append(f"  带宽: {boll.get('bandwidth_desc', '-')}  |  价格: {boll.get('position_desc', '-')}")
    return lines


def _render_rsi_section(rsi_data):
    """渲染 RSI 段落（P1：补背离/趋势回调/多周期上下文/数据质量）。"""
    lines = []
    lines.append("\n## RSI")
    zone = rsi_data.get("zone_desc", "")
    rsi_val = rsi_data.get("rsi", 50)
    multi = []
    for p in (6, 12, 24):
        v = rsi_data.get(f"rsi{p}")
        multi.append(f"{p}: {v if v is not None else '-'}")
    lines.append(f"  RSI-14: {rsi_val} ({zone})   |   {', '.join(multi)}")
    if rsi_data.get("divergence"):
        meta = rsi_data.get("divergence_meta") or {}
        lines.append(f"  背离: **{rsi_data['divergence']}**（确认延迟 {meta.get('lag', '-')} 根，非重绘）")
    if rsi_data.get("trend_pullback"):
        lines.append("  趋势回调: 是（RSI 弱势区 + MA5>MA20，需 T+1 入场确认）")
    distortion = rsi_data.get("distortion") or {}
    if distortion.get("persistent"):
        up_streak = int(distortion.get("limit_up_streak", 0))
        down_streak = int(distortion.get("limit_down_streak", 0))
        kind = "涨停" if up_streak >= down_streak else "跌停"
        lines.append(f"  ⚠️ 连续{kind} {max(up_streak, down_streak)} 根：情绪/流动性失真，勿据此判超买超卖")
    multi_desc = {
        "multi_oversold": "多周期超卖（仅 1–5 日短线参考）",
        "multi_overbought": "多周期超买（仅提示不追高，不作卖出）",
    }.get(rsi_data.get("multi_period", ""))
    if multi_desc:
        lines.append(f"  多周期: {multi_desc}")
    quality = rsi_data.get("quality") or {}
    degraded = quality.get("degraded") or []
    if quality.get("suspended"):
        lines.append(f"  ⚠️ 停牌/缺失交易日: {quality.get('gap_days', 0)} 个（复牌跳空会影响 RSI，按可用 K 线计算）")
    if degraded:
        lines.append(f"  ⚠️ 数据质量: {', '.join(degraded)}（结论可信度下降）")
    elif quality.get("warmup") == "insufficient":
        lines.append("  ⚠️ RSI 预热不足（<120 根），与第三方平台可能不一致")
    return lines


def _render_volume_section(vol):
    """渲染量能段落。"""
    lines = []
    lines.append("\n## 成交量")
    lines.append(f"  量比: {_fmt(vol.get('volume_ratio'))} ({vol.get('volume_ratio_desc', '-')})")
    lines.append(f"  量价: {vol.get('volume_price', '-')}")
    if vol.get("obv_divergence"):
        lines.append(f"  OBV: {vol['obv_divergence']}")
    return lines


def _render_candlestick_section(patterns):
    """渲染 K 线形态段落。"""
    lines = []
    if patterns:
        lines.append("\n## K线形态")
        for p in patterns:
            lines.append(f"  {p['position']} [{p['date']}] {p['type']}")
    else:
        lines.append("\n## K线形态\n  (无明显形态)")
    return lines


def _render_classification_section(features):
    """渲染个股分类段落。"""
    classification = features.get("classification")
    if not classification:
        return []
    lines = []
    lines.append("\n## 个股分类")
    lines.append(f"  类型: {classification['type']} (置信度: {classification['confidence']})")
    if classification.get("reasons"):
        lines.append(f"  依据: {'; '.join(classification['reasons'])}")
    if classification.get("priority_indicators"):
        lines.append(f"  推荐指标: {', '.join(classification['priority_indicators'])}")
    return lines


def _render_chan_section(features):
    """渲染缠论分析段落。"""
    chan = features.get("chan_theory") or {}
    if not chan.get("valid"):
        return []
    lines = []
    lines.append("\n## 缠论分析")
    lines.append(
        f"  处理后K线: {chan.get('merged_count', '-')}/{chan.get('original_count', '-')}"
        f" (合并率{chan.get('merge_ratio_pct', '-')}%)"
    )
    lines.append(
        f"  分型: {chan.get('fenxing_count', 0)} (顶{chan.get('top_fenxing', 0)}/底{chan.get('bottom_fenxing', 0)})"
        f"  →  笔: {chan.get('bi_count', 0)} (↑{chan.get('up_bi', 0)} ↓{chan.get('down_bi', 0)})"
        f"  →  线段: {chan.get('xianduan_count', 0)}"
    )
    zs_list = chan.get("zhongshu_list", [])
    if zs_list:
        zs_desc = "; ".join(f"[{z['zd']}-{z['zg']}]" for z in zs_list[-2:])
        lines.append(f"  中枢({chan.get('zhongshu_count', 0)}): {zs_desc}")
    beichi = chan.get("beichi", {})
    if beichi.get("summary"):
        lines.append(f"  背驰: {beichi['summary']}")
    maidain = chan.get("maidian", {})
    buy_pts = maidain.get("buy_points", [])
    sell_pts = maidain.get("sell_points", [])
    if buy_pts:
        bp_desc = "; ".join(bp["type"] + "(" + bp.get("confidence", "") + ")" for bp in buy_pts)
        lines.append(f"  买点: {bp_desc}")
    if sell_pts:
        sp_desc = "; ".join(sp["type"] + "(" + sp.get("confidence", "") + ")" for sp in sell_pts)
        lines.append(f"  卖点: {sp_desc}")
    if buy_pts and sell_pts:
        # 买卖点并存（如中枢上方宽幅震荡同时满足三买与二卖）：提示信号冲突
        lines.append("  ⚠️ 缠论买卖点并存，多空信号冲突（简化实现的中枢可能偏宽），" "以更高级别走势与止损纪律为准")
    if not buy_pts and not sell_pts:
        lines.append("  买卖点: 当前无明确缠论买卖点")
    lines.append(f"  当前位置: {chan.get('current_position', '-')}")
    return lines


def _render_local_patterns_section(features):
    """渲染 A 股本土战法段落。"""
    local_p = features.get("local_patterns") or {}
    if not local_p.get("patterns") and not local_p:
        return []
    lines = []
    if local_p.get("patterns"):
        lines.append("\n## A股本土战法")
        for lp in local_p["patterns"]:
            icon = "↑" if lp["type"] == "看涨" else "↓"
            lines.append(f"  {icon} {lp['name']} ({lp['confidence']}): {lp['desc']}")
            # 展示量化指标
            metrics = lp.get("metrics", {})
            if metrics:
                vol_ratio = metrics.get("vol_ratio", 0)
                total_decline = metrics.get("total_decline", 0)
                rebound_ratio = metrics.get("rebound_ratio", 0)
                if vol_ratio > 0:
                    detail_parts = []
                    if vol_ratio > 0:
                        detail_parts.append(f"量比{vol_ratio:.1f}x")
                    if total_decline != 0:
                        detail_parts.append(f"跌幅{total_decline:.1f}%")
                    if rebound_ratio > 0:
                        detail_parts.append(f"反弹{rebound_ratio:.0f}%")
                    if detail_parts:
                        lines.append(f"    → {' | '.join(detail_parts)}")
        lines.append(f"  {local_p.get('summary', '')}")
    elif local_p:
        lines.append(f"\n## A股本土战法\n  {local_p.get('summary', '未检测到形态')}")
    return lines


def _render_market_env_section(features):
    """渲染市场环境自适应段落。"""
    market_env = features.get("market_environment") or {}
    if not market_env.get("state") or market_env["state"] == "震荡":
        return []
    lines = []
    lines.append("\n## 市场环境自适应")
    lines.append(f"  市场状态: {market_env['state']} (置信度: {market_env.get('confidence', '-')})")
    adj_info = market_env.get("weight_adjustments", {})
    if adj_info.get("desc"):
        lines.append(f"  权重调整: {adj_info['desc']}")
    return lines


def _render_support_resistance_section(sr, meta):
    """渲染支撑与阻力段落。"""
    lines = []
    lines.append("\n## 支撑与阻力")
    lines.append(f"  {'支撑位':<10} {'来源':<8} {'强度'}")
    for s in sr.get("supports", []):
        status = "（已破位，转为阻力）" if support_broken(s["level"], meta.get("price_num")) else ""
        lines.append(f"  {s['level']:<10} {s['source']:<8} {s['strength']}{status}")
    lines.append(f"  {'阻力位':<10} {'来源':<8} {'强度'}")
    for r in sr.get("resistances", []):
        lines.append(f"  {r['level']:<10} {r['source']:<8} {r['strength']}")
    return lines


def _render_factions_section(features):
    """渲染派别状态段落（段子式"支撑位阵亡名单"的客观版）。"""
    fac = features.get("factions") or {}
    entries = fac.get("entries") or []
    if not entries:
        return []
    lines = []
    lines.append("\n## 派别支撑/阻力状态")
    wave = fac.get("wave_structure")
    if wave:
        lines.append(f"  波浪结构: {wave}")
    lines.append(f"  {'派别':<8} {'点位':<10} {'方向':<6} {'状态':<8} {'来源'}")
    for e in entries:
        kind = "支撑" if e.get("kind") == "support" else "阻力"
        lines.append(f"  {e['faction']:<8} {e['level']:<10} {kind:<6} {e['status']:<8} {e.get('source', '')}")
    fallen = fac.get("fallen_count", 0)
    if fallen:
        lines.append(f"  已跌破支撑 {fallen} 档（段子口径：已阵亡）")
    lines.append("  注: 客观点位与状态标注，不含买卖建议。")
    return lines


def _render_trend_section(features):
    """渲染趋势结构段落。"""
    wave = features.get("wave", "")
    box = features.get("box")
    breakout = features.get("breakout") or {}
    lines = []
    lines.append("\n## 趋势结构")
    lines.append(f"  波浪状态: {wave}")
    if box:
        lines.append(f"  箱体: {box['top']}-{box['bottom']} 震荡 (幅度{box['range_pct']}%, {box['days']}日)")
    if breakout and breakout.get("status", "未突破") != "未突破":
        lines.append(f"  突破: {breakout.get('status')}")
    return lines


def _render_chip_section(features):
    """渲染成本分布（筹码）段落。仅在 --chip 时存在。"""
    chip = features.get("chip_distribution")
    if not chip:
        return []
    lines = ["\n## 成本分布（筹码）"]
    if chip.get("error"):
        lines.append(f"  不可用: {chip['error']}")
        return lines
    main = chip.get("main_cluster")
    rebound = chip.get("rebound_to_main_pct")
    avg_vs = chip.get("price_vs_avg_cost_pct")
    avg_cost = chip.get("avg_cost", "-")
    avg_txt = f"{avg_cost}（现价 {avg_vs:+.1f}%）" if avg_vs is not None else f"{avg_cost}"
    lines.append(f"  平均成本 {avg_txt} | 获利盘 {chip.get('profit_ratio')}% / 套牢盘 {chip.get('trapped_ratio')}%")
    if main:
        band = main.get("band") or ["-", "-"]
        lines.append(
            f"  主密集区 {band[0]}-{band[1]}（峰 {main.get('peak', '-')}，占流通盘 {main.get('mass_pct', '-')}%）"
        )
    else:
        lines.append("  主密集区 无（现价上方无筹码密集区，反弹第一压力=均线）")
    if rebound is None:
        lines.append(f"  上方无筹码密集区 | 档位 {chip.get('tier', '-')}")
    else:
        lines.append(f"  需反弹至密集区 {rebound:+.1f}% | 档位 {chip.get('tier', '-')}")
    lines.append("  ⚠ 模型推算值（三角分布+换手衰减），非交易所观测数据")
    return lines


def _render_limit_section(features):
    """渲染 A 股特化（涨跌停/连板）段落。"""
    limit_data = features.get("limit_analysis") or {}
    if not limit_data:
        return []
    lines = []
    lines.append("\n## A股特化分析")
    lines.append(f"  板块制度: {limit_data.get('board', '-')} (涨跌停{limit_data.get('limit_ratio', 10)}%)")
    lines.append(
        f"  涨跌停价: 涨停{limit_data.get('limit_up_price', '-')} / 跌停{limit_data.get('limit_down_price', '-')}"
    )
    lines.append(f"  当前状态: {limit_data.get('board_status', '-')}")
    if limit_data.get("limit_streak", 0) > 0:
        lines.append(f"  连板: {limit_data.get('limit_streak')}连板 ({limit_data.get('streak_type')})")
        if limit_data.get("streak_volume"):
            lines.append(f"  连板量能: {limit_data['streak_volume']}")
    if limit_data.get("t1_risk"):
        lines.append(f"  ⚠ {limit_data['t1_risk']}")
    return lines


def _render_risk_section(features, meta):
    """渲染风险提示/仓位参考段落。

    破位检测：若 nearest_support >= 现价，表明股价已跌破该支撑（破位），
    此时止损位已失效。破位时不输出虚假的"距现价 -X%"，而是显式警示，
    并说明该支撑已转为阻力，需参考下一档更低支撑或提示无有效下方支撑。
    """
    sr = features.get("support_resistance") or {}
    supports = sr.get("supports", [])
    lines = []
    lines.append("\n## 仓位参考（技术面）")
    price_num = meta.get("price_num", 0)
    nearest_support = sr.get("nearest_support")
    if nearest_support and price_num > 0:
        stop_pct = round((price_num - nearest_support) / price_num * 100, 1)
        if support_broken(nearest_support, price_num):
            if nearest_support == price_num:
                warning = f"现价 {price_num} 触及支撑 {nearest_support}，按破位处理"
            else:
                distance = abs(stop_pct) if stop_pct else "不足 0.1"
                warning = f"现价 {price_num} 已跌破支撑 {nearest_support}（支撑在现价上方 {distance}%）"
            lines.append(f"  ⚠️ 破位警示: {warning}，已转为阻力，原止损位失效")
            # 破位时尝试寻找下一档更低支撑作为新止损参考
            lower_supports = [s for s in supports if 0 < s["level"] < price_num]
            if lower_supports:
                next_support = max(lower_supports, key=lambda x: x["level"])
                next_pct = round((price_num - next_support["level"]) / price_num * 100, 1)
                lines.append(
                    f"  下一支撑(新止损参考): {next_support['level']}" f"({next_support['source']}) 距现价 -{next_pct}%"
                )
            else:
                lines.append("  下方无有效支撑，建议关注整数关口或前低")
        else:
            lines.append(f"  止损位: {nearest_support} (距现价 -{stop_pct}%)")
    nearest_resistance = sr.get("nearest_resistance")
    if nearest_resistance and price_num > 0:
        tp_pct = round((nearest_resistance - price_num) / price_num * 100, 1)
        lines.append(f"  止盈位: {nearest_resistance} (距现价 +{tp_pct}%)")
    lines.append("  纯技术视角，不构成投资建议。需结合基本面、市场环境综合判断。")
    return lines


def _render_data_stamp(meta):
    """数据时间戳 + stale/复权口径警告（SKILL guardrail：stale >3 交易日必须警告）。"""
    data_date = meta.get("data_date", "-")
    stale_days = meta.get("data_stale_days", 0)
    line = f"数据时间: {data_date}"
    if stale_days and stale_days > 3:
        line += f"  ⚠️ 数据已 stale（{stale_days} 个交易日未更新，请核对数据源）"
    # 2026-11-30 review §6.4 P1-17：K 线口径降级必须在文本层可见（不能只写进 JSON）。
    adjust = str(meta.get("kline_adjust") or "")
    if adjust in ("none", "raw"):
        line += "  ⚠️ K线为不复权数据（前复权源不可用），MA/MACD/缠论/回测口径可能失真"
    elif adjust in ("", "unknown"):
        line += "  ⚠️ K线复权口径未知（MA/MACD 等指标口径无法自证）"
    return line


def render_report(features, score, signals, meta):
    """完整技术分析报告。

    段落顺序改为列表驱动（RenderSection 抽象），便于未来配置化。
    渲染函数签名统一为 (features, score, signals, meta) -> list[str]，
    或仅 (features, score, signals, meta, **kwargs) 兼容其他签名。
    """
    lines = []

    # 提取子结构
    ma = features.get("ma_system") or {}
    macd = features.get("macd") or {}
    kdj = features.get("kdj") or {}
    boll = features.get("bollinger") or {}
    rsi_data = features.get("rsi") or {}
    vol = features.get("volume") or {}
    sr = features.get("support_resistance") or {}
    patterns = features.get("patterns", [])

    # 头部
    lines.extend(_render_header(meta))

    # 综合评分
    lines.extend(_render_score_section(features, score, meta))

    # 各技术指标段落（列表驱动，便于调整顺序）
    sections = [
        lambda: _render_ma_section(ma),
        lambda: _render_macd_section(macd),
        lambda: _render_kdj_section(kdj),
        lambda: _render_boll_section(boll),
        lambda: _render_volume_section(vol),
        lambda: _render_rsi_section(rsi_data),
        lambda: _render_candlestick_section(patterns),
        lambda: _render_classification_section(features),
        lambda: _render_chan_section(features),
        lambda: _render_local_patterns_section(features),
        lambda: _render_market_env_section(features),
        lambda: _render_support_resistance_section(sr, meta),
        lambda: _render_factions_section(features),
        lambda: _render_trend_section(features),
        lambda: _render_limit_section(features),
        lambda: _render_chip_section(features),
    ]
    for section_fn in sections:
        lines.extend(section_fn())

    # 风险提示
    lines.extend(_render_risk_section(features, meta))

    # 数据时间戳（尾行，与 SKILL"尾行数据时间戳"契约一致）
    lines.append(_render_data_stamp(meta))
    lines.append("═" * 72)
    return "\n".join(lines)


def render_quick(features, score, meta):
    """快速技术摘要。"""
    ma = features.get("ma_system") or {}
    macd = features.get("macd") or {}
    vol = features.get("volume") or {}
    sr = features.get("support_resistance") or {}
    limit_data = features.get("limit_analysis") or {}

    lines = []
    lines.append(f"## 技术面快扫: {meta['name']} ({meta['code']})")
    lines.append(f"现价: {meta['price']} | 涨跌: {meta['change_pct']}% | 板块: {meta['board']} | {meta['timestamp']}")
    lines.append("")
    lines.append(f"评分: {score['score']}/100 ({score['grade']})")
    lines.append(f"趋势: {ma.get('alignment', '-')}")
    macd_icon = "↑金叉" if macd.get("signal") == 1 else "↓死叉" if macd.get("signal") == -1 else "→"
    lines.append(f"MACD: {macd_icon} | {macd.get('bar_trend', '-')}")
    if macd.get("divergence"):
        lines.append(f"  ⚠ {macd['divergence']}")
    lines.append(f"量能: {vol.get('volume_ratio_desc', '-')} | {vol.get('volume_price', '-')}")
    lines.append(f"支撑: {_support_label(sr, meta)} | 阻力: {sr.get('nearest_resistance', '-')}")
    if limit_data and limit_data.get("limit_streak", 0) > 0:
        lines.append(f"连板: {limit_data['limit_streak']}板 ({limit_data.get('board_status')})")
    if score["buy_signals"]:
        lines.append(f"买入: {', '.join(score['buy_signals'])}")
    if score["sell_signals"]:
        lines.append(f"卖出: {', '.join(score['sell_signals'])}")
    lines.append(_render_data_stamp(meta))
    lines.append("⚠ 纯技术视角，不构成投资建议")
    return "\n".join(lines)
