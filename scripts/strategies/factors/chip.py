"""
筹码因子评分：股东户数变化率（Phase 1 静态）+ 融资融券趋势（Phase 2 动态）。

2026 新增：将 chip.py 的资金面数据纳入多因子选股管道。
Phase 1 仅用缓存数据（零网络开销），Phase 2 融合实时融资融券趋势。

v2.x (#5) 筹码稳定性增强：
- 多期平滑：用最近 4 期变化率中位数代替单期值，减小单期扰动
- 滞后衰减：最新一期 end_date 距今超过 60 交易日时，信号线性衰减至 0.5×
- 交叉验证：户均持股(avg_amount) 变化方向与股东户数变化交叉验证
"""

import logging
import statistics
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from types import SimpleNamespace

from common import clamp, to_float, normalize_quote_code
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

# P0-1：选股 Phase1/Phase2 只允许读本地筹码缓存，禁止逐股触网。
# 默认 False 保持单票/回测/既有脚本的按需拉取语义；筛选入口用
# chip_cache_only() 显式切换为纯缓存模式。
_CHIP_CACHE_ONLY: ContextVar[bool] = ContextVar("chip_cache_only", default=False)
_CHIP_HOLDERS_CACHE_TTL = 7 * 24 * 3600


@contextmanager
def chip_cache_only():
    """在上下文内禁止 chip 因子发起网络请求，仅读取本地缓存。"""
    token = _CHIP_CACHE_ONLY.set(True)
    try:
        yield
    finally:
        _CHIP_CACHE_ONLY.reset(token)


# (#5) 滞后衰减参数
_STALE_THRESHOLD_TRADING_DAYS = 60  # 超过此交易日数开始衰减
_STALE_MAX_DECAY_DAYS = 120  # 衰减至 0.5× 的天数
_STALE_FLOOR = 0.5  # 衰减下限
_TRADING_DAYS_PER_CALENDAR = 0.68  # 日历日 -> 交易日近似系数（252/365）


def chip_score_static(code: str, trade_day: str | None = None) -> float:
    """Phase 1 静态评分：仅用本地缓存数据（股东户数变化率）。满分 100。

    筛选上下文（``chip_cache_only()``）内只读磁盘缓存，缓存缺失返回中性 50；
    不在筛选阶段触发任何网络请求。单票/回测调用可回退到 ``data.chip.get_holders``。

    v2.x (#5) 评分维度：
    - 股东户数变化率（多期平滑，100分）：筹码集中度趋势
    - 滞后衰减：数据陈旧时信号打折
    - 户均持股交叉验证：户数↓+户均↑ -> 强吸筹信号加分

    Args:
        code: 股票代码（如 sh600989）
        trade_day: 回测时点（YYYY-MM-DD）。传值时仅使用 end_date <= trade_day
            的已披露户数记录，消除回测前瞻偏差；None 时用最新数据（实盘筛选）。

    Returns:
        0-100 筹码因子得分
    """
    holders = _get_cached_holders(code, periods=12 if trade_day else 4)
    if not holders or len(holders) < 2:
        return 50  # 无数据给中性分

    if trade_day:
        # 回测时点过滤：只用 trade_day 之前（含）已披露的户数记录。
        # get_holders 按时间倒序返回，eligible[:4] 取最近 4 期。
        eligible = [h for h in holders if h.end_date and h.end_date <= trade_day]
        if len(eligible) < 2:
            return 50  # 该时点已披露记录不足，给中性分（等效因子不参与选股）
        holders = eligible[:4]

    # (#5) 多期平滑：取最近 4 期变化率中位数
    recent = holders[:4]
    changes = [to_float(h.holder_num_change) for h in recent if to_float(h.holder_num_change) != 0]
    if not changes:
        return 50  # 无有效变化率
    smoothed_change = statistics.median(changes)

    # (#5) 滞后衰减：最新一期 end_date 距今（或回测时点）的交易日数
    decay = _compute_staleness_decay(holders[0].end_date, as_of=trade_day)

    # 基础评分
    base_score = _score_concentration(smoothed_change)

    # (#5) 户均持股交叉验证：户数↓ + 户均↑ -> 强吸筹，额外加分
    cross_bonus = _cross_verify_holders(holders)

    # 衰减只作用于变化信号（base_score - 50），中性基准 50 不衰减
    signal = (base_score - 50) * decay
    final = 50 + signal + cross_bonus * decay

    return clamp(final)


