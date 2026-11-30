"""
策略注册表：管理策略定义和权重配置。
"""

import threading
from typing import Dict

# ---------- 内置策略定义 ----------
# 九因子：quality / valuation / momentum / liquidity / volatility / dividend / chip / event / analyst
# volatility 为 A 股低波动异象因子，低波动得高分
# dividend 为红利因子（2026新增），股息率+分红连续性+分红率稳定性
# chip 为筹码因子（2026新增），股东户数变化率+融资融券趋势
# event 为事件因子（#10 已灰度上线，6 策略各 0.05）
# analyst 为分析师预期因子（待调优），当前权重 0.0
# cyclical 为第 10 个已注册因子（默认权重 0），不进"9 因子"外宣口径

# RLock 守护 STRATEGIES 全局 dict 的写路径；
# 外部 12+ 个读取点（strategy_performance.py / screener.py / screening_service.py / backtest/*）
# 暂未迁移到本 API，故保留 dict 直读以避免大范围 API 变更。
# 新代码请用 get_strategy() / list_strategies() 走锁路径。
_STRATEGIES_LOCK = threading.RLock()

STRATEGIES: Dict[str, dict] = {
    "balanced": {
        "quality": 0.28,
        "valuation": 0.19,
        "momentum": 0.14,
        "liquidity": 0.05,
        "volatility": 0.14,
        "dividend": 0.05,
        "chip": 0.10,
        "event": 0.05,  # (#10) 灰度上线 0.05
        "analyst": 0.0,
        "label": "均衡精选",
    },
    "quality_value": {
        "quality": 0.29,
        "valuation": 0.33,
        "momentum": 0.05,
        "liquidity": 0.05,
        "volatility": 0.09,
        "dividend": 0.09,
        "chip": 0.05,
        "event": 0.05,  # (#10) 灰度上线 0.05
        "analyst": 0.0,
        "label": "质量价值",
    },
    "growth_momentum": {
        "quality": 0.19,
        "valuation": 0.19,
        "momentum": 0.28,
        "liquidity": 0.09,
        "volatility": 0.05,
        "dividend": 0.05,
        "chip": 0.10,
        "event": 0.05,  # (#10) 灰度上线 0.05
        "analyst": 0.0,
        "label": "成长动量",
    },
    "defensive": {
        "quality": 0.21,
        "valuation": 0.19,
        "momentum": 0.05,
        "liquidity": 0.03,
        "volatility": 0.19,
        "dividend": 0.10,
        "chip": 0.18,
        "event": 0.05,  # (#10) 灰度上线 0.05
        "analyst": 0.0,
        "label": "防守低波",
    },
    "turning_point": {
        "quality": 0.19,
        "valuation": 0.19,
        "momentum": 0.14,
        "liquidity": 0.10,
        "volatility": 0.14,
        "dividend": 0.09,
        "chip": 0.10,
        "event": 0.05,  # (#10) 灰度上线 0.05
        "analyst": 0.0,
        "label": "拐点修复",
        "two_stage": True,
    },
    "ma_volume_momentum": {
        "quality": 0.14,
        "valuation": 0.14,
        "momentum": 0.33,
        "liquidity": 0.14,
        "volatility": 0.05,
        "dividend": 0.05,
        "chip": 0.10,
        "event": 0.05,  # (#10) 灰度上线 0.05
        "analyst": 0.0,
        "label": "量价动量",
    },
}

# 策略外样本验证状态。
# 与 STRATEGIES 权重 dict 分离，避免污染业务算法的因子加权（screening_service.py:614
# 等位置用 weights.get(k, 0) 做加权和，非 float 字段会触发 TypeError）。
# 状态值：in_sample | oos_verified | unknown
# 在外样本回测完成前默认标 in_sample——立场默认怀疑，避免把拟合数字当实盘表现。
STRATEGY_VALIDATION: Dict[str, dict] = {
    "balanced": {
        "validation_status": "in_sample",
        "validation_note": "未做外样本回测；建议结合 strategy_performance.py 自校准",
    },
    "quality_value": {
        "validation_status": "in_sample",
        "validation_note": "未做外样本回测；建议结合 strategy_performance.py 自校准",
    },
    "growth_momentum": {
        "validation_status": "in_sample",
        "validation_note": "未做外样本回测；建议结合 strategy_performance.py 自校准",
    },
    "defensive": {
        "validation_status": "in_sample",
        "validation_note": "未做外样本回测；建议结合 strategy_performance.py 自校准",
    },
    "turning_point": {
        "validation_status": "in_sample",
        "validation_note": "未做外样本回测；建议结合 strategy_performance.py 自校准",
    },
    # CLAUDE.md:93 自爆：71.4% 胜率 / +6.39% 平均收益 / 5 只样本均 59.7%
    # 是样本内拟合，明确标 in_sample 提醒消费方
    "ma_volume_momentum": {
        "validation_status": "in_sample",
        "validation_note": "⚠️ 71.4% 胜率、+6.39% 平均收益为样本内拟合（5 只股票样本），未经外样本验证",
    },
}


