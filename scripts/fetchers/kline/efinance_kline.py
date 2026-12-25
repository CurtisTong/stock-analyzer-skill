"""efinance K 线数据源（需要 efinance 包）。"""

import logging

from common import BaseFetcher, plain_code
from common.exceptions.silent_fallback import log_silent_fallback
from common.exceptions import (
    HTTPStatusError,
    NetworkError,
    ParseError,
    RateLimitError,
)

logger = logging.getLogger(__name__)

try:
    import efinance as ef

    HAS_EFINANCE = True
except ImportError:
    HAS_EFINANCE = False

KLT_MAP = {5: 5, 15: 15, 30: 30, 60: 60, 240: 101}


class EfinanceKlineFetcher(BaseFetcher):
    """efinance K 线数据源 (优先级 0) - 需要安装 efinance 包。"""

    def __init__(self):
        super().__init__("efinance_kline", priority=0)

    def fetch(self, code: str, **kwargs) -> list | None:
        if not HAS_EFINANCE:
            return None
        try:
            from datetime import datetime, timedelta

            scale = kwargs.get("scale", 240)
            datalen = int(kwargs.get("datalen", 30) or 30)
            plain = plain_code(code)
            klt = KLT_MAP.get(scale, 101)
            # efinance.stock.get_quote_history 不支持 count 参数，按 beg 估算起始日并取尾部 datalen 条
            beg = (datetime.now() - timedelta(days=max(int(datalen) * 2 + 20, 60))).strftime("%Y%m%d")
            df = ef.stock.get_quote_history(plain, beg=beg, klt=klt)
            if df is None or df.empty:
                return None
            result = []
            for _, row in df.iterrows():
                result.append(
                    {
                        "day": str(row.get("日期", ""))[:10],
                        "open": str(row.get("开盘", 0)),
                        "close": str(row.get("收盘", 0)),
                        "high": str(row.get("最高", 0)),
                        "low": str(row.get("最低", 0)),
                        "volume": str(row.get("成交量", 0)),
                        # P2-1（2026-11-30 review §14.5-1）：本 fetcher 不映射成交额列，
                        # 显式写 None 让 data 层落 amount_missing=True（不再落 0 当真实值）。
                        "amount": None,
                        "adjust": "qfq",
                        "source": "efinance",
                    }
                )
            if datalen and len(result) > datalen:
                result = result[-datalen:]
            return result if result else None
        except (NetworkError, RateLimitError, HTTPStatusError, ParseError):
            raise  # 网络/限速/解析异常向上抛，触发熔断和退避
        except Exception as e:
            log_silent_fallback("efinance_kline.fetch", e)
            logger.debug("efinance_kline 获取失败 %s: %s", code, e)
            return None
