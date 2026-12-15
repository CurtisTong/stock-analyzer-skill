"""交易日志模块。

记录清仓操作到 scripts/data/trade_log.json。
支持自动记录和历史查询，数据格式向后兼容。

用法:
    from portfolio.trade_log import TradeLog

    tl = TradeLog()
    tl.record(code="sh600989", name="宝丰能源", buy_date="2025-03-15",
              cost=18.5, quantity=1000, sell_price=22.0)
    history = tl.query()
    history = tl.query(code="sh600989")
    stats = tl.stats()
"""

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Optional

from common.validators import normalize_code
from portfolio._validation import validate_price, validate_quantity
from portfolio._file_utils import (
    atomic_write,
    data_dir,
    file_lock,
    raw_write,
    today as _today,
)


def _trade_log_path() -> Path:
    return data_dir() / "trade_log.json"


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# 向后兼容别名
_data_dir = data_dir
_file_lock = file_lock
_raw_write = raw_write
_atomic_write = atomic_write


class TradeLog:
    """交易日志管理器。

    记录清仓操作，支持历史查询和统计分析。
    数据文件格式向后兼容，自动处理缺失字段。
    """

    def __init__(self, path: str | Path | None = None):
        """初始化交易日志。

        Args:
            path: 自定义日志文件路径，默认 scripts/data/trade_log.json
        """
        self._path = Path(path) if path else _trade_log_path()
        self._pending: list[dict] = []
        self._data = self._load()

    @staticmethod
    def read_raw(path: Path) -> dict:
        """保留原始追加顺序和缺失字段，供复盘逐笔核对。读取失败交由调用方处理。"""
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not isinstance(data.get("records", []), list):
            raise ValueError("交易日志格式错误")
        return data

    def _load(self, *, strict: bool = False) -> dict:
        """查询兼容损坏的旧日志，追加时禁止将读取失败当作空日志。"""
        try:
            data = self.read_raw(self._path)
        except FileNotFoundError:
            return {"version": 1, "records": []}
        except (json.JSONDecodeError, OSError):
            if strict:
                raise
            return {"version": 1, "records": []}

        # 向后兼容：如果没有 version 字段，视为 v1
        if "version" not in data:
            data["version"] = 1

        # 确保 records 字段存在
        if "records" not in data:
            data["records"] = []

        # 补全旧记录的缺失字段（向后兼容）
        for record in data["records"]:
            record.setdefault("reason", "manual")
            record.setdefault("timestamp", record.get("sell_date", "") + "T00:00:00")
            record.setdefault("sell_price", 0.0)
            record.setdefault("profit", 0.0)
            record.setdefault("profit_pct", 0.0)
            # review P1-25：卖价口径标注（旧记录没有此字段，默认 unknown）
            record.setdefault("sell_price_source", "unknown")

        return data

    def _append(self, record: Optional[dict] = None) -> None:
        with _file_lock(self._path, timeout=5.0):
            latest = self._load(strict=True)
            latest["records"].extend(self._pending)
            if record is not None:
                latest["records"].append(record)
            _raw_write(self._path, latest)
            self._data = latest
            self._pending.clear()

    def save(self) -> None:
        """仅追加本实例尚未提交的流水，保留其他实例已追加的记录。"""
        if self._pending:
            self._append()

    def reload(self) -> None:
        """重新从磁盘加载数据，丢弃未提交的流水。"""
        self._data = self._load()
        self._pending.clear()

    def record(
        self,
        code: str,
        name: str = "",
        buy_date: str = "",
        cost: float = 0.0,
        quantity: int = 0,
        sell_price: float = 0.0,
        sell_date: str = "",
        reason: str = "manual",
        auto_save: bool = True,
        sell_price_source: str = "unknown",
        trade_id: str = "",
    ) -> dict:
        """记录一笔清仓交易。

        Args:
            code: 股票代码
            name: 股票名称
            buy_date: 买入日期
            cost: 买入成本（每股）
            quantity: 卖出数量
            sell_price: 卖出价格（每股），0 表示未知
            sell_date: 卖出日期，默认今天
            reason: 清仓原因（manual/reduce_to_zero/web_remove）
            auto_save: 是否自动保存
            sell_price_source: 卖价口径（provided/current_quote/cost_estimate/unknown），
                review P1-25：无真实卖价时必须标注估算口径，避免把估算价当成交价

        Returns:
            新增的交易记录
        """
        code = normalize_code(code)
        sell_date = sell_date or _today()

        validate_price(sell_price, "sell_price")
        validate_price(cost, "cost")
        validate_quantity(quantity, allow_zero=True)

        # 按实际落盘的价格计算，确保逐笔复盘能从流水重算出相同金额。
        cost, sell_price = round(cost, 3), round(sell_price, 3)
        if sell_price > 0 and cost > 0 and quantity > 0:
            profit = round((sell_price - cost) * quantity, 2)
            profit_pct = round((sell_price / cost - 1) * 100, 2)
            if not math.isfinite(profit) or not math.isfinite(profit_pct):
                raise ValueError("交易盈亏超出可记录范围")
        else:
            profit = 0.0
            profit_pct = 0.0

        record = {
            "code": code,
            "name": name or "",
            "buy_date": buy_date or "",
            "cost": cost,
            "quantity": quantity,
            "sell_date": sell_date,
            "sell_price": sell_price,
            "profit": profit,
            "profit_pct": profit_pct,
            "reason": reason,
            "timestamp": _now_iso(),
            "sell_price_source": sell_price_source or "unknown",
        }

        if trade_id:
            record["trade_id"] = trade_id
        if auto_save:
            self._append(record)
        else:
            self._pending.append(record)
            self._data["records"].append(record)

        return record

    def query(
        self,
        code: Optional[str] = None,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: Optional[int] = 100,
    ) -> list:
        """查询历史交易记录。

        Args:
            code: 按股票代码过滤
            start_date: 按卖出日期范围过滤（起始，含）
            end_date: 按卖出日期范围过滤（结束，含）
            limit: 返回记录数上限，风控取 None 使用完整历史

        Returns:
            交易记录列表（按卖出日期降序）
        """
        records = self._data.get("records", [])

        # 按代码过滤
        if code:
            code = normalize_code(code)
            records = [r for r in records if r.get("code", "") == code]

        # 按日期范围过滤
        if start_date:
            records = [r for r in records if r.get("sell_date", "") >= start_date]
        if end_date:
            records = [r for r in records if r.get("sell_date", "") <= end_date]

        # 按卖出日期降序排序
        # 同日交易以日志追加顺序为准，不重排内存中的原始流水。
        records = sorted(reversed(records), key=lambda r: r.get("sell_date", ""), reverse=True)

        return records[:limit]

    def drop_last(
        self, code: Optional[str] = None, reason: Optional[str] = None, *, trade_id: str = ""
    ) -> Optional[dict]:
        """删除最新一条交易记录（undo 用）。

        review P1（2026-11-27）：`PortfolioManager.undo()` 此前只回滚 portfolio.json，
        清仓时写入的 trade_log 与熔断状态都留着——用户按文档"撤销误清仓"后持仓恢复了，
        但那笔"未真正发生"的亏损仍计入连亏/胜率/回撤，并让该票进入 10 天冷却，
        导致买不回来。这里提供受锁保护的删除原语，供 undo 同步回滚账本。

        Args:
            code: 只删除该代码的最近一条（None = 不限代码）
            reason: 只删除该 reason 的最近一条（None = 不限）
            trade_id: 指定时只撤销该操作写入的流水

        Returns:
            被删除的记录；没有匹配时返回 None
        """
        with _file_lock(self._path, timeout=5.0):
            latest = self._load(strict=True)
            records = latest.get("records", [])
            for idx in range(len(records) - 1, -1, -1):
                rec = records[idx]
                if code and rec.get("code") != code:
                    continue
                if reason and rec.get("reason") != reason:
                    continue
                if trade_id and rec.get("trade_id") != trade_id:
                    continue
                removed = records.pop(idx)
                _raw_write(self._path, latest)
                self._data = latest
                return removed
            return None

    def stats(self) -> dict:
        """统计交易数据。"""
        records = self._data.get("records", [])
        if not records:
            return {
                "total_trades": 0,
                "total_profit": 0.0,
                "win_trades": 0,
                "loss_trades": 0,
                "win_rate": 0.0,
                "avg_profit": 0.0,
                "max_profit": 0.0,
                "max_loss": 0.0,
                "best_trade": None,
                "worst_trade": None,
                "by_stock": {},
            }

        profits = [r.get("profit", 0) for r in records]
        total_profit = sum(profits)
        win_trades = sum(1 for p in profits if p > 0)
        loss_trades = sum(1 for p in profits if p < 0)

        best_idx = profits.index(max(profits)) if profits else 0
        worst_idx = profits.index(min(profits)) if profits else 0

        # 按股票分组统计
        by_stock = {}
        for r in records:
            code = r.get("code", "")
            if code not in by_stock:
                by_stock[code] = {
                    "name": r.get("name", ""),
                    "trades": 0,
                    "total_profit": 0.0,
                    "total_quantity": 0,
                }
            by_stock[code]["trades"] += 1
            by_stock[code]["total_profit"] += r.get("profit", 0)
            by_stock[code]["total_quantity"] += r.get("quantity", 0)
            if r.get("name"):
                by_stock[code]["name"] = r["name"]

        for v in by_stock.values():
            v["total_profit"] = round(v["total_profit"], 2)

        return {
            "total_trades": len(records),
            "total_profit": round(total_profit, 2),
            "win_trades": win_trades,
            "loss_trades": loss_trades,
            "win_rate": round(win_trades / len(records) * 100, 1) if records else 0.0,
            "avg_profit": round(total_profit / len(records), 2) if records else 0.0,
            "max_profit": round(max(profits), 2) if profits else 0.0,
            "max_loss": round(min(profits), 2) if profits else 0.0,
            "best_trade": records[best_idx] if records else None,
            "worst_trade": records[worst_idx] if records else None,
            "by_stock": by_stock,
        }

    def summary(self) -> str:
        """返回交易日志摘要文本。"""
        s = self.stats()
        if s["total_trades"] == 0:
            return "暂无交易记录"

        lines = [
            f"交易记录: {s['total_trades']} 笔",
            f"总盈亏: {'+' if s['total_profit'] >= 0 else ''}{s['total_profit']:,.2f} 元",
            f"胜率: {s['win_rate']}% ({s['win_trades']}盈 / {s['loss_trades']}亏)",
            f"平均盈亏: {'+' if s['avg_profit'] >= 0 else ''}{s['avg_profit']:,.2f} 元",
        ]

        if s["best_trade"]:
            bt = s["best_trade"]
            lines.append(
                f"最佳: {bt.get('name') or bt['code']} "
                f"+{bt.get('profit', 0):,.2f}元 ({bt.get('profit_pct', 0):+.1f}%)"
            )
        if s["worst_trade"]:
            wt = s["worst_trade"]
            if wt.get("profit", 0) < 0:
                lines.append(
                    f"最差: {wt.get('name') or wt['code']} "
                    f"{wt.get('profit', 0):,.2f}元 ({wt.get('profit_pct', 0):+.1f}%)"
                )

        return "\n".join(lines)

    def to_dict(self) -> dict:
        """返回完整数据副本。"""
        import copy

        return copy.deepcopy(self._data)
