"""Yahoo Finance K 线数据源（需要 yfinance 包）。"""

import logging

from common import BaseFetcher, plain_code
from common.exceptions import RateLimitError

logger = logging.getLogger(__name__)

try:
    import yfinance as yf
except ImportError:
    yf = None

# yfinance 限流异常（不同版本可能缺失，缺失时置空元组使 except 子句不匹配）
try:
    from yfinance.exceptions import YFRateLimitError
except ImportError:
    YFRateLimitError = ()


US_PREFIX = "us:"
HK_PREFIX = "hk:"


def _to_yf_symbol(code: str) -> str:
    """转换为 yfinance 符号格式。

    us: 前缀代码直接提取符号（us:^gspc -> ^gspc, US:SPY -> spy）
    hk: 前缀港股代码转 .HK 后缀（hk:0700 -> 0700.HK, hk:00700 -> 0700.HK）
    A 股代码按交易所转换（600519 -> 600519.SS）
    """
    c = code.lower()
    if c.startswith(US_PREFIX):
        _, _, symbol = code.partition(":")
        return symbol.strip()
    if c.startswith(HK_PREFIX):
        _, _, symbol = code.partition(":")
        symbol = symbol.strip()
        if not symbol:
            return symbol
        # 港股：去前导零后补 4 位 + .HK
        digits = symbol.lstrip("0")
        return f"{digits.zfill(4)}.HK"
    plain = plain_code(code).zfill(6)
    # 00 开头数字段沪深二义（上证指数 000xxx 与深市主板 000xxx 重合）
    # 回退信任入参前缀，避免把 sh000001（上证指数）误判为深市
    if plain.startswith(("60", "68", "51", "56", "58")):
        return f"{plain}.SS"
    if plain.startswith(("30", "15", "16", "18")):
        return f"{plain}.SZ"
    if plain.startswith(("43", "83", "87", "88", "92")):
        return f"{plain}.BJ"
    # 00 开头二义段：回退信任入参前缀
    if c.startswith("sh"):
        return f"{plain}.SS"
    if c.startswith("sz"):
        return f"{plain}.SZ"
    if c.startswith("bj"):
        return f"{plain}.BJ"
    # 无前缀且二义 -> 默认深市
    if plain.startswith("00"):
        return f"{plain}.SZ"
    return code


class YfinanceKlineFetcher(BaseFetcher):
    """Yahoo Finance K 线数据源 (优先级 4) - 需要安装 yfinance 包。"""

    def __init__(self):
        super().__init__("yfinance_kline", priority=4)

    def fetch(self, code: str, **kwargs) -> list | None:
        if yf is None:
            return None
        try:
            import math

            scale = kwargs.get("scale", 240)
            datalen = int(kwargs.get("datalen", 30) or 30)
            symbol = _to_yf_symbol(code)

            def _map_yf_period(days: int) -> str:
                # yfinance period 仅接受合法枚举（不接受任意如 "30d"）
                if days <= 5:
                    return "5d"
                if days <= 20:
                    return "1mo"
                if days <= 60:
                    return "3mo"
                if days <= 120:
                    return "6mo"
                if days <= 250:
                    return "1y"
                if days <= 500:
                    return "2y"
                if days <= 1250:
                    return "5y"
                return "max"

            ticker = yf.Ticker(symbol)
            if scale == 240:
                df = ticker.history(period=_map_yf_period(datalen), auto_adjust=True)
            elif scale == 60:
                # yfinance period 不接受 "60d"，用合法枚举 "3mo" 后按 datalen 截尾
                df = ticker.history(period="3mo", interval="1h", auto_adjust=True)
            elif scale == 5:
                df = ticker.history(period="5d", interval="5m", auto_adjust=True)
            else:
                df = ticker.history(period=_map_yf_period(datalen), auto_adjust=True)

            if df is None or df.empty:
                return None

            def _safe_num(v, default: float = 0.0) -> float:
                try:
                    f = float(v)
                    return f if math.isfinite(f) else default
                except (TypeError, ValueError):
                    return default

            result = []
            for idx, row in df.iterrows():
                result.append(
                    {
                        "day": str(idx)[:10],
                        "open": str(round(_safe_num(row.get("Open", 0)), 2)),
                        "close": str(round(_safe_num(row.get("Close", 0)), 2)),
                        "high": str(round(_safe_num(row.get("High", 0)), 2)),
                        "low": str(round(_safe_num(row.get("Low", 0)), 2)),
                        "volume": str(int(_safe_num(row.get("Volume", 0)))),
                        "adjust": "qfq",
                        "source": "yfinance",
                    }
                )
            if datalen and len(result) > datalen:
                result = result[-datalen:]
            return result if result else None
        except YFRateLimitError as e:
            # 转译为项目 RateLimitError，触发 DataFetcherManager 的 429 退避 + 重试主源链路
            raise RateLimitError(url=f"yfinance:{symbol}", retry_after=60) from e
        except RateLimitError:
            # 由 YFRateLimitError 转译而来，直接向上抛
            raise
        except Exception as e:
            logger.warning("yfinance_kline 获取失败 %s: %s", code, e)
            return None
