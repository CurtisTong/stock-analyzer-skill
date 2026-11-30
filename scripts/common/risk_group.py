"""风控面分组冷却：同一 IP/风控面的数据源被封后，整组短时冷却。

背景（见 docs/free-data-tools-research.md §4.2.2）：东方财富 push2、datacenter、
reportapi、search、np-weblist 共用同一套 IP 风控，efinance 底层也是东财公开
接口。一个端点被封时，继续按优先级试同组其它 fetcher 只会把整条降级链烧掉，
并可能延长封禁时间。

设计：
- ``risk_groups``（data_source.yaml）把 provider 映射到风控面组名；未配置的
  provider 自成一组（行为与没有分组时一致）。
- **强信号**：HTTP 403 —— 明确的封禁响应，``mark_blocked()`` 立即冷却整组。
- **弱信号**：``NetworkError``（超时/DNS/连接重置）—— 单次往往是网络抖动，
  仅累计计数，连续 ``risk_group_network_failure_threshold``（默认 3）次才冷却。
  这样既不因一次抖动把健康源全部跳过，也能在真正封禁时快速止损。
- 任一组内请求成功即 ``note_success()`` 清零计数。
- 冷却窗口由 ``rate_limit.risk_group_cooldown`` 控制（默认 30s）。

配置**不做本地永久缓存**：每次读取都走 ``ConfigLoader.load``，它自带 mtime
感知缓存，运行期改 YAML 后无需重启也无需手动失效。

时间基准用 ``time.monotonic()``，避免 NTP 校时导致冷却异常。
所有状态用 threading.Lock 保护；配置异常时静默退回默认（不阻断取数）。
"""

from __future__ import annotations

import logging
import threading
import time

from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

_DEFAULT_COOLDOWN = 30.0
_DEFAULT_NETWORK_FAILURE_THRESHOLD = 3

# group -> 最近一次被封的 monotonic 时间戳
_state: dict[str, float] = {}
# group -> 连续弱信号（NetworkError）计数
_failures: dict[str, int] = {}
_lock = threading.Lock()


def _coerce_float(value: object, default: float) -> float:
    """把配置值转成非负浮点；非法值退回默认。"""
    try:
        return max(0.0, float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _policy() -> tuple[dict[str, str], float, int]:
    """读取 (分组映射, 冷却秒数, 弱信号阈值)。

    不缓存：ConfigLoader 自身按 mtime 失效，避免出现「改配置要重启」。
    任何异常都退回默认，取数链路不因配置问题中断。
    """
    groups: dict[str, str] = {}
    cooldown = _DEFAULT_COOLDOWN
    threshold = _DEFAULT_NETWORK_FAILURE_THRESHOLD
    try:
        from config.loader import ConfigLoader

        cfg = ConfigLoader.load("data_source.yaml")
        if isinstance(cfg, dict):
            raw_groups = cfg.get("risk_groups")
            if isinstance(raw_groups, dict):
                groups = {str(k): str(v) for k, v in raw_groups.items()}
            raw_rate = cfg.get("rate_limit")
            if isinstance(raw_rate, dict):
                cooldown = _coerce_float(raw_rate.get("risk_group_cooldown"), _DEFAULT_COOLDOWN)
                raw_threshold = raw_rate.get("risk_group_network_failure_threshold")
                try:
                    if raw_threshold is None:
                        raise TypeError("threshold missing")
                    threshold = max(1, int(raw_threshold))
                except (TypeError, ValueError):
                    threshold = _DEFAULT_NETWORK_FAILURE_THRESHOLD
    except Exception as e:
        log_silent_fallback("risk_group._policy", e)
        logger.debug("加载风控面配置失败，使用默认值: %s", e)
    return groups, cooldown, threshold


def get_risk_group(provider: str) -> str:
    """provider 所属风控面组；未配置时返回 provider 自身。"""
    groups, _cooldown, _threshold = _policy()
    return groups.get(provider, provider)


def mark_blocked(provider: str) -> None:
    """强信号（403）：立即冷却 provider 所属风控面，并清零弱信号计数。"""
    groups, cooldown, _threshold = _policy()
    group = groups.get(provider, provider)
    with _lock:
        _state[group] = time.monotonic()
        _failures.pop(group, None)
    logger.debug("风控面 [%s] 标记为被封，冷却 %.1fs（provider=%s）", group, cooldown, provider)


def note_failure(provider: str) -> bool:
    """弱信号（NetworkError）：累计连续失败，达阈值时冷却整组。

    Returns:
        True 表示本次调用触发了冷却（调用方可据此记日志/血缘）。
    """
    groups, cooldown, threshold = _policy()
    group = groups.get(provider, provider)
    with _lock:
        count = _failures.get(group, 0) + 1
        if count < threshold:
            _failures[group] = count
            logger.debug("风控面 [%s] 连续网络失败 %d/%d（provider=%s）", group, count, threshold, provider)
            return False
        _failures.pop(group, None)
        _state[group] = time.monotonic()
    logger.debug(
        "风控面 [%s] 连续网络失败达 %d 次，冷却 %.1fs（provider=%s）",
        group,
        threshold,
        cooldown,
        provider,
    )
    return True


def note_success(provider: str) -> None:
    """组内任一请求成功：清零该组弱信号计数（证明风控面健康）。"""
    groups, _cooldown, _threshold = _policy()
    group = groups.get(provider, provider)
    with _lock:
        _failures.pop(group, None)


def is_cooling_down(provider: str) -> bool:
    """provider 所属风控面是否仍在冷却窗口内。"""
    groups, cooldown, _threshold = _policy()
    group = groups.get(provider, provider)
    with _lock:
        blocked_at = _state.get(group)
        if blocked_at is None:
            return False
        if time.monotonic() - blocked_at >= cooldown:
            _state.pop(group, None)
            return False
        return True


def remaining_cooldown(provider: str) -> float:
    """剩余冷却秒数（冷却外返回 0）。"""
    groups, cooldown, _threshold = _policy()
    group = groups.get(provider, provider)
    with _lock:
        blocked_at = _state.get(group)
        if blocked_at is None:
            return 0.0
        remaining = cooldown - (time.monotonic() - blocked_at)
        if remaining <= 0:
            _state.pop(group, None)
            return 0.0
        return remaining


def reset(provider: str = "") -> None:
    """清除 provider 所属组（或全部）的冷却与计数状态，主要用于测试。"""
    groups, _cooldown, _threshold = _policy()
    with _lock:
        if provider:
            group = groups.get(provider, provider)
            _state.pop(group, None)
            _failures.pop(group, None)
        else:
            _state.clear()
            _failures.clear()


def stats() -> dict:
    """当前风控面状态（接入 scripts/monitor.py 健康检查）。

    剩余冷却为**秒数**（不是绝对时间戳），可直接展示。
    """
    groups, cooldown, threshold = _policy()
    now = time.monotonic()
    with _lock:
        cooling = {}
        for group, blocked_at in list(_state.items()):
            remaining = cooldown - (now - blocked_at)
            if remaining <= 0:
                _state.pop(group, None)
                continue
            cooling[group] = round(remaining, 2)
        failures = dict(_failures)
    return {
        "cooldown": cooldown,
        "network_failure_threshold": threshold,
        "groups": groups,
        "cooling": cooling,
        "consecutive_failures": failures,
    }


__all__ = [
    "get_risk_group",
    "mark_blocked",
    "note_failure",
    "note_success",
    "is_cooling_down",
    "remaining_cooldown",
    "reset",
    "stats",
]
