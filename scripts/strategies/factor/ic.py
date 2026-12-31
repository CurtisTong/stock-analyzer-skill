"""因子 IC（Information Coefficient）计算与持久化。

手写 Spearman rank correlation（无 scipy 依赖）。
按 regime 分桶计算 IC，用于动态调整 overlay 权重。

数据流：
  backtest engine 存 per-factor parts + return_pct + regime
  -> compute_all_factor_ic 按 regime 分桶计算 IC
  -> save_ic 持久化到 data/factor_ic.json
  -> live path 的 compute_overlay_weights 读取 IC 动态调整 multiplier

IC 解读：
  IC > 0：因子有效（高因子分 -> 高收益）
  IC < 0：因子失效或反向（高因子分 -> 低收益）
  IC ≈ 0：因子无预测力

贝叶斯式融合：
  IC > 0 -> 保持基础 multiplier
  IC < 0 -> 线性衰减至 min_mult（0.5）
"""

import json
import logging
import statistics
from datetime import datetime
from pathlib import Path
from typing import Dict, List
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

IC_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "factor_ic.json"


def _rank(values: List[float]) -> List[float]:
    """计算 rank（平均秩处理并列）。"""
    indexed = sorted(enumerate(values), key=lambda x: x[1])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(indexed):
        j = i
        while j + 1 < len(indexed) and indexed[j + 1][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + j) / 2 + 1  # 1-based
        for k in range(i, j + 1):
            ranks[indexed[k][0]] = avg_rank
        i = j + 1
    return ranks


def _pearson(x: List[float], y: List[float]) -> float:
    """手写 Pearson 相关系数。"""
    n = len(x)
    if n < 3:
        return 0.0
    mx, my = statistics.mean(x), statistics.mean(y)
    cov = sum((xi - mx) * (yi - my) for xi, yi in zip(x, y))
    sx = sum((xi - mx) ** 2 for xi in x) ** 0.5
    sy = sum((yi - my) ** 2 for yi in y) ** 0.5
    if sx == 0 or sy == 0:
        return 0.0
    return cov / (sx * sy)


def compute_factor_ic(selections: List[dict], factor: str) -> float:
    """计算单因子 IC（逐日截面 Spearman rank correlation 的跨日平均）。

    标准 rank IC = 每日**截面**秩相关，再跨日平均。把不同日期的 (score, return)
    混池算单一相关是错误做法（P0-4）：日期间水平漂移会污染"截面"相关性。
    每条 selections 需含 ``date``（YYYY-MM-DD）、``parts[factor]``、``return_pct``。

    Args:
        selections: backtest 输出（全量候选明细，含未入选 top_n 的股票）
        factor: 因子名（如 "momentum"）

    Returns:
        跨日平均 IC [-1, 1]；无有效截面（单日 < 5 只）返回 0.0
    """
    daily: Dict[str, list] = {}
    for s in selections:
        score = s.get("parts", {}).get(factor)
        # 优先使用无止损/无成本纯前瞻收益，缺失时回退 return_pct（向后兼容）
        ret = s.get("forward_return_pct")
        if ret is None:
            ret = s.get("return_pct")
        date = s.get("date")
        if score is None or ret is None or not date:
            continue
        daily.setdefault(date, []).append((float(score), float(ret)))

    ic_values = []
    for pairs in daily.values():
        if len(pairs) < 5:  # 单日截面样本不足，不纳入
            continue
        scores = [p[0] for p in pairs]
        # B1 修复：单日截面因子分全为常数（如财务/筹码缺失统一回退中性分）时
        # 无区分度，不得将假 0.0 纳入跨日均值稀释真实有效日的 IC。
        if len(set(scores)) <= 1:
            continue
        returns = [p[1] for p in pairs]
        ic_values.append(_pearson(_rank(scores), _rank(returns)))
    if not ic_values:
        return 0.0
    return round(sum(ic_values) / len(ic_values), 6)


