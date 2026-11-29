"""数据源打分模块：把"哪个数据源更可信"从经验判断变成可复核的分数。

背景（docs/free-data-tools-research.md）：本项目有 11 个数据域、39 个 fetcher，
优先级此前完全由 ``data_source.yaml`` 的静态 ``priority`` 决定。静态优先级无法
反映"某源今天一直超时""某源返回最小字段集""某源许可风险高"这类事实。

本模块按五个维度打分（权重可配，默认见 ``DEFAULT_WEIGHTS``）：

============ ============================================================
维度          取值依据
============ ============================================================
reliability  成功率 = ok / (ok + 各类错误)，429 额外扣分；样本不足给中性分
performance  平均延迟对比 latency_good_ms / latency_bad_ms 线性插值
availability 启用状态 + CircuitBreaker 状态 + 风控面冷却
quality      空结果率（"没数据"不是故障但影响可信度）+ 最小字段源惩罚
compliance   静态许可风险分级（低/中/高），见 license_risk 配置
============ ============================================================

设计约定：
- **样本不足不惩罚**：新进程/冷启动时无采样，reliability 与 performance 给中性
  70 分并在 ``reasons`` 注明，避免"没跑过 = 差评"。
- **评分只读**：不改变 failover 顺序，也不写回 YAML；由
  ``scripts/source_scores.py`` / ``monitor.py`` 展示，人工据此调优先级。
- 配置畸形一律退回默认（与 ``risk_group`` / ``rate_limiter`` 同一容错口径）。
"""

from __future__ import annotations

import logging
from typing import Any, Mapping

from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

DEFAULT_WEIGHTS: dict[str, float] = {
    "reliability": 0.35,
    "performance": 0.20,
    "availability": 0.20,
    "quality": 0.15,
    "compliance": 0.10,
}

#: 计入"错误"的 outcome（``empty`` 是"没数据"，不算源故障）
ERROR_OUTCOMES = ("rate_limited", "http_4xx", "http_5xx", "timeout", "network", "error")

#: 许可风险 -> 合规分（口径见 docs/data-source-license.md）
LICENSE_SCORE = {"low": 100.0, "medium": 60.0, "high": 30.0, "unknown": 50.0}

_DEFAULT_POLICY: dict[str, Any] = {
    "weights": dict(DEFAULT_WEIGHTS),
    "latency_good_ms": 800.0,
    "latency_bad_ms": 5000.0,
    "min_samples": 5,
    "neutral_score": 70.0,
    "minimal_penalty": 25.0,
    "minimal_providers": ("ths",),
    "license_risk": {},
}

_GRADE_THRESHOLDS = ((85.0, "A"), (70.0, "B"), (55.0, "C"), (0.0, "D"))


