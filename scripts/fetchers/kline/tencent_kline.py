"""腾讯 K 线数据源。"""

import json
import logging

from common import BaseFetcher, http_get
from common.exceptions import ParseError

logger = logging.getLogger(__name__)

# 2026-11-30 review §5 P0-4：`web.ifzq.gtimg.cn` 已被腾讯 WAF 持久拦截
# （HTTP 501 挑战页，加浏览器 UA/Referer 仍 501），而同一路径换 `ifzq.gtimg.cn`
# 即 200 且返回 qfqday。这里改为 host 兜底列表：按顺序尝试，任一可用即返回，
# 避免"最高优先级前复权源在部分网络下恒失败、把 K 线静默压到新浪不复权"。
TENCENT_URLS = (
    "https://ifzq.gtimg.cn/appstock/app/fqkline/get?param={stockCode},{period},,,{count},qfq",
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={stockCode},{period},,,{count},qfq",
)
# 向后兼容：旧常量指向首选 host（测试/文档可能引用）。
TENCENT_URL = TENCENT_URLS[1]
SCALE_MAP = {5: "m5", 15: "m15", 30: "m30", 60: "m60", 240: "day"}
# 腾讯 ifzq kline 固定最多返回 640 个交易日（实测上限，文档记载）。
# 请求 count 超过此值会被静默截断，故在此钳位并在截断时记录日志。
TENCENT_MAX_BARS = 640


class TencentKlineFetcher(BaseFetcher):
    """腾讯 K 线数据源（优先级见 config/data_source.yaml，默认 6）。"""

    def __init__(self):
        super().__init__("tencent_kline", priority=5)

    def fetch(self, code: str, **kwargs) -> list | None:
        scale = kwargs.get("scale", 240)
        datalen = kwargs.get("datalen", 30)
        period = SCALE_MAP.get(scale, "day")
        # 钳位 datalen，避免超过 ifzq 640 日上限被静默截断。
        # 取 self.max_datalen（yaml 配置）与 TENCENT_MAX_BARS 的较小值作为上限。
        upper = TENCENT_MAX_BARS
        if self.max_datalen and self.max_datalen < upper:
            upper = self.max_datalen
        if datalen > upper:
            logger.debug(
                "tencent_kline datalen %d 超过上限 %d，已钳位（数据将被截断）",
                datalen,
                upper,
            )
            datalen = upper
        # host 兜底：逐个尝试，全部失败时抛出最后一个网络异常（交给 manager 熔断/换源）。
        raw = None
        last_error: Exception | None = None
        for template in TENCENT_URLS:
            url = template.format(stockCode=code, period=period, count=datalen)
            try:
                raw = http_get(url, timeout=self.timeout, max_retries=self.retry)
                break
            except Exception as e:  # noqa: BLE001 - host 级兜底，保留最后异常向上抛
                last_error = e
                logger.debug("tencent_kline host 失败 %s: %s", url.split("/")[2], e)
                continue
        if raw is None:
            if last_error is not None:
                raise last_error
            raise ParseError("", "tencent_kline", "所有腾讯 K 线 host 均未返回数据")
        try:
            resp = json.loads(raw)
        except json.JSONDecodeError as e:
            # review 4.1-P2：解析失败是错误而非"无此数据"，抛 ParseError 计入熔断
            raise ParseError(str(raw), "tencent_kline", f"JSON 解析失败: {e}") from e
        if resp.get("code") != 0 or "data" not in resp:
            return None
        stock_data = resp["data"].get(code, {})
        key_candidates = [f"qfq{period}", period]
        records = []
        matched_key = ""
        for key in key_candidates:
            if key in stock_data:
                records = stock_data[key]
                matched_key = key
                break
        if not records:
            return None
        adjust_mode = "qfq" if matched_key.startswith("qfq") else "none"
        result = []
        for row in records:
            if len(row) >= 6:
                result.append(
                    {
                        "day": row[0],
                        "open": row[1],
                        "high": row[3],
                        "low": row[4],
                        "close": row[2],
                        "volume": row[5],
                        "adjust": adjust_mode,
                        "source": "tencent",
                    }
                )
        return result if result else None
