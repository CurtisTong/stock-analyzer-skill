"""降级遥测：跑批统计、跨进程 wire 与汇总渲染。

职责边界（2026-12-03 从 ``common/exceptions/silent_fallback.py`` 拆出）：

- **本模块只管「计数 + 序列化 + 渲染」**，不持有任何去重/限速状态。
  去重表（``_SEEN`` / ``_LAST_WARN``）与限速时间窗仍归 ``silent_fallback`` 所有。
- 进程内计数用 :func:`record` 写、:func:`counters` 读；
  含去重派生值的**组合快照**由 ``silent_fallback.silent_fallback_stats()``
  合成后传进来，因此本模块不 import 回 ``exceptions``，不产生循环依赖。

拆分动机：``log_silent_fallback()`` 被 96 个生产文件依赖，而 wire 协议（v1.35.0
引入）是最年轻、最可能演进的部分。把协议挪到本模块后，改 wire 的格式/解析/渲染
不再触碰那 96 个调用点所依赖的模块。

数据流::

    log_silent_fallback()  --record()-->  _COUNTERS
    silent_fallback_stats()  --counters() + 去重表长度-->  组合快照
    emit_wire(快照) / format_summary(快照) / parse_wire(stderr)
"""

from __future__ import annotations

import json
import os
import sys
import threading

__all__ = [
    "FALLBACK_WIRE_ENV",
    "WIRE_PREFIX",
    "STATS_KEYS",
    "counters",
    "emit_wire",
    "format_summary",
    "merge",
    "parse_wire",
    "record",
    "reset_counters",
    "snapshot",
]

# 跨进程汇总（v1.35.0）：screener 的 --analyze 会为每只候选起一个 stock.py 子进程，
# 子进程的降级对父进程不可见。父进程通过 FALLBACK_WIRE_ENV 让子进程在退出时打一行
# 机器可读统计（stderr），再由父进程解析相加——不改任何既有日志格式。
FALLBACK_WIRE_ENV = "STOCK_FALLBACK_STATS_WIRE"
WIRE_PREFIX = "[fallback-stats] "
STATS_KEYS = ("optional_dep_kinds", "real_failure_sites", "warnings_emitted", "suppressed")

_COUNTERS_LOCK = threading.Lock()
# 跑批统计（v1.34.0）：去重带来的"抑制"如果没有计数，跑批结束只看到零散 warning，
# 没人知道这次一共降级了几次。计数只增不减（除 reset_counters），不参与去重判定。
_COUNTERS: dict[str, int] = {"suppressed": 0, "warnings_emitted": 0}


def record(key: str, amount: int = 1) -> None:
    """计数器自增（线程安全）。key 必须已存在于 ``_COUNTERS``。"""
    with _COUNTERS_LOCK:
        _COUNTERS[key] += amount


def counters() -> dict[str, int]:
    """进程内计数器快照（不含去重派生值）。"""
    with _COUNTERS_LOCK:
        return dict(_COUNTERS)


def reset_counters() -> None:
    """清零所有计数器（仅测试用；不触碰去重状态）。"""
    with _COUNTERS_LOCK:
        for key in _COUNTERS:
            _COUNTERS[key] = 0


def snapshot(optional_dep_kinds: int = 0, real_failure_sites: int = 0) -> dict[str, int]:
    """把计数器与调用方提供的去重派生值合成四字段快照。

    Args:
        optional_dep_kinds: 去重表里已提示过的可选依赖种类数
        real_failure_sites: 限速表里已告警过的真实故障站点数

    这两个派生值由 ``silent_fallback`` 计算后传入——本模块不持有去重状态。
    """
    counts = counters()
    return {
        "optional_dep_kinds": int(optional_dep_kinds),
        "real_failure_sites": int(real_failure_sites),
        "warnings_emitted": counts["warnings_emitted"],
        "suppressed": counts["suppressed"],
    }


def merge(*parts: dict[str, int] | None) -> dict[str, int]:
    """把多个分片（父进程 / 子进程 / 历史快照）的统计逐项相加。"""
    merged: dict[str, int] = {key: 0 for key in STATS_KEYS}
    for part in parts:
        if not part:
            continue
        for key in STATS_KEYS:
            merged[key] += int(part.get(key, 0) or 0)
    return merged


def format_summary(stats: dict[str, int] | None, *, child_processes: int = 0) -> str | None:
    """把统计快照渲染成一行跑批汇总；没有任何降级时返回 None。

    用在跑批入口（目前是 ``screener``）的收尾处：逐条 warning 已由
    ``silent_fallback`` 去重/限速，这里补一句总量，避免"刷了很多行但没人知道
    一共降级几次"。

    Args:
        stats: 统计快照（调用方负责提供，本模块不去取）
        child_processes: 已并入统计的子进程数（>0 时表头注明，避免读者误判口径）
    """
    s = stats or {}
    if not any(s.values()):
        return None
    parts: list[str] = []
    if s.get("warnings_emitted"):
        parts.append(f"已告警 {s['warnings_emitted']} 条")
    if s.get("real_failure_sites"):
        parts.append(f"涉及 {s['real_failure_sites']} 处真实故障")
    if s.get("optional_dep_kinds"):
        parts.append(f"可选依赖缺失 {s['optional_dep_kinds']} 类")
    if s.get("suppressed"):
        parts.append(f"抑制重复 {s['suppressed']} 次")
    scope = f"本进程 + {child_processes} 个子进程" if child_processes else "本进程"
    return f"⚠️ 降级汇总（{scope}）: " + " / ".join(parts)


def emit_wire(stats: dict[str, int] | None) -> bool:
    """把统计快照打成一行机器可读 wire（仅当 ``FALLBACK_WIRE_ENV`` 置位）。

    由子进程在退出时（atexit）调用；父进程用 :func:`parse_wire` 解析。
    无降级时不输出，返回 False。

    Returns:
        是否实际输出了一行。
    """
    if not os.environ.get(FALLBACK_WIRE_ENV):
        return False
    if not stats or not any(stats.values()):
        return False
    print(
        WIRE_PREFIX + json.dumps(stats, ensure_ascii=False, sort_keys=True),
        file=sys.stderr,
        flush=True,
    )
    return True


def parse_wire(text: str) -> tuple[dict[str, int] | None, str]:
    """从子进程 stderr 中剥离 wire 行，返回 (合并后的统计, 剩余文本)。

    解析失败的 wire 行按普通日志保留在剩余文本里（不静默吞掉子进程输出）。
    """
    stats: dict[str, int] | None = None
    kept: list[str] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(WIRE_PREFIX):
            try:
                piece = json.loads(stripped[len(WIRE_PREFIX) :])
            except (ValueError, TypeError):
                kept.append(line)
                continue
            if isinstance(piece, dict):
                stats = merge(stats, piece)
                continue
        kept.append(line)
    return stats, "\n".join(kept)
