"""通达信 K 线数据源（需要 pytdx 包）。

.. note::
    pytdx 不支持复权，返回不复权数据。除权日 OHLC 会跳变，
    与前复权源（eastmoney/tencent）混用会导致技术指标错误。
    因此优先级从 9 降为 0.5（低于**所有**前复权源，含 baostock=1；
    只高于同样不复权、作为最后兜底的 sina=0）。

    review P0-2 收口（2026-11-27 §4.2）：本模块此前只在注释里声明"不复权"，
    fetch 结果不带 ``adjust`` 字段，data 层 ``_infer_kline_adjust()`` 只能靠
    source 名推断（pytdx 不在 sina/eastmoney/tencent 名单里）→ ``KlineBar.adjust``
    落空串，下游无法识别口径。现在每条记录显式带 ``adjust="none"``，
    与 sina_kline.py 的写法一致。
"""

import logging

from common import BaseFetcher, plain_code
from common.exceptions import (
    HTTPStatusError,
    NetworkError,
    ParseError,
    RateLimitError,
)
from fetchers._common.pytdx_meta import DEFAULT_SERVERS, get_market as _get_market
from fetchers._common.pytdx_pool import HAS_PYTDX, get_default_pool
from fetchers._common.pytdx_probe import any_server_available

logger = logging.getLogger(__name__)

CATEGORY_MAP = {5: 0, 15: 1, 30: 2, 60: 3, 240: 9}


class PytdxKlineFetcher(BaseFetcher):
    """通达信 K 线数据源 (优先级 0.5) - 需要安装 pytdx 包。

    .. warning:: 不支持复权，返回不复权数据（adjust="none"）。优先级低于
       eastmoney(8)/tencent(6)/efinance(4)/akshare(3)/tushare(2)/baostock(1)
       **所有**前复权源；仅高于同为不复权且作为最后兜底的 sina(0)。
       P0-2 收口：此默认值与 data_source.yaml 的 kline_sources.pytdx.priority
       保持一致（原 2 会压过 baostock 等前复权源）。
    """

    def __init__(self):
        super().__init__("pytdx_kline", priority=0.5)

    def fetch(self, code: str, **kwargs) -> list | None:
        if not HAS_PYTDX:
            return None
        # 探活：没有通达信服务时跳过（环境缺能力，不是数据源故障）
        if not any_server_available(DEFAULT_SERVERS):
            logger.debug("pytdx_kline: 无可用通达信服务，跳过")
            return None
        scale = kwargs.get("scale", 240)
        datalen = kwargs.get("datalen", 30)
        plain = plain_code(code).zfill(6)
        market = _get_market(code)
        category = CATEGORY_MAP.get(scale, 9)
        pool = get_default_pool(DEFAULT_SERVERS)

        api, host, port = pool.get()
        success = False
        try:
            data = api.get_security_bars(category, market, plain, 0, datalen)
            if not data:
                return None
            result = []
            for d in data:
                result.append(
                    {
                        "day": str(d.get("datetime", ""))[:10],
                        "open": str(d.get("open", 0)),
                        "close": str(d.get("close", 0)),
                        "high": str(d.get("high", 0)),
                        "low": str(d.get("low", 0)),
                        "volume": str(d.get("vol", 0)),
                        "source": "pytdx",
                        # P0-2 收口（2026-11-27 review §4.2）：显式标注不复权口径，
                        # 由 data 层写入 KlineBar.adjust，下游（回测/技术指标/缓存桶）
                        # 才能识别"这条 K 线不能与前复权数据混用"。
                        "adjust": "none",
                    }
                )
            success = True
            return result if result else None
        except (NetworkError, RateLimitError, HTTPStatusError, ParseError):
            raise  # 网络/限速/解析异常向上抛，触发熔断和退避
        except Exception as e:
            # 与 pytdx_quote 保持一致的失败语义：必须按失败上报，
            # 否则熔断器不累计失败，连接池会重复尝试 8×5s 的服务器轮询
            logger.warning("pytdx_kline 请求 %s:%s 失败: %s", host, port, e)
            raise NetworkError(f"pytdx_kline {code}", str(e)) from e
        finally:
            # 异常时连接可能已损坏，不归还连接池避免污染后续请求
            if success:
                pool.put(api, host, port)
