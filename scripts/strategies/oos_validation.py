"""多股票回测的跨池核验。跨池达标不证明策略通过了时间样本外验证。"""

import hashlib
import json
import math
import re
from collections.abc import Mapping
from datetime import date, datetime
from itertools import combinations
from pathlib import Path

from common.utils import atomic_write_json, normalize_quote_code

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
OOS_FILE = PKG_ROOT / "data" / "strategy_oos_validation.json"
OOS_MIN_STOCKS = 30
OOS_MIN_WIN_RATE = 50.0
MAX_POOL_JACCARD = 0.8
OOS_POOL_MAX_AGE_DAYS = 90.0

# 时间样本外验证（walk-forward 训练选参 + 冻结测试）门禁：
# 与跨池门槛同样保守，额外要求至少 3 个互不重叠的有效测试窗口、训练选参
# 状态完整，并由逐窗收益重算汇总指标，防止手写 JSON 冒充 oos_verified。
TIME_OOS_MIN_WINDOWS = 3
TIME_OOS_MIN_STOCKS = OOS_MIN_STOCKS
TIME_OOS_MIN_WIN_RATE = OOS_MIN_WIN_RATE
TIME_OOS_MIN_SHARPE = 0.0
TIME_OOS_MAX_AGE_DAYS = OOS_POOL_MAX_AGE_DAYS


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


def _compound_return_pct(returns: list[float]) -> float:
    total = 1.0
    for r in returns:
        total *= 1 + r / 100.0
    return (total - 1) * 100.0


def _time_oos_sharpe(returns: list[float], holding_days: int) -> float:
    """按 walk_forward._calc_sharpe 同一口径从逐期收益重算年化夏普。"""
    import statistics

    if len(returns) < 2 or holding_days <= 0:
        return 0.0
    periods_per_year = 252 / holding_days
    rf_per_period = 0.03 / periods_per_year
    excess = [r / 100 - rf_per_period for r in returns]
    mean = sum(excess) / len(excess)
    std = statistics.stdev(excess)
    return mean / std * (periods_per_year**0.5) if std > 0 else 0.0


