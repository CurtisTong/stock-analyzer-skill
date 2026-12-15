#!/usr/bin/env python3
"""RSI P2 剩余验证：MACD 背离重叠、波动三分位、自适应阈值 OOS、评分门槛相关性。

设计依据：docs/design/rsi-scheme-design.md §7.3/§8.5 的遗留项。
数据：默认复用 reports/rsi-empirical-2026-11-29-scripts/bars.json（离线快照）；
评分相关性部分需要联网取数（可用 --no-score 跳过）。

用法:
  PYTHONPATH=scripts:. python3 scripts/rsi_p2_validation.py \
      --bars-json reports/rsi-empirical-2026-11-29-scripts/bars.json
输出:
  reports/rsi-p2-validation-<YYYY-MM-DD>.md / .json
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rsi_event_study import (  # noqa: E402
    INDEX_CODE,
    POOL,
    _mean,
    _median,
    build_study,
    load_bars_offline,
    replay_environment,
    wilder_series,
    win_rate,
)
from rsi_evidence import EvidenceError  # noqa: E402
from technical.macd import macd_full  # noqa: E402
from technical.rsi import rsi_adaptive_thresholds  # noqa: E402

SPLIT_DAY = "2025-08-01"


def _stats(vals, direction="bull"):
    if not vals:
        return None
    return {
        "n": len(vals),
        "win": win_rate(vals, direction) * 100,
        "mean": _mean(vals),
        "med": _median(vals),
    }


def _fmt(x, spec=".1f"):
    return "-" if x is None else format(x, spec)


def _vol20(closes, t, window=20):
    if t < window:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(t - window + 1, t + 1) if closes[i - 1] > 0]
    if len(rets) < 2:
        return None
    return statistics.stdev(rets) * math.sqrt(252)


def _tercile_bounds(values):
    vals = sorted(values)
    if len(vals) < 3:
        return None, None
    return vals[len(vals) // 3], vals[(2 * len(vals)) // 3]


def _bucket(value, lo, hi):
    if value is None or lo is None:
        return "unknown"
    if value < lo:
        return "low"
    if value < hi:
        return "mid"
    return "high"


def macd_overlap(bars, events):
    """MACD 与 RSI 背离的重叠率 + 分拆后的 T+1 前瞻收益。"""
    expected = {"div_bot": "底背离(看涨)", "div_top": "顶背离(看跌)"}
    closes_by_code = {code: [r["close"] for r in meta["rows"]] for code, meta in bars.items() if code != INDEX_CODE}
    out = {}
    for key in ("div_bot", "div_top"):
        evs = events.get(key, [])
        if not evs:
            out[key] = None
            continue
        for ev in evs:
            closes = closes_by_code.get(ev["code"], [])
            macd = macd_full(closes[: ev["t"] + 1]) if ev["t"] + 1 <= len(closes) else {}
            ev["macd_same"] = bool(macd and macd.get("divergence") == expected[key])
        overlap = sum(1 for ev in evs if ev.get("macd_same")) / len(evs) * 100
        rows = {}
        for nd in (5, 10, 20):
            same = [ev["rets_t1"][nd] for ev in evs if ev.get("macd_same") and nd in ev["rets_t1"]]
            only = [ev["rets_t1"][nd] for ev in evs if not ev.get("macd_same") and nd in ev["rets_t1"]]
            rows[nd] = {
                "same": _stats(same, "bull" if key == "div_bot" else "bear"),
                "only": _stats(only, "bull" if key == "div_bot" else "bear"),
            }
        out[key] = {"n": len(evs), "overlap": overlap, "by_hold": rows}
    return out


def volatility_tercile(bars, events):
    """底背离/趋势回调的 20 日波动三分位分层（T+1 10/20 日）。"""
    closes_by_code = {code: [r["close"] for r in meta["rows"]] for code, meta in bars.items() if code != INDEX_CODE}
    out = {}
    for key in ("div_bot", "trend_pullback"):
        evs = events.get(key, [])
        vols = []
        for ev in evs:
            vol = _vol20(closes_by_code.get(ev["code"], []), ev["t"])
            ev["vol20"] = vol
            if vol is not None:
                vols.append(vol)
        lo, hi = _tercile_bounds(vols)
        rows = {}
        for nd in (10, 20):
            groups = defaultdict(list)
            for ev in evs:
                if nd in ev["rets_t1"]:
                    groups[_bucket(ev.get("vol20"), lo, hi)].append(ev["rets_t1"][nd])
            rows[nd] = {g: _stats(v, "bull") for g, v in groups.items()}
        out[key] = {"n": len(evs), "low_bound": lo, "mid_bound": hi, "by_hold": rows}
    return out


def _edge_indices(values, threshold):
    """返回首次跌破 threshold 的索引（状态边沿触发）。"""
    out = []
    in_state = False
    for i, v in enumerate(values):
        if v is None:
            continue
        if not in_state and v < threshold:
            in_state = True
            out.append(i)
        elif in_state and v > threshold + 5:
            in_state = False
    return out


def adaptive_oos(bars, hold=10):
    """自适应分位阈值 vs 固定 30 的 T+1 前瞻收益 / 信号日重叠（H1/H2）。"""
    from config.rsi import get_rsi_config

    cfg = get_rsi_config()
    cfg["adaptive"] = {**cfg["adaptive"], "enabled": True}
    results = []
    for code, meta in bars.items():
        if code == INDEX_CODE:
            continue
        rows = meta["rows"]
        closes = [r["close"] for r in rows]
        opens = [r["open"] for r in rows]
        dates = [r["day"] for r in rows]
        rser = wilder_series(closes, 14)
        n = len(closes)
        fixed, adaptive = [], []
        for t in range(252, n):
            v = rser[t]
            if v is None or t + 1 >= n or t + hold >= n or opens[t + 1] <= 0:
                continue
            low, _high = rsi_adaptive_thresholds(closes[: t + 1], cfg)
            if v < 30:
                fixed.append(t)
            if v < low:
                adaptive.append(t)
        fset, aset = set(fixed), set(adaptive)
        overlap = len(fset & aset) / max(1, len(fset | aset)) * 100
        rows_out = {
            "code": code,
            "name": meta["name"],
            "fixed_n": len(fset),
            "adaptive_n": len(aset),
            "overlap": overlap,
        }
        for half, pred in (("H1", lambda d: d < SPLIT_DAY), ("H2", lambda d: d >= SPLIT_DAY), ("ALL", lambda d: True)):
            for label, idxs in (("fixed", sorted(fset)), ("adaptive", sorted(aset))):
                vals = [
                    (closes[t + hold] / opens[t + 1] - 1) * 100
                    for t in idxs
                    if pred(dates[t]) and t + hold < n and opens[t + 1] > 0
                ]
                rows_out[f"{half}_{label}"] = _stats(vals)
        results.append(rows_out)
    return results


def _rank(values):
    idx = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(idx):
        j = i
        while j + 1 < len(idx) and values[idx[j + 1]] == values[idx[i]]:
            j += 1
        avg = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[idx[k]] = avg
        i = j + 1
    return ranks


def _spearman(xs, ys):
    if len(xs) < 5:
        return None
    rx, ry = _rank(xs), _rank(ys)
    mx, my = _mean(rx), _mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else None


def rsi_ic(bars, hold=10, step=5):
    """RSI 截面 IC（Spearman）：高 RSI → 未来 T+1 N 日收益？H1/H2 分层。"""
    codes = [c for c in bars if c != INDEX_CODE]
    closes = {c: [r["close"] for r in bars[c]["rows"]] for c in codes}
    opens = {c: [r["open"] for r in bars[c]["rows"]] for c in codes}
    dates = {c: [r["day"] for r in bars[c]["rows"]] for c in codes}
    rsis = {c: wilder_series(closes[c], 14) for c in codes}
    idx_map = {c: {d: i for i, d in enumerate(dates[c])} for c in codes}
    calendar = max((dates[c] for c in codes), key=len)
    daily = []
    for t in range(252, len(calendar) - hold - 1, step):
        day = calendar[t]
        xs, ys, halves = [], [], []
        for c in codes:
            i = idx_map[c].get(day)
            if i is None or i < 252 or rsis[c][i] is None:
                continue
            if i + 1 + hold >= len(closes[c]) or opens[c][i + 1] <= 0:
                continue
            xs.append(rsis[c][i])
            ys.append((closes[c][i + hold] / opens[c][i + 1] - 1) * 100)
            halves.append("H1" if day < SPLIT_DAY else "H2")
        ic = _spearman(xs, ys)
        if ic is not None:
            daily.append({"day": day, "ic": ic, "half": halves[0] if halves else "", "n": len(xs)})
    if not daily:
        return None
    ics = [d["ic"] for d in daily]
    out = {
        "n_days": len(ics),
        "mean_ic": _mean(ics),
        "std_ic": statistics.stdev(ics) if len(ics) > 1 else 0.0,
        "icir": _mean(ics) / statistics.stdev(ics) if len(ics) > 1 and statistics.stdev(ics) else None,
        "positive_ratio": sum(1 for v in ics if v > 0) / len(ics),
    }
    for half in ("H1", "H2"):
        vals = [d["ic"] for d in daily if d["half"] == half]
        out[half] = _mean(vals) if vals else None
        out[f"{half}_n"] = len(vals)
    return out


def score_correlation(codes, hold=10):
    """评分门槛开/关的截面相关性（需联网；不改变磁盘配置）。"""
    import subprocess

    import technical.scoring as scoring

    orig = scoring.get_rsi_config
    cfg_off = json.loads(json.dumps(orig()))
    cfg_off["scoring"]["enabled"] = False
    cfg_on = json.loads(json.dumps(cfg_off))
    cfg_on["scoring"]["enabled"] = True
    rows, off, on = [], [], []
    try:
        scoring.get_rsi_config = lambda: cfg_on
        for code in codes:
            proc = subprocess.run(
                [sys.executable, str(PROJECT_ROOT / "scripts" / "technical.py"), code, "-j"],
                capture_output=True,
                text=True,
                timeout=90,
            )
            if proc.returncode != 0:
                continue
            try:
                data = json.loads(proc.stdout)
            except json.JSONDecodeError:
                continue
            features = data.get("features") or {}
            if not features.get("rsi"):
                continue
            score_on = scoring.composite_score(features, "普通股", "震荡")["score"]
            scoring.get_rsi_config = lambda: cfg_off
            score_off = scoring.composite_score(features, "普通股", "震荡")["score"]
            scoring.get_rsi_config = lambda: cfg_on
            rows.append({"code": code, "off": score_off, "on": score_on, "delta": score_on - score_off})
            off.append(score_off)
            on.append(score_on)
    finally:
        scoring.get_rsi_config = orig
    corr = None
    if len(off) >= 3:
        mo, mn = _mean(off), _mean(on)
        num = sum((a - mo) * (b - mn) for a, b in zip(off, on))
        den = math.sqrt(sum((a - mo) ** 2 for a in off) * sum((b - mn) ** 2 for b in on))
        corr = num / den if den else None
    return {"n": len(off), "corr": corr, "rows": rows}


def render_report(meta, overlap, vol, adaptive, score):
    lines = [
        "# RSI P2 剩余验证报告",
        "",
        f"> 生成时间：{meta['time']} · 数据：{meta['source']} · 口径：t 收盘确认、t+1 开盘入场、t+N 收盘出场",
        "",
        "## 1. MACD 与 RSI 背离重叠率",
        "",
    ]
    for key, name in (("div_bot", "底背离"), ("div_top", "顶背离")):
        item = overlap.get(key)
        if not item:
            lines.append(f"- {name}：无样本")
            continue
        lines.append(f"- {name}：n={item['n']}，与 MACD 同向背离重叠 **{item['overlap']:.1f}%**")
        for nd, groups in item["by_hold"].items():
            same, only = groups["same"], groups["only"]
            lines.append(
                f"  - {nd} 日：MACD 同向 n={_fmt(same and same['n'])} 胜率 {_fmt(same and same['win'])}%；"
                f"仅 RSI n={_fmt(only and only['n'])} 胜率 {_fmt(only and only['win'])}%"
            )
    lines += ["", "## 2. 波动三分位（20 日年化）", ""]
    for key, name in (("div_bot", "底背离"), ("trend_pullback", "趋势回调")):
        item = vol.get(key)
        if not item:
            lines.append(f"- {name}：无样本")
            continue
        lines.append(
            f"- {name}：n={item['n']}，low<{_fmt(item['low_bound'] * 100 if item['low_bound'] else None, '.0f')}%≤mid<{_fmt(item['mid_bound'] * 100 if item['mid_bound'] else None, '.0f')}%≤high"
        )
        for nd, groups in item["by_hold"].items():
            parts = [
                f"{g} 胜率 {_fmt(groups[g]['win']) if groups.get(g) else '-'}%(n={groups[g]['n'] if groups.get(g) else 0})"
                for g in ("low", "mid", "high")
            ]
            lines.append(f"  - {nd} 日：" + "；".join(parts))
    lines += ["", "## 3. 自适应分位阈值 OOS（T+1 10 日）", ""]
    lines.append("| 股票 | 固定 10d 胜率(n) | 自适应 10d 胜率(n) | 信号日重叠 | H1 固定/自适应 | H2 固定/自适应 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for r in adaptive:

        def cell(half, label):
            s = r.get(f"{half}_{label}")
            return f"{s['win']:.1f}%({s['n']})" if s else "-"

        lines.append(
            f"| {r['name']} | {cell('ALL','fixed')} | {cell('ALL','adaptive')} | {r['overlap']:.0f}% | "
            f"{cell('H1','fixed')}/{cell('H1','adaptive')} | {cell('H2','fixed')}/{cell('H2','adaptive')} |"
        )
    lines += ["", "## 4. RSI 截面 IC（Spearman，T+1 10 日）", ""]
    ic = meta.get("ic")
    if ic:
        lines.append(
            f"- 有效截面 {ic['n_days']} 个，平均 IC **{ic['mean_ic']:+.4f}**，ICIR {_fmt(ic['icir'])}，"
            f"IC>0 占比 {ic['positive_ratio']:.0%}；H1 {_fmt(ic['H1'])} / H2 {_fmt(ic['H2'])}"
        )
        lines.append(
            "- 解读：IC>0 偏向动量（高 RSI 后续更强），IC<0 偏向反转；当前值仅作校准参考，未接入 live overlay。"
        )
    else:
        lines.append("- 样本不足")
    lines += ["", "## 5. 评分门槛开/关相关性（截面）", ""]
    if score and score.get("n"):
        lines.append(f"- 样本 n={score['n']}，Pearson 相关系数 **{score['corr']:.4f}**（验收线 >0.98）")
        lines.append(
            f"- 平均分差 {_mean([r['delta'] for r in score['rows']]):+.2f}；最大绝对分差 {max(abs(r['delta']) for r in score['rows']):.2f}"
        )
        lines.append("- 明细：" + "，".join(f"{r['code']} {r['off']:.1f}→{r['on']:.1f}" for r in score["rows"]))
    else:
        lines.append("- 未运行（--no-score 或联网/取数失败）")
    lines += [
        "",
        "## 6. 局限",
        "",
        "- 评分相关性为当前截面代理，未覆盖 T+1 历史回测（评分门槛只影响个股技术分，不直接驱动策略回测）。",
        "- 自适应阈值为逐日 252 日分位，未做参数搜索；重叠率低说明它是另一套信号。",
        "- 波动三分位为事件层面分层，样本量有限（底背离 n≈70）。",
        "",
    ]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="RSI P2 剩余验证")
    ap.add_argument("--bars-json", default="", help="证据快照路径（必填，支持 .json.gz）")
    ap.add_argument("--out-md", default=None)
    ap.add_argument("--out-json", default=None)
    ap.add_argument("--no-score", action="store_true")
    args = ap.parse_args(argv)
    if not args.bars_json:
        print("[error] 必须提供 --bars-json；CI 自检请用 rsi_iteration.py --fixture", file=sys.stderr)
        return 2
    path = Path(args.bars_json)
    if not path.is_absolute():
        path = (PROJECT_ROOT / path) if not path.exists() else path
    try:
        bars = load_bars_offline(path)
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    index_rows = bars[INDEX_CODE]["rows"]
    env_by_date, _env_meta = replay_environment(index_rows)
    study = build_study(bars, env_by_date)
    events = study["events"]
    overlap = macd_overlap(bars, events)
    vol = volatility_tercile(bars, events)
    adaptive = adaptive_oos(bars)
    ic = rsi_ic(bars)
    score = None if args.no_score else score_correlation([code for code, _n, _i in POOL if code != INDEX_CODE][:10])
    meta = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "source": f"offline:{path.name}",
        "bars": len(bars),
        "ic": ic,
    }
    result = {"meta": meta, "overlap": overlap, "volatility": vol, "adaptive": adaptive, "ic": ic, "score": score}
    today = datetime.now().strftime("%Y-%m-%d")
    out_md = Path(args.out_md) if args.out_md else PROJECT_ROOT / "reports" / f"rsi-p2-validation-{today}.md"
    out_json = Path(args.out_json) if args.out_json else out_md.with_suffix(".json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_report(meta, overlap, vol, adaptive, score), encoding="utf-8")
    out_json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告：{out_md}")
    print(f"JSON：{out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