def _safe_float(value, default: float = 0.0) -> float:
    """把 JSON 里的脏值收敛为 float（运行时覆盖文件内容不可信，禁止抛异常）。"""
    try:
        if value is None or isinstance(value, bool):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value, default: int = 0) -> int:
    """把 JSON 里的脏值收敛为 int（同上）。"""
    try:
        if value is None or isinstance(value, bool):
            return default
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _recompute_status_from_pools(oos: dict, declared_note: str) -> tuple[str, str]:
    """用 OOS JSON 的 `pools` 明细重算验证状态（不信任顶层 validation_status）。

    docs/code-review-2026-11-27.md §4.4 P1：`get_validation` 原先直接透传
    `oos.get("validation_status")`，而 `load_oos_overrides` 只 json.load 不校验
    ——手写一份
    `{"balanced":{"validation_status":"oos_verified","pools":{"default":
    {"win_rate_pct":10,"n_stocks":5,"total_return_pct":-30}}}}`
    就能让消费方（screener / backtest）读到 oos_verified。更现实的失效来自
    生产路径本身：multi_stock_backtest.py 先按单池写顶层 status，随后才做多池
    联合判定并覆盖，两步之间崩溃就留下"单池 oos_verified"。

    规则（保守优先）：
    - 有 `pools` 且 ≥1 个池 → 以 evaluate_multi_pool 重算结果为准；与顶层
      status 不一致时降级 in_sample，并在 note 里说明已按池结果重算。
    - 没有 `pools`（旧格式）→ 无法自证，一律 in_sample。
    - 重算时把池指纹与池时间戳一并传入，空指纹/过期池同样会被判 in_sample
      ——"文件纪律"不能代替内容自洽。

    Args:
        oos: 单个策略的 OOS 覆盖 dict（来自 data/strategy_oos_validation.json）
        declared_note: JSON 里已有的 validation_note（用于拼装降级说明）

    Returns:
        (validation_status, validation_note)
    """
    # 函数内延迟导入：避免 strategies/__init__ 加载时与 oos_validation 循环
    from .oos_validation import evaluate_multi_pool

    pools = oos.get("pools")
    declared = oos.get("validation_status")

    if not isinstance(pools, dict) or not pools:
        # 旧格式 / 无明细：顶层说什么都不采信，按 in_sample + 说明
        note = "缺少 pools 明细，无法自证，按 in_sample 处理"
        if declared:
            note += f"（JSON 顶层声明 {declared}，未采信）"
        return "in_sample", note

    pool_results: dict[str, tuple[float, int, float]] = {}
    pool_fingerprints: dict[str, str] = {}
    pool_timestamps: dict[str, object] = {}
    top_validated_at = oos.get("validated_at")
    for pool_type, detail in pools.items():
        if not isinstance(detail, dict):
            continue
        pool_results[pool_type] = (
            _safe_float(detail.get("win_rate_pct")),
            _safe_int(detail.get("n_stocks")),
            _safe_float(detail.get("total_return_pct")),
        )
        pool_fingerprints[pool_type] = str(detail.get("universe_fingerprint") or "")
        # 池时间戳优先；旧记录只有顶层 validated_at，退而用它（仍会被 TTL 判过期）
        pool_timestamps[pool_type] = detail.get("validated_at") or top_validated_at or ""

    if not pool_results:
        note = "pools 明细全部不可解析，无法自证，按 in_sample 处理"
        return "in_sample", note

    recomputed, pool_note = evaluate_multi_pool(pool_results, pool_fingerprints, pool_timestamps)

    if declared == recomputed:
        # 顶层与池重算一致 → 采信池重算（note 优选 JSON 自带的人类可读说明）
        return recomputed, declared_note or pool_note

    detail = declared if declared else "缺失"
    note = f"顶层状态与池结果不一致，已按池结果重算（顶层={detail} / 池重算={recomputed}）：{pool_note}"
    if declared_note and declared_note not in pool_note:
        note += f"（JSON 原 note：{declared_note}）"
    return "in_sample", note


