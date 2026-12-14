"""数据源抽象基类和管理器。

包含 BaseFetcher（数据源抽象）、DataFetcherManager（优先级故障切换）、
NOT_HANDLED 哨兵（标记不处理的代码）。
"""

import logging
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Protocol

from common.circuit_breaker import get_circuit_breaker

logger = logging.getLogger(__name__)
from common.exceptions import NetworkError, RateLimitError, HTTPStatusError
from common.exceptions.silent_fallback import log_silent_fallback

# 股票代码安全白名单：允许字母、数字、下划线、点号、冒号、脱字符（美股指数如 us:^gspc）。
# v1.24.0 修复：+ → *，允许空串——lhb/block_trade/limit_up 等域的空 code 语义是
# "全市场查询"，此前被白名单静默拦截返回 None（空串不携带任何输入，无注入风险）。
_SAFE_CODE_PATTERN = re.compile(r"^[a-zA-Z0-9_.:^]*$")

# ---------- 数据源指标记录（供 common.source_scoring 打分） ----------


class _MetricFetcher(Protocol):
    """指标记录只需要数据源标识，兼容 BaseFetcher 与轻量协议实现。"""

    provider: str


def _metric_outcome(exc: BaseException) -> str:
    """把异常映射为 metrics.outcome（用于区分故障类型与"没数据"）。"""
    if isinstance(exc, RateLimitError):
        return "rate_limited"
    if isinstance(exc, HTTPStatusError):
        return "http_5xx" if exc.status >= 500 else "http_4xx"
    if isinstance(exc, NetworkError):
        details = getattr(exc, "details", None)
        reason = str(details.get("reason") or "") if isinstance(details, dict) else str(exc)
        return "timeout" if "timeout" in reason.lower() else "network"
    return "error"


def _record_source_metric(fetcher: _MetricFetcher, started_at: float, outcome: str) -> None:
    """记录一次请求结果到全局 MetricsCollector。

    指标属于观测能力：任何异常都吞掉并记 debug，绝不能影响取数主流程。
    """
    if started_at <= 0:
        return  # 尚未真正发起请求（如获取信号量阶段就失败），不计入该源延迟
    try:
        from common.metrics import get_collector

        latency_ms = max(0.0, (time.monotonic() - started_at) * 1000.0)
        get_collector().record_fetch(fetcher.provider, outcome == "ok", latency_ms, outcome=outcome)
    except Exception as e:  # pragma: no cover - 观测失败不应影响业务
        logger.debug("记录数据源指标失败: %s", e)


# ---------- NOT_HANDLED 哨兵（可序列化） ----------


def _get_not_handled():
    """pickle 反序列化用：返回 NOT_HANDLED 单例。"""
    return NOT_HANDLED


class _NotHandled:
    """可序列化的 NOT_HANDLED 哨兵。"""

    def __repr__(self):
        return "NOT_HANDLED"

    def __reduce__(self):
        return (_get_not_handled, ())

    def __eq__(self, other):
        return isinstance(other, _NotHandled)

    def __hash__(self):
        return hash("_NOT_HANDLED_")


NOT_HANDLED = _NotHandled()


# ---------- 数据源抽象基类 ----------


