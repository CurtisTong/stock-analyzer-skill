"""
拐点修复两阶段模型：Stage 1 硬条件过滤 + Stage 2 因子加权打分。

解决问题（review#2）：原 turning_point 与 balanced 区分度不足，
两策略输出大量重叠股票。引入 Stage 1 硬条件显著提高策略专一性。

Stage 1 硬条件（须全部满足）：
  1. 超卖：20 日跌幅 ≤ -10%
  2. 量能恢复：5 日均量 ≥ 20 日均量 × 1.0（至少不萎缩）
  3. 基本面底线：ROE > 8% 且 EPS > 0
  4. 资金流向确认（#4）：近 5 日大单净流入 ≥ 3 日
     - 数据不可用时降级为"放量日（volume_ratio>1.2）同步上涨"判定

可选加分（满足其一增加通过优先级）：
  - MACD 底背离信号
  - KDJ 超卖金叉

通过 Stage 1 的股票进入 Stage 2（复用 balanced 因子加权打分）。
未通过 Stage 1 的股票在 result 中以 rejected=["未通过拐点过滤: <原因>"] 标记。
"""

from common import to_float


def turning_point_filter(
    quote: dict,
    fin: dict,
    features: dict,
    flow_data: list = None,
    *,
    max_ret20: float = -10.0,
    min_vol_ratio: float = 1.0,
    min_roe: float = 8.0,
    fallback_vol_ratio: float = 1.2,
) -> tuple:
    """拐点修复 Stage 1 硬条件过滤。

    Args:
        quote: 行情 dict（含 amount/turnover 等）
        fin: 财务 dict（含 roe/eps 等）
        features: 技术指标 dict（含 ret20/volume_ratio/macd_signal 等）
        flow_data: 近 5 日资金流向数据 list（可选，每项含 main_net 字段）。
                   None 时自动获取；获取失败降级为放量日上涨判定。
        max_ret20: 超跌阈值（默认 -10.0%）
        min_vol_ratio: 量能恢复下限（默认 1.0）
        min_roe: 基本面 ROE 下限（默认 8.0%）
        fallback_vol_ratio: 无资金流数据降级时的放量阈值（默认 1.2）

    Returns:
        (pass, reason) - pass=True 进入 Stage 2 打分；False 写明拒绝原因
    """
    reasons = []

    # 1. 超跌确认：20 日跌幅 ≤ max_ret20
    ret20 = features.get("ret20", 0)
    # 数据缺失（ret20 == 0 且 features 无该字段）时跳过该检查
    if "ret20" in features and ret20 > max_ret20:
        reasons.append(f"未超跌(ret20={ret20:.1f}%>{max_ret20:g}%)")

    # 2. 量能恢复：5 日均量 ≥ 20 日均量 × min_vol_ratio
    volume_ratio = features.get("volume_ratio", 1)
    if volume_ratio < min_vol_ratio:
        reasons.append(f"量能萎缩(vol_ratio={volume_ratio:.2f}<{min_vol_ratio:g})")

    # 3. 基本面底线：ROE > min_roe 且 EPS > 0
    roe = to_float(fin.get("roe", 0))
    eps = to_float(fin.get("eps", 0))
    if roe <= min_roe or eps <= 0:
        reasons.append(f"基本面差(ROE={roe:.1f}, EPS={eps})")

    # 4. (#4) 资金流向确认：近 5 日大单净流入 ≥ 3 日
    flow_pass, flow_reason = _check_fund_flow(
        quote,
        features,
        flow_data,
        fallback_vol_ratio=fallback_vol_ratio,
    )
    if not flow_pass:
        reasons.append(flow_reason)

    return (len(reasons) == 0, "; ".join(reasons))


