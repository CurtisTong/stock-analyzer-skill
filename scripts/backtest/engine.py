"""
回测核心引擎：策略模拟、因子计算、收益归集。
"""

import logging
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

from common import (
    to_float,
    normalize_quote_code,
    normalize_finance_code,
    parallel_fetch_dict,
)
from data import get_finance
from data import get_kline as get_kline  # noqa: F401 - 显式 re-export（walk_forward 经 engine 调用，测试 patch 此属性）
from strategies import get_strategy
from strategies.factors.volatility import volatility_score as _volatility_score
from strategies.factors.chip import chip_score_static_optional as _chip_score
from strategies.factors.quality import quality_score
from strategies.factors.valuation import valuation_score
from strategies.factors.liquidity import liquidity_score
from strategies.factors.momentum import momentum_score
from technical.pipeline import compute_indicators as _compute_indicators
from strategies.regime import compute_overlay_weights, RegimeState
from strategies.regime.classifier import classify_regime
from strategies.regime.detector import compute_signals_from_bars
from config.loader import safe_get
from classifier import infer_industry
from common.exceptions import DataNotReadyError
from common.kline_quality import check_daily_kline
from common.exceptions.silent_fallback import log_silent_fallback

from ._run_inputs import KlineRequest, fetch_many, index_bars as load_index_bars
from .universe_history import HISTORY_NOTE, UniverseHistory

logger = logging.getLogger(__name__)

# 因子计算所需的最小历史 K 线根数（回测评估起点）。
# metrics._fetch_benchmark_returns 依赖此常量对齐基准与策略评估窗口。
MIN_HISTORY = 60


def compute_indicators(bars):
    """回测只需要基础指标，跳过 RSI 事件扩展。"""
    return _compute_indicators(bars, rsi_extras=False)


def fetch_historical_returns(code: str, days: int = 60) -> list:
    """获取历史日收益率序列。"""
    bars = get_kline(normalize_quote_code(code), scale=240, datalen=days + 5)
    if not bars or len(bars) < 2:
        return []
    returns = []
    for i in range(1, len(bars)):
        prev_close = bars[i - 1].close
        curr_close = bars[i].close
        if prev_close > 0:
            returns.append((curr_close - prev_close) / prev_close)
    return returns


def _compute_ttm_eps(fin: dict, fin_records: list, trade_day: str, *, strict: bool = False) -> float | None:
    """在累计财报期（Q1/H1/Q3）利用已披露历史多期财报合成 TTM EPS。

    TTM EPS = 当期累计 EPS + 上年年报 EPS - 上年同期累计 EPS。
    Q1 在数据层标记为 quarterly（单季=年初至今累计），同样适用该公式；
    period_type 为空时按 report_date 兜底推断。非累计期或缺少上年年报/
    上年同期，返回 None（保持原有 compute_pe 行为）。
    """
    if not isinstance(fin, dict) or not isinstance(fin_records, list):
        return None
    rd_str = str(fin.get("report_date", ""))[:10]
    if len(rd_str) != 10:
        return None
    mmdd = rd_str[5:]
    if mmdd not in ("03-31", "06-30", "09-30"):
        return None
    period_type = str(fin.get("period_type") or "").lower()
    if not period_type:
        from data.helpers import expected_period_type

        period_type = expected_period_type(rd_str)
    if period_type == "cumulative":
        pass
    elif period_type == "quarterly" and mmdd == "03-31":
        pass
    else:
        return None
    try:
        year = int(rd_str[:4])
    except ValueError:
        return None
    if fin.get("eps") is None:
        return None
    cur_eps = to_float(fin.get("eps"))

    prev_annual_date = f"{year - 1}-12-31"
    prev_same_date = f"{year - 1}-{mmdd}"
    prev_annual_eps: float | None = None
    prev_same_eps: float | None = None

    for rec in fin_records:
        row = rec.to_dict() if hasattr(rec, "to_dict") else rec
        if not isinstance(row, dict):
            continue
        rdate = str(row.get("report_date", ""))[:10]
        if rdate not in (prev_annual_date, prev_same_date):
            continue
        if strict:
            if not _visible_fin_records([row], trade_day, strict=True):
                continue
        elif not _fin_visible(row, trade_day):
            continue
        if row.get("eps") is None:
            continue
        if rdate == prev_annual_date:
            prev_annual_eps = to_float(row.get("eps"))
        elif rdate == prev_same_date:
            prev_same_eps = to_float(row.get("eps"))

    if prev_annual_eps is not None and prev_same_eps is not None:
        return cur_eps + prev_annual_eps - prev_same_eps
    return None


def _build_hist_quote(bars, i, fin, code):
    """基于历史 K 线和财务数据构建估值/流动性用的行情 dict（严格无前瞻）。

    P1-13：PE 一律复用 data.helpers.compute_pe 的报告期口径，禁止 price/eps 自行相除；
    P1-5（2026-11-30 第二轮）：compute_pe 返回 ``None``（累计期不可直接算 PE /
    口径未知 / 财务未披露）时 **保持 None**，不得 ``or 0.0`` 落成 pe=0——
    pe=0 会被 valuation_score 的旧 ``pe <= 0`` 分支误判为"亏损股"（实测 5 分
    vs 年报口径 38 分）。未知与真实亏损（eps<0）由 valuation_score 用 fin 区分。
    P1-14：总市值/换手优先从可用字段推导（净资产 + 每股净资产 → 股本），
           无法推导时通过 ``_factor_degradation`` 上报，由 simulate_strategy 汇总披露，
           不伪造 0 以外的数字、不改因子模块。
    §14.5-1（2026-11-30 第三轮）：``bar.amount`` 缺失语义兼容——源不返回成交额时
           ``amount`` 只是占位 0.0（由 ``amount_missing`` 标记），或未来改为
           Optional/移除属性；统一用 ``getattr`` 读取，缺失时传 ``None``（不伪造 0）。
    """
    from data.helpers import compute_pe

    close = to_float(bars[i].close)
    eps = to_float(fin.get("eps", 0))
    bps = to_float(fin.get("bps", 0))
    # 累计期若已由多期已披露财报合成 TTM EPS，优先使用 TTM 口径计算 PE；
    # 否则沿用 compute_pe（缺年报/无法算 TTM 时返回 None 保持缺失语义）。
    ttm_eps = fin.get("_ttm_eps") if isinstance(fin, dict) else None
    if ttm_eps is not None:
        pe = compute_pe(close, to_float(ttm_eps), "ttm").get("pe")
    else:
        pe = compute_pe(close, eps, str(fin.get("period_type", "") or "")).get("pe")
    pb = close / bps if bps > 0 else 0

    # P1-14：net_assets（亿元）= bps（元/股）× 股本（股）/ 1e8，据此反推股本。
    # 这是财务快照给出的股本，配合历史 close/volume 得到当日市值与换手率，
    # 均不引入未来数据（财务可见性已在 _visible_fin_records 过滤）。
    net_assets = to_float(fin.get("net_assets", 0))
    shares = net_assets * 1e8 / bps if net_assets > 0 and bps > 0 else None
    total_cap = to_float(fin.get("total_cap", 0))  # 兼容旧 dict 直接给市值的调用方
    if total_cap <= 0 and shares and close > 0:
        total_cap = shares * close / 1e8  # 亿元
    volume = to_float(getattr(bars[i], "volume", 0))
    turnover = volume / shares * 100 if shares and volume > 0 else 0.0  # %（按总股本近似）
    # amount 语义兼容（§14.5-1，2026-11-30 第三轮 data 层）：成交额可能因数据源
    # 不返回而缺失——KlineBar 用 amount_missing 标记缺失（amount 只是占位 0.0），
    # 也可能未来改成 Optional/移除属性。引擎不伪造 0：缺失时传 None，由因子层按
    # 缺失口径处理（liquidity_score 的 to_float(None)=0 即该分量不计分）。
    amount = getattr(bars[i], "amount", None)
    if amount is None or bool(getattr(bars[i], "amount_missing", False)):
        amount = None

    degraded = []
    if total_cap <= 0:
        degraded.append("total_cap")
    if shares is None:
        degraded.append("turnover")

    return {
        "code": code,
        "price": close,
        "pe": pe,
        "pb": pb,
        "amount": amount,
        "volume": bars[i].volume,
        "total_cap": total_cap,
        "turnover": turnover,
        # 私有键：只供引擎汇总披露，不参与任何因子计算（下方 pop 掉）。
        "_factor_degradation": degraded,
    }


def _exclude_event_factor(weights: dict) -> tuple[dict, bool]:
    """P1-17：复制权重 dict、剔除 event 并将剩余因子重新归一化。

    回测明确禁用 event 因子（需要网络事件数据，且有前视风险），若保留 0.05
    权重，打分时 event 取中性 50 会白占 5%，使回测策略 ≠ 实盘策略。
    本函数只操作副本，调用方传入的 weights / 策略注册表原 dict 均不变。

    Returns:
        (新权重 dict, 是否实际剔除了 event)
    """
    if not isinstance(weights, dict):
        return {}, False
    if "event" not in weights:
        return dict(weights), False
    cleaned = {k: v for k, v in weights.items() if k != "event"}
    numeric_keys = [k for k, v in cleaned.items() if k not in ("label", "two_stage") and isinstance(v, (int, float))]
    total = sum(float(cleaned[k]) for k in numeric_keys)
    if total > 0:
        for k in numeric_keys:
            cleaned[k] = float(cleaned[k]) / total
    return cleaned, True


