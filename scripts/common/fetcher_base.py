"""数据源抽象基类和管理器。

包含 BaseFetcher（数据源抽象）、DataFetcherManager（优先级故障切换）、
NOT_HANDLED 哨兵（标记不处理的代码）。
"""

import logging
import re
import threading
import time
from abc import ABC, abstractmethod

from common.circuit_breaker import get_circuit_breaker

logger = logging.getLogger(__name__)
from common.exceptions import NetworkError, RateLimitError, HTTPStatusError
from common.exceptions.silent_fallback import log_silent_fallback

# 股票代码安全白名单：允许字母、数字、下划线、点号、冒号、脱字符（美股指数如 us:^gspc）。
# v1.24.0 修复：+ → *，允许空串——lhb/block_trade/limit_up 等域的空 code 语义是
# "全市场查询"，此前被白名单静默拦截返回 None（空串不携带任何输入，无注入风险）。
_SAFE_CODE_PATTERN = re.compile(r"^[a-zA-Z0-9_.:^]*\Z")

# ---------- 数据源指标记录（供 common.source_scoring 打分） ----------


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


def _record_source_metric(fetcher: "BaseFetcher", started_at: float, outcome: str) -> None:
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


# ---------- 统一取数执行器（三条 failover 路径共用） ----------
#
# 背景（排查）：Manager / fetch_with_breaker / fetch_with_fallback 曾各自复制一套
# 异常处理，语义已漂移：breaker 把 404 计入熔断、manager 的 500 不熔断、非 manager
# 域 429 不标记退避。这里收口为“调用 + 异常分类 + 副作用”三小块，避免再次漂移。


def _call_fetcher(fetcher: "BaseFetcher", fetch_fn, args: tuple, kwargs: dict, *, treat_empty: bool = False):
    """在 RateLimiter 槽位内执行 fetch，并记录指标（不吞异常）。"""
    from common.rate_limiter import get_rate_limiter

    limiter = get_rate_limiter()
    with limiter.slot(fetcher.provider):
        started = time.monotonic()
        try:
            result = fetch_fn(*args, **kwargs)
        except Exception as exc:
            _record_source_metric(fetcher, started, _metric_outcome(exc))
            raise
        if not isinstance(result, _NotHandled):
            if result is None or (treat_empty and not result):
                outcome = "empty"
            else:
                outcome = "ok"
            _record_source_metric(fetcher, started, outcome)
        return result


def _handle_failed_attempt(fetcher: "BaseFetcher", exc: BaseException, *, mark_429: bool = True) -> str:
    """按异常类型应用统一的熔断/风控/限流副作用，返回事件类别。

    分类口径（与 ``_metric_outcome`` 对齐）：
    - RateLimitError(429)：只标记 RateLimiter 退避，不计熔断、不冷却风控面；
    - HTTPStatusError 403：强信号，冷却整个风控面（不重复计入单源熔断）；
    - HTTPStatusError >=500：服务端故障，计入熔断 + 风控弱信号；
    - 其他 4xx：业务错误（如 404 无数据），只换源，不计熔断也不冷却；
    - NetworkError（超时/DNS/连接重置）：弱信号，计熔断 + 风控弱信号；
    - 其他异常：计熔断（解析/编程错误按故障处理）。
    """
    if isinstance(exc, RateLimitError):
        if mark_429:
            from common.rate_limiter import get_rate_limiter

            get_rate_limiter().mark_429(fetcher.provider)
        return "rate_limited"

    if isinstance(exc, HTTPStatusError):
        from common.risk_group import mark_blocked, note_failure

        status = int(getattr(exc, "status", 0) or 0)
        if status == 403:
            # 403 由风控面冷却（整组 30s）处理；不再重复计入单源熔断，
            # 避免冷却到期后单源仍被 60s 熔断器挡住、无法探测恢复。
            mark_blocked(fetcher.provider)
        elif status >= 500:
            note_failure(fetcher.provider)
            fetcher.on_failure()
        # 其余 4xx 是业务错误：不触发熔断，也不计入风控弱信号
        return "http_error"

    if isinstance(exc, NetworkError):
        from common.risk_group import note_failure

        note_failure(fetcher.provider)
        fetcher.on_failure()
        return "network"

    log_silent_fallback(
        "fetcher_base._handle_failed_attempt",
        exc if isinstance(exc, Exception) else Exception(str(exc)),
    )
    fetcher.on_failure()
    return "error"


