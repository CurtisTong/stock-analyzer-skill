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
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rsi_event_study import INDEX_CODE, load_bars_offline, replay_environment  # noqa: E402
from rsi_evidence import EvidenceError, load_snapshot, resolve_path, sha256_file, snapshot_summary  # noqa: E402
from rsi_score_backtest import _metrics, _round_returns  # noqa: E402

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
    """保守判据：walk-forward 必须在验证段**同时**跑赢两个静态基线（收益更高、回撤不更差）。"""
    wf = summary.get("walk_forward") or {}
    if int(summary.get("n_windows") or 0) < MIN_WINDOWS or int(wf.get("rounds") or 0) < MIN_TEST_ROUNDS:
        return "insufficient", "windows_or_test_rounds_below_min"
    off = summary.get("always_off") or {}
    on = summary.get("always_on") or {}
    baseline = max((off, on), key=lambda item: float(item.get("total_return") or 0.0))
    if float(wf.get("total_return") or 0.0) > float(baseline.get("total_return") or 0.0) and float(
        wf.get("max_drawdown") or 0.0
    ) >= float(baseline.get("max_drawdown") or 0.0):
        return "pass", "wf_beats_best_static"
    return "fail", "wf_not_better_than_best_static"


def evaluate_pool(
    bars: dict[str, Any],
    env_by_date: dict[str, str],
    *,
    train_rounds: int = DEFAULT_TRAIN_ROUNDS,
    test_rounds: int = DEFAULT_TEST_ROUNDS,
    step_rounds: int = DEFAULT_STEP_ROUNDS,
    hold: int = DEFAULT_HOLD,
    top: int = DEFAULT_TOP,
) -> dict[str, Any]:
    """单池 walk-forward：一次跑全窗口两臂，再按日期切片做滚动选择（无前视）。"""
    rounds_off = _round_returns(bars, env_by_date, hold, top, enabled=False)
    rounds_on = _round_returns(bars, env_by_date, hold, top, enabled=True)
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
    }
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
    return {
        "snapshot": p.name,
        "sha256": sha256_file(p),
        "universe_fingerprint": _universe_fingerprint(codes),
        "n_stocks": summary["n_stocks"],
        "n_bars": summary["n_bars"],
        "date_range": summary["date_range"],
    }


def run_walk_forward(
    snapshot_paths: list[str | Path],
    *,
    train_rounds: int = DEFAULT_TRAIN_ROUNDS,
    test_rounds: int = DEFAULT_TEST_ROUNDS,
    step_rounds: int = DEFAULT_STEP_ROUNDS,
    hold: int = DEFAULT_HOLD,
    top: int = DEFAULT_TOP,
) -> dict[str, Any]:
    """多池 walk-forward：每池独立滚动；顶层要求每个池都 pass（与多池 OOS 立场一致）。"""
    if not snapshot_paths:
        raise EvidenceError("walk-forward 至少需要 1 个证据快照")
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
        "> 口径：t 日收盘确认 → t+1 开盘入场；每轮按 hold 日再平衡；0.2% 往返成本；",
        "> 选择规则只看训练段，验证段只做评估；验证段之间不重叠。",
        "",
    ]
    for pool in result["pools"]:
        meta = pool["meta"]
        lines += [
            f"## {meta['snapshot']}",
            "",
            f"- sha256：`{meta['sha256']}` · 宇宙指纹：`{meta['universe_fingerprint']}` · "
            f"{meta['n_stocks']} 股 × {meta['n_bars']} 根（{meta['date_range']}）",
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
            "",
        ]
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
