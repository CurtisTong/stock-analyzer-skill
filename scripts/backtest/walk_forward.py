"""Walk-forward 回测框架。

将历史数据划分为多个 train + test 窗口，在 train 段优化策略参数，
在 test 段（out-of-sample）评估，汇总 OOS 性能指标。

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
from dataclasses import dataclass, field
from typing import Any, Optional

from . import engine
from .engine import MIN_HISTORY, simulate_strategy, SimContext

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

    def to_dict(self) -> dict:
        """转为 dict 便于 JSON 序列化。"""
        return {
            "config": {
                "strategy_name": self.config.strategy_name,
                "train_days": self.config.train_days,
                "test_days": self.config.test_days,
                "n_windows": self.config.n_windows,
                "top_n": self.config.top_n,
                "holding_days": self.config.holding_days,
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
        }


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


def _pool_date_axis(codes: list, datalen: int) -> list[str]:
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

    取数失败/无数据时返回 []，调用方回退到旧的绝对下标窗口（单票场景行为
    不变，并在 errors 里留痕）。
    """
    from common import parallel_fetch_dict, normalize_quote_code

    def _fetch(code):
        # 经 engine.get_kline 取数：engine 是该函数在本模块的唯一 re-export 点，
        # 单测通过 monkeypatch(engine.get_kline) 注入 fixture，不能绕过。
        return engine.get_kline(normalize_quote_code(code), scale=240, datalen=datalen)

    try:
        fetched = parallel_fetch_dict(codes, _fetch, label="walk_forward:axis")
    except Exception as e:  # noqa: BLE001 - 取数失败只降级，不阻断 walk-forward
        logger.warning("walk-forward 日期轴构建失败: %s", e)
        return []
    series = [bars for bars in fetched.values() if bars and len(bars) >= MIN_HISTORY]
    if not series:
        return []
    last_days = {idx: bars[-1].day for idx, bars in enumerate(series)}
    main_end, _basis = engine._pool_main_end(last_days)
    ref = max(series, key=len)
    if main_end:
        ref = [bar for bar in ref if bar.day <= main_end]
    return [bar.day for bar in ref]


def _period_date_range(result: dict) -> Optional[dict]:
    """从引擎结果的 period_dates 提取实际评估日期区间（供窗口核对）。"""
    dates = [p.get("start") for p in (result.get("period_dates") or []) if p.get("start")]
    if not dates:
        return None
    return {"start": min(dates), "end": max(dates)}


