"""统一配置管理。

配置优先级：环境变量 > YAML 配置 > 代码默认值
"""

import logging
import os

logger = logging.getLogger(__name__)
from dataclasses import dataclass
from datetime import date  # 顶层导入，便于测试 patch
from common.exceptions.silent_fallback import log_silent_fallback


def _load_yaml_config() -> dict:
    """从 ConfigLoader 加载 YAML 配置（延迟导入避免循环依赖）。"""
    try:
        from config.loader import ConfigLoader

        return ConfigLoader.load("data_source.yaml")
    except Exception as e:
        log_silent_fallback("config._load_yaml_config", e)
        logger.debug("加载 YAML 数据源配置失败，使用空配置: %s", e)
        return {}


@dataclass
class DataConfig:
    """数据层配置。"""

    # 缓存 TTL (秒) - 分类型配置
    quote_cache_ttl: int = 900  # 15 分钟（盘后）
    intraday_quote_cache_ttl: int = 90  # 90 秒（盘中）
    kline_cache_ttl: int = 21600  # 6 小时
    kline_1m_cache_ttl: int = 30  # 30 秒（分钟K线）
    kline_240m_cache_ttl: int = 3600  # 1 小时（日K线）
    finance_cache_ttl: int = 21600  # 6 小时
    margin_cache_ttl: int = 3600  # 1 小时（融资融券）
    ann_cache_ttl: int = 1800  # 30 分钟

    # HTTP 超时（秒）
    http_timeout: int = 10  # 单次 HTTP 请求超时
    # P2 #8(4.1): 独立配置键，不再误用 http.read_timeout（改单次读超时不应改批量预算）
    parallel_timeout: int = 30  # parallel_map 总超时

    # 缓存容量治理（P2 #8）：让 YAML cache.max_size/max_age 不再是死配置
    cache_max_size: int = 1000  # 最大缓存文件数（YAML cache.max_size）
    cache_max_age: int = 604800  # 缓存文件最大存活秒数（YAML cache.max_age，7 天）

    # 熔断器
    circuit_failure_threshold: int = 5
    circuit_recovery_timeout: int = 60

    # 并发 - 动态计算
    @property
    def max_workers(self) -> int:
        """动态计算最优工作线程数"""
        import os

        cpu_count = os.cpu_count() or 4
        return min(max(cpu_count * 2, 8), 32)

    @classmethod
    def from_yaml_and_env(cls) -> "DataConfig":
        """从 YAML 配置加载默认值，环境变量覆盖。"""
        yaml_cfg = _load_yaml_config()
        cache_cfg = yaml_cfg.get("cache", {})
        cb_cfg = yaml_cfg.get("circuit_breaker", {})

        cfg = cls()
        # YAML 默认值
        http_cfg = yaml_cfg.get("http", {})
        cfg.http_timeout = http_cfg.get("connect_timeout", cfg.http_timeout)
        # P2 #8(4.1): 并行超时独立键。旧实现把 http.read_timeout(30s) 当并行预算，
        # 改单次读超时会意外改变批量任务的超时；默认仍为 30s（向后兼容默认值）。
        cfg.parallel_timeout = http_cfg.get("parallel_timeout", cfg.parallel_timeout)
        # P2 #8(4.1): YAML cache.max_size/max_age 由 common.cache 的周期清理消费
        cfg.cache_max_size = cache_cfg.get("max_size", cfg.cache_max_size)
        cfg.cache_max_age = cache_cfg.get("max_age", cfg.cache_max_age)
        cfg.quote_cache_ttl = cache_cfg.get("quote_ttl", cfg.quote_cache_ttl)
        cfg.intraday_quote_cache_ttl = cache_cfg.get("intraday_quote_ttl", cfg.intraday_quote_cache_ttl)
        cfg.kline_cache_ttl = cache_cfg.get("kline_ttl", cfg.kline_cache_ttl)
        cfg.kline_1m_cache_ttl = cache_cfg.get("kline_1m_ttl", cfg.kline_1m_cache_ttl)
        cfg.kline_240m_cache_ttl = cache_cfg.get("kline_240m_ttl", cfg.kline_240m_cache_ttl)
        cfg.finance_cache_ttl = cache_cfg.get("finance_ttl", cfg.finance_cache_ttl)
        cfg.margin_cache_ttl = cache_cfg.get("margin_ttl", cfg.margin_cache_ttl)
        cfg.ann_cache_ttl = cache_cfg.get("ann_ttl", cfg.ann_cache_ttl)
        cfg.circuit_failure_threshold = cb_cfg.get("failure_threshold", cfg.circuit_failure_threshold)
        cfg.circuit_recovery_timeout = cb_cfg.get("recovery_timeout", cfg.circuit_recovery_timeout)

        # 环境变量覆盖（容错：非法值回退到默认）
        def _safe_int(env_val, default: int) -> int:
            try:
                return int(env_val)
            except (TypeError, ValueError):
                return default

        cfg.http_timeout = _safe_int(os.getenv("DATA_HTTP_TIMEOUT", cfg.http_timeout), cfg.http_timeout)
        cfg.parallel_timeout = _safe_int(
            os.getenv("DATA_PARALLEL_TIMEOUT", cfg.parallel_timeout),
            cfg.parallel_timeout,
        )
        # P2 #8(4.1): 缓存容量也支持环境变量覆盖（优先级：环境变量 > YAML > 默认值）
        cfg.cache_max_size = _safe_int(os.getenv("DATA_CACHE_MAX_SIZE", cfg.cache_max_size), cfg.cache_max_size)
        cfg.cache_max_age = _safe_int(os.getenv("DATA_CACHE_MAX_AGE", cfg.cache_max_age), cfg.cache_max_age)
        cfg.quote_cache_ttl = _safe_int(os.getenv("DATA_QUOTE_TTL", cfg.quote_cache_ttl), cfg.quote_cache_ttl)
        cfg.intraday_quote_cache_ttl = _safe_int(
            os.getenv("DATA_INTRADAY_QUOTE_TTL", cfg.intraday_quote_cache_ttl),
            cfg.intraday_quote_cache_ttl,
        )
        cfg.kline_cache_ttl = _safe_int(os.getenv("DATA_KLINE_TTL", cfg.kline_cache_ttl), cfg.kline_cache_ttl)
        cfg.kline_1m_cache_ttl = _safe_int(
            os.getenv("DATA_KLINE_1M_TTL", cfg.kline_1m_cache_ttl),
            cfg.kline_1m_cache_ttl,
        )
        cfg.kline_240m_cache_ttl = _safe_int(
            os.getenv("DATA_KLINE_240M_TTL", cfg.kline_240m_cache_ttl),
            cfg.kline_240m_cache_ttl,
        )
        cfg.finance_cache_ttl = _safe_int(os.getenv("DATA_FINANCE_TTL", cfg.finance_cache_ttl), cfg.finance_cache_ttl)
        cfg.margin_cache_ttl = _safe_int(os.getenv("DATA_MARGIN_TTL", cfg.margin_cache_ttl), cfg.margin_cache_ttl)
        cfg.circuit_failure_threshold = _safe_int(
            os.getenv("DATA_CIRCUIT_THRESHOLD", cfg.circuit_failure_threshold),
            cfg.circuit_failure_threshold,
        )
        cfg.circuit_recovery_timeout = _safe_int(
            os.getenv("DATA_CIRCUIT_TIMEOUT", cfg.circuit_recovery_timeout),
            cfg.circuit_recovery_timeout,
        )
        # max_workers 通过 @property 动态计算，不从环境变量读取
        return cfg

    @classmethod
    def from_env(cls) -> "DataConfig":
        """向后兼容：从环境变量加载配置。"""
        return cls.from_yaml_and_env()