def chip_score_dynamic(code: str) -> float:
    """Phase 2 动态评分：融合融资融券趋势 + 机构持仓变化 + 北向资金。需网络请求。

    Args:
        code: 股票代码（如 sh600989）

    Returns:
        0-100 筹码因子得分
    """
    base = chip_score_static(code)

    # 融资净买入趋势（近5日）
    margin_score = _score_margin_trend(code)
    base += margin_score

    # 机构持仓变化（十大流通）
    inst_score = _score_institution_change(code)
    base += inst_score

    # 北向资金净买入（2026 新增）-- 复用模块级缓存
    northbound_score = _score_northbound_flow(code)
    base += northbound_score

    return clamp(base)


# (#11) 北向资金模块级缓存：全市场级别数据，所有股票共享同一份
# 避免每只股票重复请求北向资金数据（从 O(N) 降到 O(1)）
_NORTHBOUND_CACHE: dict = {}
_NORTHBOUND_CACHE_TS: float = 0.0
_NORTHBOUND_CACHE_TTL: int = 300  # 5 分钟


def _get_northbound_flow_cached(code: str, days: int = 20) -> list:
    """(#11) 获取北向资金数据（带模块级缓存）。

    北向资金是市场级别数据，所有股票共享同一份缓存。
    """
    import time

    global _NORTHBOUND_CACHE, _NORTHBOUND_CACHE_TS

    # 缓存有效期内直接返回（北向资金按 code 过滤，但市场级数据共享）
    cache_key = f"{code}:{days}"
    now = time.time()
    if cache_key in _NORTHBOUND_CACHE and (now - _NORTHBOUND_CACHE_TS) < _NORTHBOUND_CACHE_TTL:
        return _NORTHBOUND_CACHE[cache_key]

    # 获取数据
    try:
        from data.flow import get_northbound_flow

        flow = get_northbound_flow(code, days=days)
    except Exception as e:
        log_silent_fallback("chip._get_northbound_flow_cached", e)
        logger.debug("get_northbound_flow 失败 %s: %s", code, e)
        flow = []

    _NORTHBOUND_CACHE[cache_key] = flow
    _NORTHBOUND_CACHE_TS = now
    return flow


def chip_score_dynamic_batch(codes: list) -> dict:
    """(#11) 批量动态评分：用 parallel_fetch_dict 并发获取 margin/top_holders。

    将 Phase 2 的 N×3 串行网络请求改为并行，大幅缩短运行时间。
    northbound 使用模块级缓存（O(1) 请求）。

    Args:
        codes: 股票代码列表

    Returns:
        {code: score} dict
    """
    if not codes:
        return {}

    from common import parallel_fetch_dict

    # 并行获取 margin 和 top_holders
    margin_data = parallel_fetch_dict(codes, lambda c: _get_margin_data(c, days=5), label="margin")
    top_holders_data = parallel_fetch_dict(codes, lambda c: _get_top_holders(c), label="top_holders")

    results = {}
    for code in codes:
        base = chip_score_static(code)

        # 用预取的 margin 数据评分
        margin = margin_data.get(code, [])
        base += _score_margin_trend_from_data(margin)

        # 用预取的 top_holders 数据评分
        top = top_holders_data.get(code, [])
        base += _score_institution_change_from_data(top)

        # 北向资金（模块级缓存）
        base += _score_northbound_flow(code)

        results[code] = clamp(base)

    return results


def _score_margin_trend_from_data(margin: list) -> float:
    """从预取的 margin 数据评分（避免重复网络请求）。"""
    if not margin or len(margin) < 3:
        return 0

    rzjme_5d = sum(m.rzjme for m in margin[:5])
    positive_count = sum(1 for m in margin[:5] if m.rzjme > 0)

    if positive_count >= 4:
        return 15
    elif rzjme_5d > 0:
        return 8
    elif positive_count <= 1:
        return -15
    elif rzjme_5d < 0:
        return -8
    return 0


def _score_institution_change_from_data(top: list) -> float:
    """从预取的 top_holders 数据评分。"""
    if not top:
        return 0

    inst_up = sum(1 for t in top if t.is_institution and t.change_type == "增持")
    inst_down = sum(1 for t in top if t.is_institution and t.change_type == "减持")

    return max(-10, min(10, (inst_up - inst_down) * 8))


