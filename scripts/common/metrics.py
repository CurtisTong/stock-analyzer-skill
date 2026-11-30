"""轻量级指标收集器：fetch 延迟、成功率、缓存命中率。

2026-11-29（数据源打分模块）：新增 outcome 维度与 ``snapshot()``。
此前本模块虽已实现但**全仓无调用方**；现在由 ``fetcher_base`` 的三条 failover
路径在每次请求后记录，供 ``common.source_scoring`` 计算数据源评分。

outcome 取值（用于区分"源坏了"与"这只票没数据"）：
``ok`` / ``empty`` / ``rate_limited`` / ``http_4xx`` / ``http_5xx`` /
``timeout`` / ``network`` / ``error``
"""

import json
import time
import threading
from pathlib import Path
from collections import defaultdict, deque


class MetricsCollector:
    """线程安全的指标收集器。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, int] = defaultdict(int)
        self._latencies: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=1000))
        self._start_time = time.time()

    #: 与 source_scoring 约定的 outcome 枚举
    OUTCOMES = (
        "ok",
        "empty",
        "rate_limited",
        "http_4xx",
        "http_5xx",
        "timeout",
        "network",
        "error",
    )

    def record_fetch(
        self,
        source: str,
        success: bool,
        latency_ms: float,
        outcome: str | None = None,
    ) -> None:
        """记录一次 fetch 调用。

        Args:
            source: provider 名（如 ``eastmoney``）
            success: 是否取到数据（``empty`` 视为未成功但非故障）
            latency_ms: 本次请求耗时（毫秒）
            outcome: 细分结果，见 ``OUTCOMES``；为 None 时仅记 success/failure
                （保持既有调用方行为不变）。
        """
        with self._lock:
            self._counters[f"fetch.{source}.total"] += 1
            if success:
                self._counters[f"fetch.{source}.success"] += 1
            else:
                self._counters[f"fetch.{source}.failure"] += 1
            self._latencies[f"fetch.{source}"].append(latency_ms)
            if outcome:
                self._counters[f"fetch.{source}.outcome.{outcome}"] += 1

    def snapshot(self) -> dict[str, dict]:
        """按 provider 汇总原始计数与延迟分位（供 source_scoring 使用）。

        Returns:
            {provider: {total, success, failure, outcomes, avg_ms, p95_ms}}
        """
        with self._lock:
            sources: set[str] = set()
            for key in self._counters:
                parts = key.split(".")
                if parts[0] == "fetch" and len(parts) >= 3:
                    sources.add(parts[1])
            for key in self._latencies:
                parts = key.split(".")
                if parts[0] == "fetch" and len(parts) >= 2:
                    sources.add(parts[1])

            result: dict[str, dict] = {}
            for source in sources:
                outcomes = {}
                for outcome in self.OUTCOMES:
                    count = self._counters.get(f"fetch.{source}.outcome.{outcome}", 0)
                    if count:
                        outcomes[outcome] = count
                values = list(self._latencies.get(f"fetch.{source}", ()))
                result[source] = {
                    "total": self._counters.get(f"fetch.{source}.total", 0),
                    "success": self._counters.get(f"fetch.{source}.success", 0),
                    "failure": self._counters.get(f"fetch.{source}.failure", 0),
                    "outcomes": outcomes,
                    "avg_ms": round(sum(values) / len(values), 1) if values else 0.0,
                    "p95_ms": (
                        round(
                            sorted(values)[min(len(values) - 1, max(0, int(round(len(values) * 0.95)) - 1))],
                            1,
                        )
                        if values
                        else 0.0
                    ),
                }
            return result

    def reset(self) -> None:
        """清空所有指标（仅用于测试与长驻进程轮转）。"""
        with self._lock:
            self._counters.clear()
            self._latencies.clear()
            self._start_time = time.time()

    def record_cache(self, hit: bool) -> None:
        """记录一次缓存访问。"""
        with self._lock:
            self._counters["cache.total"] += 1
            if hit:
                self._counters["cache.hit"] += 1
            else:
                self._counters["cache.miss"] += 1

    def get_summary(self) -> dict[str, object]:
        """获取指标摘要。"""
        with self._lock:
            counters: dict[str, int | float] = dict(self._counters)
            latency: dict[str, dict[str, float | int]] = {}
            summary: dict[str, object] = {
                "uptime_seconds": round(time.time() - self._start_time, 1),
                "counters": counters,
                "latency": latency,
            }
            # 计算延迟统计
            for key, values in self._latencies.items():
                if values:
                    latency[key] = {
                        "avg_ms": round(sum(values) / len(values), 1),
                        "min_ms": round(min(values), 1),
                        "max_ms": round(max(values), 1),
                        "p50_ms": round(sorted(values)[len(values) // 2], 1),
                        "count": len(values),
                    }
            # 计算成功率
            for source in set(k.split(".")[1] for k in self._counters if k.startswith("fetch.")):
                total = self._counters.get(f"fetch.{source}.total", 0)
                success = self._counters.get(f"fetch.{source}.success", 0)
                if total > 0:
                    counters[f"fetch.{source}.success_rate"] = round(success / total * 100, 1)
            # 缓存命中率
            cache_total = self._counters.get("cache.total", 0)
            cache_hit = self._counters.get("cache.hit", 0)
            if cache_total > 0:
                counters["cache.hit_rate"] = round(cache_hit / cache_total * 100, 1)
            return summary

    def dump(self, path: Path | None = None) -> None:
        """将指标写入 JSON 文件（原子写，防崩溃损坏）。"""
        if path is None:
            from common import cache

            path = cache.CACHE_DIR / "metrics.json"
        path.parent.mkdir(exist_ok=True)
        # 直接从 utils 导入避免 common 包内循环引用
        from common.utils import atomic_write_json

        atomic_write_json(path, self.get_summary())


# 全局实例
_collector: MetricsCollector | None = None
_collector_lock = threading.Lock()


def get_collector() -> MetricsCollector:
    """获取全局指标收集器。"""
    global _collector
    if _collector is None:
        with _collector_lock:
            if _collector is None:
                _collector = MetricsCollector()
    return _collector


__all__ = ["MetricsCollector", "get_collector"]
