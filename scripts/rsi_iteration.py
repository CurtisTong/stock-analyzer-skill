"""RSI 自我迭代驱动：一条命令重跑证据 → 产出决策 → 校验配置/记录是否漂移。

它把此前分散在 4 个研究脚本里的步骤收成一条闭环：

    snapshot(sha256) → 事件研究(§8.5) → 评分门槛对照(§7.3) → decision(record)
        → 与 rsi.yaml 的 applied 配置对账 → --check 在 CI/提交前阻断漂移

设计约束：
- **不会自动改默认配置**。通过/失败只产出 recommendation；改 `rsi.yaml` 必须人工提交，
  然后 `--update-record` 记录 applied，`--check` 才继续通过。
- **单池不得直接改默认**：`--require-oos` 默认开启；单池即使过线也只给
  `hold_for_oos`，避免重蹈「5 只样本内拟合」覆辙。
- **真实行情不随仓库分发**（数据源协议），CI 用 `--fixture` 的确定性合成快照；
  真实证据用 `rsi_evidence.py pack` 外置交付，记录里带 sha256。

用法：
  # CI / 干净克隆：用合成 fixture 自检（不联网，不需要真实快照）
  python3 scripts/rsi_iteration.py --fixture --out-md /tmp/rsi.md --out-json /tmp/rsi.json

  # 用真实证据重跑并更新决策记录（人工确认后才改 rsi.yaml）
  python3 scripts/rsi_iteration.py --bars-json reports/rsi-bars-2026-11-30.json \\
      --sha256 <sha256> --update-record docs/design/rsi-decision.json

  # 提交前 / CI：只校验记录与实际配置一致；带快照则连同证据一起复核
  python3 scripts/rsi_iteration.py --check
  python3 scripts/rsi_iteration.py --check --bars-json <snapshot> --strict
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from config.rsi import get_rsi_config  # noqa: E402
from rsi_event_study import (  # noqa: E402
    INDEX_CODE,
    _CTX,
    analyze,
    build_study,
    judge_acceptance,
    load_bars_offline,
    replay_environment,
)
from rsi_evidence import (  # noqa: E402
    EvidenceError,
    build_manifest,
    load_snapshot,
    resolve_path,
    sha256_file,
    snapshot_summary,
)
from rsi_score_backtest import _metrics, _pearson, _round_returns  # noqa: E402

RECORD_SCHEMA_VERSION = 1
DEFAULT_RECORD = PROJECT_ROOT / "docs" / "design" / "rsi-decision.json"
DEFAULT_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "rsi" / "synthetic_bars.json.gz"

# acceptance key -> record key
_HYPOTHESIS_KEYS = ("div_bot", "trend_pullback", "os30", "ob70", "mp_all_low", "div_top")


def _git_info() -> dict[str, Any]:
    def _run(args: list[str]) -> str:
        try:
            return subprocess.run(
                ["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, check=False, timeout=10
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    commit = _run(["rev-parse", "--short", "HEAD"])
    dirty = bool(_run(["status", "--porcelain"]))
    return {"commit": commit or "unknown", "dirty": dirty}


def _num(value: Any, nd: int = 4) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
        return None
    return round(value, nd) if isinstance(value, float) else value


def _pct(value: Any) -> str:
    if value is None:
        return "—"
    return f"{value:+.1f}pp"


def _status_text(status: str) -> str:
    return {"pass": "通过", "fail": "未通过", "insufficient": "样本不足", "no_data": "无事件"}.get(status, status)


def _mode_for(row: dict[str, Any]) -> str:
    key, status = row["key"], row["status"]
    if key == "div_bot":
        return "auxiliary" if status == "pass" else "display_only"
    if key == "trend_pullback":
        return "entry_filter_candidate" if status == "pass" else "display_only"
    if key == "os30":
        return "recheck_required" if status == "pass" else "confirm_only"
    if key == "ob70":
        return "recheck_required" if status == "pass" else "no_mid_term_sell"
    if key == "div_top":
        return "risk_hint_only"
    return "context_only"


def _score_gate(bars: dict[str, Any], env_by_date: dict[str, str], *, hold: int, top: int) -> dict[str, Any]:
    """跑评分门槛关/开两臂；返回可写入决策记录的对照结果。"""
    rounds_off = _round_returns(bars, env_by_date, hold, top, enabled=False)
    rounds_on = _round_returns(bars, env_by_date, hold, top, enabled=True)
    off = _metrics(rounds_off)
    on = _metrics(rounds_on)
    xs = [p["score"] for r in rounds_off for p in r["picks"]]
    ys = [p["score"] for r in rounds_on for p in r["picks"]]
    corr = _pearson(xs, ys) if len(xs) == len(ys) and len(xs) >= 3 else None
    rounds = int(off.get("rounds", 0) or 0)
    if rounds < 20 or corr is None:
        status = "insufficient"
    else:
        improved = (
            corr > 0.98
            and float(on.get("total_return", 0.0)) >= float(off.get("total_return", 0.0))
            and float(on.get("max_drawdown", 0.0)) >= float(off.get("max_drawdown", 0.0))
        )
        status = "pass" if improved else "fail"
    return {
        "status": status,
        "hold": hold,
        "top": top,
        "rounds": rounds,
        "score_corr": _num(corr),
        "off": {
            "total_return": _num(off.get("total_return")),
            "max_drawdown": _num(off.get("max_drawdown")),
            "win_rate": _num(off.get("win_rate")),
        },
        "on": {
            "total_return": _num(on.get("total_return")),
            "max_drawdown": _num(on.get("max_drawdown")),
            "win_rate": _num(on.get("win_rate")),
        },
        "arms_identical": bool(rounds_off and rounds_off == rounds_on),
    }


def _build_hypotheses(acceptance: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    q_map = {(r["key"], r["nd"]): r.get("q") for r in result["primary"]}
    out: dict[str, Any] = {}
    for row in acceptance:
        key = row["key"]
        if key not in _HYPOTHESIS_KEYS:
            continue
        t1 = row.get("t1") or {}
        h1 = row.get("h1") or {}
        h2 = row.get("h2") or {}
        out[key] = {
            "label": row["hypothesis"],
            "nd": row["nd"],
            "status": row["status"],
            "reason": row["reason"],
            "n": t1.get("n"),
            "excess_pp": _num(t1.get("excess")),
            "q": _num(q_map.get((key, row["nd"]))),
            "h1_pp": _num(h1.get("excess")),
            "h2_pp": _num(h2.get("excess")),
            "mode": _mode_for(row),
            "criterion": row["criterion"],
        }
    return out


def _applied() -> dict[str, Any]:
    cfg = get_rsi_config()
    return {
        "scoring_enabled": bool((cfg.get("scoring") or {}).get("enabled", False)),
        "adaptive_enabled": bool((cfg.get("adaptive") or {}).get("enabled", False)),
    }


def run_evidence(
    snapshot_path: str | Path,
    *,
    hold: tuple[int, ...] = (1, 3, 5, 10, 20),
    warmup: int = 70,
    split_day: str = "2025-08-01",
    score_hold: int = 10,
    score_top: int = 5,
    skip_score: bool = False,
    source: str = "external-snapshot",
    bundled: bool = False,
    expected_sha256: str = "",
    require_oos: bool = True,
) -> dict[str, Any]:
    """跑一次完整证据链并返回决策记录（不写文件）。"""
    p = resolve_path(snapshot_path)
    if not p.is_file():
        raise EvidenceError(
            f"证据快照不存在：{p}\n"
            "  真实快照：python3 scripts/rsi_event_study.py --datalen 800 --dump-bars <path>\n"
            "  CI 自检：python3 scripts/rsi_iteration.py --fixture"
        )
    if expected_sha256:
        actual = sha256_file(p)
        if actual != expected_sha256.lower():
            raise EvidenceError(f"快照 sha256 不匹配：expected={expected_sha256.lower()} actual={actual}")
    payload = load_snapshot(p)
    bars = load_bars_offline(p)
    if not bars:
        raise EvidenceError(f"快照清洗后没有可用标的：{p}")
    if INDEX_CODE not in bars:
        raise EvidenceError(f"快照缺少指数 {INDEX_CODE}，无法做环境分层：{p}")
    summary = snapshot_summary(payload)

    env_by_date, env_meta = replay_environment(bars[INDEX_CODE]["rows"])
    study = build_study(bars, env_by_date, warmup=warmup, hold=hold, split_day=split_day)
    _CTX["base"] = study["base"]
    result = analyze(study, hold, split_day)
    acceptance = judge_acceptance(result)
    halves = {ev["half"] for evs in study["events"].values() for ev in evs}
    split_warning = ""
    if halves and ("H1" not in halves or "H2" not in halves):
        split_warning = f"H1/H2 有一侧无事件（halves={sorted(halves)}）"
    elif not halves:
        split_warning = "样本内没有任何事件"

    score = (
        {"status": "skipped", "reason": "skip_score"}
        if skip_score
        else _score_gate(bars, env_by_date, hold=score_hold, top=score_top)
    )
    hypotheses = _build_hypotheses(acceptance, result)

    if skip_score:
        scoring_recommendation = "not_evaluated"
    elif score.get("status") == "pass":
        scoring_recommendation = "hold_for_oos" if require_oos else "enable_candidate"
    elif score.get("status") == "insufficient":
        scoring_recommendation = "keep_disabled"
    else:
        scoring_recommendation = "keep_disabled"
    applied = _applied()
    pending_action = bool(scoring_recommendation == "enable_candidate" and not applied["scoring_enabled"])

    manifest = build_manifest(payload, source=source, snapshot_path=p)
    manifest.update(
        {
            "bundled": bundled,
            "artifact_status": "bundled" if bundled else "external-not-bundled",
            "params": {
                "warmup": warmup,
                "hold": list(hold),
                "split_day": split_day,
                "score_hold": score_hold,
                "score_top": score_top,
                "n_pools": 1,
                "require_oos": require_oos,
            },
        }
    )
    record: dict[str, Any] = {
        "schema_version": RECORD_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": "scripts/rsi_iteration.py",
        "git": _git_info(),
        "evidence": {
            **manifest,
            "n_stocks": summary["n_stocks"],
            "n_bars": summary["n_bars"],
            "date_range": summary["date_range"],
            "split_warning": split_warning,
            "env": {k: v for k, v in env_meta.items() if k in ("impl", "days", "index_range")},
        },
        "hypotheses": hypotheses,
        "scoring_gate": {**score, "recommendation": scoring_recommendation},
        "adaptive": {
            "status": "not_evaluated",
            "recommendation": "keep_disabled",
            "reason": "adaptive 需要独立 OOS；当前事件层仍固定 30/70",
        },
        "applied": applied,
        "recommendations": {
            "scoring_enabled": scoring_recommendation,
            "trend_pullback": hypotheses.get("trend_pullback", {}).get("mode", "display_only"),
            "bottom_divergence": hypotheses.get("div_bot", {}).get("mode", "display_only"),
            "adaptive_enabled": "keep_disabled",
        },
        "pending_action": pending_action,
        "notes": [
            "单池证据不得直接改默认；升级默认需 §8.4 的 ≥2 池 OOS。",
            "真实行情快照不随仓库分发；用 scripts/rsi_evidence.py pack 交付外部 evidence pack。",
        ],
    }
    return record


def _aggregate_status(statuses: list[str]) -> str:
    """多池聚合：全部 pass 才 pass；任一 insufficient/no_data/skipped → insufficient。"""
    clean = [s for s in statuses if s]
    if not clean:
        return "no_data"
    if all(s == "pass" for s in clean):
        return "pass"
    if any(s in {"insufficient", "no_data", "skipped"} for s in clean):
        return "insufficient"
    return "fail"


def _weighted_excess(members: list[dict[str, Any]]) -> float | None:
    den = sum(int(m.get("n") or 0) for m in members)
    if den <= 0:
        return None
    num = sum(float(m.get("excess_pp") or 0.0) * int(m.get("n") or 0) for m in members)
    return _num(num / den)


def run_pools(
    snapshot_paths: list[str | Path],
    *,
    hold: tuple[int, ...] = (1, 3, 5, 10, 20),
    warmup: int = 70,
    split_day: str = "2025-08-01",
    score_hold: int = 10,
    score_top: int = 5,
    skip_score: bool = False,
    require_oos: bool = True,
) -> dict[str, Any]:
    """跑 ≥2 个独立证据池并聚合为一条决策记录。

    - 每个池独立跑完整事件研究 + 评分门槛；
    - 假设仅在**所有池** pass 时聚合为 pass；任一池 insufficient → insufficient；
    - 两池（≥2）全部 pass 时评分门槛才给 `enable_candidate`（仍需人工改配置）；
    - 单池仍只给 `hold_for_oos`，与 run_evidence 的单池语义一致。
    """
    paths = [Path(p) for p in snapshot_paths]
    if not paths:
        raise EvidenceError("多池验证至少需要 1 个快照")
    records = [
        run_evidence(
            p,
            hold=hold,
            warmup=warmup,
            split_day=split_day,
            score_hold=score_hold,
            score_top=score_top,
            skip_score=skip_score,
            source="multi-pool-member",
            bundled=_is_bundled(p),
            require_oos=require_oos,
        )
        for p in paths
    ]
    n_pools = len(records)
    pool_evidence: list[dict[str, Any]] = []
    for i, rec in enumerate(records):
        ev = dict(rec["evidence"])
        ev["pool"] = f"pool-{i + 1}"
        pool_evidence.append(ev)

    combined_sha = hashlib.sha256("|".join(str(p.get("sha256", "")) for p in pool_evidence).encode()).hexdigest()
    dates = [d for p in pool_evidence for d in (p.get("date_range") or []) if d]
    params = dict(pool_evidence[0].get("params") or {})
    params["n_pools"] = n_pools
    evidence: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "multi-pool" if not all(p.get("bundled") for p in pool_evidence) else "synthetic-multi-pool",
        "n_pools": n_pools,
        "pools": pool_evidence,
        "sha256": combined_sha,
        "n_stocks": sum(int(p.get("n_stocks") or 0) for p in pool_evidence),
        "n_bars": sum(int(p.get("n_bars") or 0) for p in pool_evidence),
        "n_bars_total": sum(int(p.get("n_bars_total") or 0) for p in pool_evidence),
        "date_range": [min(dates), max(dates)] if dates else [],
        "artifact_status": "bundled" if all(p.get("bundled") for p in pool_evidence) else "external-not-bundled",
        "bundled": all(bool(p.get("bundled")) for p in pool_evidence),
        "params": params,
        "split_warning": "；".join(str(p.get("split_warning")) for p in pool_evidence if p.get("split_warning")),
        "env": pool_evidence[0].get("env") or {},
    }

    hypotheses: dict[str, Any] = {}
    for key in _HYPOTHESIS_KEYS:
        members: list[dict[str, Any]] = []
        labels: list[str] = []
        for rec in records:
            h = rec["hypotheses"].get(key)
            if not h:
                continue
            labels.append(str(h.get("label") or key))
            members.append(
                {
                    "snapshot": rec["evidence"].get("snapshot"),
                    "status": h.get("status"),
                    "mode": h.get("mode"),
                    "n": h.get("n"),
                    "excess_pp": h.get("excess_pp"),
                    "q": h.get("q"),
                }
            )
        if not members:
            continue
        status = _aggregate_status([str(m["status"]) for m in members])
        hypotheses[key] = {
            "label": labels[0] if labels else key,
            "nd": 10 if key != "trend_pullback" else 20,
            "status": status,
            "reason": "all_pools_pass" if status == "pass" else "not_all_pools_pass",
            "n": sum(int(m.get("n") or 0) for m in members),
            "excess_pp": _weighted_excess(members),
            "q": None,
            "h1_pp": None,
            "h2_pp": None,
            "mode": _mode_for({"key": key, "status": status}),
            "criterion": "多池聚合；全部池通过才升级",
            "n_pools": n_pools,
            "pools": members,
        }

    score_records = [rec["scoring_gate"] for rec in records]
    score_statuses = [str(s.get("status")) for s in score_records]
    score_status = _aggregate_status(score_statuses)
    if skip_score:
        score_recommendation = "not_evaluated"
    elif score_status == "pass":
        score_recommendation = (
            "enable_candidate" if n_pools >= 2 else ("hold_for_oos" if require_oos else "enable_candidate")
        )
    else:
        score_recommendation = "keep_disabled"
    scoring_gate: dict[str, Any] = {
        "status": score_status,
        "recommendation": score_recommendation,
        "n_pools": n_pools,
        "hold": score_hold,
        "top": score_top,
        "pools": [
            {
                "snapshot": rec["evidence"].get("snapshot"),
                "status": s.get("status"),
                "rounds": s.get("rounds"),
                "score_corr": s.get("score_corr"),
                "off": s.get("off"),
                "on": s.get("on"),
            }
            for rec, s in zip(records, score_records)
        ],
    }
    if n_pools == 1:
        first = score_records[0]
        for k in ("score_corr", "off", "on", "rounds", "arms_identical"):
            scoring_gate[k] = first.get(k)
    else:
        scoring_gate["score_corr"] = None
        scoring_gate["off"] = None
        scoring_gate["on"] = None

    applied = _applied()
    pending_action = bool(score_recommendation == "enable_candidate" and not applied["scoring_enabled"])
    record: dict[str, Any] = {
        "schema_version": RECORD_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": "scripts/rsi_iteration.py",
        "git": _git_info(),
        "evidence": evidence,
        "hypotheses": hypotheses,
        "scoring_gate": scoring_gate,
        "adaptive": {
            "status": "not_evaluated",
            "recommendation": "keep_disabled",
            "reason": "adaptive 需要独立 OOS；当前事件层仍固定 30/70",
        },
        "applied": applied,
        "recommendations": {
            "scoring_enabled": score_recommendation,
            "trend_pullback": hypotheses.get("trend_pullback", {}).get("mode", "display_only"),
            "bottom_divergence": hypotheses.get("div_bot", {}).get("mode", "display_only"),
            "adaptive_enabled": "keep_disabled",
        },
        "pending_action": pending_action,
        "pool_results": {
            f"pool-{i + 1}": {
                "snapshot": rec["evidence"].get("snapshot"),
                "sha256": rec["evidence"].get("sha256"),
                "hypotheses": {
                    k: {"status": v.get("status"), "mode": v.get("mode")} for k, v in rec["hypotheses"].items()
                },
                "scoring_gate": {"status": rec["scoring_gate"].get("status")},
            }
            for i, rec in enumerate(records)
        },
        "notes": [
            f"多池验证：{n_pools} 个独立快照；全部 pass 才升级。",
            "单池/多池都不会自动改 rsi.yaml；人工确认后 --update-record 并提交配置。",
            "真实行情快照不随仓库分发；用 scripts/rsi_evidence.py pack 交付外部 evidence pack。",
        ],
    }
    return record


def _fmt_evidence(record: dict[str, Any]) -> list[str]:
    ev = record["evidence"]
    pools = ev.get("pools") or []
    if len(pools) > 1:
        lines = [
            f"- 来源：`{ev.get('source')}` · 证据池：**{ev.get('n_pools')} 个**",
            f"- 聚合 sha256：`{ev.get('sha256', '—')}`",
            f"- 合计样本：{ev.get('n_stocks')} 股 × {ev.get('n_bars')} 根（{ev.get('date_range')}）",
            f"- 产物位置：**{ev.get('artifact_status')}**（bundled={ev.get('bundled')}）",
        ]
        for i, pool in enumerate(pools, 1):
            lines.append(
                f"- pool-{i}：`{pool.get('snapshot')}` · sha256 `{pool.get('sha256')}` · "
                f"{pool.get('n_stocks')} 股 × {pool.get('n_bars')} 根"
            )
        return lines
    return [
        f"- 来源：`{ev.get('source')}` · 文件：`{ev.get('snapshot', '—')}`",
        f"- sha256：`{ev.get('sha256', '—')}`",
        f"- 样本：{ev.get('n_stocks')} 股 × {ev.get('n_bars')} 根（{ev.get('date_range')}）",
        f"- 产物位置：**{ev.get('artifact_status')}**（bundled={ev.get('bundled')}）",
    ]


def _reproduce_command(record: dict[str, Any]) -> str:
    pools = record["evidence"].get("pools") or []

    def _path(pool: dict[str, Any]) -> str:
        name = str(pool.get("snapshot") or "<snapshot>")
        prefix = "tests/fixtures/rsi" if pool.get("bundled") else "<artifact>"
        return f"{prefix}/{name}"

    if len(pools) > 1:
        args = " ".join(f"--bars-json {_path(p)}" for p in pools)
        return f"python3 scripts/rsi_iteration.py {args} --check --strict"
    extra = ""
    snapshot = record["evidence"].get("snapshot")
    sha = record["evidence"].get("sha256")
    if snapshot:
        prefix = "tests/fixtures/rsi" if record["evidence"].get("bundled") else "<artifact>"
        extra += f" --bars-json {prefix}/{snapshot}"
    if sha:
        extra += f" --sha256 {sha}"
    return f"python3 scripts/rsi_iteration.py{extra} --check --strict"


def render_markdown(record: dict[str, Any]) -> str:
    hyps = record["hypotheses"]
    score = record["scoring_gate"]
    lines = [
        "# RSI 自我迭代决策记录",
        "",
        f"> 生成：{record['generated_at']} · 代码：`{record['git']['commit']}`"
        f"{'（工作区有未提交改动）' if record['git'].get('dirty') else ''}",
        "> 口径：t 日收盘确认 → t+1 开盘入场；"
        + (
            "多池全部通过才升级（§8.4）。"
            if record["evidence"].get("n_pools", 1) > 1
            else "单池证据不直接改默认（§8.4）。"
        ),
        "",
        "## 证据",
        "",
        *_fmt_evidence(record),
        "",
        "## 验收结论",
        "",
        "| 假设 | 状态 | n | 超额 | q | 决策模式 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for key in _HYPOTHESIS_KEYS:
        h = hyps.get(key)
        if not h:
            continue
        lines.append(
            f"| {h['label']} | {_status_text(h['status'])} | {h.get('n', '—')} | "
            f"{_pct(h.get('excess_pp'))} | {h.get('q') if h.get('q') is not None else '—'} | `{h['mode']}` |"
        )
    if record["evidence"].get("n_pools", 1) > 1:
        lines += ["", "### 分池明细", ""]
        for i, pool in enumerate(record["evidence"].get("pools") or [], 1):
            lines.append(
                f"- **pool-{i}** `{pool.get('snapshot')}`：{pool.get('n_stocks')} 股 × {pool.get('n_bars')} 根"
            )
        for key in _HYPOTHESIS_KEYS:
            h = hyps.get(key)
            if not h or not h.get("pools"):
                continue
            detail = "；".join(f"pool-{i + 1}={m.get('status')}" for i, m in enumerate(h["pools"]))
            lines.append(f"- `{key}`：{detail}")

    lines += [
        "",
        "## 评分门槛（§7.3）",
        "",
        f"- 状态：**{_status_text(score.get('status', 'insufficient'))}**；hold={score.get('hold')} / top={score.get('top')}",
    ]
    if record["evidence"].get("n_pools", 1) > 1:
        for i, pool in enumerate(score.get("pools") or [], 1):
            lines.append(
                f"- pool-{i} `{pool.get('snapshot')}`：{_status_text(str(pool.get('status')))}；"
                f"相关={pool.get('score_corr')}；关={pool.get('off')}；开={pool.get('on')}"
            )
    else:
        lines += [
            f"- 评分相关：`{score.get('score_corr')}`；两臂相同：`{score.get('arms_identical')}`",
            f"- 门槛关：总收益 {score.get('off', {}).get('total_return')}% / 回撤 {score.get('off', {}).get('max_drawdown')}%",
            f"- 门槛开：总收益 {score.get('on', {}).get('total_return')}% / 回撤 {score.get('on', {}).get('max_drawdown')}%",
        ]
    lines += [
        f"- 建议：`{score.get('recommendation')}`",
        "",
        "## 决策与配置",
        "",
        f"- 记录 applied：`{json.dumps(record['applied'], ensure_ascii=False)}`",
        f"- 待执行动作：`{record['pending_action']}`",
        f"- 建议：`{json.dumps(record['recommendations'], ensure_ascii=False)}`",
        "",
        "## 复跑",
        "",
        "```bash",
        _reproduce_command(record),
        "```",
        "",
    ]
    if record["evidence"].get("split_warning"):
        lines.insert(6, f"> ⚠️ {record['evidence']['split_warning']}")
        lines.insert(7, "")
    return "\n".join(lines)


def _record_problems(record: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(record, dict):
        return ["决策记录不是 JSON 对象"]
    if record.get("schema_version") != RECORD_SCHEMA_VERSION:
        problems.append(f"schema_version={record.get('schema_version')!r}，期望 {RECORD_SCHEMA_VERSION}")
    if not isinstance(record.get("applied"), dict):
        problems.append("缺少 applied 配置快照")
    if not isinstance(record.get("hypotheses"), dict) or not record["hypotheses"]:
        problems.append("缺少 hypotheses")
    if not isinstance(record.get("scoring_gate"), dict):
        problems.append("缺少 scoring_gate")
    return problems


def check_record(
    record: dict[str, Any],
    *,
    snapshot_path: str | Path | list[str | Path] | None = None,
    strict: bool = False,
    hold: tuple[int, ...] = (1, 3, 5, 10, 20),
    warmup: int = 70,
    split_day: str = "2025-08-01",
    score_hold: int = 10,
    score_top: int = 5,
    skip_score: bool = False,
) -> tuple[list[str], list[str]]:
    """返回 (errors, warnings)。errors 非空即 exit 1。"""
    errors = _record_problems(record)
    warnings: list[str] = []
    current = _applied()
    applied = record.get("applied") or {}
    for key, value in current.items():
        if applied.get(key) != value:
            errors.append(f"applied.{key} 漂移：record={applied.get(key)!r} current={value!r}")
    if snapshot_path is None:
        if strict:
            errors.append("--strict 需要提供 --bars-json/--fixture 以重新验证证据")
        else:
            warnings.append("未提供证据快照：仅校验 record↔rsi.yaml；证据未重跑（用 --strict 强制）")
        return errors, warnings

    paths = [snapshot_path] if isinstance(snapshot_path, (str, Path)) else list(snapshot_path)
    record_pools = (record.get("evidence") or {}).get("pools") or []
    record_n = int((record.get("evidence") or {}).get("n_pools") or len(record_pools) or 1)
    if len(paths) != record_n:
        errors.append(f"证据池数量不一致：record={record_n} provided={len(paths)}")
        return errors, warnings

    require_oos = bool(((record.get("evidence") or {}).get("params") or {}).get("require_oos", True))
    if len(paths) == 1 and record_n == 1:
        fresh = run_evidence(
            paths[0],
            hold=hold,
            warmup=warmup,
            split_day=split_day,
            score_hold=score_hold,
            score_top=score_top,
            skip_score=skip_score,
            source="check-rerun",
            bundled=_is_bundled(paths[0]),
            require_oos=require_oos,
        )
    else:
        fresh = run_pools(
            paths,
            hold=hold,
            warmup=warmup,
            split_day=split_day,
            score_hold=score_hold,
            score_top=score_top,
            skip_score=skip_score,
            require_oos=require_oos,
        )

    old_sha = (record.get("evidence") or {}).get("sha256")
    new_sha = (fresh.get("evidence") or {}).get("sha256")
    if old_sha and new_sha and old_sha != new_sha:
        errors.append(f"证据 sha256 漂移：record={old_sha} fresh={new_sha}")
    old_pool_shas = [p.get("sha256") for p in record_pools]
    new_pool_shas = [p.get("sha256") for p in (fresh.get("evidence") or {}).get("pools") or []]
    if old_pool_shas and new_pool_shas and old_pool_shas != new_pool_shas:
        errors.append(f"分池 sha256 漂移：record={old_pool_shas} fresh={new_pool_shas}")
    for key in _HYPOTHESIS_KEYS:
        old = (record.get("hypotheses") or {}).get(key) or {}
        new = (fresh.get("hypotheses") or {}).get(key) or {}
        if old.get("status") != new.get("status"):
            errors.append(f"{key}.status 漂移：record={old.get('status')!r} fresh={new.get('status')!r}")
        if old.get("mode") != new.get("mode"):
            errors.append(f"{key}.mode 漂移：record={old.get('mode')!r} fresh={new.get('mode')!r}")
    old_pool_results = record.get("pool_results") or {}
    new_pool_results = fresh.get("pool_results") or {}
    for pool_id, old_pool in old_pool_results.items():
        new_pool = new_pool_results.get(pool_id) or {}
        for key, old_h in (old_pool.get("hypotheses") or {}).items():
            new_h = (new_pool.get("hypotheses") or {}).get(key) or {}
            if old_h.get("status") != new_h.get("status"):
                errors.append(
                    f"{pool_id}.{key}.status 漂移：record={old_h.get('status')!r} fresh={new_h.get('status')!r}"
                )
    old_score = (record.get("scoring_gate") or {}).get("status")
    new_score = (fresh.get("scoring_gate") or {}).get("status")
    if old_score != new_score:
        errors.append(f"scoring_gate.status 漂移：record={old_score!r} fresh={new_score!r}")
    return errors, warnings


def _is_bundled(path: str | Path) -> bool:
    try:
        resolve_path(path).resolve().relative_to((PROJECT_ROOT / "tests" / "fixtures").resolve())
        return True
    except ValueError:
        return False


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSI 自我迭代驱动（证据→决策→配置对账）")
    src = parser.add_mutually_exclusive_group(required=False)
    src.add_argument(
        "--bars-json",
        action="append",
        default=[],
        help="离线证据快照路径（可重复；≥2 个为多池 OOS）",
    )
    src.add_argument("--fixture", action="store_true", help="使用 tests/fixtures/rsi 的合成 fixture（CI 自检）")
    parser.add_argument("--sha256", default="", help="期望快照 sha256（不匹配则拒绝运行）")
    parser.add_argument("--record", default=str(DEFAULT_RECORD), help="决策记录 JSON 路径")
    parser.add_argument("--update-record", action="store_true", help="把本次决策写入 --record")
    parser.add_argument("--check", action="store_true", help="只校验记录/配置；带快照则复核证据")
    parser.add_argument("--strict", action="store_true", help="--check 时必须提供快照并重跑")
    parser.add_argument(
        "--require-oos", action=argparse.BooleanOptionalAction, default=True, help="单池过线只给 hold_for_oos"
    )
    parser.add_argument("--hold", default="1,3,5,10,20", help="事件研究持有期")
    parser.add_argument("--warmup", type=int, default=70, help="预热根数")
    parser.add_argument("--split-day", default="2025-08-01", help="H1/H2 切分日")
    parser.add_argument("--score-hold", type=int, default=10, help="评分门槛再平衡天数")
    parser.add_argument("--score-top", type=int, default=5, help="评分门槛 top N")
    parser.add_argument("--skip-score", action="store_true", help="跳过评分门槛回测（更快，但决策不完整）")
    parser.add_argument("--out-md", default="", help="运行报告输出路径")
    parser.add_argument("--out-json", default="", help="运行 JSON 输出路径（默认同名前缀）")
    args = parser.parse_args(argv)

    hold = tuple(int(x) for x in str(args.hold).replace(" ", "").split(",") if x)
    record_path = resolve_path(args.record)
    snapshot_paths: list[str] = [str(DEFAULT_FIXTURE)] if args.fixture else list(args.bars_json)
    if args.sha256 and len(snapshot_paths) > 1:
        print("[error] --sha256 只支持单快照；多池请分别校验后再合并", file=sys.stderr)
        return 2

    try:
        if args.check:
            if not record_path.is_file():
                print(f"[error] 决策记录不存在：{record_path}", file=sys.stderr)
                return 2
            record = json.loads(record_path.read_text(encoding="utf-8"))
            errors, warnings = check_record(
                record,
                snapshot_path=snapshot_paths or None,
                strict=args.strict,
                hold=hold,
                warmup=args.warmup,
                split_day=args.split_day,
                score_hold=args.score_hold,
                score_top=args.score_top,
                skip_score=args.skip_score,
            )
            for warning in warnings:
                print(f"[warn] {warning}", file=sys.stderr)
            for error in errors:
                print(f"[error] {error}", file=sys.stderr)
            print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
            return 1 if errors else 0

        if not snapshot_paths:
            print(
                "[error] 需要 --bars-json 或 --fixture；真实快照可用 rsi_event_study --dump-bars 生成", file=sys.stderr
            )
            return 2
        for path in snapshot_paths:
            if not Path(path).is_file() and not resolve_path(path).is_file():
                print(f"[error] 证据快照不存在：{path}", file=sys.stderr)
                return 2
        if len(snapshot_paths) == 1:
            record = run_evidence(
                snapshot_paths[0],
                hold=hold,
                warmup=args.warmup,
                split_day=args.split_day,
                score_hold=args.score_hold,
                score_top=args.score_top,
                skip_score=args.skip_score,
                source="synthetic-fixture" if args.fixture else "external-snapshot",
                bundled=bool(args.fixture),
                expected_sha256=args.sha256,
                require_oos=args.require_oos,
            )
        else:
            record = run_pools(
                snapshot_paths,
                hold=hold,
                warmup=args.warmup,
                split_day=args.split_day,
                score_hold=args.score_hold,
                score_top=args.score_top,
                skip_score=args.skip_score,
                require_oos=args.require_oos,
            )
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    today = datetime.now().strftime("%Y-%m-%d")
    out_json = Path(args.out_json) if args.out_json else PROJECT_ROOT / "reports" / f"rsi-iteration-{today}.json"
    out_md = Path(args.out_md) if args.out_md else out_json.with_suffix(".md")
    _write_json(out_json, record)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(record), encoding="utf-8")
    if args.update_record:
        _write_json(record_path, record)
        print(f"决策记录已更新：{record_path}")

    print(f"证据：{record['evidence'].get('n_stocks')} 股 × {record['evidence'].get('n_bars')} 根")
    for key, h in record["hypotheses"].items():
        print(f"  {key}: {_status_text(h['status'])}（n={h.get('n')}，excess={_pct(h.get('excess_pp'))}）→ {h['mode']}")
    print(f"评分门槛：{record['scoring_gate'].get('status')} → {record['scoring_gate'].get('recommendation')}")
    print(f"报告：{out_md}")
    print(f"JSON：{out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