def evaluate_time_oos(
    evidence: dict | None,
    *,
    now: datetime | None = None,
    max_age_days: float = TIME_OOS_MAX_AGE_DAYS,
) -> tuple[str, str]:
    """校验 walk-forward 时间样本外证据。

    只信任可从逐窗明细复算的证据，手写顶层 ``time_oos_verified: true`` 不会生效：
    - 至少 3 个有效窗口，各窗口测试段按日期严格递进且互不重叠；
    - 必须为 ``--train-weights`` 训练选参 + 冻结测试模式且状态 complete；
    - 实际入池名单 >=30 只、数量与指纹一致；
    - 由逐窗 oos_returns 重算累计收益 / 胜率 / 夏普并与汇总字段一致；
    - 门槛：累计收益 >0，胜率 >=50%，夏普 >0，证据在有效期内。

    Returns:
        ("time_oos_verified" | "in_sample", 说明)。
    """
    if not isinstance(evidence, dict) or not evidence:
        return "in_sample", "未记录时间样本外验证（time_oos）"
    age = _pool_age_days(evidence.get("validated_at"), now=now)
    if age is None:
        return "in_sample", "时间样本外证据缺少可解析的 validated_at"
    if max_age_days is not None and age > max_age_days:
        return "in_sample", f"时间样本外证据已过期（{age:.0f} 天 > {max_age_days:.0f} 天），需重跑"

    config = evidence.get("config")
    if not isinstance(config, dict) or config.get("train_weights") is not True:
        return "in_sample", "时间样本外证据须为 --train-weights 训练选参+冻结测试模式"
    if evidence.get("weight_selection_status") != "complete":
        return "in_sample", "训练选参状态不是 complete，时间样本外证据不完整"
    n_valid = evidence.get("n_valid_windows")
    n_windows = config.get("n_windows")
    if type(n_valid) is not int or type(n_windows) is not int or n_valid < TIME_OOS_MIN_WINDOWS:
        return "in_sample", f"有效时间窗口不足：要求至少 {TIME_OOS_MIN_WINDOWS} 个，实际 {n_valid!r}"
    if n_valid != n_windows:
        return "in_sample", f"有效窗口 {n_valid} 与计划窗口 {n_windows} 不一致，存在失败/跳过窗口"
    errors = evidence.get("errors")
    if not isinstance(errors, list) or errors:
        return "in_sample", "时间样本外证据含窗口错误或错误列表缺失"

    windows = evidence.get("windows")
    if not isinstance(windows, list) or len(windows) != n_valid:
        return "in_sample", "窗口明细数量与 n_valid_windows 不一致"
    holding_days = config.get("holding_days")
    if type(holding_days) is not int or holding_days <= 0:
        return "in_sample", "时间样本外 config.holding_days 无效"

    all_returns: list[float] = []
    previous_end: date | None = None
    for idx, window in enumerate(windows):
        if not isinstance(window, dict) or window.get("status") != "ok":
            return "in_sample", f"窗口 {idx} 状态不是 ok"
        start_raw, end_raw = window.get("test_start_date"), window.get("test_end_date")
        train_end_raw = window.get("train_end_date")
        try:
            start = date.fromisoformat(str(start_raw))
            end = date.fromisoformat(str(end_raw))
            train_end = date.fromisoformat(str(train_end_raw))
        except (TypeError, ValueError):
            return "in_sample", f"窗口 {idx} 缺少可解析的 train/test 日期"
        if end < start:
            return "in_sample", f"窗口 {idx} 测试段起止日期倒置"
        if train_end >= start:
            return "in_sample", f"窗口 {idx} 训练期末日未早于测试期首日（存在重叠）"
        if previous_end is not None and start <= previous_end:
            return "in_sample", f"窗口 {idx} 测试段与前一个窗口重叠（非独立时间样本外）"
        previous_end = end
        if not isinstance(window.get("selected_weights"), dict):
            return "in_sample", f"窗口 {idx} 缺少冻结权重 selected_weights"
        returns = window.get("oos_returns")
        if not isinstance(returns, list) or not returns or not all(is_finite_number(r) for r in returns):
            return "in_sample", f"窗口 {idx} 缺少有效的 oos_returns"
        all_returns.extend(float(r) for r in returns)

    codes = normalize_universe(evidence.get("effective_universe_codes"))
    size = evidence.get("effective_universe_size")
    if len(codes) < TIME_OOS_MIN_STOCKS or type(size) is not int or size != len(codes):
        return "in_sample", f"时间样本外实际入池不足 {TIME_OOS_MIN_STOCKS} 只或名单与数量不符"
    min_window_size = evidence.get("min_window_universe_size")
    if type(min_window_size) is not int or min_window_size < TIME_OOS_MIN_STOCKS:
        return "in_sample", f"存在窗口实际入池不足 {TIME_OOS_MIN_STOCKS} 只"
    fingerprint = evidence.get("universe_fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint.strip():
        return "in_sample", "时间样本外股票池指纹缺失"
    if fingerprint != universe_fingerprint(codes):
        return "in_sample", "时间样本外股票池指纹与名单不符"

    total_return = _compound_return_pct(all_returns)
    win_rate = sum(1 for r in all_returns if r > 0) / len(all_returns) * 100.0
    sharpe = _time_oos_sharpe(all_returns, holding_days)
    reported_total = evidence.get("oos_total_return_pct")
    reported_win = evidence.get("oos_win_rate_pct")
    reported_sharpe = evidence.get("oos_sharpe")
    if not all(is_finite_number(v) for v in (reported_total, reported_win, reported_sharpe)):
        return "in_sample", "时间样本外汇总指标缺失或非有限数"
    assert reported_total is not None and reported_win is not None and reported_sharpe is not None
    if abs(float(reported_total) - total_return) > 0.05:
        return "in_sample", "oos_total_return_pct 与逐窗收益复算不一致"
    if abs(float(reported_win) - win_rate) > 0.15:
        return "in_sample", "oos_win_rate_pct 与逐窗收益复算不一致"
    if abs(float(reported_sharpe) - sharpe) > 0.05:
        return "in_sample", "oos_sharpe 与逐窗收益复算不一致"
    max_dd = evidence.get("oos_max_drawdown_pct")
    if not is_finite_number(max_dd) or max_dd is None or max_dd < 0:
        return "in_sample", "oos_max_drawdown_pct 缺失或非法"

    if total_return <= 0 or win_rate < TIME_OOS_MIN_WIN_RATE or sharpe <= TIME_OOS_MIN_SHARPE:
        return (
            "in_sample",
            f"时间样本外门槛未通过：累计收益 {total_return:+.2f}% / 胜率 {win_rate:.1f}% / 夏普 {sharpe:.2f}",
        )
    note = (
        f"时间样本外验证通过（{n_valid} 个滚动窗口，{len(codes)} 只实际入池）："
        f"累计收益 {total_return:+.2f}% / 胜率 {win_rate:.1f}% / 夏普 {sharpe:.2f}"
    )
    return "time_oos_verified", note


def build_time_oos_evidence(
    result: dict,
    *,
    pool_type: str = "default",
    validated_at: str | None = None,
) -> dict:
    """从 walk-forward 结果 dict 构造可复核的 time_oos 证据（不写入文件）。"""
    if not isinstance(result, dict):
        raise ValueError("walk-forward 结果必须是 dict")
    config_in_raw = result.get("config")
    config_in = config_in_raw if isinstance(config_in_raw, dict) else {}
    config = {
        "strategy_name": config_in.get("strategy_name"),
        "train_days": config_in.get("train_days"),
        "test_days": config_in.get("test_days"),
        "n_windows": config_in.get("n_windows"),
        "top_n": config_in.get("top_n"),
        "holding_days": config_in.get("holding_days"),
        "eval_end_date": config_in.get("eval_end_date"),
        "train_weights": config_in.get("train_weights") is True,
    }
    windows = []
    for window in result.get("windows") or []:
        if not isinstance(window, dict):
            continue
        windows.append(
            {
                "window": window.get("window"),
                "status": window.get("status"),
                "reason": window.get("reason"),
                "train_start_date": window.get("train_start_date"),
                "train_end_date": window.get("train_end_date"),
                "test_start_date": window.get("test_start_date"),
                "test_end_date": window.get("test_end_date"),
                "selected_trial": window.get("selected_trial"),
                "selected_weights": window.get("selected_weights"),
                "oos_total_return_pct": window.get("oos_total_return_pct"),
                "oos_returns": window.get("oos_returns"),
                "oos_date_range": window.get("oos_date_range"),
            }
        )
    codes = normalize_universe(result.get("effective_universe_codes"))
    selection_raw = result.get("weight_selection")
    selection = selection_raw if isinstance(selection_raw, dict) else {}
    return {
        "validated_at": validated_at or datetime.now().isoformat(timespec="seconds"),
        "pool_type": pool_type,
        "config": config,
        "n_windows": config.get("n_windows"),
        "n_valid_windows": result.get("n_valid_windows"),
        "weight_selection_status": selection.get("status"),
        "oos_total_return_pct": result.get("oos_total_return_pct"),
        "oos_win_rate_pct": result.get("oos_win_rate_pct"),
        "oos_sharpe": result.get("oos_sharpe"),
        "oos_max_drawdown_pct": result.get("oos_max_drawdown_pct"),
        "errors": list(result.get("errors") or []),
        "effective_universe_codes": codes,
        "effective_universe_size": len(codes),
        "min_window_universe_size": result.get("min_window_universe_size", 0),
        "universe_fingerprint": universe_fingerprint(codes),
        "windows": windows,
    }


def save_time_oos_result(strategy_name: str, evidence: dict) -> dict:
    """写入（或更新）某策略的时间样本外证据，并重算验证状态后原子落盘。

    只保存证据，不信任调用方传入的 ``time_oos_verified``/``validation_status``；
    最终状态一律由 :func:`evaluate_time_oos` 从证据复算。
    """
    if not isinstance(strategy_name, str) or not strategy_name:
        raise ValueError("策略名不能为空")
    if not isinstance(evidence, dict):
        raise ValueError("时间样本外证据必须是 dict")
    records = _read_records()
    existing = records.get(strategy_name)
    record = dict(existing) if isinstance(existing, dict) else {}
    record["time_oos"] = evidence
    record.setdefault("validated_at", evidence.get("validated_at"))
    record.pop("validation_status", None)
    record.update(_validation_fields(record))
    records[strategy_name] = record
    atomic_write_json(OOS_FILE, records)
    return record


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
    time_status, time_note = evaluate_time_oos(record.get("time_oos"))
    time_verified = time_status == "time_oos_verified"
    validation_status = "oos_verified" if time_verified else "in_sample"
    if not time_verified and not results:
        note = "缺少 pools 明细，无法自证，按 in_sample 处理"
        if isinstance(record.get("time_oos"), dict) and time_note:
            note = f"{note}；{time_note}"
    elif not time_verified and results:
        # 保留既有跨池说明；若存在 time_oos 证据但未通过，附上原因便于消费方定位
        if isinstance(record.get("time_oos"), dict):
            note = f"{note}；{time_note}"
    elif time_verified:
        note = time_note if not results else f"{time_note}；跨池：{note}"
    if record.get("validation_status") not in (None, validation_status):
        if not (record.get("validation_status") == "oos_verified" and time_verified):
            prefix = "顶层状态与池结果不一致，已按池结果重算。" if results else "顶层状态与证据不一致，已按证据重算。"
            note = f"{prefix}{note}"
    return {
        "validation_status": validation_status,
        "validation_note": note,
        "cross_pool_verified": status == "cross_pool_verified",
        "time_oos_verified": time_verified,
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
    if isinstance(existing, dict) and isinstance(existing.get("time_oos"), dict):
        # 更新跨池结果时保留已有时间样本外证据（由 _validation_fields 重新复核）
        record["time_oos"] = existing["time_oos"]
    record.update(_validation_fields(record))
    records[strategy_name] = record
    atomic_write_json(OOS_FILE, records)
    return record


def build_oos_note(win_rate_pct: float, n_stocks: int, total_return_pct: float) -> str:
    """生成单池指标说明。"""
    return f"单池回测（{n_stocks} 只股票池）：胜率 {win_rate_pct:.1f}% / 累计收益 {total_return_pct:+.2f}%"