def chip_details(code: str) -> dict:
    """筹码详情（展示用）。返回 holders/margin 汇总。"""
    holders = _get_cached_holders(code)
    margin = _get_margin_data(code, days=5)

    result = {
        "holder_count": holders[0].holder_num if holders else None,
        "holder_change": holders[0].holder_num_change if holders else None,
        "concentration": holders[0].concentration if holders else None,
        "margin_net_5d": None,
        "margin_trend": None,
    }

    if margin and len(margin) >= 3:
        net_5d = sum(m.rzjme for m in margin[:5])
        result["margin_net_5d"] = net_5d
        if all(m.rzjme > 0 for m in margin[:5]):
            result["margin_trend"] = "连续净买入"
        elif all(m.rzjme < 0 for m in margin[:5]):
            result["margin_trend"] = "连续净卖出"
        elif net_5d > 0:
            result["margin_trend"] = "偏多"
        elif net_5d < 0:
            result["margin_trend"] = "偏空"
        else:
            result["margin_trend"] = "中性"

    return result


# ---------- 内部工具函数 ----------


# 股东户数进程内记忆化缓存：key = (code, periods)
# v1.30.0：get_holders 实际每次都发网络请求（data/chip.py 无缓存层），
# 而 chip_score_static 在回测中按 (代码 × 每根 K 线) 调用 →
# 一次网格寻优实测发出 **660 次** HTTP 请求（占 25 秒里的 20 秒），
# CI 上直接触发 60s 超时。股东户数数据与 trade_day 无关（时点过滤在
# chip_score_static 内做），按 (code, periods) 记忆化在语义上安全。
_HOLDERS_MEMO: dict = {}
_HOLDERS_MEMO_MAX = 512


def _load_cached_holders(code: str, periods: int) -> list:
    """读取本地进度缓存中的股东户数快照（无网络、无异常）。

    periods=4 与 periods=12 均可能由不同入口写入：优先读精确键，未命中时
    回退另一个周期键并按当前请求期数截断，避免预热与读取周期不一致导致 miss。
    """
    normalized = normalize_quote_code(code or "")
    candidates = [periods] if periods <= 0 else [periods] + [p for p in (12, 4) if p != periods]
    try:
        from common.cache import cache_key_for_stock, get_json

        for key_periods in candidates:
            key = cache_key_for_stock("chip_holders", normalized, periods=key_periods)
            cached = get_json(key, _CHIP_HOLDERS_CACHE_TTL)
            if isinstance(cached, list) and cached:
                holders = [SimpleNamespace(**item) for item in cached if isinstance(item, dict)]
                if holders:
                    return holders[:periods] if periods > 0 else holders
    except Exception as e:
        logger.debug("chip 本地股东户数缓存读取失败 %s: %s", code, e)
    return []


def _store_cached_holders(code: str, periods: int, holders: list) -> None:
    if not holders:
        return
    try:
        from common.cache import cache_key_for_stock, set_json

        normalized = normalize_quote_code(code or "")
        payload = [h.to_dict() if hasattr(h, "to_dict") else dict(h) for h in holders]
        set_json(cache_key_for_stock("chip_holders", normalized, periods=periods), payload)
    except Exception as e:
        logger.debug("chip 本地股东户数缓存写入失败 %s: %s", code, e)


def prime_chip_cache(codes, periods: int = 12) -> int:
    """批量预热本地股东户数缓存（选股只读缓存前的显式刷新入口）。

    Returns:
        成功写入缓存的股票数量；单票失败跳过，不阻断整批。
    """
    from data.chip import get_holders

    written = 0
    seen = set()
    for raw in codes or []:
        code = normalize_quote_code(str(raw or ""))
        if not code or code in seen:
            continue
        seen.add(code)
        try:
            holders = get_holders(code, periods=periods)
        except Exception as e:
            log_silent_fallback("chip.prime_chip_cache", e)
            continue
        if holders:
            _store_cached_holders(code, periods, holders)
            written += 1
    return written