def _coerce_float(value: object, default: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _coerce_int(value: object, default: int) -> int:
    try:
        result = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return result if result > 0 else default


def load_policy() -> dict[str, Any]:
    """从 ``data_source.yaml`` 的 ``source_scoring`` 段读取评分策略。

    任何畸形配置都退回默认值，保证打分本身不会让调用方崩溃。
    """
    policy = {
        "weights": dict(DEFAULT_WEIGHTS),
        "latency_good_ms": _DEFAULT_POLICY["latency_good_ms"],
        "latency_bad_ms": _DEFAULT_POLICY["latency_bad_ms"],
        "min_samples": _DEFAULT_POLICY["min_samples"],
        "neutral_score": _DEFAULT_POLICY["neutral_score"],
        "minimal_penalty": _DEFAULT_POLICY["minimal_penalty"],
        "minimal_providers": tuple(_DEFAULT_POLICY["minimal_providers"]),
        "license_risk": {},
    }
    try:
        from config.loader import ConfigLoader

        raw = ConfigLoader.load("data_source.yaml").get("source_scoring")
        if not isinstance(raw, dict):
            return policy

        weights = raw.get("weights")
        if isinstance(weights, dict):
            parsed = {}
            for key in DEFAULT_WEIGHTS:
                value = _coerce_float(weights.get(key), DEFAULT_WEIGHTS[key])
                parsed[key] = max(0.0, value)
            if sum(parsed.values()) > 0:
                policy["weights"] = parsed

        good = _coerce_float(raw.get("latency_good_ms"), _DEFAULT_POLICY["latency_good_ms"])
        bad = _coerce_float(raw.get("latency_bad_ms"), _DEFAULT_POLICY["latency_bad_ms"])
        if 0 < good < bad:
            policy["latency_good_ms"], policy["latency_bad_ms"] = good, bad

        policy["min_samples"] = _coerce_int(raw.get("min_samples"), _DEFAULT_POLICY["min_samples"])
        policy["neutral_score"] = min(
            100.0, max(0.0, _coerce_float(raw.get("neutral_score"), _DEFAULT_POLICY["neutral_score"]))
        )
        policy["minimal_penalty"] = min(
            100.0,
            max(0.0, _coerce_float(raw.get("minimal_penalty"), _DEFAULT_POLICY["minimal_penalty"])),
        )

        minimal = raw.get("minimal_providers")
        if isinstance(minimal, (list, tuple)):
            policy["minimal_providers"] = tuple(str(p) for p in minimal)

        risk = raw.get("license_risk")
        if isinstance(risk, dict):
            policy["license_risk"] = {
                str(k): str(v).lower() for k, v in risk.items()
            }
    except Exception as e:
        log_silent_fallback("source_scoring.load_policy", e)
        logger.debug("加载 source_scoring 配置失败，使用默认策略: %s", e)
    return policy


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _grade(total: float) -> str:
    for threshold, label in _GRADE_THRESHOLDS:
        if total >= threshold:
            return label
    return "D"


def _score_reliability(sample: Mapping[str, Any], policy: Mapping[str, Any]) -> tuple[float, str]:
    outcomes = sample.get("outcomes") or {}
    ok = int(outcomes.get("ok", 0))
    errors = sum(int(outcomes.get(name, 0)) for name in ERROR_OUTCOMES)
    relevant = ok + errors
    if relevant < int(policy["min_samples"]):
        return float(policy["neutral_score"]), f"样本不足({relevant}次)，可靠性按中性分"
    rate_limited = int(outcomes.get("rate_limited", 0))
    base = ok / relevant * 100.0
    penalty = min(30.0, rate_limited / relevant * 100.0)
    score = _clamp(base - penalty)
    detail = f"成功率 {base:.1f}%（ok={ok}/有效={relevant}）"
    if penalty > 0:
        detail += f"，429 占比 {rate_limited / relevant * 100:.1f}% 扣 {penalty:.1f} 分"
    return score, detail


def _score_performance(sample: Mapping[str, Any], policy: Mapping[str, Any]) -> tuple[float, str]:
    total = int(sample.get("total", 0))
    avg_ms = float(sample.get("avg_ms") or 0.0)
    if total <= 0 or avg_ms <= 0:
        return float(policy["neutral_score"]), "无延迟样本，性能按中性分"
    good = float(policy["latency_good_ms"])
    bad = float(policy["latency_bad_ms"])
    if avg_ms <= good:
        score = 100.0
    elif avg_ms >= bad:
        score = 0.0
    else:
        score = (bad - avg_ms) / (bad - good) * 100.0
    return _clamp(score), f"平均延迟 {avg_ms:.0f}ms（good≤{good:.0f}/bad≥{bad:.0f}）"


def _score_availability(*, enabled: bool, cb_state: str, cooling: bool) -> tuple[float, str]:
    if not enabled:
        return 0.0, "配置已禁用（enabled: false）"
    if cooling:
        return 40.0, "风控面冷却中（403 封禁或连续网络失败）"
    state = (cb_state or "closed").lower()
    if state == "open":
        return 10.0, "熔断器已打开"
    if state == "half_open":
        return 60.0, "熔断器试探中（half_open）"
    return 100.0, "熔断器正常（closed）"


def _score_quality(
    provider: str, sample: Mapping[str, Any], policy: Mapping[str, Any]
) -> tuple[float, str]:
    total = int(sample.get("total", 0))
    empty = int((sample.get("outcomes") or {}).get("empty", 0))
    score = 100.0
    details = []
    if total > 0 and empty > 0:
        empty_rate = empty / total
        penalty = empty_rate * 60.0
        score -= penalty
        details.append(f"空结果率 {empty_rate * 100:.1f}% 扣 {penalty:.1f} 分")
    if provider in tuple(policy["minimal_providers"]):
        penalty = float(policy["minimal_penalty"])
        score -= penalty
        details.append(f"最小字段源（is_minimal）扣 {penalty:.0f} 分")
    if not details:
        details.append("空结果率 0%，字段完整")
    return _clamp(score), "；".join(details)


def _score_compliance(provider: str, policy: Mapping[str, Any]) -> tuple[float, str]:
    risk = (policy.get("license_risk") or {}).get(provider, "unknown")
    score = LICENSE_SCORE.get(risk, LICENSE_SCORE["unknown"])
    label = {"low": "低", "medium": "中", "high": "高"}.get(risk, "未标注")
    return score, f"许可风险 {label}"


def score_provider(
    provider: str,
    *,
    sample: Mapping[str, Any] | None = None,
    domain: str | None = None,
    domains: list[str] | None = None,
    enabled: bool = True,
    cb_state: str = "closed",
    cooling: bool = False,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """给单个 provider 打分（纯函数，便于测试与复用）。

    Args:
        provider: provider 名（如 ``eastmoney``）
        sample: ``MetricsCollector.snapshot()[provider]`` 的原始计数；
            缺省视为"无采样"
        domain: 单域视角（可选）
        domains: 该 provider 覆盖的数据域（可选）
        enabled: 配置是否启用
        cb_state: 熔断器状态（closed/half_open/open）
        cooling: 是否处于风控面冷却
        policy: 评分策略（缺省读配置）

    Returns:
        {provider, domain(s), total, grade, dimensions, samples, reasons}
    """
    effective = dict(policy) if policy is not None else load_policy()
    sample = sample or {}

    reliability, r_detail = _score_reliability(sample, effective)
    performance, p_detail = _score_performance(sample, effective)
    availability, a_detail = _score_availability(
        enabled=enabled, cb_state=cb_state, cooling=cooling
    )
    quality, q_detail = _score_quality(provider, sample, effective)
    compliance, c_detail = _score_compliance(provider, effective)

    dimensions = {
        "reliability": round(reliability, 1),
        "performance": round(performance, 1),
        "availability": round(availability, 1),
        "quality": round(quality, 1),
        "compliance": round(compliance, 1),
    }
    weights = effective["weights"]
    weight_sum = sum(weights.values()) or 1.0
    total = sum(dimensions[name] * weights.get(name, 0.0) for name in dimensions) / weight_sum
    total = round(_clamp(total), 1)

    samples = int(sample.get("total", 0))
    return {
        "provider": provider,
        "domain": domain,
        "domains": list(domains or ([domain] if domain else [])),
        "total": total,
        "grade": _grade(total),
        "sampled": samples > 0,
        "dimensions": dimensions,
        "weights": dict(weights),
        "samples": samples,
        "reasons": [r_detail, p_detail, a_detail, q_detail, c_detail],
    }


def _collect_fetchers(domain: str | None) -> list[tuple[str, object]]:
    """枚举 (domain, fetcher) 对；导入失败返回空列表（打分不阻断）。"""
    try:
        from fetchers import get_fetchers_by_domain, list_data_domains
    except Exception as e:
        log_silent_fallback("source_scoring._collect_fetchers", e)
        return []
    domains = [domain] if domain else list(list_data_domains())
    pairs: list[tuple[str, object]] = []
    for d in domains:
        try:
            for fetcher in get_fetchers_by_domain(d):
                pairs.append((d, fetcher))
        except Exception as e:
            log_silent_fallback("source_scoring._collect_fetchers.domain", e)
            logger.debug("枚举数据域 %s 的 fetcher 失败: %s", d, e)
    return pairs


def score_all(domain: str | None = None, *, policy: Mapping[str, Any] | None = None) -> list[dict]:
    """给所有数据源打分（provider 级聚合，跨域只算一次）。

    同一 provider 在多个数据域出现时：``domains`` 汇总，``enabled`` 取"任一启用"，
    熔断状态取**最差**状态（更保守），冷却为风控面级（同组共享）。
    """
    effective = dict(policy) if policy is not None else load_policy()
    try:
        from common.metrics import get_collector
        from common.risk_group import is_cooling_down

        samples = get_collector().snapshot()
    except Exception as e:
        log_silent_fallback("source_scoring.score_all", e)
        samples, is_cooling_down = {}, lambda _p: False  # type: ignore[assignment]

    aggregated: dict[str, dict[str, Any]] = {}
    for dom, fetcher in _collect_fetchers(domain):
        provider = getattr(fetcher, "provider", None) or getattr(fetcher, "name", "unknown")
        entry = aggregated.setdefault(
            provider,
            {"domains": [], "enabled": False, "cb_state": "closed", "names": []},
        )
        if dom not in entry["domains"]:
            entry["domains"].append(dom)
        entry["names"].append(getattr(fetcher, "name", provider))
        if getattr(fetcher, "enabled", True):
            entry["enabled"] = True
        cb = getattr(fetcher, "circuit_breaker", None)
        state = getattr(getattr(cb, "state", None), "value", "closed")
        # 保守取值：open > half_open > closed
        order = {"closed": 0, "half_open": 1, "open": 2}
        if order.get(str(state), 0) > order.get(entry["cb_state"], 0):
            entry["cb_state"] = str(state)

    scores = []
    for provider, entry in aggregated.items():
        try:
            cooling = bool(is_cooling_down(provider))
        except Exception as e:
            log_silent_fallback("source_scoring.score_all.cooling", e)
            cooling = False
        scores.append(
            score_provider(
                provider,
                sample=samples.get(provider, {}),
                domains=entry["domains"],
                enabled=entry["enabled"],
                cb_state=entry["cb_state"],
                cooling=cooling,
                policy=effective,
            )
        )
    scores.sort(key=lambda item: item["total"], reverse=True)
    return scores


def summarize(scores: list[dict]) -> dict[str, Any]:
    """汇总评分结果：等级分布 + 平均分 + 需关注数据源。"""
    grades = {"A": 0, "B": 0, "C": 0, "D": 0}
    sampled = [item for item in scores if item.get("sampled")]
    for item in sampled:
        grades[item["grade"]] = grades.get(item["grade"], 0) + 1
    # 只对"有真实采样"的源提示关注：无采样时分数仅反映静态维度，不该报警
    attention = [item["provider"] for item in sampled if item["grade"] in ("C", "D")]
    average = round(sum(item["total"] for item in scores) / len(scores), 1) if scores else 0.0
    return {
        "count": len(scores),
        "sampled_count": len(sampled),
        "average": average,
        "grades": grades,
        "attention": attention,
    }


__all__ = [
    "DEFAULT_WEIGHTS",
    "ERROR_OUTCOMES",
    "LICENSE_SCORE",
    "load_policy",
    "score_provider",
    "score_all",
    "summarize",
]