def is_trading_hours() -> bool:
    """判断当前是否在 A 股交易时段（含午休和节假日处理）。

    v1.7.1 增强：
    - 拆分上午 9:30-11:30 / 下午 13:00-15:00（午休 11:30-13:00 判为非交易时段）
    - 节假日从 data/a_share_holidays.json 读取，文件不存在时降级到"仅周末判断"

    review P2（2026-11-27 §4.1）：时区口径统一为**北京时间**。
    原实现用 ``dev.clock.now()``（= ``datetime.now()``，本机时区），而本模块
    ``market_now()`` 的注释明确要求"交易日类口径必须用北京时间"——海外/CI 主机
    （UTC）在 UTC 02:00 = 北京 10:00 盘中会判成"非交易时段"，进而让
    ``get_quote_cache_ttl()`` 返回 900s（盘后 TTL），行情最多旧 15 分钟，
    而 ``quote.py`` 又把这个 900 当 ``staleness_ttl``，等于自己给自己发"新鲜"证明。

    收盘边界按"15:00:00 起算收盘"：``< 15*60`` 排除 15:00 整点
    （连续竞价 14:57-15:00 收盘集合竞价结束于 15:00:00）。

    Returns:
        True 当前处于 A 股正常交易时段；False 非交易时段（含周末/午休/节假日）
    """
    from dev.clock import market_now

    # market_now() 内部已处理测试注入的无参时钟（TypeError 回退），不破坏 freeze_time。
    now = market_now()

    # 1. 周末
    if now.weekday() >= 5:
        return False

    # 2. 节假日（文件缺失时降级跳过）
    if _is_holiday(now.date()):
        return False

    # 3. 交易时段（按上交所/深交所规则）：9:30-11:30 + 13:00-15:00
    current_minutes = now.hour * 60 + now.minute
    morning = 9 * 60 + 30 <= current_minutes <= 11 * 60 + 30
    # 15:00 整点属于收盘时刻，不算盘中（原 <= 会把 15:00-15:00:59 判成交易时段）
    afternoon = 13 * 60 <= current_minutes < 15 * 60
    return morning or afternoon


