"""Walk-forward 回测框架。

默认在多个 train + test 窗口评估固定策略。显式启用 train_weights 时，
仅在定长训练窗选择权重，冻结后在紧随其后的独立测试窗评估。

核心思想：
  - 避免全样本回测的过拟合问题
  - 每个窗口的 test 段是策略从未见过的数据
  - 汇总所有窗口的 OOS 收益，计算可信的夏普/胜率

用法：
  from backtest.walk_forward import run_walk_forward, WalkForwardConfig

  config = WalkForwardConfig(
      strategy_name="balanced",
      codes=["sh600519", "sh600989"],
      train_days=120,
      test_days=30,
      n_windows=5,
  )
  result = run_walk_forward(config)
  print(f"OOS 夏普: {result['oos_sharpe']}")
  print(f"OOS 胜率: {result['oos_win_rate']}%")
"""

import logging
import math
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Optional

from common import normalize_quote_code
from common.exceptions import DataNotReadyError
from strategies import get_strategy

from . import engine
from ._run_inputs import KlineRequest, reuse_inputs
from .engine import MIN_HISTORY, simulate_strategy, SimContext
from .universe_history import HISTORY_NOTE, UniverseHistory

logger = logging.getLogger(__name__)


@dataclass
class WalkForwardConfig:
    """Walk-forward 回测配置。

    Args:
        strategy_name: 策略名称
        codes: 候选股票代码列表
        train_days: 每个窗口训练段天数
        test_days: 每个窗口测试段天数（OOS）
        n_windows: 滚动窗口数量
        top_n: 每轮选股数量
        holding_days: 持有天数
        step_days: 窗口滚动步长（默认 = test_days，无重叠）
        eval_end_date: 评估截止日期（ISO 'YYYY-MM-DD'）。None = 最新一日
            （第五轮行为不变）；显式给出时日期轴截断到该日、窗口整体后移，
            使最后一个 OOS 窗口的末端日期正好落在该日（历史截止场景：轴与
            评估都不要求当日收盘 bar）。
    """

    strategy_name: str
    codes: list
    train_days: int = 120
    test_days: int = 30
    n_windows: int = 5
    top_n: int = 5
    holding_days: int = 5
    step_days: int = 0  # 0 时自动设为 test_days
    atr_stop_multiplier: float | None = None  # ATR 止损倍数（None=固定 -8%）
    trailing_stop_pct: float | None = None  # 移动止盈回撤比例（None=固定 +20%）
    # 第六轮（§17.5-4）：_pool_date_axis 早已支持 eval_end_date 参数但无配置入口，
    # 历史截止场景（"as of 某日"）只能改内部函数。显式给出时：
    # - 日期轴取数截断到该日（主末根 ≤ 截止日），并因 eval_end_date < 当日而不传
    #   require_date（历史回测口径）；
    # - 窗口整体后移，最后一个 OOS 窗口末端 = 截止日；
    # - 引擎取数深度追加"截止日→今天"的日历日数，保证截止日前的窗口历史可取到。
    # 默认 None = 最新一日，第五轮行为完全不变。
    eval_end_date: str | None = None
    # 仅显式选参模式使用以下成本配置，固定策略沿用原引擎默认值。
    train_weights: bool = False
    initial_capital: float = SimContext.initial_capital
    commission: float = SimContext.commission
    stamp_tax: float = SimContext.stamp_tax
    slippage: float = SimContext.slippage
    min_commission: float = SimContext.min_commission
    universe_history: UniverseHistory | None = None


@dataclass
class WalkForwardResult:
    """Walk-forward 回测结果。"""

    config: WalkForwardConfig
    windows: list = field(default_factory=list)  # 每个窗口的 {train, test, returns}
    oos_returns: list = field(default_factory=list)  # 所有 OOS 期收益
    is_returns: list = field(default_factory=list)  # 所有 IS 期收益（与 OOS 同口径汇总）
    oos_total_return: float = 0.0
    oos_avg_return: float = 0.0
    oos_win_rate: float = 0.0
    oos_sharpe: float = 0.0
    oos_max_drawdown: float = 0.0
    is_sharpe: float = 0.0  # 样本内夏普（参考）
    is_total_return: float = 0.0  # 样本内总收益（参考）
    n_valid_windows: int = 0
    errors: list = field(default_factory=list)
    # §16.5-5（2026-11-30 第五轮）：日期轴披露——是否要求当日收盘 bar、主末根、
    # 因 DataNotReadyError 被剔除出日期轴候选的票（不占用重试预算、不用旧 bar）。
    date_axis: dict = field(default_factory=dict)
    weight_selection: dict = field(default_factory=dict)
    # 实际参与评估的股票池（各有效窗口 effective_universe_codes 并集）：
    # 时间样本外证据需要可核对的真实入池名单（n_stocks 不能用请求数）。
    effective_universe_codes: list = field(default_factory=list)
    effective_universe_size: int = 0
    min_window_universe_size: int = 0

    def to_dict(self) -> dict:
        """转为 dict 便于 JSON 序列化。"""
        payload = {
            "config": {
                "strategy_name": self.config.strategy_name,
                "train_days": self.config.train_days,
                "test_days": self.config.test_days,
                "n_windows": self.config.n_windows,
                "top_n": self.config.top_n,
                "holding_days": self.config.holding_days,
                # 第六轮：显式评估截止日随结果透出（None = 最新一日，默认行为不变）
                "eval_end_date": self.config.eval_end_date,
            },
            "n_valid_windows": self.n_valid_windows,
            "oos_returns": self.oos_returns,
            "oos_total_return_pct": round(self.oos_total_return, 2),
            "oos_avg_return_pct": round(self.oos_avg_return, 2),
            "oos_win_rate_pct": round(self.oos_win_rate, 1),
            "oos_sharpe": round(self.oos_sharpe, 2),
            "oos_max_drawdown_pct": round(self.oos_max_drawdown, 2),
            "is_sharpe": round(self.is_sharpe, 2),
            "is_total_return_pct": round(self.is_total_return, 2),
            "windows": self.windows,
            "errors": self.errors,
            "date_axis": self.date_axis,
            "effective_universe_codes": self.effective_universe_codes,
            "effective_universe_size": self.effective_universe_size,
            "min_window_universe_size": self.min_window_universe_size,
        }
        if self.config.universe_history:
            payload["config"]["universe_history"] = self.config.universe_history.mode
            payload["survivorship_bias_disclosure"] = {"note": HISTORY_NOTE}
        if self.config.train_weights:
            payload["config"]["train_weights"] = True
            payload["weight_selection"] = self.weight_selection
            if not self.n_valid_windows:
                for key in (
                    "oos_total_return_pct",
                    "oos_avg_return_pct",
                    "oos_win_rate_pct",
                    "oos_sharpe",
                    "oos_max_drawdown_pct",
                    "is_sharpe",
                    "is_total_return_pct",
                ):
                    payload[key] = None
        return payload


