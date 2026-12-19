"""
数据源集合：自动发现并加载可用的数据源。
依赖包未安装时自动跳过对应数据源。

v1.3.2 起按数据域分组（11 个工厂数据域 × 39 个 fetcher 类；另
``fetchers/valuation_history.py`` 的 DailyBasicFetcher 为按需直调源，共 40 个
fetcher 类 / 12 个数据域），便于扩展时定位代码。子目录化后通过 __init__.py
re-export 屏蔽 import 路径变更。

数据域分块（文件数 / fetcher 类数）：
  quote   - 实时行情        （10 文件 / 10 类：tencent/eastmoney/sina/xueqiu/ths/efinance/akshare/tushare/pytdx/yfinance）
  kline   - K 线            （9 文件 / 9 类：sina/eastmoney/tencent/efinance/akshare/tushare/baostock/pytdx/yfinance）
  finance - 财务            （2 文件 / 2 类：eastmoney/akshare；akshare_balance 为字段补全器，非 fetcher 类）
  flow    - 资金流向        （2 文件 / 3 类：eastmoney 2 类 / sina 1 类）
  lhb     - 龙虎榜          （1 文件 / 2 类：eastmoney）
  event   - 事件日历        （2 文件 / 6 类：eastmoney 5 类 / performance_forecast 1 类）
  block_trade - 大宗交易    （1 文件 / 1 类：eastmoney）
  limit_up - 涨停原因归因    （1 文件 / 1 类：ths）
  ipo     - 新股日历         （1 文件 / 1 类：eastmoney）
  cb      - 可转债行情       （1 文件 / 1 类：eastmoney）
  chip    - 融资融券/股东   （1 文件 / 3 类：eastmoney）
  _common - 内部辅助        （akshare_compat/akshare_probe/tushare_check/pytdx_pool/pytdx_meta/pytdx_probe，非 fetcher）
"""

import logging
import threading

from common import BaseFetcher, DataFetcherManager
from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

# 工厂函数缓存：避免每次调用创建新的 fetcher 实例（含 CircuitBreaker）
_fetcher_cache: dict[str, list] = {}
_cache_lock = threading.Lock()


def _try_import(module_name, class_name):
    """尝试导入模块，失败返回 None。

    仅捕获 ImportError/AttributeError（依赖未安装或类不存在），
    其他异常（SyntaxError/TypeError 等模块级 bug）打 warning 并 re-raise，
    避免掩盖真实的 fetcher 模块缺陷。
    """
    try:
        import importlib

        mod = importlib.import_module(f".{module_name}", package=__name__)
        return getattr(mod, class_name, None)
    except (ImportError, AttributeError) as e:
        logger.debug("可选依赖 %s.%s 加载失败: %s", module_name, class_name, e)
        return None


def _apply_domain_source_config(domain: str, fetchers: list) -> list:
    """把 data_source.yaml 对应配置节应用到本域 fetcher（P1，2026-11-27 review §4.4）。

    为什么必须加在这一层：
    flow/lhb/event/chip/block_trade/limit_up/ipo/cb 这 8 个域的 fetcher 返回类型
    各不相同，走不了 DataFetcherManager 的同数据多源故障转移，生产入口是
    ``get_xxx_fetchers()`` 取裸列表 + ``fetch_with_breaker``；而
    ``get_xxx_manager()`` **全仓零调用方**（manager 里的
    ``_apply_source_config`` 因此从未被执行）——于是这 8 域的
    priority/timeout/retry/enabled 配置从未生效（实测 limit_up fetcher
    ``retry=3`` 而 YAML 写 2、flow 的 sina ``priority=8`` 而 YAML 写 3、
    ``enabled: false`` 关不掉），与 YAML 首行"运行时优先级以此文件为准"直接矛盾。

    方案取侵入更小的一种：在工厂返回前复用
    ``DataFetcherManager._apply_source_config`` 的现成逻辑（按 provider 键覆盖
    priority/timeout/retry/max_datalen/enabled）。不改公开函数签名、不引入
    manager 实例、不动降级链与熔断器行为；只改属性、不重排列表顺序，
    需要按优先级遍历的调用方（``fetch_with_fallback`` / 各域聚合入口）本就自行排序。
    """
    section = _DOMAIN_SECTIONS.get(domain)
    if not section:
        return fetchers
    cfg = _load_source_config(section)
    if cfg:
        DataFetcherManager._apply_source_config(fetchers, cfg)
    return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: quote（行情）
