"""按生效日和可知日重建历史成分。只接受用户提供的完整快照或增删记录。"""

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from common import normalize_quote_code

HISTORY_NOTE = (
    "按调仓日已生效且已可知的成分选股，退池不追溯平仓，覆盖前空仓。"
    "成分漏报、退市结算与历史行情缺失仍可能造成幸存者偏差。"
)


def _code(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"(?:sh|sz|bj)?[0-9]{6}", value, re.IGNORECASE):
        code = normalize_quote_code(value)
        if len(code) == 8 and (len(value) == 6 or value.lower() == code):
            return code
    raise ValueError(f"无效或交易所不符的证券代码 {value!r}")


def _day(value: object) -> str:
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("effective_date 和 known_date 须为 YYYY-MM-DD")
    return value


@dataclass(frozen=True)
class _Record:
    effective: str
    known: str
    codes: frozenset[str]
    remove: bool = False

    @property
    def visible(self) -> str:
        return max(self.effective, self.known)


@dataclass(frozen=True)
class UniverseHistory:
    mode: str
    records: tuple[_Record, ...]

    @classmethod
    def load(cls, path: Path) -> "UniverseHistory":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or set(data) not in ({"changes"}, {"snapshots"}):
            raise ValueError("历史股票池须包含且仅包含 changes 或 snapshots")
        mode, rows = next(iter(data.items()))
        if not isinstance(rows, list) or not rows:
            raise ValueError(f"{mode} 必须是非空数组")
        records = []
        seen = set()
        for number, row in enumerate(rows, 1):
            try:
                if not isinstance(row, dict):
                    raise ValueError("记录须为对象")
                effective = _day(row.get("effective_date"))
                known = _day(row.get("known_date"))
                if mode == "snapshots":
                    if not isinstance(row.get("codes"), list):
                        raise ValueError("快照须含完整的 codes 数组")
                    codes = frozenset(_code(code) for code in row["codes"])
                    if len(codes) != len(row["codes"]):
                        raise ValueError("快照内证券代码重复")
                    record = _Record(effective, known, codes)
                    key = (effective, known, "")
                else:
                    code = _code(row.get("code"))
                    if row.get("action") not in ("add", "remove"):
                        raise ValueError("action 须为 add 或 remove")
                    record = _Record(effective, known, frozenset([code]), row["action"] == "remove")
                    key = (effective, known, code)
                if key in seen:
                    raise ValueError("相同生效日与可知日存在重复或冲突记录")
                seen.add(key)
                records.append(record)
            except ValueError as exc:
                raise ValueError(f"{mode} 第 {number} 条记录无效，{exc}") from exc
        # 先按生效日排，迟到的旧记录不会覆盖已知的新状态。同一生效日允许后续更正。
        return cls(mode, tuple(sorted(records, key=lambda r: (r.effective, r.known))))

    @property
    def coverage_start(self) -> str:
        return min(r.visible for r in self.records)

    def possible_codes(self, end: str | None = None) -> list[str]:
        return sorted({c for r in self.records if not r.remove and (end is None or r.visible <= end) for c in r.codes})

    def unmatched_removals(self, day: str) -> list[str]:
        """首条可见变动即退池，无法确认此前的成员身份。"""
        if self.mode != "changes":
            return []
        first: dict[str, bool] = {}
        for record in self.records:
            if record.visible <= day:
                first.setdefault(next(iter(record.codes)), record.remove)
        return sorted(code for code, removed in first.items() if removed)

    def window(self, days: list[str]) -> dict[str, frozenset[str]]:
        """交易日按升序输入，成分变动之间共享同一份只读名单。"""
        updates = iter(sorted({r.visible for r in self.records}))
        pending = next(updates, None)
        members: frozenset[str] = frozenset()
        by_day = {}
        for day in days:
            if pending and pending <= day:
                members = frozenset(self.members_on(day))
                while pending and pending <= day:
                    pending = next(updates, None)
            by_day[day] = members
        return by_day

    def members_on(self, day: str) -> set[str]:
        members: set[str] = set()
        if self.mode == "snapshots":
            return next((set(r.codes) for r in reversed(self.records) if r.visible <= day), members)
        for record in self.records:
            if record.effective > day:
                break
            if record.known <= day:
                if record.remove:
                    members.difference_update(record.codes)
                else:
                    members.update(record.codes)
        return members
