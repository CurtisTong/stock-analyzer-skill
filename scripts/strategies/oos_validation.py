"""多股票回测的跨池核验。跨池达标不证明策略通过了时间样本外验证。"""

import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import datetime
from itertools import combinations
from pathlib import Path

from common.utils import atomic_write_json, normalize_quote_code

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
OOS_FILE = PKG_ROOT / "data" / "strategy_oos_validation.json"
OOS_MIN_STOCKS = 30
OOS_MIN_WIN_RATE = 50.0
MAX_POOL_JACCARD = 0.8
OOS_POOL_MAX_AGE_DAYS = 90.0


def normalize_universe(codes: list[str] | None) -> list[str]:
    """按行情口径规范化实际入池代码。成员有误时整池证据不可用。"""
    if not isinstance(codes, (list, tuple, set)) or not codes:
        return []
    members = set()
    for code in codes:
        if not isinstance(code, str):
            return []
        normalized = normalize_quote_code(code)
        if not re.fullmatch(r"(?:sh|sz|bj)[0-9]{6}", normalized):
            return []
        members.add(normalized)
    return sorted(members)


def universe_fingerprint(codes: list[str]) -> str:
    """保留旧版短指纹供审计。哈希之间的距离不能衡量股票池重合度。"""
    members = normalize_universe(codes)
    return hashlib.sha1("\n".join(members).encode()).hexdigest()[:8] if members else ""


def is_finite_number(value: object) -> bool:
    try:
        return (type(value) is int or type(value) is float) and math.isfinite(value)
    except OverflowError:
        return False


def evaluate_oos(win_rate_pct: float | None, n_stocks: int | None, total_return_pct: float | None) -> str:
    """兼容旧函数名，只判断单池指标门槛。"""
    if (
        type(n_stocks) is int
        and n_stocks >= OOS_MIN_STOCKS
        and win_rate_pct is not None
        and is_finite_number(win_rate_pct)
        and OOS_MIN_WIN_RATE <= win_rate_pct <= 100
        and total_return_pct is not None
        and is_finite_number(total_return_pct)
        and total_return_pct > 0
    ):
        return "threshold_met"
    return "in_sample"


def _parse_validated_at(value) -> datetime | None:
    """解析池结果时间戳（ISO 字符串或 datetime）；失败返回 None。

    save_oos_result 用 naive 本地时间（isoformat(timespec="seconds")）写入；
    同时兼容带时区/Z 的写法，避免手工 JSON 或跨时区写入被误判。
    """
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _pool_age_days(value, *, now: datetime | None = None) -> float | None:
    """池结果距今天数；时间戳缺失/不可解析 → None（由调用方按"过期"处理）。"""
    ts = _parse_validated_at(value)
    if ts is None:
        return None
    if now is None:
        now = datetime.now(ts.tzinfo) if ts.tzinfo is not None else datetime.now()
    return (now - ts).total_seconds() / 86400.0


def evaluate_multi_pool(
    pool_results: Mapping[str, tuple[float | None, int | None, float | None]],
    pool_fingerprints: Mapping[str, str | None] | None = None,
    pool_timestamps: Mapping[str, object] | None = None,
    max_age_days: float | None = OOS_POOL_MAX_AGE_DAYS,
    *,
    pool_codes: Mapping[str, list[str] | None] | None = None,
) -> tuple[str, str]:
    """全部池指标达标、实有成员可核对且两两 Jaccard < 0.8 才跨池通过。

    旧调用仍可传指纹。仅凭指纹无法证明各池独立，必须提供实际入池名单。
    """
    if not pool_results:
        return "in_sample", "无任何池的回测结果"
    if len(pool_results) < 2:
        return "in_sample", f"仅有单池（{next(iter(pool_results))}），无法跨池验证"

    hints = []
    if max_age_days is None:
        hints.append("未启用池结果 TTL 校验")
    elif pool_timestamps is None:
        hints.append(f"未提供池验证时间，新鲜度未校验（TTL {max_age_days:.0f} 天）")
    else:
        stale: list[str] = []
        for pt in pool_results:
            age = _pool_age_days(pool_timestamps.get(pt))
            if age is None:
                stale.append(f"{pt} 缺少可解析的 validated_at")
            elif age > max_age_days:
                stale.append(f"{pt} 结果已过期（{age:.0f} 天 > {max_age_days:.0f} 天）")
        if stale:
            return (
                "in_sample",
                f"⚠️ {'；'.join(stale)}，需重跑（过期池不计入达标判定），保持 in_sample",
            )

    if pool_fingerprints is not None:
        missing = [
            name for name in pool_results if not isinstance(fp := pool_fingerprints.get(name), str) or not fp.strip()
        ]
        if missing:
            return "in_sample", f"{', '.join(missing)} 池指纹缺失，需重跑补指纹和实际入池名单"

        # 旧指纹可能是分隔的代码列表。只能用来发现冲突，不能替代实际入池证据。
        for a, b in combinations(pool_results, 2):
            left_fp, right_fp = pool_fingerprints[a], pool_fingerprints[b]
            if left_fp == right_fp:
                return "in_sample", f"{a} 与 {b} 池指纹相同，需核对实际入池名单"
            if isinstance(left_fp, str) and isinstance(right_fp, str) and not pool_codes:
                left_codes = set(normalize_universe(re.split(r"[,|\s]+", left_fp)))
                right_codes = set(normalize_universe(re.split(r"[,|\s]+", right_fp)))
                if (
                    left_codes
                    and right_codes
                    and len(left_codes & right_codes) / len(left_codes | right_codes) >= MAX_POOL_JACCARD
                ):
                    return "in_sample", f"{a} 与 {b} 池代码指纹高度重合，需核对实际入池名单"

    members = {}
    for name, (win_rate, size, total_return) in pool_results.items():
        if evaluate_oos(win_rate, size, total_return) != "threshold_met":
            return "in_sample", f"跨池验证未通过，{name} 池指标未达标或数据不完整"
        codes = normalize_universe((pool_codes or {}).get(name))
        if not codes:
            return "in_sample", f"{name} 池缺少有效的实际入池名单，仅凭指纹无法核实重合度"
        if len(codes) != size:
            return "in_sample", f"{name} 池实际入池名单去重后与记录数量不符"
        fingerprint = (pool_fingerprints or {}).get(name)
        if fingerprint and fingerprint != universe_fingerprint(codes):
            return "in_sample", f"{name} 池指纹与实际入池名单不符"
        members[name] = set(codes)

    for a, b in combinations(members, 2):
        left, right = members[a], members[b]
        overlap = len(left & right) / len(left | right)
        if overlap >= MAX_POOL_JACCARD:
            return "in_sample", f"{a} 与 {b} 实际入池股票高度重合（Jaccard {overlap:.1%}），跨池验证未通过"

    parts = " / ".join(f"{pt} {n} 只 胜率{wr:.1f}% 收益{tr:+.2f}%" for pt, (wr, n, tr) in pool_results.items())
    suffix = f"。{'，'.join(hints)}" if hints else ""
    return "cross_pool_verified", f"跨池验证通过，未经时间样本外验证。{parts}{suffix}"


