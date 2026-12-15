"""持仓和交易流水共用的数值校验。"""

import math


def validate_price(value: float, field: str, *, allow_zero: bool = True) -> None:
    try:
        valid = type(value) in (int, float) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    if not valid or (not allow_zero and round(value, 3) == 0):
        raise ValueError(f"{field} 必须是有限的{'非负数' if allow_zero else '正数（保留三位小数）'}")


def validate_quantity(value: int, *, allow_zero: bool = False) -> None:
    if type(value) is not int or value < (0 if allow_zero else 1):
        raise ValueError(f"quantity 必须是{'非负整数' if allow_zero else '正整数'}")


def validate_snapshot(data: dict) -> None:
    """校验回调、手工保存及撤销共用的账户结构，兼容旧版零股占位。"""
    if not isinstance(data, dict) or not ("positions" in data or "watchlist" in data):
        raise ValueError("账户快照缺少持仓或自选")
    for key, prices in (("positions", ("cost",)), ("watchlist", ("target_buy", "target_sell"))):
        rows = data.get(key, [])
        if not isinstance(rows, list):
            raise ValueError(f"{key} 必须是列表")
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("code"), str) or not row["code"].strip():
                raise ValueError(f"{key} 缺少证券代码")
            for price in prices:
                if price in row:
                    validate_price(row[price], price)
            if key == "positions" and "quantity" in row:
                validate_quantity(row["quantity"], allow_zero=True)