class BaseFetcher(ABC):
    """数据源抽象基类。"""

    def __init__(self, name: str, priority: float = 0, provider: str | None = None):
        self.name = name
        # TODO(v2.0) 强制要求子类显式传 provider
        # 当前保留隐式推断作为兼容层，避免大量子类重构。
        # 显式 provider 优先；否则从 name 推断（取最后一个 _ 前的段落，
        # 这样 "northbound_flow_eastmoney" -> "eastmoney"，"tencent_quote" -> "tencent"）
        if provider is not None:
            self.provider = provider
        elif "_" in name:
            # 尝试取最后一段作为 provider（如 xxx_eastmoney -> eastmoney），
            # 兼容旧格式 xxx_tencent -> tencent
            parts = name.split("_")
            # 如果最后一段是已知 provider，用它；否则用第一段
            _KNOWN_PROVIDERS = {
                "tencent",
                "eastmoney",
                "sina",
                "xueqiu",
                "ths",
                "efinance",
                "akshare",
                "tushare",
                "pytdx",
                "baostock",
                "yfinance",
            }
            inferred = parts[-1] if parts[-1] in _KNOWN_PROVIDERS else parts[0]
            logger.debug(
                "Fetcher %s 隐式推断 provider=%s（建议子类显式传 provider=...）",
                name,
                inferred,
            )
            self.provider = inferred
        else:
            self.provider = name
        self.priority = priority
        self.enabled = True  # 可通过 data_source.yaml 的 enabled 字段覆盖
        # timeout/retry 从 data_source.yaml 读取（_apply_source_config 覆盖），
        # 默认值与 http_get 内置默认一致，保证未配置时行为不变。
        self.timeout: int = 10
        self.retry: int = 3
        # 最大数据长度上限（kline 域用），从 data_source.yaml 的 max_datalen 读取。
        # 各源接口对返回行数有上限（如腾讯 ifzq 固定最多 640 日），fetcher 据此钳位。
        self.max_datalen: int | None = None
        # 熔断器配置改为实例级缓存，避免类级共享导致跨子类/测试串味
        # （原 _cb_config_cache 类变量在首个子类实例化后被所有子类共享，
        #  且 conftest 的 _reload_config_loader reload 配置后不会重置该缓存）。
        self._cb_config = self._load_cb_config()
        self.circuit_breaker = get_circuit_breaker(name, **self._cb_config)

    def _load_cb_config(self) -> dict[str, int]:
        """从 data_source.yaml 加载熔断器配置。

        改为实例方法，每个 fetcher 实例独立读取配置，
        不再使用类级缓存，避免跨子类污染和测试间串味。
        """
        try:
            from config.loader import ConfigLoader

            cb = ConfigLoader.load("data_source.yaml").get("circuit_breaker", {})
            return {
                "failure_threshold": cb.get("failure_threshold", 5),
                "recovery_timeout": cb.get("recovery_timeout", 60),
                "half_open_max": cb.get("half_open_max", 3),
            }
        except Exception as e:
            log_silent_fallback("fetcher_base._load_cb_config", e)
            logger.debug("加载熔断器配置失败，使用默认值: %s", e)
            return {}

    @abstractmethod
    def fetch(self, code: str, **kwargs: object) -> dict[str, object] | list[object] | _NotHandled | None:
        """获取数据。

        返回值语义：
        - 非 None: 成功获取数据
        - None: 数据不存在（如新股无财务数据），不触发熔断
        - NOT_HANDLED: 不处理该类代码，跳过
        - 抛出异常: 获取失败，触发熔断
        """
        pass

    def is_available(self) -> bool:
        """检查 fetcher 是否可用（启用 + 熔断器未打开）。

        注意（T16）：can_execute() 与 record_*() 分两步调用存在 TOCTOU 竞态--
        多线程下可能在 can_execute() 返回 True 后、实际 fetch 前另一线程触发熔断。
        本项目采用"乐观并发"策略：容忍少量竞态（最多多放行 1-2 次请求），
        因 fetch 本身有超时保护，不会导致雪崩。如需严格原子性可合并为 try_fetch() 原子操作。
        """
        return self.enabled and self.circuit_breaker.can_execute()

    def on_success(self) -> None:
        self.circuit_breaker.record_success()

    def on_failure(self) -> None:
        self.circuit_breaker.record_failure()


class _BreakerFetcher(Protocol):
    provider: str

    def is_available(self) -> bool: ...
    def fetch(self, code: str, **kwargs: object) -> object: ...
    def on_success(self) -> None: ...
    def on_failure(self) -> None: ...