def _get_cached_holders(code: str, periods: int = 4) -> list:
    """获取股东户数数据（进程内记忆化；筛选上下文内只读本地缓存）。

    Args:
        code: 股票代码
        periods: 获取期数。回测时点过滤需要更多期数（默认 4，时点过滤用 12）
    """
    key = (code, periods)
    if key in _HOLDERS_MEMO:
        return _HOLDERS_MEMO[key]
    if _CHIP_CACHE_ONLY.get():
        holders = _load_cached_holders(code, periods)
    else:
        try:
            from data.chip import get_holders

            holders = get_holders(code, periods=periods)
            _store_cached_holders(code, periods, holders or [])
        except Exception as e:
            log_silent_fallback("chip._get_cached_holders", e)
            logger.debug("get_holders 失败 %s: %s", code, e)
            holders = []
    # 空结果不写进程内记忆化：缓存随后被预热/补抓时同进程仍可恢复，
    # 避免一次 cache-only miss 永久污染该标的。
    if holders:
        if len(_HOLDERS_MEMO) >= _HOLDERS_MEMO_MAX:
            _HOLDERS_MEMO.clear()
        _HOLDERS_MEMO[key] = holders
    return holders


def _get_margin_data(code: str, days: int = 5) -> list:
    """获取融资融券数据。"""
    try:
        from data.chip import get_margin

        return get_margin(code, days=days)
    except Exception as e:
        log_silent_fallback("chip._get_margin_data", e)
        logger.debug("get_margin 失败 %s: %s", code, e)
        return []


def _get_top_holders(code: str) -> list:
    """获取十大流通股东数据。"""
    try:
        from data.chip import get_top_holders

        return get_top_holders(code)
    except Exception as e:
        log_silent_fallback("chip._get_top_holders", e)
        logger.debug("get_top_holders 失败 %s: %s", code, e)
        return []


def _market_now_naive() -> datetime:
    """北京时间当前时刻（naive，统一日期口径；测试可通过 dev.clock 冻结）。"""
    try:
        from dev.clock import market_now

        return market_now().replace(tzinfo=None)
    except Exception as e:  # noqa: BLE001 - 时钟模块不可用时回退本机时间
        log_silent_fallback("chip._market_now_naive", e)
        return datetime.now()