def _validation_fields(record: dict) -> dict:
    """读写使用相同规则，旧记录保留指标，但不能凭历史标签获得认证。"""
    pools = record.get("pools")
    results, fingerprints, codes, timestamps = {}, {}, {}, {}
    if isinstance(pools, dict) and "error" not in record:
        for name, pool in pools.items():
            if not isinstance(pool, dict) or "error" in pool:
                pool = {}
            results[name] = (pool.get("win_rate_pct"), pool.get("n_stocks"), pool.get("total_return_pct"))
            fingerprints[name] = pool.get("universe_fingerprint")
            codes[name] = pool.get("effective_universe_codes")
            timestamps[name] = pool.get("validated_at", record.get("validated_at"))
    status, note = evaluate_multi_pool(results, fingerprints, timestamps, pool_codes=codes)
    if not results:
        note = "缺少 pools 明细，无法自证，按 in_sample 处理"
    elif record.get("validation_status") not in (None, "in_sample"):
        note = f"顶层状态与池结果不一致，已按池结果重算。{note}"
    return {
        "validation_status": "in_sample",
        "validation_note": note,
        "cross_pool_verified": status == "cross_pool_verified",
        "time_oos_verified": False,
    }


def _read_records() -> dict:
    try:
        data = json.loads(OOS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError("验证历史格式错误，无法读取策略记录")
    return data


def load_oos_overrides() -> dict[str, dict]:
    """只在内存中复核，缺失或损坏时回退至注册表默认值。"""
    try:
        records = _read_records()
    except (ValueError, OSError):
        return {}
    return {
        name: {**record, **_validation_fields(record)} for name, record in records.items() if isinstance(record, dict)
    }


def save_oos_result(
    strategy_name: str,
    *,
    win_rate_pct: float,
    n_stocks: int | None,
    total_return_pct: float,
    pool_type: str = "default",
    universe_fingerprint: str = "",
    effective_universe_codes: list[str] | None = None,
    extra: dict | None = None,
    validation_status: str = "in_sample",
    validation_note: str = "",
) -> dict:
    """合并本池后一次性写入最终判定。旧调用传入的状态和备注仅保留参数兼容。"""
    if not is_finite_number(win_rate_pct) or not 0 <= win_rate_pct <= 100 or not is_finite_number(total_return_pct):
        raise ValueError("回测胜率或收益无效")
    if extra and "error" in extra:
        raise ValueError("回测失败，不能写入验证历史")
    records = _read_records()
    existing = records.get(strategy_name, {})
    pools = existing.get("pools", {}) if isinstance(existing, dict) else {}
    if not isinstance(pools, dict):
        raise ValueError("验证历史中的股票池格式错误")
    # 覆盖顶层时间前先迁移旧格式，避免旧池随新池写入而延长有效期。
    stamp = datetime.now().isoformat(timespec="seconds")
    previous = existing.get("validated_at") if isinstance(existing, dict) else None
    for detail in pools.values():
        if isinstance(detail, dict) and "validated_at" not in detail:
            detail["validated_at"] = previous
    metrics = {
        **(extra or {}),
        "win_rate_pct": win_rate_pct,
        "n_stocks": n_stocks,
        "total_return_pct": total_return_pct,
    }
    pools[pool_type] = {
        **metrics,
        "validated_at": stamp,
        "universe_fingerprint": universe_fingerprint,
        "effective_universe_codes": normalize_universe(effective_universe_codes),
    }
    record = {
        **metrics,
        "validated_at": stamp,
        "pool_type": pool_type,
        "pools": pools,
    }
    record.update(_validation_fields(record))
    records[strategy_name] = record
    atomic_write_json(OOS_FILE, records)
    return record


def build_oos_note(win_rate_pct: float, n_stocks: int, total_return_pct: float) -> str:
    """生成单池指标说明。"""
    return f"单池回测（{n_stocks} 只股票池）：胜率 {win_rate_pct:.1f}% / 累计收益 {total_return_pct:+.2f}%"