def fetch_with_breaker(fetcher: _BreakerFetcher, *args, **kwargs):
    """带熔断器+限流器保护的 fetch 调用。

    用于不走 DataFetcherManager 的数据域（chip/event/flow/lhb，
    返回不同子类型数据故不走 manager 故障转移）。

    - fetcher 不可用（熔断器开启）-> 返回 None
    - provider 在 429 退避窗口内 -> 跳过返回 None
    - fetch 成功 -> 记录成功，返回结果
    - fetch 返回 None/NOT_HANDLED -> 不记录成功/失败（数据不存在，非故障）
    - fetch 抛异常 -> 记录失败，返回 None

    Returns:
        fetcher.fetch() 的返回值，或熔断/异常时 None
    """
    # 与 DataFetcherManager.fetch 保持一致：code 白名单防御
    # chip/event/flow/lhb 域不走 manager 但仍可能收到外部输入
    if args and not _SAFE_CODE_PATTERN.match(str(args[0])):
        return None
    if not fetcher.is_available():
        return None
    # 接入 RateLimiter（与 DataFetcherManager.fetch 对齐）
    from common.rate_limiter import get_rate_limiter, is_provider_disabled

    if is_provider_disabled(fetcher.provider):
        logger.debug(
            "fetch_with_breaker %s 在退避窗口内，跳过: provider=%s",
            fetcher.__class__.__name__,
            fetcher.provider,
        )
        return None
    # 风控面冷却：同组（如东财系各端点 + efinance）被封时整组短时跳过
    from common.risk_group import is_cooling_down, mark_blocked, note_failure, note_success

    if is_cooling_down(fetcher.provider):
        logger.debug(
            "fetch_with_breaker %s 风控面冷却中，跳过: provider=%s",
            fetcher.__class__.__name__,
            fetcher.provider,
        )
        return None
    limiter = get_rate_limiter()
    try:
        with limiter.slot(fetcher.provider):
            started = time.monotonic()
            try:
                result = fetcher.fetch(*args, **kwargs)
            except Exception as exc:
                _record_source_metric(fetcher, started, _metric_outcome(exc))
                raise
            if not isinstance(result, _NotHandled):
                _record_source_metric(fetcher, started, "ok" if result is not None else "empty")
    except RateLimitError as e:
        # 429 限速不计入熔断失败（同 DataFetcher.fetch 逻辑）
        logger.debug("fetch_with_breaker %s 限速(429): %s", fetcher.__class__.__name__, e)
        return None
    except HTTPStatusError as e:
        # 403 是明确的封禁响应（强信号），立即冷却整个风控面
        if e.status == 403:
            mark_blocked(fetcher.provider)
        logger.debug("fetch_with_breaker %s HTTP 错误: %s", fetcher.__class__.__name__, e)
        fetcher.on_failure()
        return None
    except NetworkError as e:
        # 超时/DNS/连接重置是弱信号：仅累计，连续 N 次才冷却整组。
        # 单次抖动就冷却会把健康的同组源一起跳过（财务域会退化到 akshare 挂起源）。
        note_failure(fetcher.provider)
        logger.debug("fetch_with_breaker %s 网络错误: %s", fetcher.__class__.__name__, e)
        fetcher.on_failure()
        return None
    except Exception as e:
        log_silent_fallback("fetcher_base.fetch_with_breaker", e)
        logger.debug("fetch_with_breaker %s 异常: %s", fetcher.__class__.__name__, e)
        fetcher.on_failure()
        return None
    if result is not None and not isinstance(result, _NotHandled):
        fetcher.on_success()
        note_success(fetcher.provider)
    return result


def fetch_with_fallback(fetchers: list[BaseFetcher], *args, **kwargs):
    """带多源故障转移的 fetch（T22）。

    按 fetcher 优先级降序遍历，每个 fetcher 走 fetch_with_breaker 逻辑：
    - NOT_HANDLED / None -> 换下一个源
    - RateLimitError / 异常 -> 记录失败，换下一个源
    - 成功 -> 立即返回结果

    用于 chip/event/flow/lhb 等不走 DataFetcherManager 的数据域。
    当仅传 1 个 fetcher 时等价于 fetch_with_breaker。

    Returns:
        第一个成功的 fetcher 结果，全部失败返回 None
    """
    if not fetchers:
        return None
    if len(fetchers) == 1:
        return fetch_with_breaker(fetchers[0], *args, **kwargs)

    # code 白名单防御
    if args and not _SAFE_CODE_PATTERN.match(str(args[0])):
        return None

    # 接入 RateLimiter（与 DataFetcherManager.fetch 对齐）
    from common.rate_limiter import get_rate_limiter, is_provider_disabled

    limiter = get_rate_limiter()
    from common.risk_group import is_cooling_down, mark_blocked, note_failure, note_success

    sorted_fetchers = sorted(fetchers, key=lambda f: f.priority, reverse=True)
    for fetcher in sorted_fetchers:
        if not fetcher.is_available():
            continue
        if is_provider_disabled(fetcher.provider):
            logger.debug(
                "fetch_with_fallback %s 在退避窗口内，跳过: provider=%s",
                fetcher.__class__.__name__,
                fetcher.provider,
            )
            continue
        if is_cooling_down(fetcher.provider):
            logger.debug(
                "fetch_with_fallback %s 风控面冷却中，跳过: provider=%s",
                fetcher.__class__.__name__,
                fetcher.provider,
            )
            continue
        try:
            with limiter.slot(fetcher.provider):
                started = time.monotonic()
                try:
                    result = fetcher.fetch(*args, **kwargs)
                except Exception as exc:
                    _record_source_metric(fetcher, started, _metric_outcome(exc))
                    raise
                if not isinstance(result, _NotHandled):
                    _record_source_metric(fetcher, started, "ok" if result is not None else "empty")
        except RateLimitError as e:
            logger.debug("fetch_with_fallback %s 限速(429): %s", fetcher.__class__.__name__, e)
            continue
        except HTTPStatusError as e:
            if e.status == 403:
                mark_blocked(fetcher.provider)
            logger.debug("fetch_with_fallback %s HTTP 错误: %s", fetcher.__class__.__name__, e)
            fetcher.on_failure()
            continue
        except NetworkError as e:
            note_failure(fetcher.provider)
            logger.debug("fetch_with_fallback %s 网络错误: %s", fetcher.__class__.__name__, e)
            fetcher.on_failure()
            continue
        except Exception as e:
            log_silent_fallback("fetcher_base.fetch_with_fallback", e)
            logger.debug("fetch_with_fallback %s 异常: %s", fetcher.__class__.__name__, e)
            fetcher.on_failure()
            continue
        if result is not None and not isinstance(result, _NotHandled):
            fetcher.on_success()
            note_success(fetcher.provider)
            return result
    return None