def _invoke_guarded(
    fetcher: "BaseFetcher",
    fetch_fn,
    args: tuple,
    kwargs: dict,
    *,
    treat_empty: bool = False,
):
    """带熔断 / 429 退避 / 风控面冷却保护执行单个 fetcher 调用。

    返回 fetch_fn 的结果；被跳过或失败返回 None。成功时记录 on_success 与
    note_success；``treat_empty=True`` 时空结果（None 或假值容器）不计成功。
    """
    if not fetcher.is_available():
        return None
    from common.rate_limiter import is_provider_disabled

    if is_provider_disabled(fetcher.provider):
        logger.debug(
            "%s 在退避窗口内，跳过: provider=%s",
            fetcher.__class__.__name__,
            fetcher.provider,
        )
        return None
    from common.risk_group import is_cooling_down, note_success

    if is_cooling_down(fetcher.provider):
        logger.debug(
            "%s 风控面冷却中，跳过: provider=%s",
            fetcher.__class__.__name__,
            fetcher.provider,
        )
        return None
    try:
        result = _call_fetcher(fetcher, fetch_fn, args, kwargs, treat_empty=treat_empty)
    except Exception as exc:
        _handle_failed_attempt(fetcher, exc)
        logger.debug("%s 调用失败: %s", fetcher.__class__.__name__, exc)
        return None
    if result is not None and not isinstance(result, _NotHandled):
        if treat_empty and not result:
            return result
        fetcher.on_success()
        note_success(fetcher.provider)
    return result


def invoke_fetcher_with_guards(
    fetcher: "BaseFetcher",
    fetch_fn,
    *args,
    treat_empty: bool = False,
    **kwargs,
):
    """供批量等非 ``fetch()`` 入口复用同一套熔断/限流/风控保护。"""
    return _invoke_guarded(fetcher, fetch_fn, args, kwargs, treat_empty=treat_empty)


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


def fetch_with_breaker(fetcher: BaseFetcher, *args, **kwargs):
    """带熔断器+限流器+风控面保护的 fetch 调用。

    用于不走 DataFetcherManager 的数据域（chip/event/flow/lhb 等）。
    异常分类与副作用由 ``_handle_failed_attempt`` 统一处理：
    - fetcher 不可用（熔断器开启）-> 返回 None
    - provider 在 429 退避窗口 / 风控面冷却 -> 跳过返回 None
    - fetch 成功 -> 记录成功，返回结果
    - fetch 返回 None/NOT_HANDLED -> 不记录成功/失败（数据不存在，非故障）
    - fetch 抛异常 -> 按类型处理（4xx 不熔断、5xx/网络熔断、429 标记退避），返回 None

    Returns:
        fetcher.fetch() 的返回值，或熔断/异常时 None
    """
    # 与 DataFetcherManager.fetch 保持一致：code 白名单防御
    # chip/event/flow/lhb 域不走 manager 但仍可能收到外部输入
    if args and not _SAFE_CODE_PATTERN.match(str(args[0])):
        return None
    return _invoke_guarded(fetcher, fetcher.fetch, args, kwargs)


