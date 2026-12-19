"""RSI 评分门槛 Walk-Forward 验证：滚动训练选臂 → 验证段执行 → 静态基线对照。

与 `rsi_iteration.py` 的区别：
- `rsi_iteration` 是**全窗口静态度量**（同一批数据上比较门槛关/开两臂），能回答
  「这段历史里开与关谁更好」，不能回答「先看历史再决定开关，拿到未来段会怎样」；
- 本脚本做**真正的 walk-forward**：按再平衡轮次滚动切分训练/验证窗口；每个窗口只在
  训练段比较「关 / 开」两臂并选一个（选择规则预先注册、只看训练段），然后在紧随其后的
  验证段执行所选臂；所有验证段的轮次按时间顺序拼接，得到 walk-forward 绩效，并与
  「始终关」「始终开」两个静态基线在**同一验证段集合**上对比。

关键约束：
- **无前视**：选择函数只接收训练段轮次；验证段轮次只用于事后评估。窗口按时间前移，
  验证段之间不重叠（`step == test`），训练段可以重叠（walk-forward 允许）。
- **只产出报告，不自动改配置**：verdict 是证据结论，改 `rsi.yaml` 仍需人工提交并
  重跑 `rsi_iteration --update-record`。
- 数据与 `rsi_iteration` 同源：canonical 双池 Baostock 快照（离线、BSD-3、已入 git），
  或 `--fixture` 合成快照（CI 自检）。快照 sha256/宇宙指纹写入报告，保证可追溯。

用法：
  # canonical 双池（默认）：约 12 秒，离线
  python3 scripts/rsi_walk_forward.py

  # CI 自检（合成 fixture，不联网）
  python3 scripts/rsi_walk_forward.py --fixture --out-md /tmp/wf.md --out-json /tmp/wf.json

  # 自定义窗口（按再平衡轮次计，一轮 = hold 个交易日）
  python3 scripts/rsi_walk_forward.py --train-rounds 20 --test-rounds 10 --step-rounds 10
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import random
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rsi_event_study import INDEX_CODE, load_bars_offline, norm_cdf, replay_environment  # noqa: E402
from rsi_evidence import EvidenceError, load_snapshot, resolve_path, sha256_file, snapshot_summary  # noqa: E402
from rsi_score_backtest import DEFAULT_COST, _metrics, _round_returns  # noqa: E402

SCHEMA_VERSION = 1
DEFAULT_CORE = PROJECT_ROOT / "tests" / "fixtures" / "rsi" / "baostock_core.json.gz"
DEFAULT_EXTENDED = PROJECT_ROOT / "tests" / "fixtures" / "rsi" / "baostock_extended.json.gz"
DEFAULT_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "rsi" / "synthetic_bars.json.gz"

DEFAULT_TRAIN_ROUNDS = 20
DEFAULT_TEST_ROUNDS = 10
DEFAULT_STEP_ROUNDS = 10
DEFAULT_HOLD = 10
DEFAULT_TOP = 5
MIN_WINDOWS = 3
MIN_TEST_ROUNDS = 20
_STAT_KEYS = ("rounds", "total_return", "max_drawdown", "win_rate")


def _stats(rounds: list[dict[str, Any]]) -> dict[str, Any]:
    """统一指标视图（与 rsi_iteration 记录口径一致：4 位小数）。"""
    metrics = _metrics(rounds)
    out: dict[str, Any] = {"rounds": int(metrics.get("rounds") or 0)}
    for key in _STAT_KEYS[1:]:
        value = metrics.get(key)
        out[key] = round(value, 4) if isinstance(value, float) else value
    return out


def _universe_fingerprint(codes: list[str]) -> str:
    """股票宇宙指纹（与 rsi_iteration/strategies 同口径：排序后 SHA1 前 8 位）。"""
    return hashlib.sha1(",".join(sorted(codes)).encode("utf-8")).hexdigest()[:8]


def _round_days(rounds_off: list[dict[str, Any]], rounds_on: list[dict[str, Any]]) -> list[str]:
    """两臂再平衡日期的并集（升序），作为窗口切分的时间轴。"""
    return sorted({str(r["day"]) for r in rounds_off} | {str(r["day"]) for r in rounds_on})


def _slice_rounds(rounds: list[dict[str, Any]], days: set[str]) -> list[dict[str, Any]]:
    return [r for r in rounds if str(r["day"]) in days]


def _window_ranges(days: list[str], train_rounds: int, test_rounds: int, step_rounds: int) -> list[dict[str, Any]]:
    """滚动窗口：训练段 [t, t+train)，验证段紧随其后 [t+train, t+train+test)，按 step 前移。

    验证段之间不重叠（调用方应保证 step >= test；若 step < test 则允许重叠但会在
    报告中标注）。返回的 days 集合用于轮次切片，区间仅用于展示。
    """
    if train_rounds <= 0 or test_rounds <= 0 or step_rounds <= 0:
        raise EvidenceError("train/test/step 轮次必须为正整数")
    windows: list[dict[str, Any]] = []
    total = len(days)
    t = 0
    while t + train_rounds + test_rounds <= total:
        train_days = days[t : t + train_rounds]
        test_days = days[t + train_rounds : t + train_rounds + test_rounds]
        windows.append(
            {
                "train_start": train_days[0],
                "train_end": train_days[-1],
                "test_start": test_days[0],
                "test_end": test_days[-1],
                "train_days": set(train_days),
                "test_days": set(test_days),
            }
        )
        t += step_rounds
    return windows


def _choose_arm(train_off: dict[str, Any], train_on: dict[str, Any]) -> tuple[str, str]:
    """预先注册的选择规则（只看训练段）：

    - 任一臂训练段没有轮次 → 选择关闭（保守），reason=insufficient_train；
    - 开启臂必须**收益更高且回撤不更差**才选开启，否则选关闭（默认怀疑）。
    """
    if int(train_off.get("rounds") or 0) == 0 or int(train_on.get("rounds") or 0) == 0:
        return "off", "insufficient_train"
    if float(train_on.get("total_return") or 0.0) > float(train_off.get("total_return") or 0.0) and float(
        train_on.get("max_drawdown") or 0.0
    ) >= float(train_off.get("max_drawdown") or 0.0):
        return "on", "train_on_better"
    return "off", "train_off_not_worse"


def _verdict(summary: dict[str, Any]) -> tuple[str, str]:
    """保守判据：walk-forward 必须在验证段**同时**跑赢两个静态基线。

    收益必须高于两个基线中较高者，回撤必须不劣于两个基线中较好者
    （最大回撤为负值，数值越大越不差），避免只对一个基线比较而漏掉另一个。
    """
    wf = summary.get("walk_forward") or {}
    if int(summary.get("n_windows") or 0) < MIN_WINDOWS or int(wf.get("rounds") or 0) < MIN_TEST_ROUNDS:
        return "insufficient", "windows_or_test_rounds_below_min"
    off = summary.get("always_off") or {}
    on = summary.get("always_on") or {}
    best_return = max(float(off.get("total_return") or 0.0), float(on.get("total_return") or 0.0))
    best_drawdown = max(float(off.get("max_drawdown") or 0.0), float(on.get("max_drawdown") or 0.0))
    if float(wf.get("total_return") or 0.0) > best_return and float(wf.get("max_drawdown") or 0.0) >= best_drawdown:
        return "pass", "wf_beats_best_static"
    return "fail", "wf_not_better_than_best_static"


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return float("nan")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _block_bootstrap_diff(
    wf_rounds: list[dict[str, Any]],
    baseline_rounds: list[dict[str, Any]],
    *,
    n_boot: int = 1000,
    block: int = 5,
    seed: int = 20261203,
) -> dict[str, Any] | None:
    """逐轮配对后的循环块 bootstrap 诊断（保留相邻轮次自相关；不改判定）。

    返回 walk-forward 相对基线组合的逐轮平均超额（pp）及其 95% CI / 双侧 p 值。
    """
    base_by_day = {str(r.get("day")): float(r.get("ret") or 0.0) for r in baseline_rounds}
    diffs = [
        (float(r.get("ret") or 0.0) - base_by_day[str(r.get("day"))]) * 100
        for r in wf_rounds
        if str(r.get("day")) in base_by_day
    ]
    n = len(diffs)
    if n < 10:
        return None
    block_len = max(1, min(int(block), n))
    rng = random.Random(seed)
    boot: list[float] = []
    for _ in range(max(1, int(n_boot))):
        sample: list[float] = []
        while len(sample) < n:
            start = rng.randrange(n)
            sample.extend(diffs[(start + j) % n] for j in range(block_len))
        boot.append(sum(sample[:n]) / n)
    boot.sort()
    mean_diff = sum(diffs) / n
    lo = _quantile(boot, 0.025)
    hi = _quantile(boot, 0.975)
    left = sum(1 for v in boot if v <= 0) / len(boot)
    right = sum(1 for v in boot if v >= 0) / len(boot)
    p_boot = min(1.0, 2 * min(left, right))
    return {
        "n_pairs": n,
        "block": block_len,
        "n_boot": int(n_boot),
        "mean_diff_pp": round(mean_diff, 4),
        "ci_low_pp": round(lo, 4),
        "ci_high_pp": round(hi, 4),
        "p_boot": round(p_boot, 4),
        "significant": bool(lo > 0 or hi < 0),
    }


def _per_round_series(rounds: list[dict[str, Any]]) -> dict[str, float]:
    return {str(r["day"]): float(r.get("ret") or 0.0) for r in rounds if r.get("day") is not None}


def _align_candidate_returns(
    candidates: dict[str, list[dict[str, Any]]],
) -> tuple[list[str], dict[str, list[float]]]:
    """按交易日对齐多个候选策略，返回 (共同日期, 各策略逐轮收益)。"""
    maps = {name: _per_round_series(rows) for name, rows in candidates.items()}
    if not maps:
        return [], {}
    common = set(next(iter(maps.values())))
    for cmap in maps.values():
        common &= set(cmap)
    days = sorted(common)
    if not days:
        return [], {}
    return days, {name: [cmap[d] for d in days] for name, cmap in maps.items()}


def _aligned_round_returns(
    candidates: dict[str, list[dict[str, Any]]], benchmark: list[dict[str, Any]]
) -> tuple[list[str], dict[str, list[float]], list[float]]:
    """按交易日对齐候选策略与基准，返回 (共同日期, 候选逐轮收益, 基准逐轮收益)。"""
    bench_map = _per_round_series(benchmark)
    maps = {name: _per_round_series(rows) for name, rows in candidates.items()}
    if not bench_map or not maps:
        return [], {}, []
    common = set(bench_map)
    for cmap in maps.values():
        common &= set(cmap)
    days = sorted(common)
    if not days:
        return [], {}, []
    bench_vals = [bench_map[d] for d in days]
    cand_vals = {name: [cmap[d] for d in days] for name, cmap in maps.items()}
    return days, cand_vals, bench_vals


def _block_indices(n: int, block: int, rng: random.Random) -> list[int]:
    """循环块 bootstrap 的索引序列（长度 n）。"""
    block_len = max(1, min(int(block), n))
    out: list[int] = []
    while len(out) < n:
        start = rng.randrange(n)
        out.extend((start + j) % n for j in range(block_len))
    return out[:n]


def spa_test(
    candidates: dict[str, list[dict[str, Any]]],
    benchmark: list[dict[str, Any]],
    *,
    benchmark_name: str = "always_off",
    n_boot: int = 1000,
    block: int = 5,
    seed: int = 20261203,
) -> dict[str, Any] | None:
    """White Reality Check + Hansen SPA 式块 bootstrap（数据窥探校正诊断）。

    输入为名为候选策略的逐轮明细（每条含 ``day`` / ``ret``）和基准逐轮明细。
    对每个候选计算相对基准的逐轮超额 ``d[k,t]``：

    - Reality Check 统计量：``max_k mean(d[k])``（最优候选的平均超额）；
    - SPA 统计量：``max_k t(k)``（学生化，惩罚高波动候选）；
    - 原假设下对超额做中心化（``d - mean(d)``）后按交易日做循环块 bootstrap，
      每次重采样同时作用于所有候选（保留候选间相关性），得到 bootstrap 原假设分布。
    - p 值使用 ``(1 + #{V* >= V}) / (n_boot + 1)``，避免 0 p 值。

    仅作报告诊断，不改 walk-forward 判定；T < 10 或候选为空返回 None。
    """
    days, cand_vals, bench_vals = _aligned_round_returns(candidates, benchmark)
    T = len(days)
    if T < 10 or not cand_vals:
        return None
    names = sorted(cand_vals)
    diffs: dict[str, list[float]] = {k: [a - b for a, b in zip(cand_vals[k], bench_vals)] for k in names}
    means = {k: sum(diffs[k]) / T for k in names}
    ses: dict[str, float] = {}
    for k in names:
        if T > 1:
            sd = statistics.stdev(diffs[k])
            ses[k] = sd / math.sqrt(T)
        else:
            ses[k] = 0.0
    se_eff = {k: (ses[k] if ses[k] > 0 else 1e-12) for k in names}
    t_stats = {k: means[k] / se_eff[k] for k in names}
    centered = {k: [x - means[k] for x in diffs[k]] for k in names}
    best = max(names, key=lambda k: means[k])
    rc_stat = means[best] * 100
    spa_stat = max(t_stats.values()) if t_stats else 0.0
    rng = random.Random(seed)
    boot_rc: list[float] = []
    boot_spa: list[float] = []
    for _ in range(max(1, int(n_boot))):
        idx = _block_indices(T, block, rng)
        b_means = {}
        for k in names:
            arr = centered[k]
            b_means[k] = sum(arr[i] for i in idx) / T
        boot_rc.append(max(b_means.values()) * 100)
        boot_t = {k: b_means[k] / se_eff[k] for k in names}
        boot_spa.append(max(boot_t.values()))
    rc_p = (1 + sum(1 for v in boot_rc if v >= rc_stat)) / (len(boot_rc) + 1)
    spa_p = (1 + sum(1 for v in boot_spa if v >= spa_stat)) / (len(boot_spa) + 1)
    return {
        "benchmark": benchmark_name,
        "candidates": names,
        "n_rounds": T,
        "n_boot": int(n_boot),
        "block": max(1, min(int(block), T)),
        "best_candidate": best,
        "rc_stat_pp": round(rc_stat, 4),
        "rc_p": round(rc_p, 4),
        "spa_stat": round(spa_stat, 4),
        "spa_p": round(spa_p, 4),
        "per_candidate": {
            k: {
                "mean_diff_pp": round(means[k] * 100, 4),
                "se_pp": round(ses[k] * 100, 4),
                "t_stat": round(t_stats[k], 4),
            }
            for k in names
        },
    }


def deflated_sharpe_ratio(
    returns: list[float],
    *,
    n_trials: int = 1,
    periods_per_year: float | None = None,
) -> dict[str, Any] | None:
    """Bailey & López de Prado Deflated Sharpe Ratio（多重试验后的 Sharpe 显著性）。

    ``returns`` 为逐期（此处为逐再平衡轮次）收益序列；``n_trials`` 为研究期间尝试过的
    策略/参数组合数，用于抬高 Sharpe 的零假设阈值 ``SR0``。返回 ``dsr_prob``
    （已校正多重试验的 Sharpe > 0 概率）与未校正的 ``psr_prob``；样本不足或零波动返回 None。
    """
    vals = [float(x) for x in returns if x is not None and math.isfinite(float(x))]
    T = len(vals)
    if T < 4 or int(n_trials) < 1:
        return None
    mean = sum(vals) / T
    variance = sum((x - mean) ** 2 for x in vals) / (T - 1)
    if variance <= 0:
        return None
    sd = math.sqrt(variance)
    sr = mean / sd
    m2 = sum((x - mean) ** 2 for x in vals) / T
    m3 = sum((x - mean) ** 3 for x in vals) / T
    m4 = sum((x - mean) ** 4 for x in vals) / T
    skew = (m3 / (m2**1.5)) if m2 > 0 else 0.0
    kurt = (m4 / (m2**2)) if m2 > 0 else 3.0
    denom = 1 - skew * sr + ((kurt - 1) / 4.0) * sr * sr
    denom = max(1e-12, denom)
    gamma = 0.5772156649015329
    N = int(n_trials)
    if N > 1:
        nd = statistics.NormalDist()
        z1 = nd.inv_cdf(1 - 1.0 / N)
        z2 = nd.inv_cdf(1 - 1.0 / (N * math.e))
        sr0 = math.sqrt(max(0.0, (1 + 0.5 * sr * sr - skew * sr + ((kurt - 3) / 4.0) * sr * sr) / T)) * (
            (1 - gamma) * z1 + gamma * z2
        )
    else:
        sr0 = 0.0
    dsr = norm_cdf((sr - sr0) * math.sqrt(T - 1) / math.sqrt(denom))
    psr = norm_cdf(sr * math.sqrt(T - 1) / math.sqrt(denom))
    return {
        "n_obs": T,
        "n_trials": N,
        "sharpe_per_round": round(sr, 4),
        "sharpe_annualized": round(sr * math.sqrt(periods_per_year), 4) if periods_per_year else None,
        "sr0_per_round": round(sr0, 4),
        "dsr_prob": round(dsr, 4),
        "psr_prob": round(psr, 4),
        "skew": round(skew, 4),
        "kurtosis": round(kurt, 4),
    }


def _cscv_perf(vals: list[float], criterion: str) -> float:
    if not vals:
        return 0.0
    if criterion == "total_return":
        eq = 1.0
        for v in vals:
            eq *= 1.0 + v
        return eq - 1.0
    if criterion == "mean":
        return sum(vals) / len(vals)
    if len(vals) < 2:
        return 0.0
    mean = sum(vals) / len(vals)
    var = sum((x - mean) ** 2 for x in vals) / (len(vals) - 1)
    if var <= 0:
        return 0.0
    return mean / math.sqrt(var)


def pbo_cscv(
    candidates: dict[str, list[dict[str, Any]]],
    *,
    n_splits: int = 10,
    criterion: str = "sharpe",
) -> dict[str, Any] | None:
    """Combinatorial Symmetric Cross-Validation（PBO，Bailey et al. 2017）。

    输入为多候选策略的逐轮明细（每条含 ``day`` / ``ret``）。把共同时间轴切成 S 个
    等长连续块（S 取偶数，默认 10），枚举全部 ``C(S, S/2)`` 种「一半块为样本内、
    补集为样本外」的对称划分：

    1. 每个划分按 ``criterion`` 在样本内选出最优策略；
    2. 观察该策略在样本外所有策略中的排名，计算 logit
       ``λ = ln(ω / (1 - ω))``，其中 ``ω = rank / (N + 1)``（rank 越小越差）；
    3. **PBO = P(λ < 0)**，即样本内最优策略在样本外落到中位数以下的概率。

    返回值越低越稳健（<0.5 才不是纯过拟合）；轮次不足或策略 <2 返回 None。
    """
    days, vals = _align_candidate_returns(candidates)
    T = len(days)
    names = sorted(vals)
    if T < 8 or len(names) < 2:
        return None
    s = int(n_splits)
    if s % 2:
        s -= 1
    s = min(s, 10)
    while s >= 4 and (T // s) < 2:
        s -= 2
    if s < 4:
        return None
    block_len = T // s
    usable = block_len * s
    # 使用最近 usable 个轮次，丢弃最早余数，保证块等长
    trimmed = {name: arr[T - usable :] for name, arr in vals.items()}
    blocks = [list(range(j * block_len, (j + 1) * block_len)) for j in range(s)]
    combos = list(itertools.combinations(range(s), s // 2))
    logits: list[float] = []
    below = 0
    for is_blocks in combos:
        is_set = set(is_blocks)
        is_idx = [i for j in is_blocks for i in blocks[j]]
        oos_idx = [i for j in range(s) if j not in is_set for i in blocks[j]]
        is_perf = {name: _cscv_perf([trimmed[name][i] for i in is_idx], criterion) for name in names}
        oos_perf = {name: _cscv_perf([trimmed[name][i] for i in oos_idx], criterion) for name in names}
        best_is = max(names, key=lambda nm: is_perf[nm])
        ordered_oos = sorted(names, key=lambda nm: (oos_perf[nm], nm))
        rank = ordered_oos.index(best_is) + 1
        omega = rank / (len(names) + 1)
        logit = math.log(omega / (1 - omega))
        logits.append(logit)
        if logit < 0:
            below += 1
    return {
        "n_rounds": T,
        "n_strategies": len(names),
        "strategies": names,
        "n_splits": s,
        "block_len": block_len,
        "n_combos": len(combos),
        "criterion": criterion,
        "pbo": round(below / len(combos), 4),
        "mean_logit": round(sum(logits) / len(logits), 4),
        "median_logit": round(statistics.median(logits), 4),
        "overfit_combos": below,
    }


def _call_rounds(bars, env_by_date, hold, top, *, enabled, cost=DEFAULT_COST):
    """默认成本保持 5 参数调用，兼容测试/调用方 monkeypatch 的旧签名。"""
    if cost == DEFAULT_COST:
        return _round_returns(bars, env_by_date, hold, top, enabled=enabled)
    return _round_returns(bars, env_by_date, hold, top, enabled=enabled, cost=cost)


def evaluate_pool(
    bars: dict[str, Any],
    env_by_date: dict[str, str],
    *,
    train_rounds: int = DEFAULT_TRAIN_ROUNDS,
    test_rounds: int = DEFAULT_TEST_ROUNDS,
    step_rounds: int = DEFAULT_STEP_ROUNDS,
    hold: int = DEFAULT_HOLD,
    top: int = DEFAULT_TOP,
    cost: float = DEFAULT_COST,
    n_trials: int = 2,
) -> dict[str, Any]:
    """单池 walk-forward：一次跑全窗口两臂，再按日期切片做滚动选择（无前视）。"""
    rounds_off = _call_rounds(bars, env_by_date, hold, top, enabled=False, cost=cost)
    rounds_on = _call_rounds(bars, env_by_date, hold, top, enabled=True, cost=cost)
    days = _round_days(rounds_off, rounds_on)
    windows = _window_ranges(days, train_rounds, test_rounds, step_rounds)

    records: list[dict[str, Any]] = []
    wf_rounds: list[dict[str, Any]] = []
    always_off_rounds: list[dict[str, Any]] = []
    always_on_rounds: list[dict[str, Any]] = []
    selected_on = 0
    for index, window in enumerate(windows, 1):
        train_off = _stats(_slice_rounds(rounds_off, window["train_days"]))
        train_on = _stats(_slice_rounds(rounds_on, window["train_days"]))
        selected, reason = _choose_arm(train_off, train_on)
        if selected == "on":
            selected_on += 1
        test_off = _slice_rounds(rounds_off, window["test_days"])
        test_on = _slice_rounds(rounds_on, window["test_days"])
        test_selected = test_on if selected == "on" else test_off
        wf_rounds.extend(test_selected)
        always_off_rounds.extend(test_off)
        always_on_rounds.extend(test_on)
        records.append(
            {
                "window": index,
                "train_start": window["train_start"],
                "train_end": window["train_end"],
                "test_start": window["test_start"],
                "test_end": window["test_end"],
                "train_off": train_off,
                "train_on": train_on,
                "selected": selected,
                "reason": reason,
                "test_selected": _stats(test_selected),
                "test_off": _stats(test_off),
                "test_on": _stats(test_on),
            }
        )

    summary: dict[str, Any] = {
        "n_windows": len(windows),
        "selected_on": selected_on,
        "test_rounds": len(wf_rounds),
        "walk_forward": _stats(wf_rounds),
        "always_off": _stats(always_off_rounds),
        "always_on": _stats(always_on_rounds),
        "windows_overlap": bool(step_rounds < test_rounds and len(windows) > 1),
    }
    off_ret = float(summary["always_off"].get("total_return") or 0.0)
    on_ret = float(summary["always_on"].get("total_return") or 0.0)
    if off_ret >= on_ret:
        best_name, best_rounds = "always_off", always_off_rounds
    else:
        best_name, best_rounds = "always_on", always_on_rounds
    boot = _block_bootstrap_diff(wf_rounds, best_rounds)
    summary["wf_vs_best_static"] = {"baseline": best_name, **(boot or {})}
    rounds_per_year = 252.0 / max(1, int(hold))
    summary["data_snooping"] = {
        "spa": spa_test(
            {"always_on": rounds_on, "walk_forward": wf_rounds},
            rounds_off,
            benchmark_name="always_off",
        ),
        "deflated_sharpe": {
            "walk_forward": deflated_sharpe_ratio(
                [float(r.get("ret") or 0.0) for r in wf_rounds],
                n_trials=n_trials,
                periods_per_year=rounds_per_year,
            ),
            "always_on": deflated_sharpe_ratio(
                [float(r.get("ret") or 0.0) for r in always_on_rounds],
                n_trials=n_trials,
                periods_per_year=rounds_per_year,
            ),
        },
        "n_trials": int(n_trials),
    }
    summary["pbo"] = pbo_cscv(
        {"always_off": always_off_rounds, "always_on": always_on_rounds, "walk_forward": wf_rounds}
    )
    verdict, verdict_reason = _verdict(summary)
    return {
        "windows": records,
        "summary": summary,
        "verdict": verdict,
        "verdict_reason": verdict_reason,
    }


def _pool_meta(path: str | Path) -> dict[str, Any]:
    p = resolve_path(path)
    payload = load_snapshot(p)
    summary = snapshot_summary(payload)
    codes = sorted(str(code) for code in payload if code != INDEX_CODE)
    delisted_codes = sorted(
        str(code)
        for code, meta in payload.items()
        if code != INDEX_CODE and isinstance(meta, dict) and meta.get("delisted")
    )
    return {
        "snapshot": p.name,
        "sha256": sha256_file(p),
        "universe_fingerprint": _universe_fingerprint(codes),
        "n_stocks": summary["n_stocks"],
        "n_bars": summary["n_bars"],
        "date_range": summary["date_range"],
        "delisted_count": len(delisted_codes),
        "delisted_codes": delisted_codes,
    }


def run_walk_forward(
    snapshot_paths: list[str | Path],
    *,
    train_rounds: int = DEFAULT_TRAIN_ROUNDS,
    test_rounds: int = DEFAULT_TEST_ROUNDS,
    step_rounds: int = DEFAULT_STEP_ROUNDS,
    hold: int = DEFAULT_HOLD,
    top: int = DEFAULT_TOP,
    cost: float = DEFAULT_COST,
    n_trials: int = 2,
) -> dict[str, Any]:
    """多池 walk-forward：每池独立滚动；顶层要求每个池都 pass（与多池 OOS 立场一致）。"""
    if not snapshot_paths:
        raise EvidenceError("walk-forward 至少需要 1 个证据快照")
    if not math.isfinite(cost) or cost < 0:
        raise EvidenceError("cost 必须是非负有限数值")
    if int(n_trials) < 1:
        raise EvidenceError("n_trials 必须是 >= 1 的整数")
    pools: list[dict[str, Any]] = []
    for path in snapshot_paths:
        p = resolve_path(path)
        if not p.is_file():
            raise EvidenceError(f"证据快照不存在：{p}")
        bars = load_bars_offline(p)
        if not bars or INDEX_CODE not in bars:
            raise EvidenceError(f"快照缺少指数 {INDEX_CODE} 或没有可用标的：{p}")
        env_by_date, _ = replay_environment(bars[INDEX_CODE]["rows"])
        result = evaluate_pool(
            bars,
            env_by_date,
            train_rounds=train_rounds,
            test_rounds=test_rounds,
            step_rounds=step_rounds,
            hold=hold,
            top=top,
            cost=cost,
            n_trials=n_trials,
        )
        result["meta"] = _pool_meta(p)
        pools.append(result)

    verdicts = [str(pool["verdict"]) for pool in pools]
    if any(v == "fail" for v in verdicts):
        verdict, verdict_reason = "fail", "some_pool_failed"
    elif any(v == "insufficient" for v in verdicts):
        verdict, verdict_reason = "insufficient", "some_pool_insufficient"
    else:
        verdict, verdict_reason = "pass", "all_pools_pass"
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": "scripts/rsi_walk_forward.py",
        "params": {
            "train_rounds": int(train_rounds),
            "test_rounds": int(test_rounds),
            "step_rounds": int(step_rounds),
            "hold": int(hold),
            "top": int(top),
            "cost": float(cost),
            "n_trials": int(n_trials),
            "candidates": ["off", "on"],
            "selection_rule": "on if train_return(on)>train_return(off) and train_drawdown(on)>=train_drawdown(off), else off",
        },
        "pools": pools,
        "summary": {
            "n_pools": len(pools),
            "n_windows_total": sum(int(pool["summary"]["n_windows"]) for pool in pools),
            "selected_on_total": sum(int(pool["summary"]["selected_on"]) for pool in pools),
        },
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "notes": [
            "walk-forward 是独立证据通道，不自动改 rsi.yaml；升级默认仍需人工提交并重跑 rsi_iteration --update-record。",
            "选择规则只看训练段；验证段不重叠（step==test），训练段允许重叠。",
            "判据保守：walk-forward 必须在验证段同时跑赢两个静态基线（收益更高、回撤不更差）。",
            *(
                ["⚠️ 本次 step_rounds < test_rounds：验证段存在重叠，显著性会被高估，建议 step >= test。"]
                if any(pool["summary"].get("windows_overlap") for pool in pools)
                else []
            ),
        ],
    }


def _pct(value: Any) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f}%"


def _stat_cell(stats: dict[str, Any]) -> str:
    return (
        f"{stats.get('rounds', 0)}轮 / {_pct(stats.get('total_return'))} / "
        f"{_pct(stats.get('max_drawdown'))} / {stats.get('win_rate')}%"
    )


def render_markdown(result: dict[str, Any]) -> str:
    params = result["params"]
    lines = [
        "# RSI 评分门槛 Walk-Forward 验证",
        "",
        f"> 生成：{result['generated_at']} · 候选：关/开 两臂 · "
        f"训练 {params['train_rounds']} 轮 → 验证 {params['test_rounds']} 轮（步长 {params['step_rounds']} 轮）",
        f"> 口径：t 日收盘确认 → t+1 开盘入场；每轮按 hold 日再平衡；"
        f"{float(params.get('cost', DEFAULT_COST)) * 100:.2f}% 往返成本；",
        "> 选择规则只看训练段，验证段只做评估；验证段之间不重叠（step >= test 时成立）。",
        "",
    ]
    for pool in result["pools"]:
        meta = pool["meta"]
        lines += [
            f"## {meta['snapshot']}",
            "",
            f"- sha256：`{meta['sha256']}` · 宇宙指纹：`{meta['universe_fingerprint']}` · "
            f"{meta['n_stocks']} 股 × {meta['n_bars']} 根（{meta['date_range']}）"
            + (
                f" · 含退市股 **{meta['delisted_count']}** 只（退市样本已纳入，缓解幸存者偏差）"
                if meta.get("delisted_count")
                else ""
            ),
            "",
            "| # | 训练段 | 验证段 | 训练关 | 训练开 | 选择 | 验证（所选） | 验证关 | 验证开 |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for window in pool["windows"]:
            lines.append(
                f"| {window['window']} | {window['train_start']}→{window['train_end']} | "
                f"{window['test_start']}→{window['test_end']} | {_stat_cell(window['train_off'])} | "
                f"{_stat_cell(window['train_on'])} | **{window['selected']}** | "
                f"{_stat_cell(window['test_selected'])} | {_stat_cell(window['test_off'])} | "
                f"{_stat_cell(window['test_on'])} |"
            )
        summary = pool["summary"]
        lines += [
            "",
            "### 汇总",
            "",
            "| 口径 | 指标 |",
            "| --- | --- |",
            f"| walk-forward | {_stat_cell(summary['walk_forward'])} |",
            f"| 始终关 | {_stat_cell(summary['always_off'])} |",
            f"| 始终开 | {_stat_cell(summary['always_on'])} |",
            "",
            f"- 窗口数：{summary['n_windows']}；开启被选中：{summary['selected_on']} 次；"
            f"验证轮次：{summary['test_rounds']}",
            f"- 判定：**{pool['verdict']}**（{pool['verdict_reason']}）",
        ]
        if summary.get("windows_overlap"):
            lines.append("- ⚠️ **验证段存在重叠**（step < test）：窗口间共享验证轮次，显著性会被高估。")
        boot = summary.get("wf_vs_best_static") or {}
        if boot.get("n_pairs"):
            lines.append(
                f"- 块 bootstrap 诊断（vs 最佳静态基线 {boot.get('baseline')}）：逐轮均值差 "
                f"{boot['mean_diff_pp']:+.2f}pp，95% CI [{boot['ci_low_pp']:+.2f}, {boot['ci_high_pp']:+.2f}]，"
                f"p={boot['p_boot']:.3f}，显著={'是' if boot['significant'] else '否'}（仅诊断，不改判定）"
            )
        snoop = summary.get("data_snooping") or {}
        spa = snoop.get("spa") or {}
        if spa.get("n_rounds"):
            lines.append(
                f"- 数据窥探校正（SPA/Reality Check，候选 {'/'.join(spa.get('candidates') or [])} vs 基准 "
                f"{spa.get('benchmark')}）：SPA p={spa['spa_p']:.3f}，RC p={spa['rc_p']:.3f}，"
                f"最优候选 {spa.get('best_candidate')}（块 bootstrap {spa.get('n_boot')} 次，仅诊断）"
            )
        dsr = (snoop.get("deflated_sharpe") or {}).get("walk_forward") or {}
        if dsr:
            lines.append(
                f"- Deflated Sharpe（walk-forward，N={dsr.get('n_trials')} 次试验）：每轮 SR="
                f"{dsr.get('sharpe_per_round'):.3f}，DSR={dsr.get('dsr_prob'):.3f}，PSR={dsr.get('psr_prob'):.3f}"
                "（≥0.95 才视为显著，仅诊断，不改判定）"
            )
        pbo = summary.get("pbo") or {}
        if pbo.get("n_combos"):
            lines.append(
                f"- PBO/CSCV（{pbo['n_strategies']} 策略 × {pbo['n_splits']} 块，"
                f"{pbo['n_combos']} 个对称划分）：PBO={pbo['pbo']:.3f}，"
                f"mean_logit={pbo['mean_logit']:+.3f}（越低越稳健，<0.5 才不是纯过拟合；仅诊断）"
            )
        lines.append("")
    lines += [
        "## 总结",
        "",
        f"- 判定：**{result['verdict']}**（{result['verdict_reason']}）",
        f"- 证据池：{result['summary']['n_pools']} 个；窗口合计：{result['summary']['n_windows_total']}；"
        f"开启被选中：{result['summary']['selected_on_total']} 次",
        "",
        "## 复跑",
        "",
        "```bash",
        "python3 scripts/rsi_walk_forward.py --train-rounds "
        f"{params['train_rounds']} --test-rounds {params['test_rounds']} --step-rounds {params['step_rounds']}",
        "```",
        "",
        "> 指标单元格格式：轮次 / 总收益 / 最大回撤 / 胜率。",
        "",
    ]
    return "\n".join(lines)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSI 评分门槛 Walk-Forward 验证（滚动训练选臂 + 验证段执行）")
    src = parser.add_mutually_exclusive_group(required=False)
    src.add_argument(
        "--bars-json",
        action="append",
        default=[],
        help="证据快照（可重复；默认 canonical 双池 tests/fixtures/rsi/baostock_*.json.gz）",
    )
    src.add_argument("--fixture", action="store_true", help="使用合成 fixture（CI 自检）")
    parser.add_argument("--train-rounds", type=int, default=DEFAULT_TRAIN_ROUNDS, help="训练窗口轮次数")
    parser.add_argument("--test-rounds", type=int, default=DEFAULT_TEST_ROUNDS, help="验证窗口轮次数")
    parser.add_argument("--step-rounds", type=int, default=DEFAULT_STEP_ROUNDS, help="窗口前移轮次数")
    parser.add_argument("--hold", type=int, default=DEFAULT_HOLD, help="再平衡天数")
    parser.add_argument("--top", type=int, default=DEFAULT_TOP, help="每轮 top N")
    parser.add_argument("--cost", type=float, default=DEFAULT_COST, help="往返交易成本（小数，默认 0.002 = 0.2%%）")
    parser.add_argument("--n-trials", type=int, default=2, help="Deflated Sharpe 使用的试验次数（默认 2：关/开两臂）")
    parser.add_argument("--out-md", default="", help="报告输出路径")
    parser.add_argument("--out-json", default="", help="JSON 输出路径")
    args = parser.parse_args(argv)

    if args.fixture:
        snapshot_paths: list[str] = [str(DEFAULT_FIXTURE)]
    elif args.bars_json:
        snapshot_paths = list(args.bars_json)
    else:
        snapshot_paths = [str(DEFAULT_CORE), str(DEFAULT_EXTENDED)]

    try:
        result = run_walk_forward(
            snapshot_paths,
            train_rounds=args.train_rounds,
            test_rounds=args.test_rounds,
            step_rounds=args.step_rounds,
            hold=args.hold,
            top=args.top,
            cost=args.cost,
            n_trials=args.n_trials,
        )
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    today = datetime.now().strftime("%Y-%m-%d")
    out_json = Path(args.out_json) if args.out_json else PROJECT_ROOT / "reports" / f"rsi-walk-forward-{today}.json"
    out_md = Path(args.out_md) if args.out_md else out_json.with_suffix(".md")
    _write_json(out_json, result)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(result), encoding="utf-8")

    print(
        f"walk-forward：{result['summary']['n_pools']} 池 / {result['summary']['n_windows_total']} 窗口 → "
        f"判定 {result['verdict']}（{result['verdict_reason']}）"
    )
    for pool in result["pools"]:
        summary = pool["summary"]
        print(
            f"  {pool['meta']['snapshot']}: WF {_pct(summary['walk_forward'].get('total_return'))} / "
            f"{_pct(summary['walk_forward'].get('max_drawdown'))}；"
            f"基线关 {_pct(summary['always_off'].get('total_return'))}、"
            f"开 {_pct(summary['always_on'].get('total_return'))}；"
            f"选中开 {summary['selected_on']}/{summary['n_windows']}"
        )
    print(f"报告：{out_md}")
    print(f"JSON：{out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
