#!/usr/bin/env python3
"""RSI 评分门槛分项消融（T+1 评分驱动回测）。

背景：整套 `rsi.scoring.enabled=true` 在整改后复跑劣化（收益/回撤、相关 <0.98）。
本脚本把门槛拆成 5 个可单独开关的组件，在同一快照/参数下逐项对照：
  low_vol_zero / strong_env_zero / downtrend_penalty / divergence_bonus / trend_pullback_bonus
目的：判断"整套有害"是某一个组件导致，还是所有组件都无增量，为 opt-in 提供依据。

用法:
  PYTHONPATH=scripts:. python3 scripts/rsi_gate_ablation.py \
    --bars-json reports/rsi-bars-2026-11-30.json --hold 10 --top 5
输出:
  reports/rsi-gate-ablation-<YYYY-MM-DD>.md / .json
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rsi_event_study import INDEX_CODE, load_bars_offline, replay_environment  # noqa: E402
from rsi_evidence import EvidenceError  # noqa: E402
from rsi_score_backtest import DEFAULT_COST, WARMUP, _metrics, _pearson, _round_returns  # noqa: E402
from config.rsi import get_rsi_config  # noqa: E402

BASE_OFF = {
    "low_vol_zero": False,
    "strong_env_zero": False,
    "downtrend_penalty": 1.0,
    "divergence_bonus": 0.0,
    "trend_pullback_bonus": 0.0,
}
COMPONENTS = [
    ("neutral", "仅启用门槛框架（所有组件关闭）", {}),
    ("low_vol", "低波股超卖归零", {"low_vol_zero": True}),
    ("strong_env", "强势/亢奋市超卖归零", {"strong_env_zero": True}),
    ("downtrend", "MA 空头排列 ×0.6", {"downtrend_penalty": 0.6}),
    ("divergence", "底背离 +2", {"divergence_bonus": 2.0}),
    ("trend_pullback", "趋势回调 +2", {"trend_pullback_bonus": 2.0}),
    (
        "all",
        "全部组件（当前 opt-in 配置）",
        {
            k: v
            for k, v in {
                "low_vol_zero": True,
                "strong_env_zero": True,
                "downtrend_penalty": 0.6,
                "divergence_bonus": 2.0,
                "trend_pullback_bonus": 2.0,
            }.items()
        },
    ),
]


def _arm(base_cfg, overrides):
    cfg = deepcopy(base_cfg)
    cfg.setdefault("scoring", {})
    cfg["scoring"].update(BASE_OFF)
    cfg["scoring"]["enabled"] = True
    cfg["scoring"].update(overrides)
    return cfg


def main(argv=None):
    ap = argparse.ArgumentParser(description="RSI 评分门槛分项消融")
    ap.add_argument("--bars-json", default="", help="证据快照路径（必填，支持 .json.gz）")
    ap.add_argument("--hold", type=int, default=10)
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--cost", type=float, default=DEFAULT_COST, help="往返交易成本（小数，默认 0.002 = 0.2%%）")
    ap.add_argument("--warmup", type=int, default=WARMUP, help="指标预热根数（默认 70）")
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
    path = Path(args.bars_json)
    if not path.is_absolute():
        path = (PROJECT_ROOT / path) if not path.exists() else path
    try:
        bars = load_bars_offline(path)
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2
    env_by_date, _ = replay_environment(bars[INDEX_CODE]["rows"])
    base_cfg = get_rsi_config()

    rounds_off = _round_returns(
        bars, env_by_date, args.hold, args.top, enabled=False, cost=args.cost, warmup=args.warmup
    )
    off_m = _metrics(rounds_off)
    off_scores = [p["score"] for r in rounds_off for p in r["picks"]]
    results = [("off", "门槛关（legacy）", off_m, None)]
    for key, label, overrides in COMPONENTS:
        rounds = _round_returns(
            bars,
            env_by_date,
            args.hold,
            args.top,
            enabled=True,
            cfg_on=_arm(base_cfg, overrides),
            cost=args.cost,
            warmup=args.warmup,
        )
        metrics = _metrics(rounds)
        scores = [p["score"] for r in rounds for p in r["picks"]]
        corr = _pearson(off_scores, scores) if len(off_scores) == len(scores) and len(scores) >= 3 else None
        results.append((key, label, metrics, corr))

    lines = [
        "# RSI 评分门槛分项消融（T+1 评分驱动回测）",
        "",
        f"> 生成：{datetime.now().isoformat(timespec='seconds')} · 快照：`{path.name}` · hold {args.hold} / top {args.top} / "
        f"成本 {args.cost * 100:.2f}% / 预热 {args.warmup} 根",
        "> 口径：t 收盘算分 → t+1 开盘买入 → t+H 收盘卖出；门槛关为 baseline，各组件与 neutral 对照。",
        "",
        "| 实验 | 组件 | 总收益 | 逐轮均值 | 胜率 | 最大回撤 | vs 关收益 | 评分相关 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key, label, m, corr in results:
        delta = (m.get("total_return", 0) - off_m.get("total_return", 0)) if key != "off" else 0
        lines.append(
            f"| {key} | {label} | {m.get('total_return', 0):+.2f}% | {m.get('avg_return', 0):+.2f}% | "
            f"{m.get('win_rate', 0):.1f}% | {m.get('max_drawdown', 0):.2f}% | {delta:+.2f}pp | "
            f"{corr:.4f} |"
            if corr is not None
            else f"| {key} | {label} | {m.get('total_return', 0):+.2f}% | {m.get('avg_return', 0):+.2f}% | "
            f"{m.get('win_rate', 0):.1f}% | {m.get('max_drawdown', 0):.2f}% | {delta:+.2f}pp | - |"
        )
    lines += [
        "",
        "## 判读",
        "",
        "- 与 `off` 比：只有**收益不降且回撤不劣化、评分相关 >0.98** 的组件才具备单独开启资格；",
        "- `neutral` 用于区分“门槛框架本身的极端区/超买归零”与“可开关组件”的影响；",
        "- 本消融是技术评分驱动、等权 top-N、33 股样本，未做行业中性；结论仅作 opt-in 决策参考。",
        "",
    ]
    today = datetime.now().strftime("%Y-%m-%d")
    out_md = Path(args.out_md) if args.out_md else PROJECT_ROOT / "reports" / f"rsi-gate-ablation-{today}.md"
    out_json = Path(args.out_json) if args.out_json else out_md.with_suffix(".json")
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines), encoding="utf-8")
    out_json.write_text(
        json.dumps(
            {
                "meta": {
                    "time": datetime.now().isoformat(timespec="seconds"),
                    "bars": path.name,
                    "hold": args.hold,
                    "top": args.top,
                    "cost": args.cost,
                    "warmup": args.warmup,
                },
                "results": [
                    {"key": key, "label": label, "metrics": m, "score_corr": corr} for key, label, m, corr in results
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"报告：{out_md}")
    for key, _label, m, corr in results:
        print(key, {k: round(v, 2) if isinstance(v, float) else v for k, v in m.items()}, "corr", corr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