def fetch_with_fallback(fetchers: list[BaseFetcher], *args, **kwargs):
    """带多源故障转移的 fetch（T22）。

    按 fetcher 优先级降序遍历，每个 fetcher 走与 ``fetch_with_breaker`` 完全一致的
    熔断/限流/风控逻辑：
    - NOT_HANDLED / None -> 换下一个源
    - RateLimitError / 异常 -> 统一分类处理，换下一个源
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

    sorted_fetchers = sorted(fetchers, key=lambda f: f.priority, reverse=True)
    for fetcher in sorted_fetchers:
        result = _invoke_guarded(fetcher, fetcher.fetch, args, kwargs)
        if result is not None and not isinstance(result, _NotHandled):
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
        # 本次调用的证据只在取数线程采集，返回时复制给调用方。
        self._fallback_local = threading.local()
        # 旧版按代码查询接口共享历史。胜出源和降级链在同一把锁下归档。
        self._fallback_chain_lock = threading.Lock()
        self._fallback_chains: dict[str, list[dict]] = {}
        self._success_providers: dict[str, str] = {}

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
            return [event.copy() for event in next(reversed(self._fallback_chains.values()))]

    def fallback_chain(self, code: str) -> list:
        """取指定标的的降级事件链（只读副本）。"""
        with self._fallback_chain_lock:
            return [event.copy() for event in self._fallback_chains.get(str(code), [])]

    def fetch_with_evidence(
        self, code: str, **kwargs: object
    ) -> tuple[dict[str, object] | list[object] | None, str | None, list[dict]]:
        """连同本次调用的证据返回，避免同码并发时回读共享归档。"""
        self._fallback_local.provider = None
        self._fallback_local.chain = []
        result = self.fetch(code, **kwargs)
        return result, self._fallback_local.provider, [event.copy() for event in self._fallback_local.chain]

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

        异常分类与副作用统一走 ``_handle_failed_attempt``：
        - 4xx 业务错误不熔断；5xx 计入熔断与风控弱信号；403 冷却风控面；
        - 429 标记 RateLimiter 退避，并在首次 429 后重试主源一次；
        - 网络错误累计风控弱信号，达阈值冷却整组。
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
        from common.risk_group import is_cooling_down, note_success

        retried_429: set[str] = set()  # 每 provider 最多重试一次

        for fetcher in self.fetchers:
            if not fetcher.is_available():
                self._record_fallback(fetcher.provider, fetcher.name, "circuit_open", "熔断器打开")
                continue
            # 风控面冷却：东财系各端点共用 IP 风控，一个被封时同组一并跳过
            if is_cooling_down(fetcher.provider):
                self._record_fallback(fetcher.provider, fetcher.name, "risk_group_cooldown", "风控面冷却中")
                continue
            # 429 退避窗口内直接跳过（让 RateLimiter 与熔断器形成正交抑制）
            if is_provider_disabled(fetcher.provider):
                logger.debug(
                    "fetcher %s 当前在 RateLimiter 退避窗口内，跳过: provider=%s",
                    fetcher.name,
                    fetcher.provider,
                )
                self._record_fallback(fetcher.provider, fetcher.name, "rate_limiter_skip", "429 退避窗口内")
                continue

            try:
                result = _call_fetcher(fetcher, fetcher.fetch, (code,), kwargs)
            except RateLimitError as e:
                self._set_last_error(e)
                self._record_fallback(fetcher.provider, fetcher.name, "429", "HTTP 429")
                if fetcher.provider not in retried_429:
                    retried_429.add(fetcher.provider)
                    get_rate_limiter().mark_429(fetcher.provider)
                    logger.debug("fetcher %s 触发 429，退避后重试主源", fetcher.name)
                    # 用同 fetcher 重试一次（RateLimiter 在拿槽前按退避状态 sleep）
                    try:
                        result = _call_fetcher(fetcher, fetcher.fetch, (code,), kwargs)
                    except RateLimitError as retry_err:
                        # 重试仍 429：不记熔断失败（429 由 RateLimiter 退避收敛）
                        self._set_last_error(retry_err)
                        self._record_fallback(fetcher.provider, fetcher.name, "429_retry", "HTTP 429")
                        logger.debug("fetcher %s 重试仍 429，切源", fetcher.name)
                        continue
                    except Exception as retry_err:
                        # 重试遇普通异常：按统一分类记录失败并换源
                        log_silent_fallback("fetcher_base.retry_429", retry_err)
                        _handle_failed_attempt(fetcher, retry_err, mark_429=False)
                        self._set_last_error(retry_err)
                        self._record_fallback(fetcher.provider, fetcher.name, "error", type(retry_err).__name__)
                        logger.debug("fetcher %s 重试异常，切源: %s", fetcher.name, type(retry_err).__name__)
                        continue
                    if isinstance(result, _NotHandled):
                        self._record_fallback(fetcher.provider, fetcher.name, "not_handled", "不处理该标的")
                    elif result is not None:
                        fetcher.on_success()
                        note_success(fetcher.provider)
                        self._archive_fallback_chain(fetcher.provider)
                        return result
                    else:
                        self._record_fallback(fetcher.provider, fetcher.name, "empty", "无数据")
                continue
            except HTTPStatusError as e:
                # 统一分类：4xx 业务错误不熔断；403 冷却风控面；5xx 计熔断+风控弱信号
                _handle_failed_attempt(fetcher, e)
                self._set_last_error(e)
                self._record_fallback(fetcher.provider, fetcher.name, "http_error", f"HTTP {e.status}")
                continue
            except Exception as e:
                log_silent_fallback("fetcher_base.fetch_with_breaker", e)
                _handle_failed_attempt(fetcher, e)
                self._set_last_error(e)
                self._record_fallback(fetcher.provider, fetcher.name, "error", type(e).__name__)
                continue

            if isinstance(result, _NotHandled):
                self._record_fallback(fetcher.provider, fetcher.name, "not_handled", "不处理该标的")
                continue
            if result is not None:
                fetcher.on_success()
                note_success(fetcher.provider)
                self._archive_fallback_chain(fetcher.provider)
                return result
            # None 表示数据不存在，不触发熔断，尝试下一个源
            self._record_fallback(fetcher.provider, fetcher.name, "empty", "无数据")

        self._archive_fallback_chain()
        return None

    def success_provider(self, code: str | None = None) -> str | None:
        """最近一次请求的胜出源。指定标的最近一次请求失败时返回 None。"""
        with self._fallback_chain_lock:
            if code is not None:
                return self._success_providers.get(str(code))
            if not self._success_providers:
                return None
            return next(reversed(self._success_providers.values()))

    def _archive_fallback_chain(self, provider: str | None = None) -> None:
        """每次完成都覆盖旧链和赢家，并把重复代码移到末尾。"""
        self._fallback_local.provider = provider
        code = self._fallback_local.code
        with self._fallback_chain_lock:
            self._fallback_chains.pop(code, None)
            self._fallback_chains[code] = self._fallback_local.chain
            self._success_providers.pop(code, None)
            if provider:
                self._success_providers[code] = provider

    def fetch_with_fallback(self, code: str, fallback: object = None, **kwargs: object) -> object:
        result = self.fetch(code, **kwargs)
        return result if result is not None else fallback