def _compute_staleness_decay(end_date_str: str, as_of: str | None = None) -> float:
    """(#5) 计算数据滞后衰减系数。

    最新一期报告截止日距今超过 60 交易日时，信号线性衰减至 0.5×（120 交易日时）。

    Args:
        end_date_str: 报告截止日期（YYYY-MM-DD）
        as_of: 基准日期（YYYY-MM-DD）。回测时传 trade_day，使衰减相对该时点
            而非"现在"计算（否则历史时点的数据会被误判为陈旧）；None 用今天。

    Returns:
        衰减系数 [0.5, 1.0]，无法解析时返回 1.0（不衰减）
    """
    if not end_date_str:
        return 1.0  # 无日期信息时不衰减（容错）
    try:
        end_date = datetime.strptime(end_date_str[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return 1.0

    if as_of:
        try:
            ref = datetime.strptime(as_of[:10], "%Y-%m-%d")
        except (ValueError, TypeError):
            ref = _market_now_naive()
    else:
        ref = _market_now_naive()
    calendar_days = (ref - end_date).days
    if calendar_days <= 0:
        return 1.0  # 未来日期不衰减

    # 日历日 -> 交易日近似
    trading_days = calendar_days * _TRADING_DAYS_PER_CALENDAR
    if trading_days <= _STALE_THRESHOLD_TRADING_DAYS:
        return 1.0  # 60 交易日内不衰减

    # 线性衰减：60 -> 120 交易日，从 1.0 衰减到 0.5
    excess = trading_days - _STALE_THRESHOLD_TRADING_DAYS
    decay_range = _STALE_MAX_DECAY_DAYS - _STALE_THRESHOLD_TRADING_DAYS  # 60
    decay = 1.0 - (excess / decay_range) * (1.0 - _STALE_FLOOR)
    return max(_STALE_FLOOR, decay)


def _cross_verify_holders(holders: list) -> float:
    """(#5) 户均持股交叉验证：户数↓ + 户均↑ -> 强吸筹信号。

    当股东户数减少（主力吸筹）且户均持股增加（筹码集中）时，
    两个信号同向确认，额外加分。

    Args:
        holders: 最近 2 期+的 HolderData 列表（holders[0] 最新）

    Returns:
        交叉验证加分 [0, +8]
    """
    if len(holders) < 2:
        return 0.0
    latest = holders[0]
    prev = holders[1]

    # 户数减少（change < 0）+ 户均持股增加 -> 强吸筹
    latest_change = to_float(latest.holder_num_change)
    latest_avg = to_float(latest.avg_amount)
    prev_avg = to_float(prev.avg_amount)
    holder_decreasing = latest_change < 0
    avg_increasing = latest_avg > 0 and prev_avg > 0 and latest_avg > prev_avg

    if holder_decreasing and avg_increasing:
        # 双信号确认，加分幅度与变化率相关
        intensity = min(abs(latest_change) / 15, 1.0)
        return 8.0 * intensity

    # 户数增加 + 户均持股减少 -> 主力出货，不额外扣分（已在基础评分中体现）
    return 0.0


def _score_concentration(change_pct: float) -> float:
    """股东户数变化率评分（100分满分）。

    负值 = 集中（主力吸筹），正值 = 分散（主力出货）。

    v2.x (#5): 接收平滑后的变化率（中位数），减小单期扰动。
    """
    if change_pct < -15:
        return 80.0  # 大幅集中（主力吸筹）
    elif change_pct < -10:
        return 70.0
    elif change_pct < -5:
        return 60.0  # 集中
    elif change_pct < -2:
        return 52.0
    elif change_pct < 2:
        return 50.0  # 正常
    elif change_pct < 5:
        return 45.0
    elif change_pct < 10:
        return 35.0  # 分散
    elif change_pct < 15:
        return 28.0
    else:
        return 20.0  # 大幅分散（主力出货）


def _score_margin_trend(code: str) -> float:
    """融资净买入趋势评分（±15分）。"""
    margin = _get_margin_data(code, days=5)
    if not margin or len(margin) < 3:
        return 0

    rzjme_5d = sum(m.rzjme for m in margin[:5])
    positive_count = sum(1 for m in margin[:5] if m.rzjme > 0)

    if positive_count >= 4:
        return 15  # 连续净买入
    elif rzjme_5d > 0:
        return 8  # 偏多
    elif positive_count <= 1:
        return -15  # 连续净卖出
    elif rzjme_5d < 0:
        return -8  # 偏空
    return 0


def _score_institution_change(code: str) -> float:
    """机构持仓变化评分（±10分）。"""
    top = _get_top_holders(code)
    if not top:
        return 0

    inst_up = sum(1 for t in top if t.is_institution and t.change_type == "增持")
    inst_down = sum(1 for t in top if t.is_institution and t.change_type == "减持")

    # P2-H4: 限制在 ±10，避免机构全增持时 +80 远超注释声称的 ±10
    return max(-10, min(10, (inst_up - inst_down) * 8))


def _score_northbound_flow(code: str) -> float:
    """北向资金净买入评分（±12分）。

    连续 5 日/20 日净买入作为加分信号。
    北向资金是 A 股最重要的"聪明钱"信号之一。
    """
    try:
        from data.flow import get_northbound_flow

        flow = get_northbound_flow(code, days=20)
    except Exception as e:
        log_silent_fallback("chip._score_northbound_flow", e)
        logger.debug("get_northbound_flow 失败 %s: %s", code, e)
        return 0

    if not flow or len(flow) < 3:
        return 0

    # flow 按日期升序排列（旧->新），取最后 5 根为"近 5 日"
    recent_5d = flow[-5:]
    net_5d = sum(f.get("net_buy", 0) for f in recent_5d)
    net_20d = sum(f.get("net_buy", 0) for f in flow[-20:])
    pos_5d = sum(1 for f in recent_5d if f.get("net_buy", 0) > 0)

    score = 0.0

    # 连续 5 日净买入
    if pos_5d >= 5:
        score += 8.0
    elif pos_5d >= 4:
        score += 5.0
    elif pos_5d <= 0:
        score -= 5.0

    # 5 日累计净买入
    if net_5d > 0:
        score += 3.0
    elif net_5d < 0:
        score -= 2.0

    # 20 日累计净买入
    if net_20d > 0:
        score += 4.0
    elif net_20d < 0:
        score -= 3.0

    return clamp(score, -15, 15)