def holiday_table_years() -> set[int]:
    """返回节假日表覆盖的年份集合（表为空时返回空集）。"""
    years = set()
    for item in _load_holidays():
        try:
            years.add(int(str(item)[:4]))
        except ValueError:
            continue
    return years


def is_holiday_table_covering(d: "date") -> bool:
    """节假日表是否覆盖指定年份。

    表里的日期是「休市日」清单，某年没有任何休市日剩余不代表缺数据；但**整年缺失**
    意味着该年节假日全被当成交易日——这条必须能被调度层发现并告警，而不是静默放行。
    """
    return d.year in holiday_table_years()


def is_trading_day(d: "date | None" = None) -> bool:
    """判断指定日期（默认今天）是否为 A 股交易日。

    与 `is_trading_hours()` 的区别：后者判「此刻是否在盘中」，08:45 / 15:05 /
    18:30 一律返回 False；拿它当调度前置会把盘前盘后任务静默跳过且不报错。
    调度、跑批、盘前盘后任务请一律用本函数。

    P2-6（2026-11-30 review §13.5-2）：默认日期必须用**北京时间**（``market_now``），
    不能再用 ``dev.clock.now()``（= 本机墙钟）。修复前在 UTC 主机上
    UTC 周五 16:30（= 北京周六 00:30）会判成"周五交易日"→ True，调度器在北京
    周六凌晨拉起一个注定没有当日数据的任务；反过来 UTC 周一 01:00（= 北京
    09:00）可能被判成周日。与 ``is_trading_hours()`` 保持同一时区口径。

    Args:
        d: 目标日期，None 表示北京时间今天

    Returns:
        True 表示当天开市（非周末且不在节假日表里）
    """
    if d is None:
        from dev.clock import market_now

        d = market_now().date()
    if d.weekday() >= 5:
        return False
    return not _is_holiday(d)


# ═══════════════════════════════════════════════════════════════
# 节假日缓存（v1.7.1 新增）
# ═══════════════════════════════════════════════════════════════

_holiday_set: set | None = None


def _load_holidays() -> set:
    """从 data/a_share_holidays.json 加载节假日集合（惰性 + 单次加载）。"""
    global _holiday_set
    if _holiday_set is not None:
        return _holiday_set
    try:
        from pathlib import Path

        path = Path(__file__).resolve().parent.parent.parent / "data" / "a_share_holidays.json"
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        _holiday_set = set(data.get("holidays", []))
    except Exception as e:
        log_silent_fallback("config._load_holidays", e)
        logger.debug("加载节假日文件失败，降级为空集: %s", e)
        _holiday_set = set()
    return _holiday_set


def _is_holiday(d: "date") -> bool:
    """判断指定日期是否为 A 股休市日。"""
    return d.isoformat() in _load_holidays()


def is_call_auction_hours() -> bool:
    """判断当前是否处于 A 股早盘集合竞价时段（交易日 09:15–09:30，北京时间）。"""
    from dev.clock import market_now

    now = market_now()
    if now.weekday() >= 5 or _is_holiday(now.date()):
        return False
    current_minutes = now.hour * 60 + now.minute
    return 9 * 60 + 15 <= current_minutes < 9 * 60 + 30


def get_quote_cache_ttl() -> int:
    """获取行情缓存 TTL（盘中与早盘集合竞价短 TTL，盘后长 TTL）。"""
    cfg = get_config()
    if is_trading_hours() or is_call_auction_hours():
        return cfg.intraday_quote_cache_ttl
    return cfg.quote_cache_ttl


def get_source_timeout(source_type: str, source_name: str, default: int = 10) -> int:
    """从 YAML 配置获取数据源超时。

    Args:
        source_type: 数据源类型（quote_sources / kline_sources / finance_sources）
        source_name: 数据源名称（tencent / eastmoney / sina / ...）
        default: 默认超时（秒）

    Returns:
        超时秒数
    """
    from config.loader import ConfigLoader

    return ConfigLoader.get("data_source.yaml", f"{source_type}.{source_name}.timeout", default)


_config = None
_config_lock = __import__("threading").Lock()


def get_config() -> DataConfig:
    """获取全局配置单例（线程安全双重检查锁）。"""
    global _config
    if _config is not None:
        return _config
    with _config_lock:
        if _config is None:
            _config = DataConfig.from_env()
    return _config


def reset_config():
    """重置配置单例（用于测试或动态重载）。"""
    global _config
    _config = None