def _calc_sharpe(returns: list, daily_returns: list = None, holding_days: int = 5) -> float:
    """计算夏普比率（年化，无风险利率 3%）。

    holding_days: 期收益年化所用的持有天数（修复：原硬编码 252/5，
    持有期非 5 天时年化因子错误）。
    """
    import statistics

    if daily_returns and len(daily_returns) > 1:
        annual_rf = 0.03
        daily_rf = annual_rf / 252
        excess = [r - daily_rf for r in daily_returns]
        mean_ex = sum(excess) / len(excess)
        std = statistics.stdev(excess)
        return mean_ex / std * (252**0.5) if std > 0 else 0.0
    if len(returns) < 2:
        return 0.0
    annual_rf = 0.03
    periods_per_year = 252 / holding_days if holding_days > 0 else 252 / 5
    rf_per_period = annual_rf / periods_per_year
    excess = [r / 100 - rf_per_period for r in returns]
    mean_ex = sum(excess) / len(excess)
    std = statistics.stdev(excess)
    return mean_ex / std * (periods_per_year**0.5) if std > 0 else 0.0


def _calc_max_drawdown(returns: list) -> float:
    """从期收益率序列计算最大回撤（百分比）。"""
    if not returns:
        return 0.0
    cumulative = 1.0
    peak = 1.0
    max_dd = 0.0
    for r in returns:
        cumulative *= 1 + r / 100
        if cumulative > peak:
            peak = cumulative
        dd = (peak - cumulative) / peak
        if dd > max_dd:
            max_dd = dd
    return max_dd * 100