class DataFetcherManager:
    """数据源策略管理器：按优先级尝试，自动故障切换。"""

    source_config_applied: bool

    def __init__(
        self,
        fetchers: list[BaseFetcher],
        source_config: dict[str, object] | None = None,
    ):
        if source_config:
            self._apply_source_config(fetchers, source_config)
        self.fetchers = sorted(fetchers, key=lambda f: f.priority, reverse=True)
        # _last_error 用 threading.Lock 保护读写，单例共享场景下避免跨线程竞争
        self._last_error: Exception | None = None
        self._last_error_lock = threading.Lock()
        # v1.24.0 数据血缘：最近一次 fetch 的降级事件链
        # [{"provider": str, "name": str, "event": "429|error|not_handled|empty", "detail": str}, ...]
        #
        # 按 code 分桶存储（v1.24.0 复审修复）：链原本挂在 manager 单例上、
        # 每次 fetch 开头整体重置——个股行情与指数行情并发共用同一 manager 时，
        # 指数的降级事件会被贴到个股的"行情[...]"行上，且缓存命中路径
        # （根本不进 manager）会保留上一次请求的残留链，血缘不可信。
        self._fallback_chains: dict[str, list[dict]] = {}
        self._fallback_chain_lock = threading.Lock()
        # 当前 fetch 的链用 thread-local 隔离：并发 fetch 不同 code 时
        # 各自的降级事件不能混进同一条链
        self._fallback_local = threading.local()
        # v1.34 数据血缘补齐：最近一次成功源（provider），按 code 归档。
        # 降级链只记"谁失败"，首行展示需要"谁最终供数"，两者缺一不可。
        self._success_providers: dict[str, str] = {}
        self._success_lock = threading.Lock()

    @property
    def last_fallback_chain(self) -> list:
        """最近一次 fetch 的降级事件链（只读副本）。

        兼容旧接口：无 code 上下文时返回最后一次 fetch 的链。
        需要精确到标的时请用 fallback_chain(code)。
        """
        with self._fallback_chain_lock:
            if not self._fallback_chains:
                return []
            # dict 保持插入序，最后一个即最近一次 fetch
            return list(next(reversed(self._fallback_chains.values())))

    def fallback_chain(self, code: str) -> list:
        """取指定标的的降级事件链（只读副本）。"""
        with self._fallback_chain_lock:
            return list(self._fallback_chains.get(str(code), []))

    def _record_fallback(self, provider: str, name: str, event: str, detail: str = "") -> None:
        """记录一次降级事件（数据血缘：谁失败、为什么切）。"""
        chain = getattr(self._fallback_local, "chain", None)
        if chain is None:
            chain = []
            self._fallback_local.chain = chain
        chain.append({"provider": provider, "name": name, "event": event, "detail": detail})

    @property
    def last_error(self) -> Exception | None:
        """最后一次 fetch 失败的异常。"""
        with self._last_error_lock:
            return self._last_error

    def _set_last_error(self, err: Exception | None) -> None:
        """线程安全地设置 _last_error。"""
        with self._last_error_lock:
            self._last_error = err

    @staticmethod
    def _apply_source_config(fetchers: list[BaseFetcher], source_config: dict[str, object]) -> None:
        for fetcher in fetchers:
            cfg = source_config.get(fetcher.provider)
            if cfg and isinstance(cfg, dict):
                fetcher.priority = cfg.get("priority", fetcher.priority)
                if "enabled" in cfg:
                    fetcher.enabled = bool(cfg["enabled"])
                # 读取 timeout/retry，使 data_source.yaml 配置生效
                if "timeout" in cfg:
                    fetcher.timeout = int(cfg["timeout"])
                if "retry" in cfg:
                    fetcher.retry = int(cfg["retry"])
                # 读取 max_datalen（kline 域各源返回行数上限）
                if "max_datalen" in cfg:
                    fetcher.max_datalen = int(cfg["max_datalen"])

    def fetch(self, code: str, **kwargs: object) -> dict[str, object] | list[object] | None:
        """按优先级尝试各数据源。

        返回 None 表示所有源都无数据（非失败）。
        仅在异常时触发熔断，None 返回不触发。

        (2026-07-21):
        - 接入 RateLimiter：per-provider 并发控制 + 429 退避
        - 遇 429 时不再立即切源：退避后重试主源一次，仍失败才切
        """
        if not code or not _SAFE_CODE_PATTERN.match(str(code)):
            return None
        self._set_last_error(None)
        # 本次 fetch 的降级链用 thread-local 隔离（并发 fetch 不同 code 时
        # 各自的事件不能混进同一条链），结束时按 code 归档
        self._fallback_local.chain = []
        self._fallback_local.code = str(code)

        # 延迟导入避免循环依赖（fetcher_base → rate_limiter 不存在反向依赖）
        from common.rate_limiter import get_rate_limiter, is_provider_disabled
        from common.risk_group import is_cooling_down, mark_blocked, note_failure, note_success

        limiter = get_rate_limiter()
        retried_429: set[str] = set()  # 每 provider 最多重试一次

        for fetcher in self.fetchers:
            if not fetcher.is_available():
                continue
            # 风控面冷却：东财系各端点共用 IP 风控，一个被封时同组一并跳过
            if is_cooling_down(fetcher.provider):
                self._record_fallback(fetcher.provider, fetcher.name, "risk_group_cooldown", "风控面冷却中")
                continue
            # v1.16.0 与 RateLimiter 编排——若 provider 当前在
            # 429 退避窗口内，直接跳过（避免对退避中的源发起新请求，
            # 让 circuit breaker 与 RateLimiter 形成正交抑制）。
            if is_provider_disabled(fetcher.provider):
                logger.debug(
                    "fetcher %s 当前在 RateLimiter 退避窗口内，跳过: provider=%s",
                    fetcher.name,
                    fetcher.provider,
                )
                continue
            started = 0.0
            try:
                # Semaphore 保护 + 退避 sleep
                limiter.acquire(fetcher.provider)
                try:
                    started = time.monotonic()
                    result = fetcher.fetch(code, **kwargs)
                finally:
                    limiter.release(fetcher.provider)
                if not isinstance(result, _NotHandled):
                    _record_source_metric(fetcher, started, "ok" if result is not None else "empty")
                if isinstance(result, _NotHandled):
                    continue
                if result is not None:
                    fetcher.on_success()
                    note_success(fetcher.provider)
                    self._record_success(fetcher.provider, str(code))
                    self._archive_fallback_chain()
                    return result
                # None 表示数据不存在，不触发熔断，尝试下一个源
                self._record_fallback(fetcher.provider, fetcher.name, "empty", "无数据")
            except RateLimitError as e:
                # 429 退避 + 重试主源一次，避免被切到数据更少的次源
                # review 4.1-P2：所有 429/重试异常都要记录血缘与日志，不能静默 pass
                _record_source_metric(fetcher, started, _metric_outcome(e))
                self._set_last_error(e)
                self._record_fallback(fetcher.provider, fetcher.name, "429", str(e))
                if fetcher.provider not in retried_429:
                    retried_429.add(fetcher.provider)
                    limiter.mark_429(fetcher.provider)
                    logger.debug(
                        "fetcher %s 触发 429，退避后重试主源: %s",
                        fetcher.name,
                        e,
                    )
                    # 用同 fetcher 重试一次（Semaphore 在 acquire 时会按退避 sleep）
                    try:
                        limiter.acquire(fetcher.provider)
                        started = 0.0
                        try:
                            started = time.monotonic()
                            result = fetcher.fetch(code, **kwargs)
                        finally:
                            limiter.release(fetcher.provider)
                        if not isinstance(result, _NotHandled):
                            _record_source_metric(fetcher, started, "ok" if result is not None else "empty")
                        if result is not None and not isinstance(result, _NotHandled):
                            fetcher.on_success()
                            note_success(fetcher.provider)
                            self._record_success(fetcher.provider, str(code))
                            self._archive_fallback_chain()
                            return result
                    except RateLimitError as retry_err:
                        # 重试仍 429：不记熔断失败（429 由 RateLimiter 退避收敛），
                        # 但血缘与 last_error 必须反映真实原因
                        _record_source_metric(fetcher, started, _metric_outcome(retry_err))
                        self._set_last_error(retry_err)
                        self._record_fallback(fetcher.provider, fetcher.name, "429_retry", str(retry_err))
                        logger.debug(
                            "fetcher %s 重试仍 429，切源: %s",
                            fetcher.name,
                            retry_err,
                        )
                    except Exception as retry_err:
                        # 重试遇普通异常：计熔断失败 + 记 error 血缘，防止故障被吞
                        # 网络故障是弱信号，累计达阈值才冷却整面（见 risk_group）
                        _record_source_metric(fetcher, started, _metric_outcome(retry_err))
                        if isinstance(retry_err, NetworkError):
                            note_failure(fetcher.provider)
                        fetcher.on_failure()
                        self._set_last_error(retry_err)
                        self._record_fallback(fetcher.provider, fetcher.name, "error", str(retry_err))
                        logger.debug(
                            "fetcher %s 重试异常，切源: %s",
                            fetcher.name,
                            retry_err,
                        )
                continue
            except HTTPStatusError as e:
                # P2-H2(common): 4xx 业务错误（如 404 数据不存在）不计入熔断，
                # 直接换下一个源尝试，避免误熔断数据源
                # 403 是 IP 级风控信号：冷却整个风控面，避免同组源逐个被烧
                _record_source_metric(fetcher, started, _metric_outcome(e))
                if e.status == 403:
                    mark_blocked(fetcher.provider)
                self._set_last_error(e)
                self._record_fallback(fetcher.provider, fetcher.name, "http_error", str(e))
                continue
            except Exception as e:
                # 超时/DNS/连接重置是弱信号：累计达阈值才冷却整面，避免单次抖动误伤
                _record_source_metric(fetcher, started, _metric_outcome(e))
                if isinstance(e, NetworkError):
                    note_failure(fetcher.provider)
                fetcher.on_failure()
                self._set_last_error(e)
                self._record_fallback(fetcher.provider, fetcher.name, "error", str(e))
                continue
        self._archive_fallback_chain()
        return None

    def _record_success(self, provider: str, code: str) -> None:
        """记录本次成功供数的 provider（按 code 归档，供 data_quality.sources 用）。"""
        with self._success_lock:
            self._success_providers[code] = provider

    def success_provider(self, code: str | None = None) -> str | None:
        """最近一次成功供数的 provider。

        code 指定时返回该标的的胜出源；不传时返回最近一次成功（兼容旧调用方）。
        """
        with self._success_lock:
            if code is not None:
                return self._success_providers.get(str(code))
            if not self._success_providers:
                return None
            return next(reversed(self._success_providers.values()))

    def _archive_fallback_chain(self) -> None:
        """把本次 fetch 的降级链按 code 归档（供按标的查询血缘）。

        review 3.1-P1-5：空链也必须按 code 覆盖写 []。此前空链提前 return，
        上一次失败留下的血缘被健康请求沿用，data_quality 持续把该标的标为
        degraded（provider 非空 → 误判"发生过降级"）。
        """
        chain = getattr(self._fallback_local, "chain", None)
        code = getattr(self._fallback_local, "code", None)
        if code is None:
            return
        with self._fallback_chain_lock:
            self._fallback_chains[code] = list(chain or [])

    def fetch_with_fallback(self, code: str, fallback: object = None, **kwargs: object) -> object:
        result = self.fetch(code, **kwargs)
        return result if result is not None else fallback

    def fetch_with_cache_fallback(
        self,
        code: str,
        cache_prefix: str | None = None,
        cache_ttl: int = 21600,
        fallback: object = None,
        **kwargs: object,
    ) -> object:
        from common import cache

        result = self.fetch(code, **kwargs)
        if result is not None:
            return result
        if cache_prefix:
            key = cache.cache_key_for_stock(cache_prefix, code, **kwargs)
            cached = cache.get(key, cache_ttl)
            if cached is not None:
                try:
                    import json

                    return json.loads(cached)
                except (json.JSONDecodeError, Exception) as e:
                    logger.warning("缓存数据损坏(key=%s)，回退到实时获取: %s", key, e)
        return fallback