def get_validation(name: str) -> dict:
    """获取策略的外样本验证状态。

    Args:
        name: 策略名。

    Returns:
        dict with keys ``validation_status`` (in_sample|oos_verified|unknown)
        and ``validation_note`` (str). 未知策略返回 unknown 占位。

    状态机：registry 默认值 + data/strategy_oos_validation.json 覆盖层。
    OOS JSON 由 scripts/multi_stock_backtest.py --update-validation 写入，
    运行时合并到返回值；删除 JSON 文件即恢复默认 in_sample 状态。

    P1 收紧（docs/code-review-2026-11-27.md §4.4）：覆盖层的
    ``validation_status`` **不再直接透传**，而是用 ``pools`` 明细经
    evaluate_multi_pool 重算（含池指纹完整性 + 90 天 TTL），顶层状态与
    池结果不一致或缺少 pools 时一律降级 in_sample。额外字段
    （validation_note / validated_at / win_rate_pct / n_stocks …）继续透传。
    """
    with _STRATEGIES_LOCK:
        base = STRATEGY_VALIDATION.get(
            name,
            {"validation_status": "unknown", "validation_note": ""},
        )
    # 函数内延迟导入：避免 strategies/__init__.py 加载时循环
    from .oos_validation import load_oos_overrides

    overrides = load_oos_overrides()
    oos = overrides.get(name)
    if not oos:
        return base
    if not isinstance(oos, dict):
        # 文件被手改成非 dict 值时也别炸，回落默认值
        return base

    status, note = _recompute_status_from_pools(oos, str(oos.get("validation_note") or ""))
    # 透传其余字段（validated_at / win_rate_pct / n_stocks / pools / sharpe_ratio …），
    # 让消费方仍能拿到数字；status/note 用重算结果覆盖。
    merged = {k: v for k, v in oos.items() if k not in ("validation_status", "validation_note")}
    merged["validation_status"] = status
    merged["validation_note"] = note
    return merged


# ---------- 策略注册 API ----------


def register_strategy(name: str, weights: dict, label: str = "", replace: bool = False) -> None:
    """注册新策略。

    Args:
        name: 策略名称
        weights: 因子权重 dict，需包含 quality/valuation/momentum/liquidity
                 volatility 和 dividend 为可选因子（默认 0）
        label: 策略中文标签
        replace: 是否允许覆盖已存在策略（默认 False，保护已注册策略不可变）。

    Raises:
        ValueError: 权重缺失必需键 / 权重和不等于 1.0 / 重复注册（replace=False）
    """
    weights = {**weights}
    with _STRATEGIES_LOCK:
        required_keys = {"quality", "valuation", "momentum", "liquidity"}
        if not required_keys.issubset(weights.keys()):
            raise ValueError(f"策略权重必须包含 {required_keys}")
        for opt_key in (
            "volatility",
            "dividend",
            "chip",
            "event",
            "analyst",
            "cyclical",
        ):
            if opt_key not in weights:
                weights[opt_key] = 0.0
        all_keys = required_keys | {
            "volatility",
            "dividend",
            "chip",
            "event",
            "analyst",
            "cyclical",
        }
        total = sum(weights.get(k, 0) for k in all_keys)
        if abs(total - 1.0) > 0.01:
            raise ValueError(f"权重之和应为 1.0，当前为 {total}")
        if name in STRATEGIES and not replace:
            raise ValueError(f"策略 {name!r} 已注册；如需覆盖请显式传 replace=True（保护全局状态不被并发修改）")
        STRATEGIES[name] = {**weights, "label": label or name}


def get_strategy(name: str) -> dict:
    """获取策略配置（返回拷贝，防止调用方修改污染全局注册表）。

    与 register_strategy 的 `{**weights}` 拷贝保护一致：读路径同样不暴露
    可变引用，外部改返回值不影响 STRATEGIES。
    """
    with _STRATEGIES_LOCK:
        if name not in STRATEGIES:
            raise KeyError(f"未知策略: {name}，可用: {list(STRATEGIES.keys())}")
        return {**STRATEGIES[name]}


def list_strategies() -> list:
    """列出所有策略名称。"""
    with _STRATEGIES_LOCK:
        return list(STRATEGIES.keys())


def strategy_exists(name: str) -> bool:
    """检查策略是否已注册（锁内 membership 测试，替代直接 STRATEGIES 直读）。"""
    with _STRATEGIES_LOCK:
        return name in STRATEGIES