# A 股财报法定披露截止日（报告期 → 最晚披露日）：
#   年报 12-31 → 次年 4-30；一季报 03-31 → 4-30；
#   半年报 06-30 → 8-31；三季报 09-30 → 10-31。
# 此前统一用 90 天保守窗口：三季报实际 10 月底已披露，引擎却要到 12 月底
# 才放行——两个月窗口内该公司 quality 因子恒为缺失（中性 50）（P1-7）。
_FINANCE_DISCLOSURE_LAG_DAYS = 90  # 异常 report_date 的回退值


def _disclosure_deadline(report_date: str):
    """财报法定披露截止日（datetime）；report_date 无法识别时返回 None。"""
    from datetime import datetime

    try:
        rd = datetime.strptime(report_date[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None
    month = rd.month
    if month == 12:  # 年报 → 次年 4-30
        return datetime(rd.year + 1, 4, 30)
    if month == 3:  # 一季报 → 4-30
        return datetime(rd.year, 4, 30)
    if month == 6:  # 半年报 → 8-31
        return datetime(rd.year, 8, 31)
    if month == 9:  # 三季报 → 10-31
        return datetime(rd.year, 10, 31)
    return None


def _fin_visible(fin: dict, trade_day: str) -> bool:
    """该财报在 trade_day 时是否已公开披露（按法定截止日判断）。"""
    if not isinstance(fin, dict):
        return False
    report_date = fin.get("report_date", "")
    if not report_date or not trade_day:
        return True  # 无 report_date 保留原行为（保守可见）
    try:
        from datetime import datetime, timedelta

        rd = datetime.strptime(report_date[:10], "%Y-%m-%d")
        td = datetime.strptime(trade_day[:10], "%Y-%m-%d")
        deadline = _disclosure_deadline(report_date)
        if deadline is None:
            deadline = rd + timedelta(days=_FINANCE_DISCLOSURE_LAG_DAYS)
        return td >= deadline
    except (ValueError, TypeError):
        return True  # 日期解析失败，保守可见


def _visible_fin(fin: dict, trade_day: str) -> dict:
    """返回交易日 trade_day 时已公开披露的财务数据。

    若 fin 尚未到法定披露截止日，返回空 dict 消除前瞻偏差；否则返回完整 fin。
    兼容旧签名：单期 dict 入口（engine 主路径已改用多期回退版本）。
    """
    return fin if _fin_visible(fin, trade_day) else {}


def _visible_fin_records(fin_records: list, trade_day: str, *, strict: bool = False) -> dict:
    """从多期财报中选择 trade_day 时已披露的**最新一期**（P1-7 修复）。

    此前只取 fin_records[0]（最新报告期）：Q3 报告披露但未到 90 天窗口时
    返回空 dict，且不**回退到上一期已披露的年报**——质量因子长时间缺失。
    披露日精确化后仍可能"最新期未披露、上一期已披露"（如 11 月跑 10-31
    截止的三季报之前），此时必须用上一期。
    """
    best = None
    from datetime import datetime

    def _rd(f):
        try:
            return datetime.strptime(str(f.get("report_date", ""))[:10], "%Y-%m-%d")
        except (ValueError, TypeError):
            return None

    for rec in fin_records:
        fin = rec.to_dict() if hasattr(rec, "to_dict") else rec
        if strict:
            # 缺失/错误报告期一律不可见。无法确认盘前披露，最早次日采用。
            if not isinstance(fin, dict) or not (rd := _rd(fin)):
                continue
            deadline = _disclosure_deadline(rd.date().isoformat()) or rd + timedelta(days=_FINANCE_DISCLOSURE_LAG_DAYS)
            try:
                announced = [
                    datetime.fromisoformat(str(fin[key])).date()
                    for key in ("disclosure_date", "notice_date", "announce_date", "ann_date")
                    if fin.get(key)
                ]
            except ValueError:
                continue
            if (
                any(day < rd.date() for day in announced)
                or max(deadline.date(), *announced, rd.date()).isoformat() >= trade_day
            ):
                continue
        else:
            if not _fin_visible(fin, trade_day):
                continue
            rd = _rd(fin)
        if best is None:
            best = fin  # 无 report_date 的可见记录也兜底入选（不伪装缺失）
            continue
        best_rd = _rd(best) if best else None
        if rd is not None and (best_rd is None or rd > best_rd):
            best = fin
    return best or {}


@dataclass
class SimContext:
    """simulate_strategy 的参数封装。"""

    strategy_name: str
    codes: list
    top_n: int = 5
    holding_days: int = 5
    initial_capital: float = 100000
    total_days: int = 60
    commission: float = 0.00025
    # 2023-08-28 起 A 股证券交易印花税减半至 0.05%（仅卖出侧）
    stamp_tax: float = 0.0005
    slippage: float = 0.001
    # v1.24.0 最低佣金（元/笔，双向各一次）：单笔佣金 = max(比例佣金, 最低佣金)。
    # 单笔金额按 initial_capital / top_n 估算；默认 5 元为行业最低佣金标准。
    min_commission: float = 5.0
    weights: dict | None = None
    # v1.21.1 盈亏比修复：ATR 自适应止损 + 移动止盈。
    # 均为 None 时保持原固定阈值行为（-8% 止损 / +20% 止盈），不改变既有回测结果。
    atr_stop_multiplier: float | None = None  # 止损价 = 入场价 - k×ATR
    trailing_stop_pct: float | None = None  # 移动止盈：最高价回撤 X% 卖出
    # walk-forward 窗口（修复：原实现窗口边界从未传给引擎，OOS 数据被 IS 见过）。
    # eval_start: 收益评估起点（bars 索引，0=全部）；window_end: 模拟终点（None=全部）。
    # 因子计算始终用 bars[:i] 全历史（无前瞻），仅评估区间受窗口限制。
    eval_start: int = 0
    eval_end: int | None = None
    # P1-3（2026-11-30 第二轮）：窗口改**日期口径**（ISO "YYYY-MM-DD"）。
    # 绝对 bar 下标在"历史长度不同的股票池"里会错位（280 根 vs 200 根同一
    # index 相差约 3 个月）；日期口径下每只股票按自身 K 线日期映射到 index，
    # 所有股票共享同一日历窗口。评估区间为 [eval_start_date, eval_end_date)。
    # 两者为 None 时保持旧的整数下标语义（向后兼容）。
    eval_start_date: str | None = None
    eval_end_date: str | None = None
    # v3.1：市场级情绪 overlay 第 5 层开关（默认关闭——阈值待快照样本校准）。
    # 开启后按每期日期的快照计算封板率/晋级率/连板高度 → 情绪冰点或亢奋时压制动量。
    use_sentiment_overlay: bool = False
    # 时间样本外选参专用，训练与测试均冻结评分权重，禁用实时快照。
    frozen_weights: bool = False
    universe_history: UniverseHistory | None = None


def _total_cost_rate(
    trade_amount: float,
    commission: float,
    stamp_tax: float,
    slippage: float,
    min_commission: float = 5.0,
) -> float:
    """单轮持有（一买一卖）的总成本率。

    佣金双向各一次，单边 = max(比例佣金, 最低佣金) / 成交金额；
    印花税卖出一次；滑点双向。A 股券商最低佣金约 5 元/笔，
    小额单笔（initial_capital / top_n 较小）此前被系统性低估。
    """
    if trade_amount <= 0:
        return 0.0
    per_side = max(commission * trade_amount, min_commission) / trade_amount
    return per_side * 2 + stamp_tax + slippage * 2


def _rank_candidates(candidates, weights):
    """复用选股截面标准化；保留原始 parts 供 IC 评估，情绪只用原始分。"""
    from business.screening_service import normalize_factors_batch

    parts = [row["parts"] for row in candidates]
    if len(parts) >= 3:
        # 选股 build_result_row 在归一化前保留一位小数。
        parts = normalize_factors_batch(
            [{k: round(v, 1) for k, v in raw.items() if k != "sentiment" and v is not None} for raw in parts]
        )
    for row, normalized in zip(candidates, parts):
        score = 0.0
        for key, weight in weights.items():
            if key in ("label", "two_stage"):
                continue
            value = (row["parts"] if key == "sentiment" else normalized).get(key)
            score += (50.0 if value is None else value) * weight
        row["score"] = round(score, 1)
    candidates.sort(key=lambda row: row["score"], reverse=True)


def _daily_changes(values):
    return [current / previous - 1 for previous, current in zip(values, values[1:])]


def _position_values(row, bars, dates, start, due, budget, ctx, is_st):
    """按买入预算建仓，持仓按收盘盯市，退出按成交价结算。返回相对期初的净值。"""
    code = row["code"]
    i = bisect_left(bars, dates[start], key=lambda bar: bar.day)
    target = bisect_left(bars, dates[due], key=lambda bar: bar.day)
    gross, duration, reason = _calc_return_with_stop_loss(
        bars,
        i,
        target - i,
        atr_multiplier=ctx.atr_stop_multiplier,
        trailing_pct=ctx.trailing_stop_pct,
        code=code,
        is_st=is_st,
    )
    closed = reason != "unrealized"
    exit_day = bars[i + duration].day if closed else None
    end = bisect_left(dates, exit_day) if closed and exit_day is not None else len(dates) - 1
    # 等额预算包含买入佣金与滑点，卖出费用按真实卖出金额独立计算。
    amount = min(budget / (1 + ctx.commission + ctx.slippage), (budget - ctx.min_commission) / (1 + ctx.slippage))
    entry = bars[i].close
    proceeds = amount * (1 + gross)
    sell_cost = (
        (max(ctx.min_commission, proceeds * ctx.commission) + proceeds * (ctx.stamp_tax + ctx.slippage))
        if closed
        else 0.0
    )
    values = [1.0]
    j = i
    for day in dates[start + 1 : end + 1]:
        if j + 1 < len(bars) and bars[j + 1].day == day:
            j += 1
        # 缺交易日沿用上一根收盘价，退出日用成交价替换收盘价。
        value = proceeds - sell_cost if day == exit_day else amount * bars[j].close / entry
        values.append(value / budget)
    row.update(
        entry_price=entry,
        exit_date=exit_day,
        exit_price=entry * (1 + gross) if closed else None,
        exit_reason=reason,
        holding_days=end - start,
        buy_cost=budget - amount,
        sell_cost=sell_cost,
        return_pct=(values[-1] - 1) * 100,
        daily_returns=_daily_changes(values),
    )
    return values


def _pool_main_end(last_days: dict) -> tuple[str, str]:
    """从 ``{code: 末根日期}`` 选出池主末根，返回 ``(主末根日期, 选取依据)``。

    §14.5-3（2026-11-30 第三轮）：旧实现取 ``min(各票末根)`` 作公共末日是
    **过度保守**的——只要池里有 1 只票尾部停牌/数据滞后，全池评估窗口就被
    它缩短（4 只数据完整的票陪跑 1 只停牌票）。改为"多数末根 + 剔除离群"：

    - **严格多数**（某日期出现次数 > n/2）→ 该日期为主末根。晚于它的尾根是
      盘中半根 bar（截断即可，不剔除）；早于它的是尾部停牌/数据滞后离群票
      （剔除并在 ``date_alignment`` 披露原因）。
    - **无严格多数**（平局/全不同）→ 取较低中位数。平局时偏向"截断"而非
      "剔除"：为保住一只票去剔除多数票（或把多数票截短）都得不偿失。

    主末根一定是池内某个真实末根日期（中位数也取排序后的元素），因此截断后
    至少有一条序列保留到主末根。
    """
    if not last_days:
        return "", "empty"
    counts = Counter(last_days.values())
    n = len(last_days)
    best_day, best_count = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
    if best_count * 2 > n:  # 严格多数（> n/2）
        return best_day, "majority"
    ordered = sorted(last_days.values())
    return ordered[(n - 1) // 2], "median"


def _align_pool_dates(kline_data: dict, min_history: int) -> tuple[dict, dict]:
    """把股票池各票 K 线对齐到**多数末根日期**，消除尾根不一致导致的整批失败。

    P1-4（docs/code-review-2026-11-30.md §6.2，2026-11-30 第二轮）：
    ``get_kline`` 返回的 bars 右对齐各自的"最后一根"，盘中跑时可能出现
    "当日半根 bar（如 11-30）"与"上一交易日收盘 bar（11-27）"混用。
    旧实现把同一 bar 下标当同一日期，各票网格永久错位（同一 index 差 1 个
    交易日），``date_groups`` 无任一日凑齐 ``min_stocks`` 只 → valid_dates 空
    → 整批 "回测失败，无有效数据"。

    §14.5-3（2026-11-30 第三轮）：第二轮的 ``common_end = min(各票末根)`` 仍
    过度保守——1 只尾部停牌票会缩短全池窗口。现在按 :func:`_pool_main_end`
    取"多数末根"作主末根，然后：

    - 末根 **晚于** 主末根 → 截断尾根（半根/未收线 bar 不进入评估样本），
      记入 ``trimmed_codes``（reason=late_tail_truncated）；
    - 末根 **早于** 主末根 → 视为离群票剔除，记入 ``dropped_details``
      （reason=tail_last_day_earlier），不再拖累全池窗口；
    - 截断/剔除后历史不足 ``min_history`` → 剔除并说明原因。

    保留各票左侧历史（因子历史不受损），日期网格的对齐由
    ``simulate_strategy`` 的池级日期网格完成。

    Returns:
        (aligned_kline_data, disclosure)。disclosure 供
        ``survivorship_bias_disclosure["date_alignment"]`` 输出，包含主末根、
        选取依据、被截断的股票与被剔除的股票（含原因），便于报告解释
        "为什么某票没参与"以及"窗口为什么没有被单只停牌票缩短"。
    """
    if not kline_data:
        return {}, {"note": "空股票池"}

    last_days: dict[str, str] = {code: bars[-1].day for code, bars in kline_data.items() if bars}
    if not last_days:
        return {}, {"note": "全部股票无有效 K 线"}

    main_end, main_end_basis = _pool_main_end(last_days)
    aligned: dict = {}
    trimmed_codes: dict[str, dict] = {}
    dropped_details: dict[str, dict] = {}
    for code, bars in kline_data.items():
        if not bars:
            dropped_details[code] = {"last_day": "", "reason": "empty_kline"}
            continue
        last_day = bars[-1].day
        if last_day < main_end:
            # 尾根早于主末根：尾部停牌/数据滞后的离群票。若保留它，全池评估
            # 窗口会被它缩短回旧问题，因此剔除并披露原因。
            dropped_details[code] = {
                "last_day": last_day,
                "reason": "tail_last_day_earlier",
                "note": f"末根早于池主末根 {main_end}（尾部停牌/数据滞后），剔除以免缩短全池评估窗口",
            }
            continue
        trimmed = bars if last_day == main_end else [b for b in bars if b.day <= main_end]
        if len(trimmed) < min_history:
            dropped_details[code] = {
                "last_day": last_day,
                "reason": "insufficient_history_after_alignment",
                "note": f"对齐到主末根 {main_end} 后仅剩 {len(trimmed)} 根 < 最小历史 {min_history}",
            }
            continue
        aligned[code] = trimmed
        if last_day > trimmed[-1].day:
            trimmed_codes[code] = {
                "before_last": last_day,
                "after_last": trimmed[-1].day,
                "reason": "late_tail_truncated",
            }

    first_days = [bars[0].day for bars in aligned.values() if bars]
    disclosure = {
        "common_end": main_end,
        "common_start": max(first_days) if first_days else "",
        "main_end_basis": main_end_basis,
        "last_day_distribution": dict(sorted(last_days.items(), key=lambda kv: kv[1])),
        "trimmed_count": len(trimmed_codes),
        "trimmed_codes": trimmed_codes,
        "dropped_count": len(dropped_details),
        "dropped_codes": list(dropped_details),
        "dropped_details": dropped_details,
        "note": (
            "各票 K 线按池内**多数末根日期**对齐（严格多数取众数，平局取较低中位数）："
            "晚于主末根的尾根（盘中半根/未收线 bar）被截断；早于主末根的尾部停牌/数据滞后票"
            "被剔除并披露原因；评估日网格按池级日期轴统一，避免同日 index 错位，"
            "也避免单只离群票缩短全池评估窗口"
        ),
    }
    if not aligned:
        return {}, {
            **disclosure,
            "note": "主末根对齐后无股票满足最小历史要求（可能池内历史普遍不足）",
        }
    return aligned, disclosure


def _evaluation_window(dates: list[str], ctx: SimContext) -> tuple[list[str], int]:
    date_mode = bool(ctx.eval_start_date or ctx.eval_end_date)
    if not date_mode and ctx.eval_end is not None:
        dates = dates[: ctx.eval_end + 1]
    start = MIN_HISTORY if date_mode else max(MIN_HISTORY, ctx.eval_start)
    if ctx.eval_start_date:
        start = max(start, bisect_left(dates, ctx.eval_start_date))
    elif not date_mode and ctx.eval_end is None:
        start = max(start, len(dates) - 1 - ctx.total_days)
    return dates, start


def history_index_bars(datalen: int, end: str | None) -> list:
    """独立交易日轴，避免未来增删、停牌或个股取数失败改变已发生的调仓日。"""
    try:
        bars = load_index_bars(get_kline, "sh000300", datalen)
        days = [bar for bar in bars if not end or bar.day <= end]
        if any(datetime.fromisoformat(b.day).date().isoformat() != b.day for b in days):
            return []
        if any(a.day >= b.day for a, b in zip(days, days[1:])):
            return []
        return days
    except Exception as exc:
        logger.warning("历史股票池交易日轴不可用，%s", exc)
        return []


def simulate_strategy(ctx: SimContext):
    """按共同交易日截面选股，等额建仓，提前退出后持币至调仓日。"""
    strategy_name = ctx.strategy_name
    history = ctx.universe_history
    codes = list(dict.fromkeys(normalize_quote_code(c) for c in ctx.codes))
    top_n = ctx.top_n
    holding_days = ctx.holding_days
    total_days = ctx.total_days
    weights = ctx.weights
    if min(top_n, holding_days, total_days, ctx.initial_capital) <= 0:
        return {
            "error": "持股数、持有期、回测天数和本金必须为正",
            "effective_universe_codes": [],
            "effective_universe_size": 0,
        }

    if weights is None:
        weights = get_strategy(strategy_name)
    # P1-17：回测禁用 event 因子——对权重副本剔除 event 并重新归一化，
    # 原 weights（可能是注册表 dict 或调用方传入）保持不变。
    scoring_weights, _ = _exclude_event_factor(weights)
    min_history = MIN_HISTORY

    datalen = min_history + total_days + 10

    # 2026-11-30 review §15.5-2 / audit-data P2-7：收盘后跑批要求日 K 末根为当日，
    # 避免把盘中半根日 K 当收盘数据回测。只对"评估末端就是最新一日"生效：
    # 常规回测（eval_end_date=None）收盘后传 require_date；walk-forward 历史窗口
    # 末端早于当日 → 不传（历史回测行为不变）。判定/重试/剔除逻辑复用 screening
    # 侧的公共 helper，避免两处漂移。
    from business.screening_service import (
        _NOT_READY_STALE_MAX_TRADING_DAYS,
        after_close_require_date,
        fetch_kline_after_close,
        format_not_ready_warning,
        not_ready_kind_from_error,
        split_not_ready_kinds,
    )

    membership: dict[str, frozenset[str]] = {}
    history_bars = history_index_bars(datalen, ctx.eval_end_date) if history else []
    if history:
        if not history_bars:
            return {
                "error": "沪深 300 历史交易日轴不可用，无法按日期重建股票池",
                "is_degraded": True,
                "effective_universe_codes": [],
                "effective_universe_size": 0,
                "survivorship_bias_disclosure": {"note": HISTORY_NOTE},
            }
        dates, start = _evaluation_window([bar.day for bar in history_bars], ctx)
        # 只取本窗可能建仓的成员。窗口前已退池或末日才公告的成员不影响本窗覆盖率。
        membership = history.window(dates[start:-holding_days])
        codes = sorted(set().union(*membership.values()))
    after_close_date = None if history else after_close_require_date(240)
    if after_close_date and ctx.eval_end_date and ctx.eval_end_date < after_close_date:
        after_close_date = None
    not_ready_codes: dict[str, str] = {}
    # §18.5-4（2026-12-01 第七轮）：未就绪标的按语义分类，stale（数据源未刷新）
    # 与 invalid（无效/长期停牌/退市）分开披露，不再混成一个"被剔除"数字。
    not_ready_kinds: dict[str, str] = {}
    # 实际尝试次数（DataNotReadyError.details["attempts"] 回填）——告警文案如实
    # 披露重试次数，不写死"已重试 1 次"（第五轮起 screening 侧重试预算可配）。
    not_ready_attempts: dict[str, int] = {}

    # 并行获取 K 线数据
    def _fetch_kline(code):
        ncode = normalize_quote_code(code)
        if after_close_date is None:
            # 盘中/非交易日/历史窗口：与修复前完全一致（单次取数，不校验末根）
            return get_kline(ncode, scale=240, datalen=datalen)
        try:
            return fetch_kline_after_close(
                ncode,
                scale=240,
                datalen=datalen,
                require_date=after_close_date,
                getter=get_kline,
            )
        except DataNotReadyError as exc:
            # 数据源未刷新到收盘：剔除该票（不得静默用旧/盘中 bar），整批继续
            not_ready_codes[ncode] = str(exc)
            not_ready_kinds[ncode] = not_ready_kind_from_error(exc)[0]
            details = getattr(exc, "details", None) or {}
            try:
                not_ready_attempts[ncode] = int(details.get("attempts") or 0)
            except (TypeError, ValueError):
                not_ready_attempts[ncode] = 0
            logger.warning("回测 K 线未刷新到收盘数据，剔除出股票池: %s", exc)
            return []

    kline_data = {}
    # 末根陈旧过滤会排除退市或长期停牌股，报告中披露幸存者偏差。
    from dev.clock import market_now

    stale_days = 30
    as_of = datetime.fromisoformat(ctx.eval_end_date) if ctx.eval_end_date else market_now().replace(tzinfo=None)
    stale_cutoff = (as_of - timedelta(days=stale_days)).strftime("%Y-%m-%d")

    request = KlineRequest(get_kline, datalen, require_date=after_close_date)
    raw_kline = request.fetch(codes, lambda missing: parallel_fetch_dict(missing, _fetch_kline, label="backtest:kline"))
    data_warnings: list[str] = []
    stale_not_ready: list[str] = []
    invalid_not_ready: list[str] = []
    if not_ready_codes and after_close_date is not None:
        # not_ready 只可能在 require_date 生效（收盘后）时产生；显式判 None 让
        # 类型收窄与逻辑事实一致（mypy 无法从 not_ready_codes 推断）。
        # §18.5-4：stale（数据源未刷新）与 invalid（无效/长期停牌/退市）分开写，
        # 不再笼统"N 只被剔除"——两者的处置与解读完全不同。
        stale_not_ready, invalid_not_ready = split_not_ready_kinds(not_ready_kinds)
        # 第五轮：screening 侧重试预算改为可配（默认 2 次重试/指数退避），文案按
        # 异常回填的**实际 attempts** 动态显示，不再写死"已重试 1 次"。
        warning = format_not_ready_warning(
            after_close_date,
            len(codes),
            stale_not_ready,
            invalid_not_ready,
            not_ready_attempts,
        )
        if warning:
            data_warnings.append(warning)
    axis_days = {bar.day for bar in history_bars}
    missing_days = Counter(code for members in membership.values() for code in members)
    quality_excluded: dict[str, str] = {}
    for code, bars in raw_kline.items():
        if history:
            # 保留轴起点之前的预热行情。持有期内只能按共同交易日盯市。
            bars = [b for b in bars or [] if b.day < history_bars[0].day or b.day in axis_days]
        # 无有效收盘价的日期沿用上一估值，不作为可成交行情。
        if ctx.frozen_weights and ctx.eval_end_date:
            # 先按日期隔离行情，再读取价格。即使单票序列乱序也不能越过窗口末日。
            bars = [bar for bar in bars or [] if bar.day <= ctx.eval_end_date]
            if bars:
                quality = check_daily_kline(bars, max_stale_days=None)
                if quality["degraded"]:
                    # 单票复权/日期口径不可比 → 剔除该票并披露；不能让一只票
                    # 拖垮整个训练窗（此前 return error 使 walk-forward 全窗口失败）。
                    quality_excluded[code] = quality["reason"]
                    logger.warning(
                        "冻结权重回测剔除日线口径不可比标的 %s: %s",
                        code,
                        quality["reason"],
                    )
                    continue
        valid = [bar for bar in bars or [] if bar.close and bar.close > 0]
        if ctx.eval_end_date and not ctx.frozen_weights:
            valid = valid[: bisect_right(valid, ctx.eval_end_date, key=lambda bar: bar.day)]
        if history:
            for bar in valid:
                if bar.day in membership and code in membership[bar.day]:
                    missing_days[code] -= 1
        if len(valid) > min_history and (history or valid[-1].day >= stale_cutoff):
            kline_data[code] = valid

    if quality_excluded:
        detail = "；".join(f"{code}({reason})" for code, reason in sorted(quality_excluded.items()))
        data_warnings.append(f"冻结权重回测剔除复权/日期口径不可比日线 {len(quality_excluded)} 只: {detail}")

    survivorship_bias_disclosure = {
        "stale_days": stale_days,
        "requested_count": len(codes),
        "effective_count": len(kline_data),
        "excluded_count": len(codes) - len(kline_data),
        # 冻结权重回测：单票日线复权/日期口径不可比被剔除的明细
        "quality_excluded_count": len(quality_excluded),
        "quality_excluded": dict(sorted(quality_excluded.items())),
        # §15.5-2：收盘后日 K 未就绪（数据源未刷新到当日收盘）的剔除明细
        "after_close_require_date": {
            "enabled": after_close_date is not None,
            "require_date": after_close_date,
            # 兼容字段（第六轮及以前口径）：未就绪总数 + 全量代码
            "not_ready_count": len(not_ready_codes),
            "not_ready_codes": sorted(not_ready_codes),
            # §18.5-4（第七轮）：按语义拆分——stale = 数据源未刷新（末根较近），
            # invalid = 标的无效/长期停牌/退市（末根为空或超过阈值）。两者相加
            # 等于 not_ready_count，便于新旧消费方并存迁移。
            "not_ready_stale_count": len(stale_not_ready),
            "not_ready_stale_codes": stale_not_ready,
            "not_ready_invalid_count": len(invalid_not_ready),
            "not_ready_invalid_codes": invalid_not_ready,
            # 分类阈值（交易日）：末根距要求日期严格超过该值即判 invalid，供报告解释口径
            "not_ready_stale_max_trading_days": _NOT_READY_STALE_MAX_TRADING_DAYS,
            # 第五轮：逐票实际尝试次数（screening 侧可配重试预算），供报告披露
            "not_ready_attempts": {code: not_ready_attempts[code] for code in sorted(not_ready_attempts)},
        },
        "note": (
            f"末根 K 线距评估截止日 > {stale_days} 天或历史不足 {min_history + 1} 根的代码被排除出股票池；"
            "退市/长期停牌股不在样本内，存在幸存者偏差，回测收益可能被高估"
        ),
    }

    # 先统一末根，再按交易日切评估窗口。终点仅供最后一笔估值，禁止延期退出越界。
    had_data = bool(kline_data)
    if history:
        date_alignment = {"main_end": dates[-1] if dates else None, "main_end_basis": "sh000300"}
        survivorship_bias_disclosure.update(stale_days=None, note=HISTORY_NOTE)
    else:
        kline_data, date_alignment = _align_pool_dates(kline_data, min_history + 1)
        dates, start = _evaluation_window(sorted({bar.day for bars in kline_data.values() for bar in bars}), ctx)
    survivorship_bias_disclosure["date_alignment"] = date_alignment

    # 只有足够预热且至少能覆盖一轮评估的标的才计入证据，恢复请求顺序以稳定同分排序。
    universe = []
    if start + holding_days < len(dates):
        last_entry = dates[-1 - holding_days]
        for code in codes:
            bars = kline_data.get(code)
            if bars and bars[min_history].day <= last_entry:
                universe.append(code)
    survivorship_bias_disclosure["effective_count"] = len(universe)
    survivorship_bias_disclosure["excluded_count"] = len(codes) - len(universe)
    universe_info = {
        "effective_universe_codes": universe,
        "effective_universe_size": len(universe),
        "survivorship_bias_disclosure": survivorship_bias_disclosure,
        "data_warnings": data_warnings,
    }
    audit: dict = {}
    if history:
        audit = {
            "mode": history.mode,
            "coverage_start": history.coverage_start,
            "calendar": "sh000300",
            "unmatched_removals": history.unmatched_removals(dates[-1]) if dates else [],
            "missing_kline_codes": [code for code in codes if not raw_kline.get(code)],
            "missing_member_days": {c: missing_days[c] for c in codes if missing_days[c] > 0},
            "insufficient_history_codes": [code for code in codes if raw_kline.get(code) and code not in universe],
            "uncovered_dates": [],
            "rebalances": [],
            "holding_gaps": [],
            "unrealized_codes": [],
        }
        survivorship_bias_disclosure["universe_history"] = audit
        if audit["unmatched_removals"]:
            data_warnings.append("存在缺少入池记录的退池变动，未反推此前成分")
        if (
            not ctx.eval_start_date
            and not ctx.eval_end_date
            and ctx.eval_end is None
            and len(dates) - start - 1 < total_days
        ):
            data_warnings.append("沪深 300 交易日轴不足，无法覆盖全部回测天数和预热期")
        if not codes:
            message = (
                "可建仓区间无已知且生效的历史成员，未使用当前名单补齐"
                if membership
                else "交易日不足以覆盖预热期和持有期"
            )
            data_warnings.append(message)
            return {"error": message, "is_degraded": True, **universe_info}
        if audit["missing_kline_codes"] or audit["insufficient_history_codes"]:
            data_warnings.append(f"历史成员缺少行情或预热不足，涉及 {len(codes) - len(universe)} 只")
    if not universe:
        if history:
            universe_info["is_degraded"] = True
        if not had_data:
            reason = f"（{'；'.join(data_warnings)}）" if data_warnings else ""
            return {"error": f"无法获取足够的 K 线数据{reason}", **universe_info}
        return {"error": "无法计算收益（对齐后历史不足或评估窗口为空）", **universe_info}
    kline_data = {
        code: kline_data[code][: bisect_right(kline_data[code], dates[-1], key=lambda bar: bar.day)]
        for code in universe
    }

    # ST 股识别（v1.25 复审修复）：ST 股涨跌停为 ±5%（主板），
    # 而引擎此前只有 10/20/30 三档 —— ST 主板股的 ±5% 涨停不会被识别为涨停，
    # 引擎会在"涨停板"上买入。ST 名单需实时行情取名（静态股票池只存代码），
    # 拉取失败时降级为板块标准幅，不阻断回测。
    st_codes = set() if ctx.frozen_weights or history else _detect_st_codes(list(kline_data.keys()))

    # 并行获取财务数据
    fin_cache = {}
    industry_cache = {}

    def _fetch_finance(code):
        industry = infer_industry("", code)
        source = None
        is_degraded = False
        try:
            # 解构 (records, meta) tuple
            fin_records, _meta = get_finance(normalize_finance_code(code))
            # v1.26 多期保留：_visible_fin_records 需要全部报告期做"已披露"
            # 回退（最新期未披露时用上一期已披露的财报），不再只留最新一期。
            if _meta is not None:
                source = getattr(_meta, "source", None)
                is_degraded = getattr(_meta, "is_degraded", False)
        except Exception as e:
            logger.warning("获取财务数据失败 %s: %s", code, e)
            fin_records = []
        return industry, fin_records, source, is_degraded

    finance_sources = set()
    finance_degraded = False
    fin_results = fetch_many(
        ("finance", get_finance, infer_industry),
        universe,
        lambda missing: parallel_fetch_dict(missing, _fetch_finance, label="backtest:finance"),
        valid=lambda payload: bool(payload and payload[1]),
    )
    for code, payload in fin_results.items():
        # 兼容旧签名（无 source/is_degraded）
        if len(payload) == 2:
            industry, fin_records = payload
        else:
            industry, fin_records, src, deg = payload
            if src:
                finance_sources.add(src)
            finance_degraded = finance_degraded or deg
        industry_cache[code] = industry
        fin_cache[code] = fin_records

    # 指数取数深度和原始行情一致，保留早期窗口的预热历史。判定时再按决策日截断。
    index_bars = history_bars
    if not history and not ctx.frozen_weights:
        index_bars = _fetch_index_bars_for_backtest({code: raw_kline[code] for code in universe})

    all_selections = []
    degraded_factors: set[str] = set()
    portfolio_returns = []
    portfolio_daily_returns = []
    portfolio_period_daily_returns = []
    period_dates = []
    selection_details = []
    capital = ctx.initial_capital
    required = min(top_n, len(universe))
    # 两阶段策略零调仓时，必须能区分"数据不足"与"硬过滤全部拒绝"。
    two_stage = bool(get_strategy(strategy_name).get("two_stage"))
    missing_finance_codes: set[str] = set()
    filter_evaluated = 0
    filter_rejected = 0
    filter_reasons: Counter = Counter()
    while start + holding_days < len(dates):
        date = dates[start]
        due = start + holding_days
        candidates = []
        if history:
            members = membership[date]
            if date < audit["coverage_start"]:
                audit["uncovered_dates"].append(date)
            rebalance: dict = {
                "date": date,
                "member_count": len(members),
                "missing_codes": sorted(members.difference(universe)),
                "suspended_codes": [],
            }
            audit["rebalances"].append(rebalance)
        for code in universe:
            if history and code not in members:
                continue
            bars = kline_data[code]
            i = bisect_left(bars, date, key=lambda bar: bar.day)
            if i < min_history or i == len(bars) or bars[i].day != date or bars[i].close <= 0:
                if history:
                    rebalance["missing_codes"].append(code)
                continue
            if history and bars[i].volume <= 0:
                rebalance["suspended_codes"].append(code)
                continue
            if _is_limit_or_suspended(bars, i, code, code in st_codes):
                continue
            fin_raw = fin_cache.get(code, [])
            industry = industry_cache.get(code, "manufacturing")

            # 仅使用交易日已披露的财务数据，消除前瞻偏差（多期回退：最新期未
            # 披露时用上一期已披露的财报，避免质量因子长时间缺失）
            if ctx.frozen_weights:
                fin = _visible_fin_records(fin_raw, date, strict=True)
                if not fin:
                    missing_finance_codes.add(code)
            else:
                fin = _visible_fin_records(fin_raw, date)
            ttm_eps = _compute_ttm_eps(fin, fin_raw, date, strict=ctx.frozen_weights)
            fin_for_quote = {**fin, "_ttm_eps": ttm_eps} if (ttm_eps is not None and isinstance(fin, dict)) else fin
            hist_quote = _build_hist_quote(bars, i, fin_for_quote, code)
            # 私有披露键不能流进因子函数（P1-14）
            degraded_factors.update(hist_quote.pop("_factor_degradation", []))

            # 评分同源化：与 screener 的 compute_all_factors 同一套因子
            # （原 quality ×0.85 系数仅回测存在；momentum 用自研分桶而非 momentum_score）
            features = request.indicators(code, bars, i, compute_indicators)

            # 两阶段策略（turning_point）：Stage 1 硬条件过滤，与实盘 screener 同源。
            # 修复：原回测引擎未实现 two_stage，turning_point 回测只是 balanced 变权，
            # 与实盘"先硬过滤再打分"口径不一致。财务未披露（fin 为空）时跳过过滤——
            # 保守不误杀（无法确认基本面）；flow_data=[] 避免资金流网络请求。
            # 用策略注册表标记而非 weights（optimize_weights 传入的自定义 weights
            # 不含 two_stage 键，会导致过滤静默失效）。
            if two_stage and fin:
                from strategies.filters.turning_point import turning_point_filter

                filter_evaluated += 1
                pass_, reason = turning_point_filter(hist_quote, fin, features, flow_data=[])
                if not pass_:
                    filter_rejected += 1
                    for part in reason.split("; "):
                        filter_reasons[part.split("(")[0]] += 1
                    continue

            parts = {
                "quality": quality_score(fin, industry),
                "valuation": valuation_score(hist_quote, fin, industry),
                "momentum": momentum_score(features, hist_quote),
                "liquidity": liquidity_score(hist_quote),
                "volatility": _volatility_score(bars[:i], industry),
            }
            dividend = _calc_dividend_score(hist_quote, fin, industry)
            if dividend is not None:
                parts["dividend"] = dividend

            # 筹码因子（股东户数变化率，静态评分，零网络开销）
            # 修复：原调用 chip_score_dynamic(hist_quote, fin, industry) 签名错误
            # （chip_score_dynamic 只收 code），TypeError 被 except 吞掉致 chip 因子永远为 0。
            # 改用 chip_score_static(code)，回测中避免网络请求。
            # v1.22.1 修复：传 trade_day 做披露时点过滤，消除 chip 因子前瞻偏差
            # （原实现用当前股东户数数据评分历史所有时点）。
            try:
                chip = None if ctx.frozen_weights else _chip_score(code, trade_day=date)
                if chip is not None:
                    parts["chip"] = chip
            except Exception as e:
                log_silent_fallback("engine._fetch_finance", e)
                logger.debug("chip 因子计算失败: %s", e)

            # 事件因子（解禁/分红/增减持/违规）
            # 注意：event_score 涉及网络请求，回测中禁用以避免超时
            # 如需启用，请确保事件数据已预加载到缓存

            # 情绪因子（v1.26 阶段 2）：**T-1 语义**，严格无前瞻。
            # 两个原因：① 涨停池/炸板池是收盘后（15:30）采集的数据——当日快照
            # 用于当日决策本身就有半个前视；② 当日触及涨停的个股被上面的跳过
            # 规则排除（当日买不到），其当日情绪分在回测中**永不可观测**（连板
            # 高度等核心信号结构性缺失）。改用前一根 K 线（前一个交易日）快照：
            # T-1 封板的股票在 T 日仍可交易时，其连板/封板质量才对买入有决策
            # 意义；连续封板的股票持续被跳过 → 买不到，符合实盘语义。
            sentiment = None
            if i >= 1 and not ctx.frozen_weights:
                sentiment = _sentiment_score_at(code, bars[i - 1].day)
            if sentiment is not None:
                parts["sentiment"] = sentiment

            candidates.append({"code": code, "date": date, "parts": parts})

        if history:
            required = min(top_n, len(candidates))
            rebalance["candidate_count"] = len(candidates)
            rebalance["position_count"] = required
        if not required or len(candidates) < required:
            # 本轮无法建仓，现金留至下一次调仓，不将空仓计为一笔交易。
            portfolio_daily_returns.extend([0.0] * holding_days)
            start = due
            continue

        if ctx.frozen_weights:
            regime, effective_weights = "frozen", scoring_weights
        else:
            regime, extreme_drop = _classify_regime_from_index(index_bars, date)
            effective_weights = compute_overlay_weights(
                scoring_weights,
                regime,
                extreme_drop=extreme_drop,
                sentiment_multipliers=(
                    _sentiment_overlay_multipliers(dates[start - 1]) if ctx.use_sentiment_overlay else None
                ),
                use_persisted_ic=False,
            )
            # overlay 的策略混合可能重新带入 event。
            effective_weights, _ = _exclude_event_factor(effective_weights)
        _rank_candidates(candidates, effective_weights)
        budget = capital / required
        if budget <= 2 * ctx.min_commission:
            return {"error": "单笔本金不足以支付最低佣金", **universe_info}
        positions = []
        for rank, row in enumerate(candidates):
            code = row["code"]
            row["regime"] = getattr(regime, "value", str(regime))
            # 全截面保留假设成交的因子收益供 IC 使用，只有选中的标的计入净值。
            values = _position_values(row, kline_data[code], dates, start, due, budget, ctx, code in st_codes)
            # 补充无止损/无成本的固定持有期纯前瞻收益，供 IC 评估避免尾部截断污染
            stock_bars = kline_data[code]
            entry_idx = bisect_left(stock_bars, date, key=lambda b: b.day)
            exit_day = dates[min(due, len(dates) - 1)]
            exit_idx = bisect_right(stock_bars, exit_day, key=lambda b: b.day) - 1
            if (
                entry_idx < len(stock_bars)
                and stock_bars[entry_idx].close > 0
                and exit_idx >= entry_idx
                and stock_bars[exit_idx].close > 0
            ):
                row["forward_return_pct"] = round(
                    (stock_bars[exit_idx].close / stock_bars[entry_idx].close - 1.0) * 100.0, 4
                )
            if rank < required:
                positions.append(values)
                selection_details.append(row)
                if history:
                    if row["exit_reason"] == "unrealized":
                        audit["unrealized_codes"].append(code)
                    end = start + row["holding_days"]
                    held = kline_data[code]
                    count = bisect_right(held, dates[end], key=lambda b: b.day) - bisect_right(
                        held, date, key=lambda b: b.day
                    )
                    if count < end - start:
                        audit["holding_gaps"].append(
                            {"code": code, "start": date, "end": dates[end], "missing_days": end - start - count}
                        )
        all_selections.extend(candidates)
        # 延期卖出时推迟整个组合的下次调仓，提前卖出的份额持有现金。
        # 等额买入后股数固定，按各份额净值聚合，避免隐含每日再平衡。
        duration = max(holding_days, max(len(values) - 1 for values in positions))
        nav = [sum(v[min(day, len(v) - 1)] for v in positions) / required for day in range(duration + 1)]
        daily = _daily_changes(nav)
        portfolio_daily_returns.extend(daily)
        portfolio_period_daily_returns.append(daily)
        portfolio_returns.append(nav[-1] - 1)
        capital *= nav[-1]
        start += duration
        period_dates.append({"start": date, "end": dates[start], "holding_days": duration})

    if history:
        if audit["uncovered_dates"]:
            data_warnings.append(f"历史成分未覆盖 {len(audit['uncovered_dates'])} 个调仓日，保持空仓")
        if (
            audit["missing_member_days"]
            or any(r["missing_codes"] for r in audit["rebalances"])
            or audit["holding_gaps"]
        ):
            data_warnings.append("历史成员在入池或持仓期间缺少可用行情，缺价不能建仓，持仓沿用上一估值")
        if audit["unrealized_codes"]:
            data_warnings.append("期末持仓未成交，按最后可用收盘价估值，无法确认退市清算收益")
    filter_stats = None
    if two_stage:
        filter_stats = {
            "evaluated": filter_evaluated,
            "rejected": filter_rejected,
            "top_reasons": [{"reason": k, "count": v} for k, v in filter_reasons.most_common(5)],
        }

    if not portfolio_returns:
        error = "无法计算收益：无有效调仓期"
        if filter_stats and filter_evaluated and filter_rejected == filter_evaluated:
            top = "、".join(f"{r['reason']}({r['count']})" for r in filter_stats["top_reasons"][:3])
            error += f"：拐点过滤拒绝全部 {filter_evaluated} 个候选" + (f"（{top}）" if top else "")
        return {"error": error, "filter_stats": filter_stats, **universe_info}

    avg_return = sum(portfolio_returns) / len(portfolio_returns) * 100

    return {
        "strategy": strategy_name,
        "selections": selection_details[:20],
        # v1.26：全量**候选**明细（每个评估日全部股票，含未入选 top_n 的）供
        # 因子 IC 评估——IC 需要全截面逐日计算；若只给被选出的 top_n，
        # 因子分与"是否入选"的排序相关性会自我实现（自证循环，P0-4）。
        "all_selections": all_selections,
        "returns": [r * 100 for r in portfolio_returns],
        "total_trades": len(selection_details),
        "open_positions": sum(s["exit_reason"] == "unrealized" for s in selection_details),
        "ranking_disclosure": (
            "按交易日复用选股截面归一化（不足 3 只用原始分）。历史可交易池、财务可见性、"
            "硬过滤与实时筛选存在差异，剔除事件因子，不使用当前 IC 校准，排名可能不同。"
            "市场宽度由当时指数近 20 日上涨占比代理。"
            + ("未还原历史 ST 身份，按板块限幅。" if history else "ST 身份按当前简称近似，历史变更未还原。")
        ),
        "daily_returns": portfolio_daily_returns,
        "period_daily_returns": portfolio_period_daily_returns,
        "period_dates": period_dates,
        "avg_return_pct": round(avg_return, 2),
        "total_periods": len(portfolio_returns),
        "holding_days": holding_days,
        "top_n": top_n,
        "data_sources": (sorted(finance_sources) if finance_sources else ["K线(多源聚合)"]),
        "is_degraded": finance_degraded or bool(quality_excluded) or bool(history and data_warnings),
        **({"missing_finance_codes": sorted(missing_finance_codes)} if ctx.frozen_weights else {}),
        # P1-14：缺市值/换手时的因子降维说明（空列表表示全场可推导）
        "factor_degradation": sorted(degraded_factors),
        # P1-17：回测打分已剔除 event 权重并重新归一化
        "event_excluded_from_scoring": True,
        # 两阶段策略的硬过滤统计；非两阶段为 None。
        "filter_stats": filter_stats,
        **universe_info,
    }


def _calc_daily_returns(bars, start, holding_days, total_cost=0.0):
    """计算持有期内的**净**日收益率序列（用于精确回撤/夏普计算）。

    修复 1：持仓从 bars[start].close 起算，第 1 天收益应为 bars[start+1]
    相对 bars[start] 的变化。原实现从 j=start 起算（含信号日日内波动），
    与 entry_price=bars[start].close 错位一天，导致回撤/夏普基准偏移。

    修复 2（P0-4，2026-11-27）：**必须扣除交易成本**。原实现只从"期收益"
    `ret` 里扣 total_cost，日收益序列纯按收盘价算，于是 metrics 里
    total_return 是净口径、sharpe/sortino/max_drawdown 却是毛口径——
    同一份回测报告可以同时出现"年化 -99.8%"和"夏普 0.26 / 最大回撤 5.66%"。
    实测把佣金/滑点/印花税各调 2%，sharpe 与 max_drawdown 完全不变。

    成本按**几何方式**摊到每个持有日，保证复利口径严格相等：
        Π(1 + net_i) = Π(1 + gross_i) × (1 − total_cost)

    Args:
        bars: K 线序列
        start: 入场 bar 下标（按 close 入场）
        holding_days: 持有天数
        total_cost: 一次往返的总成本率（佣金双向 + 印花税 + 滑点双向），
            见 _total_cost_rate()
    """
    gross: list[float] = []
    for j in range(start + 1, start + 1 + holding_days):
        if j < len(bars) and j > 0 and bars[j - 1].close > 0:
            gross.append((bars[j].close - bars[j - 1].close) / bars[j - 1].close)
    if not gross or not total_cost or total_cost <= 0:
        return gross
    # 成本率高到吃掉全部本金时（异常参数），退化为逐日等额扣除，避免负数开方
    if total_cost >= 1.0:
        return [g - total_cost / len(gross) for g in gross]
    per_day = (1.0 - total_cost) ** (1.0 / len(gross))
    return [(1.0 + g) * per_day - 1.0 for g in gross]


def _calc_atr(bars, period: int = 14) -> float:
    """计算给定 K 线段的平均真实波幅（ATR）。

    TR = max(high - low, |high - prev_close|, |low - prev_close|)
    ATR = 最近 period 根 TR 的简单平均。

    Args:
        bars: K 线列表（需含 high/low/close 字段）
        period: ATR 周期（默认 14）

    Returns:
        ATR 值；数据不足时返回 0（调用方回退到固定止损）
    """
    if not bars or len(bars) < period + 1:
        return 0.0
    trs = []
    for j in range(len(bars) - period, len(bars)):
        bar = bars[j]
        prev_close = bars[j - 1].close if j > 0 else bar.open
        if prev_close <= 0:
            continue
        tr = max(
            bar.high - bar.low,
            abs(bar.high - prev_close),
            abs(bar.low - prev_close),
        )
        trs.append(tr)
    if not trs:
        return 0.0
    return sum(trs) / len(trs)


def _calc_return_with_stop_loss(
    bars,
    start,
    holding_days,
    stop_loss=-0.08,
    take_profit=0.20,
    atr_multiplier=None,
    trailing_pct=None,
    code="",
    is_st: bool = False,
):
    """计算带止损止盈的持有期收益。

    三种模式（v1.21.1 起）：
    1. 默认（atr_multiplier=None 且 trailing_pct=None）：固定阈值，
       stop_loss=-8% / take_profit=+20%，行为与历史版本完全一致。
    2. ATR 止损（atr_multiplier=k）：止损价 = 入场价 - k×ATR(14)，
       波动率归一，高波动股不再被固定 -8% 频繁截断。
    3. 移动止盈（trailing_pct=x）：持仓期间最高价回撤超过 x% 即卖出，
       让盈利单跑出趋势，替代固定 +20% 止盈。

    Args:
        bars: K 线数据
        start: 起始索引
        holding_days: 持有天数
        stop_loss: 固定止损阈值（默认 -8%）
        take_profit: 固定止盈阈值（默认 +20%）
        atr_multiplier: ATR 止损倍数（None = 固定止损）
        trailing_pct: 移动止盈回撤比例（None = 固定止盈）
        code: 股票代码（用于判断跌停日无法卖出）

    Returns:
        (return_pct, exit_day, exit_reason)
    """
    entry_price = bars[start].close
    if entry_price <= 0:
        return 0.0, holding_days, "invalid"

    # ATR 止损：用 start 之前（不含当日）的 K 线计算，严格无前瞻
    if atr_multiplier is not None:
        atr = _calc_atr(bars[:start], period=14)
        if atr > 0:
            stop_price = entry_price - atr_multiplier * atr
        else:
            stop_price = entry_price * (1 + stop_loss)  # ATR 不可用回退固定
    else:
        stop_price = entry_price * (1 + stop_loss)

    take_price = entry_price * (1 + take_profit) if trailing_pct is None else None
    trailing_peak = entry_price
    for day in range(1, holding_days + 1):
        idx = start + day
        if idx >= len(bars):
            break
        bar = bars[idx]
        # 开盘可成交的委托先结算，随后的最低价和收盘跌停不能撤销开盘成交。
        opening = getattr(bar, "open", 0) or 0
        gap_stop = 0 < opening <= stop_price
        gap_take = take_price is not None and opening >= take_price
        if _exit_blocked(bars, idx, code, is_st, at_open=gap_stop or gap_take):
            continue
        if gap_stop or gap_take:
            reason = "stop_loss" if gap_stop else "take_profit"
            return (opening - entry_price) / entry_price, day, reason

        # 缺失的高低价（默认 0）以收盘价判断。盘中双触且顺序未知时优先止损。
        low = bar.low if bar.low and bar.low > 0 else bar.close
        high = bar.high if bar.high and bar.high > 0 else bar.close
        if low <= stop_price:
            loss = stop_loss if atr_multiplier is None else (stop_price - entry_price) / entry_price
            return loss, day, "stop_loss"
        if take_price is not None:
            if high >= take_price:
                return take_profit, day, "take_profit"
        else:
            # 移动止盈按收盘确认，不能回填此前的阈值价。
            trailing_peak = max(trailing_peak, high)
            if trailing_peak > entry_price and bar.close <= trailing_peak * (1 - trailing_pct):
                return (bar.close - entry_price) / entry_price, day, "take_profit"

    # 未触发止损止盈，持有到期，用末日收盘价
    # 若末日跌停无法卖出，顺延到之后第一个可交易日的收盘价
    exit_idx = start + holding_days
    while exit_idx < len(bars) and _exit_blocked(bars, exit_idx, code, is_st):
        exit_idx += 1
    if exit_idx >= len(bars):
        # 窗口末仍无法成交，只盯市，不虚构卖出或扣卖出费用。
        return bars[-1].close / entry_price - 1, len(bars) - 1 - start, "unrealized"
    return (bars[exit_idx].close - entry_price) / entry_price, exit_idx - start, "normal"


def _exit_blocked(bars, idx, code, is_st, *, at_open=False):
    bar = bars[idx]
    if getattr(bar, "volume", 1) == 0:
        return True
    if at_open and not _is_limit_down(bars, idx, code, is_st, price=bar.open):
        return False
    # 开盘封跌停后若收盘已开板，沿用按跌停价保守成交的假设。
    return _is_limit_down(bars, idx, code, is_st)


def _calc_rsi(closes: list, period: int = 14) -> float:
    """计算 RSI（Wilder 平滑），无前瞻。保留为公共工具（测试引用）。

    P0（2026-11-29）：委托 technical.rsi._rsi_wilder 作为唯一实现，修复与原实现
    的行为漂移——完全平坦序列原返回 100（误判极度超买），现返回 50（中性，
    与 TA-Lib 的 0/0→50 语义一致）；数据不足仍返回 50。
    """
    from technical.rsi import _rsi_wilder

    value = _rsi_wilder(closes, period)
    return 50.0 if value is None else value


def _calc_dividend_score(hist_quote: dict, fin: dict, industry: str) -> Optional[float]:
    """计算红利因子得分（回测用，轻量版）。

    真实分红数据缺失时返回 None（因子缺席，由上层按中性缺失处理），不得以 0.0
    冒充"红利因子最差"——否则缺失股的 dividend 分恒为常数 0，IC 恒为 0 且被
    误判为"因子无预测力"。
    """
    try:
        from strategies.factors.dividend import dividend_score

        score = dividend_score(hist_quote, fin, industry)
        return None if score is None else float(score)
    except ImportError:
        return None


def _sentiment_overlay_multipliers(day: str) -> Optional[dict]:
    """市场级情绪 → overlay multiplier（按历史日期快照，严格无前瞻）。

    无快照/无数据时返回 None（不调整权重）。
    """
    try:
        from data.sentiment_panel import get_promotion_rate, get_snapshot
        from strategies.regime.sentiment_overlay import (
            market_sentiment_metrics,
            sentiment_overlay_multipliers,
        )

        snapshot = get_snapshot(day.replace("-", ""))
        if not snapshot:
            return None
        metrics = market_sentiment_metrics(snapshot, promotion_rate=get_promotion_rate(snapshot))
        return sentiment_overlay_multipliers(metrics) or None
    except Exception as e:
        log_silent_fallback("engine._sentiment_overlay_multipliers", e)
        logger.debug("情绪 overlay 计算失败 %s: %s", day, e)
        return None


def _sentiment_score_at(code: str, day: str) -> float | None:
    """取某历史时点的情绪因子分（严格无前瞻）。

    day 是**决策日 T**；由调用方传入 T-1 的真实交易日（bars[i-1].day）——
    情绪快照是收盘后数据，且涨停日当日被跳过，T-1 语义才可观测且无前视。
    快照按 YYYYMMDD 存储；K 线的 day 是 YYYY-MM-DD，需转换。
    任何异常都按"因子缺失"处理（返回 None），不得让情绪因子拖垮回测。
    """
    try:
        from strategies.factors.sentiment import sentiment_score_at

        return sentiment_score_at(code, day.replace("-", ""))
    except Exception as e:
        log_silent_fallback("engine._sentiment_score_at", e)
        logger.debug("情绪因子计算失败 %s@%s: %s", code, day, e)
        return None


def _detect_st_codes(codes: list[str]) -> set[str]:
    """识别 ST/*ST 股票（涨跌停幅度与普通股票不同）。

    ST 股涨跌停限制：主板 ±5%、创业板/科创板 ST ±20%（同板块标准）。
    静态股票池（all_stocks.json / sector_stocks.json）只存代码不存名称，
    必须实时取行情名。取不到时返回空集（降级为板块标准幅），不阻断回测。

    Args:
        codes: 股票代码列表

    Returns:
        ST 股票代码集合
    """
    if not codes:
        return set()

    from data import get_quote

    def _fetch_name(code):
        try:
            q = get_quote(code)
            return getattr(q, "name", "") if q else ""
        except Exception as exc:
            log_silent_fallback("engine._fetch_name", exc)
            return ""

    try:
        names = fetch_many(
            ("name", get_quote),
            codes,
            lambda missing: parallel_fetch_dict(missing, _fetch_name, label="backtest:quote", timeout=45),
        )
    except Exception as e:
        log_silent_fallback("engine._fetch_name", e)
        logger.debug("ST 名单获取失败，降级为标准涨跌停幅度: %s", e)
        return set()

    st_codes = set()
    for code, name in names.items():
        if name and "ST" in str(name).upper():
            st_codes.add(code)
    if st_codes:
        logger.info("识别到 %d 只 ST 股（涨跌停按 ±5%% 处理）", len(st_codes))
    return st_codes


def _limit_ratio(code: str, is_st: bool = False) -> float:
    """按板块返回涨跌停幅度（v1.24.0 增加北交所 30cm）。

    ST 股：主板 ±5%（ST 创业板/科创板仍为 ±20%，与板块标准一致）。

    代码必须先归一化：调用方传入的可能是 "300750" 这类裸代码，
    直接 startswith("sz300") 会漏判，创业板/科创板被按主板 10% 处理，
    其 ±20% 涨跌停日不会被识别（引擎会在涨停板上"买入"）。
    """
    from common.utils import normalize_quote_code

    try:
        code = normalize_quote_code(code)
    except Exception as exc:
        log_silent_fallback("engine._limit_ratio", exc)
        pass
    if is_st:
        # ST 主板 ±5%；ST 创业板/科创板仍按板块 20%
        if code.startswith(("sz300", "sz301", "sh688", "sh689")):
            return 0.20
        return 0.05
    if code.startswith(("sz300", "sz301", "sh688", "sh689")):
        return 0.20
    if code.startswith("bj"):
        return 0.30  # 北交所
    return 0.10


def _limit_price(prev_close: float, ratio: float, up: bool = True) -> float:
    """理论涨跌停价（交易所口径：四舍五入到分）。

    不能用 Python 内置 round()：它是银行家舍入（ties-to-even）且含浮点误差，
    会把"贴阈值"的涨停多判 1.5%、把真跌停漏判 4%。交易所用 ROUND_HALF_UP。
    """
    from decimal import Decimal, ROUND_HALF_UP

    base = Decimal(str(prev_close))
    factor = Decimal("1") + Decimal(str(ratio)) if up else Decimal("1") - Decimal(str(ratio))
    return float((base * factor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _is_limit_down(bars, idx, code="", is_st: bool = False, *, price: float | None = None) -> bool:
    """判断指定成交时点的价格是否触及理论跌停价，默认使用收盘价。"""
    if idx <= 0 or idx >= len(bars):
        return False
    prev = bars[idx - 1]
    prev_close = prev.close if hasattr(prev, "close") else prev.get("close", 0)
    if price is None:
        bar = bars[idx]
        price = bar.close if hasattr(bar, "close") else bar.get("close", 0)
    if prev_close <= 0 or price <= 0:
        return False
    limit_down_price = _limit_price(prev_close, _limit_ratio(code, is_st), up=False)
    return price <= limit_down_price + 1e-6


def _is_limit_or_suspended(bars, idx, code="", is_st: bool = False):
    """检查指定日期是否涨跌停或停牌。

    涨跌停判断（v1.24.0 精确化）：收盘价触及理论涨停/跌停价
    round(prev_close × (1±ratio), 2)（A 股涨跌停价四舍五入到分）。
    此前的"涨跌幅接近 ±9.5%"近似会把 9.5%~10% 之间的未涨停大涨
    误判为涨停而跳过（回测少计可交易日）。

    停牌判断：成交量为 0。

    Args:
        bars: K 线数据
        idx: 当前索引
        code: 股票代码（如 sz300001/sh688001/bj920001），用于区分
            涨跌幅板（10cm/20cm/30cm）。KlineBar 无 code 字段，
            须由调用方传入。

    Returns:
        True 表示应跳过该日
    """
    if idx <= 0 or idx >= len(bars):
        return False

    bar = bars[idx]
    prev = bars[idx - 1]
    prev_close = prev.close if hasattr(prev, "close") else prev.get("close", 0)
    bar_close = bar.close if hasattr(bar, "close") else bar.get("close", 0)
    volume = bar.volume if hasattr(bar, "volume") else bar.get("volume", 0)

    # 停牌：成交量为 0 且价格无变化（真正的停牌）
    if volume <= 0 and bar_close == prev_close:
        return True

    # 涨跌停：精确触及理论涨跌停价（epsilon 防浮点噪声）
    if prev_close > 0 and bar_close > 0:
        ratio = _limit_ratio(code, is_st)
        limit_up_price = _limit_price(prev_close, ratio, up=True)
        limit_down_price = _limit_price(prev_close, ratio, up=False)
        eps = 1e-6
        if bar_close >= limit_up_price - eps or bar_close <= limit_down_price + eps:
            return True

    return False


# ════════════════════════════════════════
# v2.8: 指数级 regime 判定（修复回测用个股 bars 误判的 P0 bug）
# ════════════════════════════════════════


def _fetch_index_bars_for_backtest(kline_data: dict):
    """为回测获取 sh000300 指数 K 线。

    优先使用调用方已有的 kline_data["sh000300"]（避免重复网络拉取），
    缺失时调用 get_kline 拉取，失败返回空列表。

    Args:
        kline_data: 模拟上下文中已有的 K 线字典 {code: [KlineBar]}

    Returns:
        指数 K 线列表（最近的 bar 在末尾），失败时返回 []
    """
    if not isinstance(kline_data, dict):
        return []

    existing = kline_data.get("sh000300")
    if existing:
        return existing

    try:
        # v2.8: 拉取 80 根 K 线（gate 80 阈值，与 _classify_regime_from_index 对齐）。
        # v1.22.1 修复：walk-forward 旧窗口的 current_day 早于最近 80 根时，
        # 截断后 < 80 根导致 regime 恒为 RANGE_LOW_VOL。现按最深个股 K 线序列
        # 同深拉取，覆盖整个回测窗口（gate 仍为 80）。
        max_depth = max((len(b) for b in kline_data.values()), default=80)
        return load_index_bars(get_kline, "sh000300", max(80, max_depth))
    except Exception as e:
        log_silent_fallback("engine._fetch_index_bars_for_backtest", e)
        logger.debug("backtest 拉取 sh000300 失败: %s", e)
        return []


def _classify_regime_from_index(index_bars, current_day: str):
    """v2.8: 用沪深 300 指数 bars 判定市场状态（严格无前瞻）。

    与原 _classify_for_backtest 的关键差异：
      1. 数据源：指数 bars（屏蔽个股异动对 regime 的污染）
      2. 截断：current_day 之前（含）的 bars 才参与计算，杜绝未来函数
      3. Gate：< 80 根时降级 RANGE_LOW_VOL（数据不足以判定）

    Args:
        index_bars: 指数 K 线列表（最近的 bar 在末尾）
        current_day: 回测当前交易日（YYYY-MM-DD）；只用此日期及之前的 bars

    Returns:
        (regime, extreme_drop) 二元组：
          - regime: RegimeState 枚举值
          - extreme_drop: bool，是否触发极端跌幅降动量
    """
    if not index_bars:
        return RegimeState.RANGE_LOW_VOL, False

    # 无前瞻：只用 current_day 之前的 bars
    truncated = [b for b in index_bars if getattr(b, "day", "") <= current_day]
    if len(truncated) < 80:
        return RegimeState.RANGE_LOW_VOL, False

    # 计算 4 类信号
    signals = compute_signals_from_bars(truncated)
    regime = classify_regime(signals)

    # 检测 extreme_drop：近 N 个交易日内是否有任意单日跌幅 < 阈值
    threshold = safe_get("regime.yaml", "thresholds.extreme_drop_threshold", -0.05)
    window = safe_get("regime.yaml", "thresholds.extreme_drop_window", 10)
    extreme_drop = _has_extreme_drop(truncated, window, threshold)

    return regime, extreme_drop


def _has_extreme_drop(bars, window: int, threshold: float) -> bool:
    """检测近 window 个交易日内是否有任意单日跌幅 < threshold。"""
    if not bars or len(bars) < 2:
        return False

    recent = list(bars[-window:]) if len(bars) > window else list(bars)
    for i in range(1, len(recent)):
        prev_close = to_float(recent[i - 1].close)
        curr_close = to_float(recent[i].close)
        if prev_close > 0 and curr_close > 0:
            change_pct = (curr_close - prev_close) / prev_close
            if change_pct < threshold:
                return True
    return False