# ═══════════════════════════════════════════════════════════════


def get_quote_fetchers() -> list:
    """获取所有可用的行情数据源（缓存单例）。"""
    if "quote" in _fetcher_cache:
        return _fetcher_cache["quote"]
    with _cache_lock:
        if "quote" in _fetcher_cache:
            return _fetcher_cache["quote"]
        fetchers = []

        # 直接 HTTP 数据源（无依赖）
        from .quote.tencent_quote import TencentQuoteFetcher
        from .quote.eastmoney_quote import EastmoneyQuoteFetcher
        from .quote.sina_quote import SinaQuoteFetcher
        from .quote.xueqiu_quote import XueqiuQuoteFetcher
        from .quote.ths_quote import ThsQuoteFetcher

        fetchers.extend(
            [
                TencentQuoteFetcher(),
                EastmoneyQuoteFetcher(),
                SinaQuoteFetcher(),
                XueqiuQuoteFetcher(),
                ThsQuoteFetcher(),
            ]
        )

        # 可选依赖数据源
        for mod, cls in [
            ("quote.efinance_quote", "EfinanceQuoteFetcher"),
            ("quote.akshare_quote", "AkshareQuoteFetcher"),
            ("quote.tushare_quote", "TushareQuoteFetcher"),
            ("quote.pytdx_quote", "PytdxQuoteFetcher"),
            ("quote.yfinance_quote", "YfinanceQuoteFetcher"),
        ]:
            c = _try_import(mod, cls)
            if c:
                fetchers.append(c())

        fetchers = _apply_domain_source_config("quote", fetchers)
        _fetcher_cache["quote"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: kline（K 线）
# ═══════════════════════════════════════════════════════════════


def get_kline_fetchers() -> list:
    """获取所有可用的 K 线数据源（缓存单例）。"""
    if "kline" in _fetcher_cache:
        return _fetcher_cache["kline"]
    with _cache_lock:
        if "kline" in _fetcher_cache:
            return _fetcher_cache["kline"]
        fetchers = []

        from .kline.sina_kline import SinaKlineFetcher
        from .kline.eastmoney_kline import EastmoneyKlineFetcher
        from .kline.tencent_kline import TencentKlineFetcher

        fetchers.extend([SinaKlineFetcher(), EastmoneyKlineFetcher(), TencentKlineFetcher()])

        for mod, cls in [
            ("kline.efinance_kline", "EfinanceKlineFetcher"),
            ("kline.akshare_kline", "AkshareKlineFetcher"),
            ("kline.tushare_kline", "TushareKlineFetcher"),
            ("kline.baostock_kline", "BaostockKlineFetcher"),
            ("kline.yfinance_kline", "YfinanceKlineFetcher"),
            ("kline.pytdx_kline", "PytdxKlineFetcher"),
        ]:
            c = _try_import(mod, cls)
            if c:
                fetchers.append(c())

        fetchers = _apply_domain_source_config("kline", fetchers)
        _fetcher_cache["kline"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: finance（财务）
# ═══════════════════════════════════════════════════════════════


def get_finance_fetchers() -> list:
    """获取所有可用的财务数据源（缓存单例）。"""
    if "finance" in _fetcher_cache:
        return _fetcher_cache["finance"]
    with _cache_lock:
        if "finance" in _fetcher_cache:
            return _fetcher_cache["finance"]
        fetchers = []

        from .finance.eastmoney_finance import EastmoneyFinanceFetcher

        fetchers.append(EastmoneyFinanceFetcher())

        for mod, cls in [
            ("finance.akshare_finance", "AkshareFinanceFetcher"),
        ]:
            c = _try_import(mod, cls)
            if c:
                fetchers.append(c())

        fetchers = _apply_domain_source_config("finance", fetchers)
        _fetcher_cache["finance"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: flow（资金流向）
# ═══════════════════════════════════════════════════════════════


def get_flow_fetchers() -> list:
    """获取所有可用的资金流向数据源（缓存单例）。"""
    if "flow" in _fetcher_cache:
        return _fetcher_cache["flow"]
    with _cache_lock:
        if "flow" in _fetcher_cache:
            return _fetcher_cache["flow"]
        fetchers = []

        from .flow.eastmoney_flow import NorthboundFlowFetcher, StockFlowFetcher
        from .flow.sina_flow import SinaNorthboundFlowFetcher

        fetchers.extend([NorthboundFlowFetcher(), StockFlowFetcher(), SinaNorthboundFlowFetcher()])

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("flow", fetchers)
        _fetcher_cache["flow"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: lhb（龙虎榜）
# ═══════════════════════════════════════════════════════════════


def get_lhb_fetchers() -> list:
    """获取所有可用的龙虎榜数据源（缓存单例）。"""
    if "lhb" in _fetcher_cache:
        return _fetcher_cache["lhb"]
    with _cache_lock:
        if "lhb" in _fetcher_cache:
            return _fetcher_cache["lhb"]
        fetchers = []

        from .lhb.eastmoney_lhb import LhbDetailFetcher, LhbSeatFetcher

        fetchers.extend([LhbDetailFetcher(), LhbSeatFetcher()])

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("lhb", fetchers)
        _fetcher_cache["lhb"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: event（事件日历）
# ═══════════════════════════════════════════════════════════════


def get_event_fetchers() -> list:
    """获取所有可用的事件日历数据源（缓存单例）。

    calendar 类（3 个）：EarningsCalendarFetcher / LockupCalendarFetcher / DividendCalendarFetcher
    个股类（2 个）：ShareholderChangeFetcher / ViolationFetcher
    """
    if "event" in _fetcher_cache:
        return _fetcher_cache["event"]
    with _cache_lock:
        if "event" in _fetcher_cache:
            return _fetcher_cache["event"]
        fetchers = []

        from .event.eastmoney_event import (
            EarningsCalendarFetcher,
            LockupCalendarFetcher,
            DividendCalendarFetcher,
            ShareholderChangeFetcher,
            ViolationFetcher,
        )
        from .event.performance_forecast import PerformanceForecastFetcher

        fetchers.extend(
            [
                EarningsCalendarFetcher(),
                LockupCalendarFetcher(),
                DividendCalendarFetcher(),
                ShareholderChangeFetcher(),
                ViolationFetcher(),
                PerformanceForecastFetcher(),
            ]
        )

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("event", fetchers)
        _fetcher_cache["event"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: chip（融资融券/股东/十大流通股东）
# ═══════════════════════════════════════════════════════════════


def get_chip_fetchers() -> list:
    """获取所有可用的筹码相关数据源（缓存单例）。"""
    if "chip" in _fetcher_cache:
        return _fetcher_cache["chip"]
    with _cache_lock:
        if "chip" in _fetcher_cache:
            return _fetcher_cache["chip"]
        fetchers = []

        from .chip.eastmoney_chip import MarginFetcher, HolderFetcher, TopHolderFetcher

        fetchers.extend([MarginFetcher(), HolderFetcher(), TopHolderFetcher()])

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("chip", fetchers)
        _fetcher_cache["chip"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: cb（可转债行情）
# ═══════════════════════════════════════════════════════════════


def get_cb_fetchers() -> list:
    """获取所有可用的可转债行情数据源（缓存单例）。"""
    if "cb" in _fetcher_cache:
        return _fetcher_cache["cb"]
    with _cache_lock:
        if "cb" in _fetcher_cache:
            return _fetcher_cache["cb"]
        fetchers = []

        from .cb.eastmoney_cb import ConvertibleBondFetcher

        fetchers.append(ConvertibleBondFetcher())

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("cb", fetchers)
        _fetcher_cache["cb"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: ipo（新股日历）
# ═══════════════════════════════════════════════════════════════


def get_ipo_fetchers() -> list:
    """获取所有可用的新股日历数据源（缓存单例）。"""
    if "ipo" in _fetcher_cache:
        return _fetcher_cache["ipo"]
    with _cache_lock:
        if "ipo" in _fetcher_cache:
            return _fetcher_cache["ipo"]
        fetchers = []

        from .ipo.eastmoney_ipo import IpoCalendarFetcher

        fetchers.append(IpoCalendarFetcher())

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("ipo", fetchers)
        _fetcher_cache["ipo"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: block_trade（大宗交易）
# ═══════════════════════════════════════════════════════════════


def get_block_trade_fetchers() -> list:
    """获取所有可用的大宗交易数据源（缓存单例）。"""
    if "block_trade" in _fetcher_cache:
        return _fetcher_cache["block_trade"]
    with _cache_lock:
        if "block_trade" in _fetcher_cache:
            return _fetcher_cache["block_trade"]
        fetchers = []

        from .block_trade.eastmoney_block_trade import BlockTradeFetcher

        fetchers.append(BlockTradeFetcher())

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("block_trade", fetchers)
        _fetcher_cache["block_trade"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域: limit_up（涨停原因归因）
# ═══════════════════════════════════════════════════════════════


def get_limit_up_fetchers() -> list:
    """获取所有可用的涨停原因数据源（缓存单例）。"""
    if "limit_up" in _fetcher_cache:
        return _fetcher_cache["limit_up"]
    with _cache_lock:
        if "limit_up" in _fetcher_cache:
            return _fetcher_cache["limit_up"]
        fetchers = []

        from .limit_up.ths_limit_up import LimitUpReasonFetcher

        fetchers.append(LimitUpReasonFetcher())

        # P1（2026-11-27 review §4.4）：本域生产路径不走 manager，
        # 配置必须在此处显式应用，否则 priority/timeout/retry/enabled 全部失效。
        fetchers = _apply_domain_source_config("limit_up", fetchers)
        _fetcher_cache["limit_up"] = fetchers
        return fetchers


# ═══════════════════════════════════════════════════════════════
# 数据域 → fetcher 工厂注册表（v1.3.2 新增）
# ═══════════════════════════════════════════════════════════════

_DOMAIN_FACTORIES = {
    "quote": get_quote_fetchers,
    "kline": get_kline_fetchers,
    "finance": get_finance_fetchers,
    "flow": get_flow_fetchers,
    "lhb": get_lhb_fetchers,
    "event": get_event_fetchers,
    "chip": get_chip_fetchers,
    "block_trade": get_block_trade_fetchers,
    "limit_up": get_limit_up_fetchers,
    "ipo": get_ipo_fetchers,
    "cb": get_cb_fetchers,
}


def list_data_domains() -> list:
    """列出所有支持的数据域。"""
    return list(_DOMAIN_FACTORIES.keys())


def get_fetchers_by_domain(domain: str) -> list:
    """按数据域获取 fetcher 列表。未知域抛 ValueError。

    Args:
        domain: 数据域名（quote/kline/finance/flow/lhb/event/chip）

    Returns:
        该域下所有可用的 fetcher 实例列表
    """
    if domain not in _DOMAIN_FACTORIES:
        raise ValueError(f"未知数据域: {domain}，可用: {list_data_domains()}")
    return _DOMAIN_FACTORIES[domain]()


# 全局管理器（线程安全延迟初始化）
_manager_lock = threading.Lock()
_managers: dict[str, DataFetcherManager] = {}

# P2 (2026-11-21 review §4.1)：记录每个配置节是否成功加载，
# 供 manager 暴露“配置是否生效”标记（失败时整条 failover 行为退回代码默认值）。
_source_config_status: dict[str, bool] = {}
_DOMAIN_SECTIONS = {
    "quote": "quote_sources",
    "kline": "kline_sources",
    "finance": "finance_sources",
    "flow": "flow_sources",
    "lhb": "lhb_sources",
    "event": "event_sources",
    "chip": "chip_sources",
    "block_trade": "block_trade_sources",
    "limit_up": "limit_up_sources",
    "ipo": "ipo_sources",
    "cb": "cb_sources",
}


def _load_source_config(section: str) -> dict:
    """从 data_source.yaml 加载指定数据域的配置节。

    Args:
        section: YAML 配置节名（如 "quote_sources"）

    Returns:
        配置字典，加载失败时返回空 dict
    """
    try:
        from config.loader import ConfigLoader

        loaded = ConfigLoader.load("data_source.yaml")
        cfg = loaded.get(section, {}) if isinstance(loaded, dict) else {}
        if not isinstance(cfg, dict):
            cfg = {}
        # 配置节缺失/非 dict 不算成功应用（避免 YAML 键拼错被静默吞掉）
        _source_config_status[section] = bool(cfg)
        return cfg
    except Exception as e:
        # P2：此前只有 debug 级日志（默认不可见），静默退回默认优先级/超时/重试。
        # 现至少 warning，并记录状态供 is_source_config_applied() 查询。
        _source_config_status[section] = False
        log_silent_fallback("__init__._load_source_config", e)
        logger.warning(
            "数据源配置 %s 加载失败：%s；已退回代码默认优先级/超时/重试，"
            "可通过 is_source_config_applied() 查询配置是否生效",
            section,
            e,
        )
        return {}


def is_source_config_applied(domain: str) -> bool:
    """该数据域的 data_source.yaml 配置是否成功生效（P2）。

    True = 配置已加载并应用；False = 加载失败退回代码默认值；
    尚未初始化的域按对应配置节的加载结果返回（未加载过则 False）。
    """
    mgr = _managers.get(domain)
    if mgr is not None:
        return bool(getattr(mgr, "source_config_applied", False))
    section = _DOMAIN_SECTIONS.get(domain)
    return bool(_source_config_status.get(section, False)) if section else False


def _get_or_create(domain: str, factory, source_section: str | None = None) -> DataFetcherManager:
    """线程安全的管理器获取。"""
    mgr = _managers.get(domain)
    if mgr is not None:
        return mgr
    with _manager_lock:
        if domain not in _managers:
            cfg = _load_source_config(source_section) if source_section else {}
            manager = DataFetcherManager(factory(), source_config=cfg)
            # P2：把配置是否生效直接挂在 manager 上，调用方可随时自查
            setattr(  # noqa: B010 - 动态挂载审计标记，DataFetcherManager 未声明该属性
                manager,
                "source_config_applied",
                (bool(_source_config_status.get(source_section, False)) if source_section else True),
            )
            _managers[domain] = manager
        return _managers[domain]


def get_quote_manager() -> DataFetcherManager:
    return _get_or_create("quote", get_quote_fetchers, "quote_sources")


def get_kline_manager() -> DataFetcherManager:
    return _get_or_create("kline", get_kline_fetchers, "kline_sources")


def get_finance_manager() -> DataFetcherManager:
    return _get_or_create("finance", get_finance_fetchers, "finance_sources")


def get_flow_manager() -> DataFetcherManager:
    return _get_or_create("flow", get_flow_fetchers, "flow_sources")


def get_lhb_manager() -> DataFetcherManager:
    return _get_or_create("lhb", get_lhb_fetchers, "lhb_sources")


def get_event_manager() -> DataFetcherManager:
    return _get_or_create("event", get_event_fetchers, "event_sources")


def get_chip_manager() -> DataFetcherManager:
    return _get_or_create("chip", get_chip_fetchers, "chip_sources")


def get_block_trade_manager() -> DataFetcherManager:
    return _get_or_create("block_trade", get_block_trade_fetchers, "block_trade_sources")


def get_limit_up_manager() -> DataFetcherManager:
    return _get_or_create("limit_up", get_limit_up_fetchers, "limit_up_sources")


def get_ipo_manager() -> DataFetcherManager:
    return _get_or_create("ipo", get_ipo_fetchers, "ipo_sources")


def get_cb_manager() -> DataFetcherManager:
    return _get_or_create("cb", get_cb_fetchers, "cb_sources")
