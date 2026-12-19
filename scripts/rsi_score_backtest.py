#!/usr/bin/env python3
"""评分驱动的 T+1 回测：RSI 评分门槛开/关对照（P2 遗留项）。

方法：
- 股票池：33 只 A 股离线快照（`--bars-json`），或联网取数。
- 每 H 个交易日再平衡：用截至 t 的日线重算 technical.composite_score；
  按分数取 top N；**t+1 开盘入场、t+H 收盘出场**（无前瞻）；计往返成本。
- 同一批股票/日期分别跑 `rsi.scoring.enabled=false` 与 `true`，比较
  组合收益、逐轮胜率、最大回撤、选股重叠率、评分截面相关性。
- 市场环境用上证指数逐日重放（弱势/震荡/强势）。

用法:
  PYTHONPATH=scripts:. python3 scripts/rsi_score_backtest.py \
      --bars-json reports/rsi-empirical-2026-11-29-scripts/bars.json --hold 10 --top 5
输出:
  reports/rsi-score-backtest-<YYYY-MM-DD>.md / .json
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from config.rsi import get_rsi_config  # noqa: E402
from rsi_event_study import INDEX_CODE, _mean, _median, load_bars_offline, replay_environment  # noqa: E402
from rsi_evidence import EvidenceError  # noqa: E402
from technical.boll import bollinger  # noqa: E402
from technical.kdj import kdj_full  # noqa: E402
from technical.macd import macd_full  # noqa: E402
from technical.moving_average import ma_system  # noqa: E402
from technical.rsi import rsi_features  # noqa: E402
from technical.scoring import composite_score  # noqa: E402
from technical.volume import volume_analysis  # noqa: E402

WARMUP = 70
DEFAULT_COST = 0.002  # 往返交易成本（佣金+印花税+滑点，0.2%）
DEFAULT_COST_GRID = (0.0, 0.001, 0.002, 0.003)  # 0 / 0.1% / 0.2% / 0.3%
logger = logging.getLogger(__name__)


def build_arms(base_cfg=None):
    """构造"评分门槛关/开"两套 RSI 配置（两臂都显式置位，不依赖 yaml 默认值）。

    2026-11-30 修复：旧实现 `cfg_off = get_rsi_config()` 直接继承 yaml 默认，
    而 rsi.yaml 自 141670a 起默认 `scoring.enabled: true`，于是"关"臂实际仍是
    开启状态，两臂输出完全相同，默认开启的依据无法复现。现两臂均显式赋值。
    """
    cfg = deepcopy(base_cfg if base_cfg is not None else get_rsi_config())
    cfg.setdefault("scoring", {})
    cfg_off = deepcopy(cfg)
    cfg_off["scoring"]["enabled"] = False
    cfg_on = deepcopy(cfg)
    cfg_on["scoring"]["enabled"] = True
    return cfg_off, cfg_on


def _features(closes, highs, lows, volumes, code):
    rsi = rsi_features(closes, bars=[{"adjust": "qfq"}], code=code) or {}
    return {
        "ma_system": ma_system(closes),
        "macd": macd_full(closes) or {},
        "kdj": kdj_full(closes, highs, lows) or {},
        "bollinger": bollinger(closes, highs=highs, lows=lows) or {},
        "rsi": rsi,
        "volume": volume_analysis(closes, volumes) or {},
        "patterns": [],
        "valuation": {"pe": 0, "pb": 0, "pe_percentile": 50, "peg": 0},
    }


def _pearson(xs, ys):
    if len(xs) < 3:
        return None
    mx, my = _mean(xs), _mean(ys)
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    return num / den if den else None


def _max_drawdown(equity):
    peak, mdd = 1.0, 0.0
    for v in equity:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return mdd * 100


def _round_returns(bars, env_by_date, hold, top, enabled, cfg_on=None, *, cost=DEFAULT_COST, warmup=WARMUP):
    """跑一遍评分门槛（enabled True/False），返回轮次明细与汇总。

    cfg_on 可选：传入自定义"打开臂"配置（用于门槛分项消融）；None 时用 build_arms
    构造的完整开启配置。
    cost：往返交易成本（小数，默认 0.002 = 0.2%）；warmup：指标预热根数（默认 70）。

    2026-12-03 修正（审查 §P2-18/P2-19）：
    - 不再原地往输入 bars 写 `_closes` 等私有字段，改为局部 series，避免调用方数据被污染；
    - 买入端过滤**不可成交**样本：t+1 停牌（volume<=0）或一字板（high==low，开盘即封死
      无法以开盘价成交）。picks 仍记录全部 top-N（保证两臂评分对齐），收益只按可成交的
      等权平均；整轮全部不可成交则跳过该轮。
    """
    round_cost = float(cost)
    start_idx = max(2, int(warmup))
    import technical.scoring as scoring

    cfg_off, default_on = build_arms(scoring.get_rsi_config())
    cfg_on = cfg_on if cfg_on is not None else default_on
    orig = scoring.get_rsi_config
    series = {
        code: {
            "closes": [r["close"] for r in meta["rows"]],
            "opens": [r["open"] for r in meta["rows"]],
            "highs": [r["high"] for r in meta["rows"]],
            "lows": [r["low"] for r in meta["rows"]],
            "vols": [r["volume"] for r in meta["rows"]],
            "dates": [r["day"] for r in meta["rows"]],
        }
        for code, meta in bars.items()
        if code != INDEX_CODE
    }
    try:
        scoring.get_rsi_config = lambda: cfg_on if enabled else cfg_off
        rounds = []
        codes = list(series)
        # 以所有股票共同可用的交易日为日历（取最长者）
        calendar = max((s["dates"] for s in series.values()), key=len)
        date_to_index = {c: {d: i for i, d in enumerate(s["dates"])} for c, s in series.items()}
        for t in range(start_idx, len(calendar) - hold - 1, hold):
            day = calendar[t]
            candidates = []
            for code in codes:
                s = series[code]
                idx = date_to_index[code].get(day)
                if idx is None or idx + 1 + hold >= len(s["closes"]):
                    continue
                if idx < start_idx:
                    continue
                try:
                    feats = _features(
                        s["closes"][: idx + 1],
                        s["highs"][: idx + 1],
                        s["lows"][: idx + 1],
                        s["vols"][: idx + 1],
                        code,
                    )
                    score = composite_score(feats, "普通股", env_by_date.get(day, "震荡"))["score"]
                except Exception:
                    logger.warning("评分计算失败 code=%s day=%s", code, day, exc_info=True)
                    continue
                candidates.append((score, code, idx))
            if len(candidates) < top:
                continue
            candidates.sort(reverse=True)
            picks = candidates[:top]
            rets = []
            for score, code, idx in picks:
                s = series[code]
                entry_i = idx + 1
                if s["closes"][idx + hold] is None:
                    continue
                entry = s["opens"][entry_i]
                if entry is None or entry <= 0:
                    continue
                if (s["vols"][entry_i] or 0) <= 0:  # 停牌
                    continue
                if s["highs"][entry_i] == s["lows"][entry_i]:  # 一字板，开盘无法成交
                    continue
                rets.append(s["closes"][idx + hold] / entry - 1 - round_cost)
            if not rets:
                continue
            rounds.append(
                {
                    "day": day,
                    "picks": [{"code": code, "score": round(score, 2)} for score, code, _idx in picks],
                    "ret": _mean(rets),
                }
            )
    finally:
        scoring.get_rsi_config = orig
    return rounds


def summarize_cost_sensitivity(rows, grid):
    """从成本网格逐点结果提取拐点：策略自身打平成本与门槛相对优势失效成本。"""
    ordered = sorted(rows, key=lambda r: float(r["cost"]))
    on_breakeven = next(
        (r["cost"] for r in ordered if float((r.get("on") or {}).get("total_return", 0.0)) <= 0.0), None
    )
    advantage_lost = next(
        (
            r["cost"]
            for r in ordered
            if float((r.get("on") or {}).get("total_return", 0.0))
            <= float((r.get("off") or {}).get("total_return", 0.0))
            or float((r.get("on") or {}).get("max_drawdown", 0.0))
            < float((r.get("off") or {}).get("max_drawdown", 0.0))
        ),
        None,
    )
    return {
        "grid": [float(c) for c in grid],
        "rows": ordered,
        "on_breakeven_cost": on_breakeven,
        "advantage_lost_cost": advantage_lost,
        "turning_point_note": (
            "网格内未见拐点"
            if on_breakeven is None and advantage_lost is None
            else "见 on_breakeven_cost / advantage_lost_cost"
        ),
    }


def build_cost_sensitivity(bars, env_by_date, hold, top, costs, *, warmup=WARMUP):
    """对给定成本网格逐点跑门槛关/开两臂，返回汇总与拐点。"""
    rows = []
    for cost in costs:
        off_rounds = _round_returns(
            bars, env_by_date, hold, top, enabled=False, cost=cost, warmup=warmup
        )
        on_rounds = _round_returns(
            bars, env_by_date, hold, top, enabled=True, cost=cost, warmup=warmup
        )
        off_m, on_m = _metrics(off_rounds), _metrics(on_rounds)
        rows.append(
            {
                "cost": float(cost),
                "off": {
                    "total_return": off_m.get("total_return"),
                    "max_drawdown": off_m.get("max_drawdown"),
                    "win_rate": off_m.get("win_rate"),
                },
                "on": {
                    "total_return": on_m.get("total_return"),
                    "max_drawdown": on_m.get("max_drawdown"),
                    "win_rate": on_m.get("win_rate"),
                },
                "delta_return": (
                    float(on_m.get("total_return", 0.0)) - float(off_m.get("total_return", 0.0))
                ),
                "delta_max_drawdown": (
                    float(on_m.get("max_drawdown", 0.0)) - float(off_m.get("max_drawdown", 0.0))
                ),
            }
        )
    return summarize_cost_sensitivity(rows, costs)


def _metrics(rounds):
    if not rounds:
        return {}
    rets = [r["ret"] for r in rounds]
    equity = [1.0]
    for r in rets:
        equity.append(equity[-1] * (1 + r))
    return {
        "rounds": len(rounds),
        "total_return": (equity[-1] - 1) * 100,
        "avg_return": _mean(rets) * 100,
        "median_return": _median(rets) * 100,
        "win_rate": sum(1 for r in rets if r > 0) / len(rets) * 100,
        "max_drawdown": _max_drawdown(equity),
        "best": max(rets) * 100,
        "worst": min(rets) * 100,
    }


def render(meta, off_m, on_m, overlap, corr, rounds_off, rounds_on, cost_sensitivity=None):
    cost_pct = float(meta.get("cost", DEFAULT_COST)) * 100
    lines = [
        "# RSI 评分门槛 T+1 回测（评分驱动）",
        "",
        f"> 生成：{meta['time']} · 数据：{meta['source']} · 再平衡 {meta['hold']} 日 / top {meta['top']} / "
        f"成本 {cost_pct:.2f}% / 预热 {meta.get('warmup', WARMUP)} 根",
        f"> 口径：t 日收盘算分 → t+1 开盘买入 → t+{meta['hold']} 收盘卖出；无前瞻。",
        "",
    ]
    if meta.get("arms_identical"):
        lines += [
            "> ⚠️ **两臂结果完全相同**：门槛关/开配置未生效，本报告不可作为默认开启依据。",
            "",
        ]
    lines += [
        "## 组合结果（门槛关 vs 开）",
        "",
        "| 指标 | 门槛关（v1.33.1 行为） | 门槛开（P2） | 差异 |",
        "| --- | --- | --- | --- |",
    ]
    for key, label, better in (
        ("rounds", "轮数", None),
        ("total_return", "总收益 %", "up"),
        ("avg_return", "逐轮均值 %", "up"),
        ("median_return", "逐轮中位 %", "up"),
        ("win_rate", "逐轮胜率 %", "up"),
        ("max_drawdown", "最大回撤 %", "down"),
    ):
        a, b = off_m.get(key), on_m.get(key)
        diff = (b - a) if (a is not None and b is not None) else None
        lines.append(
            f"| {label} | {a:.2f} | {b:.2f} | {diff:+.2f} |" if diff is not None else f"| {label} | {a} | {b} | - |"
        )
    lines += [
        "",
        f"- 选股重叠率（逐轮 top-N 交集/并集平均）：**{overlap:.1f}%**",
        f"- 评分截面相关性（同一股票-日）：**{corr:.4f}**" if corr is not None else "- 评分相关性：样本不足",
        "",
        "## 逐轮明细",
        "",
        "| 日期 | 门槛关收益 | 门槛开收益 | 门槛关选股 | 门槛开选股 |",
        "| --- | --- | --- | --- | --- |",
    ]
    by_day_on = {r["day"]: r for r in rounds_on}
    for r in rounds_off:
        ron = by_day_on.get(r["day"], {})
        picks_off = ", ".join(p["code"] for p in r["picks"])
        picks_on = ", ".join(p["code"] for p in ron.get("picks", []))
        lines.append(
            f"| {r['day']} | {r['ret'] * 100:+.2f}% | {ron.get('ret', 0) * 100:+.2f}% | {picks_off} | {picks_on} |"
        )
    if cost_sensitivity and cost_sensitivity.get("rows"):
        lines += [
            "",
            "## 成本敏感性（自动网格）",
            "",
            "| 往返成本 | 门槛关总收益 | 门槛开总收益 | 收益差(pp) | 门槛关回撤 | 门槛开回撤 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        for row in cost_sensitivity["rows"]:
            off_r = row.get("off") or {}
            on_r = row.get("on") or {}
            lines.append(
                f"| {float(row['cost']) * 100:.2f}% | {float(off_r.get('total_return', 0.0)):+.2f}% | "
                f"{float(on_r.get('total_return', 0.0)):+.2f}% | {float(row.get('delta_return', 0.0)):+.2f} | "
                f"{float(off_r.get('max_drawdown', 0.0)):+.2f}% | {float(on_r.get('max_drawdown', 0.0)):+.2f}% |"
            )
        be = cost_sensitivity.get("on_breakeven_cost")
        lost = cost_sensitivity.get("advantage_lost_cost")
        lines += [
            "",
            f"- 门槛开收益打平成本（总收益 ≤ 0 的首个网格点）："
            f"{f'{be * 100:.2f}%' if be is not None else '网格内未见'}",
            f"- 相对门槛关优势失效成本（收益或回撤劣化的首个网格点）："
            f"{f'{lost * 100:.2f}%' if lost is not None else '网格内未见'}",
        ]
    lines += [
        "",
        "## 判读",
        "",
        "- 门槛开（低波/强势市超卖归零、空头降权、背离/趋势回调加分）应**不显著劣化**收益与回撤，且不整体漂移评分；",
        "- 若总收益/回撤改善或持平，可作为 P2 默认开启的依据之一；若明显劣化则保持默认关闭。",
        "- 本回测为技术评分驱动、等权 top-N、未做行业中性/停牌细化；样本 33 股，结论仅作 P2 决策参考。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="RSI 评分门槛 T+1 回测")
    ap.add_argument("--bars-json", default="", help="证据快照路径（必填，支持 .json.gz）")
    ap.add_argument("--hold", type=int, default=10)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--cost", type=float, default=DEFAULT_COST, help="往返交易成本（小数，默认 0.002 = 0.2%%）")
    ap.add_argument("--warmup", type=int, default=WARMUP, help="指标预热根数（默认 70）")
    ap.add_argument(
        "--cost-grid",
        default="",
        help="成本敏感性网格（逗号分隔小数，默认 0,0.001,0.002,0.003 并包含 --cost；传 single 值即只跑该点）",
    )
    ap.add_argument("--out-md", default=None)
    ap.add_argument("--out-json", default=None)
    args = ap.parse_args(argv)
    if not args.bars_json:
        print("[error] 必须提供 --bars-json；CI 自检请用 rsi_iteration.py --fixture", file=sys.stderr)
        return 2
    if not math.isfinite(args.cost) or args.cost < 0:
        print("[error] --cost 必须是非负有限数值", file=sys.stderr)
        return 2
    if args.warmup < 2:
        print("[error] --warmup 必须 >= 2", file=sys.stderr)
        return 2
    if args.cost_grid:
        try:
            cost_grid = sorted({float(x.strip()) for x in str(args.cost_grid).split(",") if x.strip()})
        except ValueError:
            print("[error] --cost-grid 必须是逗号分隔的非负数", file=sys.stderr)
            return 2
        if not cost_grid or any((not math.isfinite(c)) or c < 0 for c in cost_grid):
            print("[error] --cost-grid 必须是逗号分隔的非负数", file=sys.stderr)
            return 2
    else:
        cost_grid = sorted(set(DEFAULT_COST_GRID) | {float(args.cost)})
    path = Path(args.bars_json)
    if not path.is_absolute():
        path = (PROJECT_ROOT / path) if not path.exists() else path
    if not path.exists():
        print(
            f"[error] 离线快照不存在：{path}\n"
            f"  生成方式：PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py --datalen 800 "
            f"--dump-bars {args.bars_json}",
            file=sys.stderr,
        )
        return 2
    try:
        bars = load_bars_offline(path)
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    env_by_date, _ = replay_environment(bars[INDEX_CODE]["rows"])
    rounds_off = _round_returns(
        bars, env_by_date, args.hold, args.top, enabled=False, cost=args.cost, warmup=args.warmup
    )
    rounds_on = _round_returns(
        bars, env_by_date, args.hold, args.top, enabled=True, cost=args.cost, warmup=args.warmup
    )
    off_m, on_m = _metrics(rounds_off), _metrics(rounds_on)
    arms_identical = rounds_off == rounds_on and bool(rounds_off)
    # 两臂非空也不等于"有证据"：若样本日/选股全空，相关性、收益对比都没有意义，
    # 旧实现只在结果完全相同时告警，空臂会静默产出看似正常的报告。
    arms_empty = (
        not rounds_off
        or not rounds_on
        or not any(r.get("picks") for r in rounds_off)
        or not any(r.get("picks") for r in rounds_on)
    )
    if arms_identical or arms_empty:
        reason = "结果完全相同" if arms_identical else "至少一臂无选股样本"
        print(
            f"[warn] 门槛关/开两臂{reason}：配置未生效或样本不足（检查 rsi.yaml scoring.enabled 与 build_arms），"
            "本报告不可作为默认开启依据",
            file=sys.stderr,
        )
    by_day_on = {r["day"]: r for r in rounds_on}
    overlaps = []
    for r in rounds_off:
        a = {p["code"] for p in r["picks"]}
        b = {p["code"] for p in by_day_on.get(r["day"], {}).get("picks", [])}
        if a or b:
            overlaps.append(len(a & b) / max(1, len(a | b)) * 100)
    overlap = _mean(overlaps) if overlaps else 0.0
    corr = None
    xs = [p["score"] for r in rounds_off for p in r["picks"]]
    ys = [p["score"] for r in rounds_on for p in r["picks"]]
    if xs and len(xs) == len(ys):
        corr = _pearson(xs, ys)
    cost_sens = build_cost_sensitivity(
        bars, env_by_date, args.hold, args.top, cost_grid, warmup=args.warmup
    )
    meta = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "source": f"offline:{path.name}",
        "hold": args.hold,
        "top": args.top,
        "cost": args.cost,
        "cost_grid": cost_grid,
        "warmup": args.warmup,
        "arms_identical": arms_identical,
    }
    result = {
        "meta": meta,
        "arms_identical": arms_identical,
        "off": off_m,
        "on": on_m,
        "overlap": overlap,
        "score_corr": corr,
        "cost_sensitivity": cost_sens,
        "rounds_off": rounds_off,
        "rounds_on": rounds_on,
    }
    today = datetime.now().strftime("%Y-%m-%d")
    out_md = Path(args.out_md) if args.out_md else PROJECT_ROOT / "reports" / f"rsi-score-backtest-{today}.md"
    out_json = Path(args.out_json) if args.out_json else out_md.with_suffix(".json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(
        render(meta, off_m, on_m, overlap, corr, rounds_off, rounds_on, cost_sensitivity=cost_sens),
        encoding="utf-8",
    )
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告：{out_md}")
    print(f"门槛关：{off_m}")
    print(f"门槛开：{on_m}")
    print(f"选股重叠：{overlap:.1f}%  评分相关：{corr}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