def compute_factor_ic_stats(selections: List[dict], factor: str) -> Dict[str, float]:
    """逐日截面 IC 统计：均值 + ICIR + 覆盖天数 + 有效分化天数 + 样本数。

    Returns:
        {ic: 有效分化日均值, icir: 均值/标准差（>=2 有效日时）,
         days: 满足样本门槛的截面总天数, valid_days: 非全常数分化天数,
         samples: 总样本数, constant_days: 全截面常数天数}
    """
    daily: Dict[str, list] = {}
    for s in selections:
        score = s.get("parts", {}).get(factor)
        # 优先使用无止损/无成本纯前瞻收益，缺失时回退 return_pct（向后兼容）
        ret = s.get("forward_return_pct")
        if ret is None:
            ret = s.get("return_pct")
        date = s.get("date")
        if score is None or ret is None or not date:
            continue
        daily.setdefault(date, []).append((float(score), float(ret)))

    valid_ic_values = []
    total_days = 0
    samples = 0
    constant_days = 0
    for pairs in daily.values():
        if len(pairs) < 5:
            continue
        total_days += 1
        samples += len(pairs)
        scores = [p[0] for p in pairs]
        returns = [p[1] for p in pairs]
        if len(set(scores)) <= 1:
            constant_days += 1
            continue
        valid_ic_values.append(_pearson(_rank(scores), _rank(returns)))
    if total_days == 0 or not valid_ic_values:
        return {
            "ic": 0.0,
            "icir": 0.0,
            "days": total_days,
            "valid_days": 0,
            "samples": samples,
            "constant_days": constant_days,
        }

    mean = sum(valid_ic_values) / len(valid_ic_values)
    if len(valid_ic_values) >= 2:
        stdev = statistics.stdev(valid_ic_values) or 1e-9
        icir = mean / stdev
    else:
        icir = 0.0
    return {
        "ic": round(mean, 6),
        "icir": round(icir, 4),
        "days": total_days,
        "valid_days": len(valid_ic_values),
        "samples": samples,
        "constant_days": constant_days,
    }


def filter_informative_ic(
    ic_by_regime: Dict[str, Dict[str, float]],
    selections: List[dict],
) -> Dict[str, Dict[str, float]]:
    """过滤持久化 IC：剔除在对应 regime 下无有效分化日（全常数或零样本）的因子。

    避免因数据缺失回退常数分产生的假 ``0.0`` 写入 ``factor_ic.json``。
    """
    filtered: Dict[str, Dict[str, float]] = {}
    for regime_val, factor_map in ic_by_regime.items():
        regime_sels = [s for s in selections if s.get("regime") == regime_val]
        kept: Dict[str, float] = {}
        for factor, ic_val in factor_map.items():
            stats = compute_factor_ic_stats(regime_sels, factor)
            if stats.get("valid_days", 0) > 0:
                kept[factor] = ic_val
        if kept:
            filtered[regime_val] = kept
    return filtered


def compute_all_factor_ic(selections: List[dict]) -> Dict[str, float]:
    """计算所有因子的 IC。

    Args:
        selections: backtest 输出列表

    Returns:
        {factor_name: ic_value} dict
    """
    factors = set()
    for s in selections:
        factors.update(s.get("parts", {}).keys())
    return {f: compute_factor_ic(selections, f) for f in factors}


def compute_ic_by_regime(selections: List[dict]) -> Dict[str, Dict[str, float]]:
    """按 regime 分桶计算 IC。

    Args:
        selections: backtest 输出，每条含 regime 字段

    Returns:
        {regime_value: {factor: ic}} dict
    """
    ic_by_regime = {}
    regimes = set(s.get("regime") for s in selections if s.get("regime"))
    for regime_val in regimes:
        assert regime_val is not None
        regime_selections = [s for s in selections if s.get("regime") == regime_val]
        ic_by_regime[regime_val] = compute_all_factor_ic(regime_selections)
    return ic_by_regime


