"""专家圆桌决策引擎（编排层）。

保持原有公开 API 不变，内部委托给 market_detector / vote_engine / formatter。

公开 API：
- detect_market_state(index_quote, kline_data, breadth_data) -> dict
- aggregate_votes(expert_results, market_state, horizon, calibration_factor) -> dict
- aggregate_group_votes(expert_results, group, calibration_factor) -> dict
- run_debate(stock_code, expert_results, market_state, horizon) -> dict  (v2.4.3 新增)
- format_debate_output(result) -> str
- format_debate_brief(result) -> str  (v2.4.0 新增)
- format_debate_card(result) -> str
- format_group_output(result) -> str
"""

import logging
from typing import Optional

from experts.market_detector import detect_market_state
from experts.vote_engine import aggregate_votes, aggregate_group_votes
from common.exceptions.silent_fallback import log_silent_fallback
from experts.formatter import (
    format_debate_output,
    format_debate_brief,
    format_debate_card,
    format_group_output,
)

_logger = logging.getLogger(__name__)


def run_debate(
    stock_code: str,
    expert_results: list,
    market_state: Optional[dict] = None,
    horizon: str = "medium",
    *,
    prefer_horizon: bool = False,
    veto_results: Optional[dict] = None,
    stock_data: Optional[dict] = None,
    record: bool = True,
    group: Optional[str] = None,
    adaptive: bool = False,
) -> dict:
    """运行完整 debate 流程：校准因子回灌 + 风险分级 + 投票聚合 + 预测落库。

    v2.4.3 引入：闭环编排器，将 SKILL.md 中散落的
    "取校准因子 -> aggregate_votes -> record_prediction" 收敛为单一入口。

    v2.5.0 Phase 2：新增 stock_data 参数，自动调用 veto_evaluator 评估
    veto_conditions 并生成 risk_coefficients，实现风险分级（刚性底线归零 +
    弹性系数折扣）。若同时传入 veto_results，risk_coefficients 优先。

    Args:
        stock_code: 股票代码（sh600989）
        expert_results: 专家评分结果列表（含 name/score/direction/group 等）
        market_state: detect_market_state 返回的 dict，None 时内部调用
        horizon: 投资期限 short/medium/long
        prefer_horizon: 期限权重优先于市场状态权重
        veto_results: 否决条件字典（向后兼容，优先级低于 risk_coefficients）
        stock_data: 股票数据 dict（含 finance/quote/kline_features），
                    传入时自动评估 veto_conditions 生成 risk_coefficients
        group: 显式单组模式 long_term / short_term；默认双组，不从有效票推断。
        adaptive: 仅试算同环境、同期限及标准验证窗口的组内权重，强制不落库。
        record: 是否把本次预测落库到校准库（默认 True）。
                探索/试跑场景可传 False——落库会参与未来的校准因子计算与
                胜率统计，临时数据不应污染真实校准历史。

    Returns:
        aggregate_votes 的返回 dict，附加：
        - _pred_id: 预测记录 ID（落库失败或 record=False 时为 None）
        - _calibration_factor: 使用的校准因子
        - _risk_coefficients: 使用的风险系数（如有）
    """
    # 只按用户显式选择分派。双组中的实际弃权仍交给冲突裁决。
    calibration_factor = 0.0
    calibration_weights_enabled = False
    if group is not None:
        if group not in ("long_term", "short_term"):
            raise ValueError(f"未知专家组: {group}")
        expert_results = [r for r in expert_results if r.get("group", group) == group]
    else:
        try:
            from experts.calibration import calibration_weights_allowed, compute_calibration_factor

            calibration_weights_enabled = calibration_weights_allowed()
            if calibration_weights_enabled:
                calibration_factor = compute_calibration_factor()
        except Exception as e:
            _logger.debug("获取校准因子失败，使用默认 0.0: %s", e)

    # 1.5. 风险分级：自动评估 veto_conditions 生成 risk_coefficients（v2.5.0）
    risk_coefficients = None
    if stock_data is not None:
        try:
            from experts.veto_evaluator import evaluate_veto_conditions
            from experts.registry import EXPERT_REGISTRY

            # 只评估 expert_results 中实际参与的专家
            active_names = {r.get("name") for r in expert_results if r.get("name")}
            active_profiles = {name: EXPERT_REGISTRY[name] for name in active_names if name in EXPERT_REGISTRY}
            if active_profiles:
                _, risk_coefficients = evaluate_veto_conditions(stock_data, active_profiles)
                # 过滤掉无折扣的专家（coeff=1.0），减少 notes 噪声
                risk_coefficients = {name: coeff for name, coeff in risk_coefficients.items() if coeff < 1.0} or None
        except Exception as e:
            _logger.warning("风险分级评估失败（不影响 debate 结果）: %s", e)

    # 只使用调用方已有的环境。投票引擎的默认“震荡”不能作为历史证据。
    from experts.calibration import market_label

    context = market_state or {}
    market = market_label(context.get("state"))
    if context.get("observed") is False or "fail-safe" in str(context.get("reason", "")):
        market = None
    preview = None
    weights = None
    if adaptive:
        from experts.adaptive import adaptive_calibration
        from experts.calibration import EXPERT_HORIZON_DAYS, INVESTMENT_HORIZONS
        from experts.types import ABSTAIN

        record = False
        names = {
            r["name"]
            for r in expert_results
            if r.get("name") and r.get("score") is not None and not r.get("abstain") and r.get("direction") != ABSTAIN
        }
        weights = dict.fromkeys(names, 1.0)
        if market and horizon in INVESTMENT_HORIZONS:
            preview = adaptive_calibration(market_state=market, horizon=horizon, require_dated=True)
            preview["items"] = [
                row
                for row in preview["items"]
                if row["expert"] in names and row["window_days"] == EXPERT_HORIZON_DAYS[row["expert"]]
            ]
            weights.update({row["expert"]: row["weight"] for row in preview["items"]})
        else:
            preview = {"items": [], "note": "未取得有效市场环境或投资期限，所有专家使用中性权重。"}
        preview["weights"] = weights

    # 2. 投票聚合
    if group is not None:
        result = aggregate_group_votes(
            expert_results,
            group=group,
            veto_results=veto_results,
            risk_coefficients=risk_coefficients,
            adaptive_weights=weights,
        )
    else:
        result = aggregate_votes(
            expert_results,
            market_state=market_state,
            horizon=horizon,
            calibration_factor=calibration_factor,
            prefer_horizon=prefer_horizon,
            veto_results=veto_results,
            risk_coefficients=risk_coefficients,
            adaptive_weights=weights,
            apply_calibration=calibration_weights_enabled,
        )
    if preview is not None:
        result["_adaptive_calibration"] = preview

    # 2.5. 反思记忆注入（v1.24.0）：把每位参与专家的近期错误教训挂到
    # 结果上（近 LESSON_INJECT_LIMIT 条），formatter 渲染成"上轮教训"段。
    # 让下一轮 debate 能看到"这位专家上次在这类判断上栽在哪"。
    lessons_by_expert: dict = {}
    try:
        from experts.calibration import get_calibration, LESSON_INJECT_LIMIT

        calibration = get_calibration()
        for r in expert_results:
            name = r.get("name")
            if not name:
                continue
            rec = calibration.get(name, {})
            lessons = rec.get("lessons", [])[-LESSON_INJECT_LIMIT:]
            if lessons:
                lessons_by_expert[name] = lessons
    except Exception as e:
        _logger.debug("反思记忆读取失败（不影响 debate 结果）: %s", e)
    if lessons_by_expert:
        result["_lessons"] = lessons_by_expert

    # 3. 落库预测记录
    pred_id = None
    if record and (group is None or result["votes"]["total"] > 0):
        try:
            from experts.calibration import record_prediction

            # 兼容双组/单组返回结构
            composite = result.get("composite_score") or result.get("avg_score", 0.0)
            # 落库用**原始判断分**（_original_score），而非被风险折扣/否决改写后的
            # score——校准评估的是专家自己的判断，折价分会让胜率失去意义。
            from experts.types import ABSTAIN

            expert_scores = {
                r.get("name"): r.get("_original_score", r.get("score", 50.0))
                for r in result.get("expert_results", [])
                if r.get("name") and r.get("score") is not None and not r.get("abstain")
            }
            abstained_experts = [
                r.get("name")
                for r in expert_results
                if r.get("name") and (r.get("abstain") or r.get("direction") == ABSTAIN or r.get("score") is None)
            ]
            pred_id = record_prediction(
                stock_code=stock_code,
                expert_scores=expert_scores,
                direction=result.get("direction", "中性"),
                composite_score=float(composite),
                market_state=market,
                horizon=horizon,
                confidence=result.get("confidence"),
                abstained_experts=abstained_experts,
            )
        except Exception as e:
            _logger.warning("记录预测失败（不影响 debate 结果）: %s", e)

    # 自动检查到期待验证预测数（不拉价格，不标记 verified），
    # 提示用户有 pending 预测需手动 `calibration verify` 拉价验证
    try:
        from experts.calibration import get_pending_predictions

        pending = get_pending_predictions()
        if pending:
            result["_pending_verification_count"] = len(pending)
    except Exception as exc:
        log_silent_fallback("decide.run_debate", exc)
        pass

    result["_pred_id"] = pred_id
    result["_calibration_factor"] = calibration_factor
    if risk_coefficients is not None:
        result["_risk_coefficients"] = risk_coefficients
    return result


__all__ = [
    "detect_market_state",
    "aggregate_votes",
    "aggregate_group_votes",
    "run_debate",
    "format_debate_output",
    "format_debate_brief",
    "format_debate_card",
    "format_group_output",
]