def _check_fund_flow(
    quote: dict,
    features: dict,
    flow_data: list = None,
    *,
    fallback_vol_ratio: float = 1.2,
) -> tuple:
    """(#4) 资金流向确认。

    优先使用主力净流入数据；不可用时降级为"放量日同步上涨"判定。

    Args:
        quote: 行情 dict
        features: 技术指标 dict
        flow_data: 预取的资金流向数据（可选）

    Returns:
        (pass, reason) - pass=True 表示资金确认通过
    """
    # 尝试使用预取的 flow_data
    if flow_data is None:
        flow_data = _fetch_main_flow(quote.get("code", ""))

    if flow_data and len(flow_data) >= 3:
        # 主力净流入确认：近 5 日中 ≥ 3 日为大单净流入
        recent_5 = flow_data[:5]
        positive_days = sum(1 for d in recent_5 if _get_main_net(d) > 0)
        if positive_days >= 3:
            return (True, "")
        return (False, f"资金未确认(近{len(recent_5)}日仅{positive_days}日净流入)")

    # 降级路径：放量日同步上涨判定
    # volume_ratio > 1.2 表示放量，ret20 < 0 表示近期下跌后反弹
    # 量价配合信号 > 0 表示放量日同步上涨
    volume_ratio = features.get("volume_ratio", 1)
    vol_price_signal = features.get("vol_price_signal", 0)

    if volume_ratio > fallback_vol_ratio and vol_price_signal > 0:
        return (True, "")

    return (
        False,
        f"资金未确认(降级:vol_ratio={volume_ratio:.2f},vol_price={vol_price_signal})",
    )


def diagnose_turning_point_funnel(
    samples: list[dict],
    *,
    max_ret20: float = -10.0,
    min_vol_ratio: float = 1.0,
    min_roe: float = 8.0,
    fallback_vol_ratio: float = 1.2,
) -> dict:
    """按 4 层顺序统计拐点策略过滤漏斗，定位零候选瓶颈。

    每条样本格式：``{"quote": {...}, "fin": {...}, "features": {...}, "flow_data": [...]}``。
    """
    total = len(samples)
    pass_oversold = 0
    pass_volume = 0
    pass_fundamental = 0
    pass_flow = 0
    for item in samples:
        quote = item.get("quote") or {}
        fin = item.get("fin") or {}
        features = item.get("features") or {}
        flow_data = item.get("flow_data", [])

        if "ret20" in features and features["ret20"] > max_ret20:
            continue
        pass_oversold += 1
        if features.get("volume_ratio", 1.0) < min_vol_ratio:
            continue
        pass_volume += 1
        if to_float(fin.get("roe", 0)) <= min_roe or to_float(fin.get("eps", 0)) <= 0:
            continue
        pass_fundamental += 1
        ok, _ = _check_fund_flow(quote, features, flow_data, fallback_vol_ratio=fallback_vol_ratio)
        if ok:
            pass_flow += 1

    stages = [
        ("oversold", pass_oversold),
        ("volume", pass_volume),
        ("fundamental", pass_fundamental),
        ("fund_flow", pass_flow),
    ]
    bottleneck = min(stages, key=lambda kv: kv[1])[0] if total > 0 else "empty"
    return {
        "total": total,
        "pass_oversold": pass_oversold,
        "pass_volume": pass_volume,
        "pass_fundamental": pass_fundamental,
        "pass_flow": pass_flow,
        "pass_rate_pct": round(pass_flow / total * 100.0, 2) if total > 0 else 0.0,
        "bottleneck": bottleneck,
    }


def _fetch_main_flow(code: str) -> list:
    """获取近 5 日主力资金流向数据。

    Returns:
        每日 dict list（含 main_net 字段），失败返回空 list。
    """
    if not code:
        return []
    try:
        from data.flow import get_stock_flow

        result = get_stock_flow(code, days=5)
        if result and isinstance(result, dict):
            days = result.get("days", [])
            if isinstance(days, list):
                return days
    except Exception as e:
        # v1.16.0 MEDIUM
        from common.exceptions import log_silent_fallback

        log_silent_fallback(
            location="strategies.filters.turning_point.parse_history",
            exception=e,
            fallback_reason="拐点历史数据解析失败 → 视为无数据",
        )
        pass
    return []


def _get_main_net(day_data) -> float:
    """从日级资金流向数据中提取主力净流入。"""
    if isinstance(day_data, dict):
        return to_float(day_data.get("main_net", 0))
    return 0.0