def run_walk_forward(config: WalkForwardConfig) -> WalkForwardResult:
    """执行 walk-forward 回测。

    流程：
    1. 先算覆盖全部窗口的 max_total_days = (n_windows-1)*step + train_days + test_days；
       所有窗口的 IS/OOS 都传该值作 total_days（P0-1：bars 右对齐"今天"，
       datalen 必须恒定，否则 eval 边界与真实日期错位、OOS 全部重叠）。
    2. 构建池级日期轴，把窗口偏移翻译成真实日期（P1-3，2026-11-30 第二轮：
       绝对 bar 下标在异构历史长度股票池下会错位）。对每个窗口 w：
       - IS 评估段 = 日期轴 [MIN_HISTORY, w*step + train_days)
       - OOS 评估段 = 日期轴 [w*step + train_days, w*step + train_days + test_days)
       - 日期轴不可用时回退旧下标口径（eval_start/eval_end）。
    3. 在 IS 段运行 simulate_strategy（引擎按每只票自身日期映射 index）
    4. 在 OOS 段运行 simulate_strategy
    5. 汇总所有窗口的 OOS 收益

    Returns:
        WalkForwardResult 含 OOS 夏普/胜率/回撤 + IS 参考
    """
    result = WalkForwardResult(config=config)
    step = config.step_days or config.test_days

    # P0-1 修复：get_kline 只返回最近 datalen 根（bars 永远右对齐"今天"），
    # 引擎把 datalen 设为 MIN_HISTORY + total_days + 10，并把 eval 边界当 bars
    # 下标。旧实现每个窗口同时递增 total_days 和下标，两者相消，导致所有 OOS
    # 窗口映射到同一段真实日期、IS 还覆盖自己的 OOS。
    # 所有窗口统一传覆盖全部窗口所需的最大数据深度，datalen 恒定。
    max_total_days = (config.n_windows - 1) * step + config.train_days + config.test_days
    datalen = MIN_HISTORY + max_total_days + 10

    # P1-3（2026-11-30 第二轮）：窗口改用**日期口径**。
    # 绝对 bar 下标在异构历史长度股票池下 OOS/IS 日期错位（280 根 vs 200 根
    # 同一 index 相差约 3 个月）。先把窗口偏移翻译成池级日期轴上的真实日期，
    # 再把日期传给引擎，由引擎按每只票自身 K 线日期映射 index。
    axis = _pool_date_axis(config.codes, datalen)
    date_mode = len(axis) > MIN_HISTORY

    for w in range(config.n_windows):
        train_start = w * step
        train_end = train_start + config.train_days
        test_start = train_end
        test_end = test_start + config.test_days

        window_info: dict[str, Any] = {
            "window": w,
            "train_start": train_start,
            "train_end": train_end,
            "test_start": test_start,
            "test_end": test_end,
        }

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
            is_start_off = MIN_HISTORY
            if train_end <= is_start_off:
                reason = f"IS 窗口为空（train_end={train_end} <= MIN_HISTORY={MIN_HISTORY}）"
                result.errors.append(f"window {w}: {reason}，该窗口跳过")
                result.windows.append({**window_info, "status": "insufficient_data", "reason": reason})
                continue
            window_info.update(
                {
                    "is_start_date": axis[is_start_off],
                    "is_end_date": axis[train_end],
                    "oos_start_date": axis[train_end],
                    "oos_end_date": axis[test_end],
                    # 别名（与既有字段名对齐，便于报告/下游直接读日期段）
                    "train_start_date": axis[train_start],
                    "train_end_date": axis[train_end],
                    "test_start_date": axis[train_end],
                    "test_end_date": axis[test_end],
                }
            )

        is_kwargs: dict[str, Any] = {
            "strategy_name": config.strategy_name,
            "codes": config.codes,
            "top_n": config.top_n,
            "holding_days": config.holding_days,
            # P0-1：数据深度对所有窗口恒定，不能用 train_end 表达历史区间。
            "total_days": max_total_days,
            "atr_stop_multiplier": config.atr_stop_multiplier,
            "trailing_stop_pct": config.trailing_stop_pct,
        }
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
        is_result = simulate_strategy(is_ctx)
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
        oos_result = simulate_strategy(oos_ctx)
        if "error" in oos_result:
            reason = f"OOS: {oos_result['error']}"
            result.errors.append(f"window {w} OOS: {oos_result['error']}")
            result.windows.append({**window_info, "status": "oos_error", "reason": reason})
            continue

        oos_returns = oos_result.get("returns", [])

        result.oos_returns.extend(oos_returns)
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
                "is_date_range": _period_date_range(is_result),
                "is_sharpe": round(_calc_sharpe(is_returns, holding_days=config.holding_days), 2),
                "is_total_return_pct": round(win_is_total, 2),
                "oos_returns": oos_returns,
                "oos_date_range": _period_date_range(oos_result),
                "oos_avg_return_pct": round(sum(oos_returns) / len(oos_returns) if oos_returns else 0, 2),
                "oos_win_rate_pct": round(
                    (sum(1 for r in oos_returns if r > 0) / len(oos_returns) * 100 if oos_returns else 0),
                    1,
                ),
                # P1-14：逐窗透传因子降维说明，供 walk-forward 报告披露
                "factor_degradation": oos_result.get("factor_degradation", []),
            }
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
