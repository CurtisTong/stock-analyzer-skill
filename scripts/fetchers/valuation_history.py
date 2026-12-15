"""按证券和日期读取日估值。显式文件与 Tushare 互斥，不使用行情或财报补值。"""

import csv
import json
import os
from datetime import date
from pathlib import Path

from common import BaseFetcher, fetch_with_breaker
from fetchers._common.tushare_check import check_tushare


class DailyBasicFetcher(BaseFetcher):
    """https://tushare.pro/document/2?doc_id=32，单股十年日数据低于单次 6000 行上限。"""

    def __init__(self, start: date, end: date):
        super().__init__("tushare_daily_basic", provider="tushare")
        self.start = start
        self.end = end

    def fetch(self, code: str, **kwargs: object) -> list | None:
        import tushare as ts

        symbol = f"{code[2:]}.{code[:2].upper()}"
        try:
            # 直接传入令牌，避免 set_token 在用户目录落盘。
            frame = ts.pro_api(os.environ["TUSHARE_TOKEN"], timeout=self.timeout).daily_basic(
                ts_code=symbol,
                start_date=self.start.strftime("%Y%m%d"),
                end_date=self.end.strftime("%Y%m%d"),
                fields="ts_code,trade_date,pe_ttm,pb,dv_ttm",
            )
        except Exception:
            # 第三方异常可能带请求参数，不能透传给熔断日志。
            raise RuntimeError("Tushare daily_basic 请求失败") from None
        if frame is None or frame.empty:
            return None
        rows = []
        for row in frame.to_dict("records"):
            if row.get("ts_code") != symbol:
                raise ValueError("daily_basic 返回的证券代码不匹配")
            day = str(row.get("trade_date", ""))
            rows.append(
                {
                    "date": f"{day[:4]}-{day[4:6]}-{day[6:]}",
                    "pe_ttm": row.get("pe_ttm"),
                    "pb": row.get("pb"),
                    "dividend_yield": row.get("dv_ttm"),
                }
            )
        return rows


def _read_file(path: Path) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".json"):
        raise ValueError("历史文件仅支持 UTF-8 CSV 或 JSON")
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            if suffix == ".json":
                rows = json.load(stream)
            else:
                reader = csv.DictReader(stream, strict=True)
                headers = reader.fieldnames or []
                if len(set(headers)) != len(headers):
                    raise ValueError("历史 CSV 列名重复")
                rows = list(reader)
    except (OSError, UnicodeError, csv.Error, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取历史文件 {path.name}（{type(exc).__name__}）") from None
    if not isinstance(rows, list) or any(not isinstance(row, dict) or None in row for row in rows):
        raise ValueError("历史文件需要列数匹配的 CSV 或 JSON 对象数组")
    if rows and not any("date" in r and r.keys() & {"pe_ttm", "pb", "dividend_yield"} for r in rows):
        raise ValueError("历史文件需要 date 及 pe_ttm、pb、dividend_yield 中至少一列")
    return rows


def load_history(code: str, start: date, end: date, path: Path | None) -> tuple[list[dict], str, str | None]:
    if path is not None:
        return _read_file(path), f"本地文件 {path.name}", None
    source = "Tushare Pro daily_basic"
    if not check_tushare():
        return [], source, "需安装 tushare 并配置 TUSHARE_TOKEN，或用 --history-file 提供日估值"
    rows = fetch_with_breaker(DailyBasicFetcher(start, end), code)
    if not rows:
        return [], source, "daily_basic 无可用历史，请核对代码、日期、接口权限和限流状态，或用 --history-file"
    return rows, source, None