def _normalize_eval_end_date(value: Optional[str]) -> Optional[str]:
    """规范化 walk-forward 评估截止日期（第六轮，§17.5-4）。

    日期轴截断/窗口锚定都依赖 ISO 字符串比较，非法值会被误当"很远的历史/未来"，
    因此**显式报错**而不是静默忽略。

    Args:
        value: ``WalkForwardConfig.eval_end_date``；None/空串 = 最新一日（不截断）。

    Returns:
        'YYYY-MM-DD' 或 None。

    Raises:
        ValueError: 不是合法 ISO 日期。
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError as exc:
        raise ValueError(f"eval_end_date 需为 YYYY-MM-DD，实际 {value!r}") from exc


def _eval_end_extra_bars(eval_end_date: Optional[str]) -> int:
    """评估截止日早于今天时的额外取数深度（日历日上界 + 10 根冗余）。

    ``get_kline`` 只返回最近 datalen 根（右对齐"今天"）：固定 datalen 在历史
    截止日越早时越可能取不到截止日之前足够的窗口历史。按"截止日 → 今天"的
    日历日数多取（日历日数 ≥ 交易日数，是安全上界），再留 10 根冗余，保证
    截断到截止日后日期轴仍覆盖全部窗口。None/未来日期 → 0（默认行为不变）。
    """
    if not eval_end_date:
        return 0
    try:
        target = date.fromisoformat(eval_end_date)
    except ValueError:
        return 0
    try:
        from dev.clock import market_now

        today = market_now().date()
    except Exception:  # noqa: BLE001 - 时钟不可用时退到本机日期，只影响取数深度
        today = datetime.now().date()
    return max(0, (today - target).days) + 10


def _axis_require_date(eval_end_date: Optional[str] = None) -> Optional[str]:
    """日期轴取数是否要求末根为当日收盘 bar（§16.5-5，2026-11-30 第五轮）。

    背景：``_pool_date_axis`` 此前直接 ``engine.get_kline(...)`` 不传
    ``require_date``——收盘后（15:00 之后、数据源尚未刷新到当日收盘）可能把
    盘中半根/旧 bar 纳入日期轴与 ``engine._pool_main_end`` 的主末根判定。

    判定**单源复用**第四轮 ``business.screening_service.after_close_require_date``
    （北京时间交易日且 >= 15:00 且日 K → 当日日期；盘中/非交易日/其它周期 →
    None），再按引擎同一 gate 收窄：只有日期轴锚定的评估末端是"最新一日"
    （``eval_end_date`` 为空或 >= 当日）才要求当日收盘 bar；历史窗口
    （``eval_end_date < 当日``，含 walk-forward 各历史评估段）不传，历史回测
    口径不变。

    Args:
        eval_end_date: 日期轴将要服务的评估末端日期（ISO，None = 最新一日）

    Returns:
        'YYYY-MM-DD' 或 None（None = 不传 require_date）
    """
    from business.screening_service import after_close_require_date

    require_date = after_close_require_date(240)
    if require_date and eval_end_date and eval_end_date < require_date:
        return None
    return require_date


def _fetch_axis_kline(ncode: str, datalen: int, require_date: Optional[str]) -> list:
    """日期轴单票取数；需要时显式传 ``require_date`` 实参。

    经 ``engine.get_kline`` 取数：engine 是该函数在本模块的唯一 re-export 点，
    单测通过 monkeypatch(engine.get_kline) 注入 fixture，不能绕过。

    注入的取数器若只接受旧签名（``(code, scale, datalen)``），窄匹配
    ``unexpected keyword argument 'require_date'`` 后退化为旧调用——与
    ``screening_service._call_get_kline`` 同一套兼容语义，避免把"取数器未接线"
    误报成数据未就绪。
    """
    if require_date is None:
        return engine.get_kline(ncode, scale=240, datalen=datalen)
    try:
        return engine.get_kline(ncode, scale=240, datalen=datalen, require_date=require_date)
    except TypeError as exc:
        if "require_date" not in str(exc):
            raise
        logger.debug("walk-forward 日期轴取数器不支持 require_date，按旧口径调用: %s", ncode)
        return engine.get_kline(ncode, scale=240, datalen=datalen)


def _build_pool_date_axis(
    codes: list,
    datalen: int,
    *,
    eval_end_date: Optional[str] = None,
    errors: Optional[list] = None,
) -> tuple[list[str], dict]:
    """构建池级交易日历并返回 ``(日期轴, 披露)``，见 :func:`_pool_date_axis`。

    §16.5-5（2026-11-30 第五轮）：日期轴取数接管 ``require_date``，并在
    ``DataNotReadyError`` 时把该票**剔除出日期轴候选**（不重试、不等待——
    日期轴是辅助数据，不占用跑批/引擎的重试预算；也不得用旧/半根 bar 顶替），
    同时写入调用方 ``errors`` 并返回结构化披露。

    §17.5-4（2026-11-30 审查第六轮）：``eval_end_date`` 从"只影响 require_date
    的 gate"扩展为**日期轴截止日**——取到的序列先截断到 ``day <= eval_end_date``
    再参与主末根投票与轴构建，因此轴主末根 ≤ 截止日（历史截止场景不会把截止日
    之后的数据带进窗口）；None = 不截断（第五轮行为不变）。

    §18.5-4（2026-12-01 审查第八轮）：日期轴的未就绪候选按 ``stale``（数据源
    未刷新）与 ``invalid``（无效/长期停牌/退市）分开披露，复用 screening 侧单源
    分类 ``classify_not_ready``（120 个交易日阈值），与引擎口径一致。
    """
    from common import parallel_fetch_dict, normalize_quote_code

    require_date = _axis_require_date(eval_end_date)
    requested = list(codes)
    not_ready: dict[str, str] = {}
    not_ready_kinds: dict[str, str] = {}

    def _fetch(ncode):
        try:
            return _fetch_axis_kline(ncode, datalen, require_date)
        except DataNotReadyError as exc:
            # 日期轴是辅助数据：单次取数，未就绪直接剔除候选（不重试/不退避）。
            not_ready[ncode] = str(exc)
            # §18.5-4：与引擎/筛选同源分类（stale=未刷新 / invalid=长期停牌等）。
            try:
                from business.screening_service import not_ready_kind_from_error

                kind, _actual = not_ready_kind_from_error(exc)
            except Exception as classify_exc:  # noqa: BLE001 - 分类失败只影响披露粒度
                from common.exceptions.silent_fallback import log_silent_fallback

                log_silent_fallback("walk_forward.not_ready_classify", classify_exc)
                kind = "stale"
            not_ready_kinds[ncode] = kind
            logger.warning("walk-forward 日期轴 K 线未刷新到收盘数据，剔除候选(%s): %s", kind, exc)
            return []

    disclosure: dict[str, Any] = {
        "requested_count": len(requested),
        "candidate_count": 0,
        "length": 0,
        "main_end": "",
        "main_end_basis": "",
        "mode": "index",  # 日期轴不可用时调用方回退绝对下标窗口
        "eval_end_date": eval_end_date,
        "note": (
            "walk-forward 窗口日期轴；eval_end_date 给定时截断到该日（历史截止，"
            "不要求当日收盘 bar）；未给定时锚定最新一日"
        ),
        "after_close_require_date": {
            "enabled": require_date is not None,
            "require_date": require_date,
        },
    }

    try:
        request = KlineRequest(engine.get_kline, datalen, require_date=require_date)
        normalized = list(dict.fromkeys(normalize_quote_code(code) for code in requested))
        fetched = request.fetch(
            normalized, lambda missing: parallel_fetch_dict(missing, _fetch, label="walk_forward:axis")
        )
    except Exception as e:  # noqa: BLE001 - 取数失败只降级，不阻断 walk-forward
        logger.warning("walk-forward 日期轴构建失败: %s", e)
        fetched = {}

    # 未就绪剔除明细（fetch 阶段由工作线程回填，此处统一落披露）
    stale_codes = sorted(code for code, kind in not_ready_kinds.items() if kind == "stale")
    invalid_codes = sorted(code for code, kind in not_ready_kinds.items() if kind != "stale")
    # 兼容：旧字段保留；新增 stale/invalid 拆分（两类之和 == not_ready_count）。
    disclosure["after_close_require_date"].update(
        {
            "not_ready_count": len(not_ready),
            "not_ready_codes": sorted(not_ready),
            "not_ready_stale_count": len(stale_codes),
            "not_ready_stale_codes": stale_codes,
            "not_ready_invalid_count": len(invalid_codes),
            "not_ready_invalid_codes": invalid_codes,
        }
    )
    if not_ready:
        from business.screening_service import format_not_ready_warning

        expected = f"（要求末根 {require_date}）" if require_date else ""
        detail = format_not_ready_warning(require_date or "", len(requested), stale_codes, invalid_codes)
        msg = f"日期轴：日K取数未就绪{expected}——{detail or f'{len(not_ready)} 只被剔除出日期轴候选'}"
        if errors is not None:
            errors.append(msg)

    # §17.5-4：历史截止日先截断再参与主末根投票/长度统计（截止日之后的数据
    # 不得进入日期轴；否则窗口末端会越过用户声明的评估截止日）。
    series = []
    for bars in fetched.values():
        if not bars:
            continue
        if eval_end_date:
            bars = [bar for bar in bars if bar.day <= eval_end_date]
        if len(bars) >= MIN_HISTORY:
            series.append(bars)
    disclosure["candidate_count"] = len(series)
    if not series:
        return [], disclosure
    last_days = {idx: bars[-1].day for idx, bars in enumerate(series)}
    main_end, main_end_basis = engine._pool_main_end(last_days)
    ref = max(series, key=len)
    if main_end:
        ref = [bar for bar in ref if bar.day <= main_end]
    days = [bar.day for bar in ref]
    disclosure.update(
        {
            "length": len(days),
            "main_end": main_end,
            "main_end_basis": main_end_basis,
            "mode": "date",
        }
    )
    return days, disclosure


def _pool_date_axis(
    codes: list,
    datalen: int,
    *,
    eval_end_date: Optional[str] = None,
    errors: Optional[list] = None,
) -> list[str]:
    """构建池级交易日历（取历史最长的一只票的日期序列，并截到池主末根）。

    P1-3（docs/code-review-2026-11-30.md §6.2，2026-11-30 第二轮）：
    walk-forward 窗口改用**日期口径**后，需要先把"窗口天数偏移"翻译成真实
    日期。get_kline 返回的 bars 右对齐各自的"最后一根"，历史长度不同的股票
    同一 bar 下标对应不同日期（280 根 vs 200 根相差约 3 个月）——因此不能
    再把窗口偏移直接当下标。用池内最长序列做日期轴可覆盖全部窗口偏移，其余
    股票由引擎按自身日期映射 index（短历史票在早期窗口自然缺席，而不是把
    同一 index 当同一日期）。

    §14.5-3（2026-11-30 第三轮）：日期轴的末日必须与引擎 ``_align_pool_dates``
    的**主末根**一致。否则盘中跑时最长序列的末根是当日半根 bar，而引擎已把
    它截断（多数票末根为上一交易日）——窗口末端 ``axis[test_end]`` 会指向一根
    引擎不评估的日期，边界窗口名存实亡/越界。这里复用 ``engine._pool_main_end``
    取主末根后截断参考序列；历史不足 ``MIN_HISTORY`` 的取数结果不参与投票
    （引擎侧同样会因历史不足剔除，口径保持一致）。

    §16.5-5（2026-11-30 第五轮）：取数接管 ``require_date``（收盘后要求末根为
    当日收盘 bar），判定见 :func:`_axis_require_date`；``DataNotReadyError``
    的票被剔除出日期轴候选并在 ``errors`` 留痕（见 :func:`_build_pool_date_axis`）。

    §17.5-4（2026-11-30 审查第六轮）：``eval_end_date`` 现在是**日期轴截止日**
    （截断到该日，主末根 ≤ 截止日）；None = 最新一日（第五轮行为不变）。

    取数失败/无数据时返回 []，调用方回退到旧的绝对下标窗口（单票场景行为
    不变，并在 ``errors`` 里留痕）。
    """
    axis, _disclosure = _build_pool_date_axis(codes, datalen, eval_end_date=eval_end_date, errors=errors)
    return axis


def _period_date_range(result: dict, *, include_exit: bool = False) -> Optional[dict]:
    """原模式核对调仓日，训练选参另核对最终估值日。"""
    periods = result.get("period_dates") or []
    dates = [p["start"] for p in periods if p.get("start")]
    if not dates:
        return None
    return {"start": min(dates), "end": max(p["end"] for p in periods) if include_exit else max(dates)}


def _weight_candidates(strategy_name: str) -> dict[str, dict[str, float]]:
    """只扰动可按历史时点还原的正权重。先放基准，同分时保留先出现的候选。"""
    strategy = get_strategy(strategy_name)
    factors = ("quality", "valuation", "momentum", "liquidity", "volatility", "dividend")
    active = {k: strategy[k] for k in factors if k in strategy and strategy[k] != 0}
    if not active or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in active.values()):
        return {}
    total = math.fsum(active.values())
    base = {k: v / total for k, v in active.items()}
    candidates = {"baseline": base}
    if len(base) > 1:
        for factor in base:
            candidates[factor] = {k: (v + (0.05 if k == factor else 0)) / 1.05 for k, v in base.items()}
    return candidates


def _checked_simulation(ctx: SimContext) -> dict:
    """仅接受有可核对起止日期的有限收益。末日是估值日，含在本窗内。"""
    try:
        report = simulate_strategy(ctx)
    except Exception as exc:
        logger.warning(
            "滚动回测窗口 %s 至 %s 运行失败，异常类型 %s", ctx.eval_start_date, ctx.eval_end_date, type(exc).__name__
        )
        return {"error": f"{type(exc).__name__}: {exc}"}
    if not isinstance(report, dict):
        return {"error": "引擎未返回评估结果"}
    if report.get("error"):
        return report
    returns = report.get("returns") or []
    if not returns or not all(type(r) in (float, int) and math.isfinite(r) for r in returns):
        return {"error": "收益序列为空或含无效值"}
    periods = report.get("period_dates") or []
    if len(periods) != len(returns):
        return {"error": "交易日期与收益未对齐"}
    previous_end = ctx.eval_start_date
    for period in periods:
        if not isinstance(period, dict) or not all(isinstance(period.get(k), str) for k in ("start", "end")):
            return {"error": "交易日期缺失"}
        if not previous_end <= period["start"] < period["end"] <= ctx.eval_end_date:
            return {"error": "交易日期重叠或超出本窗"}
        previous_end = period["end"]
    score = (math.prod(1 + r / 100 for r in returns) - 1) * 100
    if not math.isfinite(score):
        return {"error": "复合收益无效"}
    return {**report, "net_return_pct": score}


def _select_weights(train: SimContext, candidates: dict, window: dict) -> dict:
    """只接收训练上下文，保留胜出试验的原始结果，无需重跑。"""
    best = None
    scores = window["trial_scores"]
    for name, weights in candidates.items():
        report = _checked_simulation(replace(train, weights=weights.copy()))
        if report.get("error"):
            if name == "baseline" and train.universe_history:
                window["train_universe_history"] = report.get("survivorship_bias_disclosure", {}).get(
                    "universe_history"
                )
            window["trial_errors"][name] = report["error"]
            continue
        score = report["net_return_pct"]
        scores[name] = score
        if best is None or score > best["net_return_pct"]:
            best = report
            winner = name
    window.update(valid_trials=len(scores), baseline_score=scores.get("baseline"))
    if best is None or len(scores) < 2 or "baseline" not in scores:
        return {"error": "训练基准不可用或有效候选不足两组"}
    window.update(
        selected_weights=candidates[winner].copy(), selected_score=best["net_return_pct"], selected_trial=winner
    )
    return best


def _record_history(result: WalkForwardResult, window: dict, report: dict, stage: str) -> None:
    qe = (report.get("survivorship_bias_disclosure") or {}).get("quality_excluded")
    if qe:
        merged = {**(window.get("quality_excluded") or {}), **qe}
        window["quality_excluded"] = dict(sorted(merged.items()))
    if result.config.universe_history:
        detail = report.get("survivorship_bias_disclosure", {}).get("universe_history")
        if detail:
            window[f"{stage}_universe_history"] = detail
        for warning in report.get("data_warnings", []):
            result.errors.append(f"window {window['window']} {stage}: {warning}")
    elif result.config.train_weights:
        for warning in report.get("data_warnings", []):
            msg = str(warning)
            if msg not in result.errors:
                result.errors.append(msg)


def run_walk_forward(config: WalkForwardConfig) -> WalkForwardResult:
    """固定策略沿用原调度。训练选参时在本次运行内固定取数快照。"""
    with reuse_inputs(freeze_missing=config.train_weights or config.universe_history is not None):
        return _run_walk_forward(config)


def _run_walk_forward(config: WalkForwardConfig) -> WalkForwardResult:
    """执行 walk-forward 回测。

    流程：
    1. 先算覆盖全部窗口的 max_total_days = (n_windows-1)*step + train_days + test_days；
       所有窗口的 IS/OOS 都传该值作 total_days（P0-1：bars 右对齐"今天"，
       datalen 必须恒定，否则 eval 边界与真实日期错位、OOS 全部重叠）。
    2. 构建池级日期轴，把窗口偏移翻译成真实日期（P1-3，2026-11-30 第二轮：
       绝对 bar 下标在异构历史长度股票池下会错位）。对每个窗口 w：
       - IS 评估段 = 日期轴 [MIN_HISTORY, window_offset + w*step + train_days)
       - OOS 评估段 = 日期轴 [window_offset + w*step + train_days,
         window_offset + w*step + train_days + test_days)
       - 日期轴不可用时回退旧下标口径（eval_start/eval_end）。
    3. 在 IS 段运行 simulate_strategy（引擎按每只票自身日期映射 index）
    4. 在 OOS 段运行 simulate_strategy
    5. 汇总所有窗口的 OOS 收益

    §17.5-4（2026-11-30 审查第六轮）：``config.eval_end_date`` 显式给出时，
    日期轴截断到该日、``window_offset`` 使最后一个 OOS 窗口末端 = 截止日
    （历史截止场景：轴与评估都不要求当日收盘 bar）；默认 None 时
    ``window_offset=0``，与第五轮行为完全一致。

    Returns:
        WalkForwardResult 含 OOS 夏普/胜率/回撤 + IS 参考
    """
    result = WalkForwardResult(config=config)
    step = config.step_days or config.test_days
    # §17.5-4（第六轮）：评估截止日（None = 最新一日，第五轮行为不变）。
    # 历史截止日越早，取数越需要更深：按"截止日→今天"的日历日数追加深度，
    # 保证截断到截止日后日期轴/引擎仍覆盖全部窗口历史。
    eval_end_date = _normalize_eval_end_date(config.eval_end_date)
    extra_bars = _eval_end_extra_bars(eval_end_date)
    history = config.universe_history
    costs = {
        k: getattr(config, k) for k in ("initial_capital", "commission", "stamp_tax", "slippage", "min_commission")
    }
    candidates = {}
    if config.train_weights:
        if min(config.n_windows, config.top_n, config.holding_days, config.train_days, config.test_days) <= 0:
            raise ValueError("窗口数量、持股数、持有期和窗口天数必须为正")
        fees = (config.commission, config.stamp_tax, config.slippage, config.min_commission)
        if (
            not math.isfinite(config.initial_capital)
            or config.initial_capital <= 0
            or any(not math.isfinite(fee) or fee < 0 for fee in fees)
        ):
            raise ValueError("训练选参要求有限正本金和有限非负费用")
        if step < config.test_days:
            raise ValueError("选参模式的测试窗不能重叠，step_days 必须不小于 test_days")
        candidates = _weight_candidates(config.strategy_name)
        result.weight_selection = {
            "objective": "maximize_train_net_compound_return_pct",
            "baseline_weights": candidates.get("baseline"),
            "candidate_count": len(candidates),
            "step_days": step,
            "costs": costs,
            "note": (
                "基准为六项可回溯因子的归一化策略权重，逐项加 0.05 再归一，同分优先基准。"
                "起止日均含，预热另计。冻结权重，禁用市场叠加、筹码和实时 ST 名单，按板块限幅。"
                "财报按法定截止日与已知公告日中较晚者的次日起可见，无法还原未标注的修订。"
                + (HISTORY_NOTE if history else "未还原历史股票池。")
                + "结果仅用于样本外评估，未判定稳健性或更新策略。"
            ),
        }

    # P0-1 修复：get_kline 只返回最近 datalen 根（bars 永远右对齐"今天"），
    # 引擎把 datalen 设为 MIN_HISTORY + total_days + 10，并把 eval 边界当 bars
    # 下标。旧实现每个窗口同时递增 total_days 和下标，两者相消，导致所有 OOS
    # 窗口映射到同一段真实日期、IS 还覆盖自己的 OOS。
    # 所有窗口统一传覆盖全部窗口所需的最大数据深度，datalen 恒定。
    max_total_days = (config.n_windows - 1) * step + config.train_days + config.test_days
    # 引擎内部 datalen = MIN_HISTORY + total_days + 10；传入"含截止日历史深度"的
    # total_days，让引擎也能取到截止日之前的窗口历史（默认 extra_bars=0 不变）。
    fetch_total_days = max_total_days + extra_bars
    datalen = MIN_HISTORY + fetch_total_days + 10

    # P1-3（2026-11-30 第二轮）：窗口改用**日期口径**。
    # 绝对 bar 下标在异构历史长度股票池下 OOS/IS 日期错位（280 根 vs 200 根
    # 同一 index 相差约 3 个月）。先把窗口偏移翻译成池级日期轴上的真实日期，
    # 再把日期传给引擎，由引擎按每只票自身 K 线日期映射 index。
    #
    # §16.5-5（2026-11-30 第五轮）：日期轴取数接管 require_date——收盘后要求
    # 末根为当日收盘 bar，DataNotReadyError 的票剔除日期轴候选并在
    # errors/date_axis 留痕（不重试、不用旧/半根 bar）。日期轴以"最新一日"
    # 数据为锚（eval_end_date 为空 → 与引擎最新一日同口径）；各窗口的历史
    # 评估段仍由引擎侧 gate（eval_end_date < 当日）保证不传 require_date。
    #
    # §17.5-4（2026-11-30 审查第六轮）：eval_end_date 显式给出时，日期轴截断到
    # 该日（见 _build_pool_date_axis），窗口整体后移使最后一个 OOS 窗口末端正好
    # 落在截止日——历史截止场景下轴与评估都不要求当日收盘 bar。
    if history:
        axis = [b.day for b in engine.history_index_bars(datalen, eval_end_date)]
        axis_disclosure = {
            "length": len(axis),
            "main_end": axis[-1] if axis else None,
            "main_end_basis": "sh000300",
            "mode": "date" if len(axis) > MIN_HISTORY else "unavailable",
            "eval_end_date": eval_end_date,
        }
    else:
        axis, axis_disclosure = _build_pool_date_axis(
            config.codes, datalen, eval_end_date=eval_end_date, errors=result.errors
        )
    result.date_axis = axis_disclosure
    date_mode = len(axis) > MIN_HISTORY
    # 历史截止：窗口整体后移，让最后一个 OOS 窗口的 test_end 索引 = 轴末根，
    # 即 oos_end_date == eval_end_date（轴主末根 ≤ 截止日；数据在该日缺失时
    # 自然落到最近的前一交易日）。None（默认）→ offset=0，第五轮行为不变。
    window_offset = 0
    if config.train_weights:
        # 新模式按交易日根数计，右对齐最后一个测试窗。负偏移仅使早期缺历史的窗失效。
        try:
            date_mode = (
                date_mode
                and axis == sorted(set(axis))
                and all(date.fromisoformat(day).isoformat() == day for day in axis)
            )
        except (ValueError, TypeError):
            date_mode = False
        if not date_mode:
            result.date_axis["mode"] = "unavailable"
        window_offset = len(axis) - max_total_days
    elif date_mode and (eval_end_date or history):
        window_offset = max(0, len(axis) - 1 - max_total_days)

    for w in range(config.n_windows):
        train_start = window_offset + w * step
        test_start = train_start + config.train_days
        # 引擎使用终点收盘价结算，选参时训练末日不得占用测试首根行情。
        train_end = test_start - 1 if config.train_weights else test_start
        test_end = test_start + config.test_days - (1 if config.train_weights else 0)

        window_info: dict[str, Any] = {
            "window": w,
            "train_start": train_start,
            "train_end": train_end,
            "test_start": test_start,
            "test_end": test_end,
        }

        if config.train_weights:
            window_info.update(
                valid_trials=0,
                baseline_score=None,
                selected_weights=None,
                selected_score=None,
                trial_scores={},
                trial_errors={},
            )
            reason = None
            if not date_mode:
                reason = "交易日期轴不可用，无法独立切分"
            elif train_start < MIN_HISTORY:
                reason = "可用历史不足以覆盖完整训练窗及预热期"
            elif min(config.train_days, config.test_days) <= config.holding_days:
                reason = "训练窗和测试窗均须覆盖至少一次完整持有及结算"
            if reason:
                for key in ("train_start", "train_end", "test_start", "test_end"):
                    idx = window_info[key]
                    window_info[f"{key}_date"] = axis[idx] if date_mode and 0 <= idx < len(axis) else None
                result.errors.append(f"window {w}: {reason}")
                result.windows.append({**window_info, "status": "insufficient_data", "reason": reason})
                continue

        if history and not date_mode:
            reason = "沪深 300 历史交易日轴不可用，无法按日期重建股票池"
            result.errors.append(f"window {w}: {reason}")
            result.windows.append({**window_info, "status": "insufficient_data", "reason": reason})
            continue
        if date_mode:
            # 可用日期轴必须覆盖本窗口末端；否则该窗口无法在日期口径下评估。
            # §14.5-3（2026-11-30 第三轮）：跳过窗口必须带机器可读 reason，
            # 只写 errors 人类文本时下游无法区分"数据不足跳过"与"回测报错"。
            if test_end >= len(axis):
                reason = f"可用历史不足（窗口需 {test_end + 1} 个交易日，实际仅 {len(axis)} 个）"
                result.errors.append(f"window {w}: {reason}，该窗口跳过")
                result.windows.append({**window_info, "status": "insufficient_data", "reason": reason})
                continue
            # IS 评估 [MIN_HISTORY, train_end)；OOS 评估 [train_end, test_end)。
            # 边界日期对所有股票一致——每只票按自身日期映射 index，不再错位。
            is_start_off = train_start if config.train_weights else MIN_HISTORY
            if history and not config.train_weights:
                is_start_off = max(MIN_HISTORY, window_offset)
            if train_end <= is_start_off:
                reason = f"IS 窗口为空（train_end={train_end} <= MIN_HISTORY={MIN_HISTORY}）"
                result.errors.append(f"window {w}: {reason}，该窗口跳过")
                result.windows.append({**window_info, "status": "insufficient_data", "reason": reason})
                continue
            window_info.update(
                {
                    "is_start_date": axis[is_start_off],
                    "is_end_date": axis[train_end],
                    "oos_start_date": axis[test_start],
                    "oos_end_date": axis[test_end],
                    # 别名（与既有字段名对齐，便于报告/下游直接读日期段）
                    "train_start_date": axis[train_start],
                    "train_end_date": axis[train_end],
                    "test_start_date": axis[test_start],
                    "test_end_date": axis[test_end],
                }
            )

        is_kwargs: dict[str, Any] = {
            "strategy_name": config.strategy_name,
            "codes": config.codes,
            "top_n": config.top_n,
            "holding_days": config.holding_days,
            # P0-1：数据深度对所有窗口恒定，不能用 train_end 表达历史区间。
            # §17.5-4：历史截止场景追加"截止日→今天"的深度，窗口在截断后的
            # 日期轴上才能取到截止日之前足够的历史。
            "total_days": fetch_total_days,
            "atr_stop_multiplier": config.atr_stop_multiplier,
            "trailing_stop_pct": config.trailing_stop_pct,
        }
        if history or config.train_weights:
            is_kwargs.update(frozen_weights=config.train_weights, universe_history=history, **costs)
        if date_mode:
            is_ctx = SimContext(
                **is_kwargs,
                eval_start_date=window_info["is_start_date"],
                eval_end_date=window_info["is_end_date"],
            )
        else:
            # 日期轴不可用（单票/取数失败）：回退旧下标口径，行为不变。
            is_ctx = SimContext(**is_kwargs, eval_start=0, eval_end=train_end)

        # IS（训练段）回测——因子历史含窗口前数据
        if config.train_weights:
            is_result = _select_weights(is_ctx, candidates, window_info)
            if window_info["trial_errors"] and "error" not in is_result:
                result.errors.append(f"window {w}: 部分训练试验失败，详见 trial_errors")
        else:
            is_result = simulate_strategy(is_ctx)
        _record_history(result, window_info, is_result, "train")
        if "error" in is_result:
            reason = f"IS: {is_result['error']}"
            result.errors.append(f"window {w} IS: {is_result['error']}")
            result.windows.append({**window_info, "status": "is_error", "reason": reason})
            continue
        is_returns = is_result.get("returns", [])

        # OOS（测试段）回测——因子历史含 train 段
        # （修复：原实现不传窗口边界，OOS 数据被 IS 见过，无样本外意义）
        if date_mode:
            oos_ctx = SimContext(
                **is_kwargs,
                eval_start_date=window_info["oos_start_date"],
                eval_end_date=window_info["oos_end_date"],
            )
        else:
            oos_ctx = SimContext(**is_kwargs, eval_start=train_end, eval_end=test_end)
        if config.train_weights:
            oos_ctx.weights = window_info["selected_weights"].copy()
            oos_result = _checked_simulation(oos_ctx)
        else:
            oos_result = simulate_strategy(oos_ctx)
        _record_history(result, window_info, oos_result, "test")
        if "error" in oos_result:
            reason = f"OOS: {oos_result['error']}"
            result.errors.append(f"window {w} OOS: {oos_result['error']}")
            result.windows.append({**window_info, "status": "oos_error", "reason": reason})
            continue

        oos_returns = oos_result.get("returns", [])
        if config.train_weights:
            window_info["oos_total_return_pct"] = oos_result["net_return_pct"]
            for stage, report in (("train", is_result), ("test", oos_result)):
                gaps = report.get("missing_finance_codes", [])
                window_info[f"{stage}_missing_finance_codes"] = gaps
                if gaps or (report.get("is_degraded") and not report.get("data_warnings")):
                    label = "训练" if stage == "train" else "测试"
                    result.errors.append(f"window {w}: {label}期存在无可见财报或财务来源降级，结果仅供核对")

        result.oos_returns.extend(oos_returns)
        # 记录本窗真实入池名单（优先 OOS 报告，缺失时回退 IS 报告；引擎会返回
        # effective_universe_codes）。时间 OOS 证据据此校验池规模与指纹。
        window_codes = oos_result.get("effective_universe_codes") or is_result.get("effective_universe_codes") or []
        window_members = sorted({normalize_quote_code(c) for c in window_codes if c})
        if window_members:
            result.effective_universe_codes = sorted(set(result.effective_universe_codes) | set(window_members))
            result.effective_universe_size = len(result.effective_universe_codes)
            if not result.min_window_universe_size or len(window_members) < result.min_window_universe_size:
                result.min_window_universe_size = len(window_members)
        # IS 指标改为**汇总后**计算（原先逐窗口算夏普再取算术平均）。
        # IS 与 OOS 必须同口径才可比：OOS 是全窗口期收益拼接后算一次夏普，
        # 若 IS 用"各窗口夏普的算术平均"（= mean of Sharpes），两者差异既来自
        # 样本外本身、也来自聚合方式，IS/OOS 对比失去意义。
        result.is_returns.extend(is_returns)
        result.n_valid_windows += 1

        # 单窗口明细仍按本窗口自身收益计算（仅用于逐窗展示，不参与汇总口径）
        win_is_total = 1.0
        for r in is_returns:
            win_is_total *= 1 + r / 100
        win_is_total = (win_is_total - 1) * 100

        result.windows.append(
            {
                **window_info,
                "status": "ok",
                "is_returns": is_returns,
                # P1-3：实际评估日期区间（与声明的 IS/OOS 日期段核对，防越界/重叠）
                "is_date_range": _period_date_range(is_result, include_exit=config.train_weights),
                "is_sharpe": round(_calc_sharpe(is_returns, holding_days=config.holding_days), 2),
                "is_total_return_pct": round(win_is_total, 2),
                "oos_returns": oos_returns,
                "oos_date_range": _period_date_range(oos_result, include_exit=config.train_weights),
                "oos_avg_return_pct": round(sum(oos_returns) / len(oos_returns) if oos_returns else 0, 2),
                "oos_win_rate_pct": round(
                    (sum(1 for r in oos_returns if r > 0) / len(oos_returns) * 100 if oos_returns else 0),
                    1,
                ),
                # P1-14：逐窗透传因子降维说明，供 walk-forward 报告披露
                "factor_degradation": oos_result.get("factor_degradation", []),
            }
        )

    if config.train_weights:
        selection = result.weight_selection
        selection["valid_trials"] = sum(w["valid_trials"] for w in result.windows)
        selection["status"] = (
            "unavailable" if not result.n_valid_windows else ("partial" if result.errors else "complete")
        )

    # 汇总 OOS 指标
    if result.oos_returns:
        result.oos_total_return = 1.0
        for r in result.oos_returns:
            result.oos_total_return *= 1 + r / 100
        result.oos_total_return = (result.oos_total_return - 1) * 100

        result.oos_avg_return = sum(result.oos_returns) / len(result.oos_returns)
        result.oos_win_rate = sum(1 for r in result.oos_returns if r > 0) / len(result.oos_returns) * 100
        result.oos_sharpe = _calc_sharpe(result.oos_returns, holding_days=config.holding_days)
        result.oos_max_drawdown = _calc_max_drawdown(result.oos_returns)

    # IS 指标与 OOS 同口径：全窗口期收益拼接后算一次（不是各窗口夏普的平均）
    if result.is_returns:
        is_total = 1.0
        for r in result.is_returns:
            is_total *= 1 + r / 100
        result.is_total_return = (is_total - 1) * 100
        result.is_sharpe = _calc_sharpe(result.is_returns, holding_days=config.holding_days)

    return result