def ic_to_multiplier(ic: float, base_mult: float, min_mult: float = 0.5) -> float:
    """IC 转换为 overlay multiplier（贝叶斯式融合）。

    IC > 0 -> 保持基础 multiplier
    IC < 0 -> 线性衰减，下限为**基础值的 min_mult 倍**

    Args:
        ic: 因子 IC 值 [-1, 1]
        base_mult: 基础 multiplier（来自 OVERLAY_MATRIX）
        min_mult: 相对衰减下限（默认 0.5 = 最多衰减到基础值一半）

    Returns:
        调整后的 multiplier
    """
    if ic >= 0:
        return base_mult
    # IC < 0: 线性衰减（ic=-1 -> 基础值×0，ic=0 -> 基础值×1），
    # 但不得低于基础值的 min_mult 倍——绝对地板（max(min_mult, ...)）会在
    # base_mult 已被 extreme_drop 压低时把 IC<0 的衰减"拉回去"，反向削弱
    # 崩盘保护（P1-2：极端跌幅下 IC 层反而把权重抬高了 2 倍）。
    decay = max(0, 1 + ic)  # ic=-1 -> decay=0, ic=0 -> decay=1
    return max(base_mult * min_mult, base_mult * decay)


def save_ic(ic_by_regime: Dict[str, Dict[str, float]]):
    """保存 IC 到 data/factor_ic.json（live path 读取）。

    Args:
        ic_by_regime: {regime: {factor: ic}} dict
    """
    try:
        data = {
            "updated": datetime.now().isoformat(),
            "ic": ic_by_regime,
        }
        IC_FILE.parent.mkdir(parents=True, exist_ok=True)
        IC_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2))
        logger.info("因子 IC 已保存到 %s", IC_FILE)
    except Exception as e:
        logger.warning("因子 IC 保存失败: %s", e)


IC_FRESH_DAYS = 7  # 与 overlay._load_fresh_ic 的 7 天 TTL 一致

# 最近一次 load_ic 的健康状态（供 CLI 输出 ic_stale，不做魔法重算）
IC_STATUS: Dict[str, object] = {"stale": True, "reason": "unknown", "updated": None, "age_days": None}


def ic_status() -> Dict[str, object]:
    """最近一次 load_ic 的 IC 健康状态。

    reason 取值：ok / missing / corrupt / all_zero / expired。
    stale=True 表示这份 IC 不可用于实盘加权（调用方按"没有 IC"处理）。
    """
    return dict(IC_STATUS)


def _set_ic_status(stale: bool, reason: str, updated=None, age_days=None) -> None:
    IC_STATUS.update({"stale": stale, "reason": reason, "updated": updated, "age_days": age_days})


def _all_zero(ic_by_regime: Dict[str, Dict[str, float]]) -> bool:
    """IC 全 0 / 全空：等于从没算过，不能当"有效但无预测力"。"""
    values = [
        v
        for factors in ic_by_regime.values()
        if isinstance(factors, dict)
        for v in factors.values()
        if isinstance(v, (int, float))
    ]
    return not values or all(v == 0 for v in values)


def load_ic() -> Dict[str, Dict[str, float]]:
    """读取最近 IC。

    守卫（P0-4 配套）：文件缺失 / 损坏 / 全 0 / 超过 IC_FRESH_DAYS 天，
    一律返回空 dict（= 不调整权重），并把原因记到 ic_status()，
    避免"全 0 占位"被当成真实 IC 参与加权。

    Returns:
        {regime: {factor: ic}} dict；不可用时返回空 dict
    """
    try:
        if not IC_FILE.exists():
            _set_ic_status(True, "missing")
            return {}
        data = json.loads(IC_FILE.read_text(encoding="utf-8"))
    except Exception as e:
        log_silent_fallback("ic.load_ic", e)
        logger.debug("因子 IC 读取失败: %s", e)
        _set_ic_status(True, "corrupt")
        return {}

    ic_by_regime = data.get("ic", {}) or {}
    updated = data.get("updated")
    age_days = None
    if updated:
        try:
            age_days = (datetime.now() - datetime.fromisoformat(updated)).total_seconds() / 86400
        except (TypeError, ValueError):
            age_days = None

    if _all_zero(ic_by_regime):
        _set_ic_status(True, "all_zero", updated, age_days)
        return {}
    if age_days is not None and age_days > IC_FRESH_DAYS:
        _set_ic_status(True, "expired", updated, round(age_days, 1))
        return {}
    _set_ic_status(False, "ok", updated, round(age_days, 1) if age_days is not None else None)
    return ic_by_regime
