"""RSI 自我迭代驱动：一条命令重跑证据 → 产出决策 → 校验配置/记录是否漂移。

它把此前分散在 4 个研究脚本里的步骤收成一条闭环：

    snapshot(sha256) → 事件研究(§8.5) → 评分门槛对照(§7.3) → decision(record)
        → 与 rsi.yaml 的 applied 配置对账 → --check 在 CI/提交前阻断漂移

设计约束：
- **默认不会自动改默认配置**。通过/失败只产出 recommendation；改 `rsi.yaml` 通常由人工确认。
  自动化场景可显式传 `--auto-apply-config`（配合 `--update-record`）：只应用确定性建议
  （`enable_candidate` / `keep_disabled`），开启要求 ≥2 池 OOS 且记录生成于干净工作区；
  非确定性建议（`hold_for_oos` / `not_evaluated`）保持待办，不自动修改。
- **单池不得直接改默认**：`--require-oos` 默认开启；单池即使过线也只给
  `hold_for_oos`，避免重蹈「5 只样本内拟合」覆辙。
- **真实行情不随仓库分发**（数据源协议），CI 用 `--fixture` 的确定性合成快照；
  真实证据用 `rsi_evidence.py pack` 外置交付，记录里带 sha256。
- **记录必须完整可复跑**：`evidence.params` 是唯一参数来源，`--check` 从记录恢复参数
  （不接受 CLI 默认值顶替）；除 `generated_at` / `git` / `history` 外逐字段对账，
  数值带 1e-6 容差。任何数值、参数、建议、待办动作的漂移都会 exit 1。
- **多池必须独立**：各池 sha256 / 股票宇宙指纹不得重复，任两池股票 Jaccard ≥ 0.8
  视为同一宇宙并拒绝运行（防「同一份快照传两次」冒充双池）。
- **零效果不算通过**：评分门槛关/开两臂结果完全相同（`arms_identical`）时判
  `insufficient`，不得作为默认开启依据（2026-11-30 整改 #1 的教训）。
- **待办动作双向**：既标「建议开启但未开启」，也标「建议关闭但仍开启」。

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
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from config.loader import reload_config  # noqa: E402
from config.rsi import get_rsi_config  # noqa: E402
from config.rsi_patch import apply_record_recommendations  # noqa: E402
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

RECORD_SCHEMA_VERSION = 4
DECISION_RULE_VERSION = 2
DEFAULT_RECORD = PROJECT_ROOT / "docs" / "design" / "rsi-decision.json"
DEFAULT_FIXTURE = PROJECT_ROOT / "tests" / "fixtures" / "rsi" / "synthetic_bars.json.gz"
POOLS_CONFIG = PROJECT_ROOT / "scripts" / "config" / "rsi_pools.json"

DEFAULT_HOLD = (1, 3, 5, 10, 20)
DEFAULT_WARMUP = 70
DEFAULT_SPLIT_DAY = "2025-08-01"
DEFAULT_SCORE_HOLD = 10
DEFAULT_SCORE_TOP = 5

# acceptance key -> record key
_HYPOTHESIS_KEYS = ("div_bot", "trend_pullback", "os30", "ob70", "mp_all_low", "div_top")
_PARAM_KEYS = ("warmup", "hold", "split_day", "score_hold", "score_top", "n_pools", "require_oos", "skip_score")
# 每次生成必然不同的字段：不参与 record↔fresh 对账
_VOLATILE_KEYS = {"generated_at", "git", "history"}
# 这些顶层字段由独立规则校验（applied/config/pending），避免 diff 重复报错
_DEDICATED_KEYS = {"applied", "config", "pending_action", "pending_actions"}
# 浮点容差：记录统一 round(4)，跨解释器实现细节不应造成 >1e-6 的差异
_NUM_TOL = 1e-6
# 多池「同一宇宙」判定线（与 docs/strategy-validation.md 的 Jaccard ≥ 0.8 对齐）
_JACCARD_MAX = 0.8


def _git_info() -> dict[str, Any]:
    def _run(args: list[str]) -> str:
        try:
            return subprocess.run(
                ["git", *args], cwd=PROJECT_ROOT, capture_output=True, text=True, check=False, timeout=10
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    commit = _run(["rev-parse", "--short", "HEAD"])
    porcelain = _run(["status", "--porcelain"])
    dirty = bool(porcelain)
    patch_sha = ""
    if dirty:
        patch = _run(["diff", "HEAD"])
        untracked = _run(["ls-files", "-o", "--exclude-standard"])
        patch_sha = hashlib.sha256((patch + "\n" + untracked).encode("utf-8")).hexdigest()[:16]
    return {"commit": commit or "unknown", "dirty": dirty, "patch_sha256": patch_sha}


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
    return {"pass": "通过", "fail": "未通过", "insufficient": "样本不足", "no_data": "无事件", "skipped": "跳过"}.get(
        status, status
    )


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


def _params(
    *,
    warmup: int = DEFAULT_WARMUP,
    hold: tuple[int, ...] | list[int] = DEFAULT_HOLD,
    split_day: str = DEFAULT_SPLIT_DAY,
    score_hold: int = DEFAULT_SCORE_HOLD,
    score_top: int = DEFAULT_SCORE_TOP,
    n_pools: int = 1,
    require_oos: bool = True,
    skip_score: bool = False,
) -> dict[str, Any]:
    """构造写入 `evidence.params` 的唯一参数快照（复跑必须完全依赖它）。"""
    return {
        "warmup": int(warmup),
        "hold": [int(h) for h in hold],
        "split_day": str(split_day),
        "score_hold": int(score_hold),
        "score_top": int(score_top),
        "n_pools": int(n_pools),
        "require_oos": bool(require_oos),
        "skip_score": bool(skip_score),
    }


def _params_from_record(record: dict[str, Any]) -> dict[str, Any]:
    """从决策记录恢复参数；缺任一键即不可复跑，抛 EvidenceError。"""
    ev = record.get("evidence") or {}
    params = ev.get("params")
    if not isinstance(params, dict):
        raise EvidenceError("决策记录缺少 evidence.params，无法复跑")
    missing = [key for key in _PARAM_KEYS if key not in params]
    if missing:
        raise EvidenceError(f"决策记录 evidence.params 缺少字段：{', '.join(missing)}，无法复跑")
    hold = params.get("hold")
    if not isinstance(hold, list) or not hold:
        raise EvidenceError("决策记录 evidence.params.hold 必须是非空列表")
    return params


def _universe_codes(payload: dict[str, Any]) -> list[str]:
    return sorted(str(code) for code in payload if code != INDEX_CODE)


def _universe_fingerprint(codes: list[str]) -> str:
    """股票宇宙指纹（与 strategies/oos_validation 的口径一致：排序后 SHA1 前 8 位）。"""
    return hashlib.sha1(",".join(sorted(codes)).encode("utf-8")).hexdigest()[:8]


def _combined_fingerprint(fingerprints: list[str]) -> str:
    return hashlib.sha1("|".join(fingerprints).encode("utf-8")).hexdigest()[:8]


def _jaccard(left: set[str], right: set[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 1.0


def _config_fingerprint() -> dict[str, str]:
    """语义配置指纹：RSI 阈值（含 events/divergence/scoring）与池定义。

    只对解析后的配置取值做哈希（注释/格式变化不触发漂移），任何阈值改动都会
    让 `--check`（即使没有快照）报配置漂移。
    """
    cfg = get_rsi_config()
    rsi_hash = hashlib.sha256(
        json.dumps(cfg, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:12]
    try:
        pools = json.loads(POOLS_CONFIG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        pools = {}
    pools_hash = hashlib.sha256(
        json.dumps(pools, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:12]
    return {"rsi": rsi_hash, "rsi_pools": pools_hash}


def _pending_actions(applied: dict[str, Any], recommendations: dict[str, Any]) -> dict[str, Any]:
    """计算「证据建议 vs 实际配置」的待办动作（双向：该开未开 / 该关未关）。"""
    out: dict[str, Any] = {}
    scoring_rec = recommendations.get("scoring_enabled")
    if scoring_rec == "enable_candidate" and not applied.get("scoring_enabled"):
        out["scoring_enabled"] = {"recommended": scoring_rec, "applied": False, "action": "enable"}
    elif scoring_rec == "keep_disabled" and applied.get("scoring_enabled"):
        out["scoring_enabled"] = {"recommended": scoring_rec, "applied": True, "action": "disable"}
    adaptive_rec = recommendations.get("adaptive_enabled")
    if adaptive_rec == "keep_disabled" and applied.get("adaptive_enabled"):
        out["adaptive_enabled"] = {"recommended": adaptive_rec, "applied": True, "action": "disable"}
    return out


def _segment_h2(rounds: list[dict[str, Any]], split_day: str) -> list[dict[str, Any]]:
    return [r for r in rounds if str(r.get("day") or "") >= split_day]


def _score_gate(
    bars: dict[str, Any], env_by_date: dict[str, str], *, hold: int, top: int, split_day: str
) -> dict[str, Any]:
    """跑评分门槛关/开两臂；返回可写入决策记录的对照结果。

    判定（§7.3）：两臂必须真正生效（`arms_identical=False`）且轮次可比、评分相关
    >0.98、全窗口收益/回撤不劣化。2026-12-03 起增加**时间分段验证**：后半段（H2）单独
    比较关/开两臂，H2 也通过才算 `pass`——双池只证明横截面独立，H2 用于检查同一窗口内
    的时间稳定性；H2 轮次 <10 判 insufficient。两臂完全相同 = 门槛没有起作用的证据，
    判 insufficient，绝不能作为默认开启依据。
    """
    rounds_off = _round_returns(bars, env_by_date, hold, top, enabled=False)
    rounds_on = _round_returns(bars, env_by_date, hold, top, enabled=True)
    off = _metrics(rounds_off)
    on = _metrics(rounds_on)
    xs = [p["score"] for r in rounds_off for p in r["picks"]]
    ys = [p["score"] for r in rounds_on for p in r["picks"]]
    corr = _pearson(xs, ys) if len(xs) == len(ys) and len(xs) >= 3 else None
    rounds = int(off.get("rounds", 0) or 0)
    arms_identical = bool(rounds_off and rounds_off == rounds_on)

    h2_off_rounds = _segment_h2(rounds_off, split_day)
    h2_on_rounds = _segment_h2(rounds_on, split_day)
    h2_off = _metrics(h2_off_rounds)
    h2_on = _metrics(h2_on_rounds)
    h2_rounds = min(int(h2_off.get("rounds", 0) or 0), int(h2_on.get("rounds", 0) or 0))
    if h2_rounds < 10:
        h2_status, h2_reason = "insufficient", "h2_rounds_insufficient"
    elif float(h2_on.get("total_return", 0.0)) >= float(h2_off.get("total_return", 0.0)) and float(
        h2_on.get("max_drawdown", 0.0)
    ) >= float(h2_off.get("max_drawdown", 0.0)):
        h2_status, h2_reason = "pass", "meets_threshold"
    else:
        h2_status, h2_reason = "fail", "below_threshold"
    time_split = {
        "split_day": split_day,
        "h2_rounds": h2_rounds,
        "h2_off": {
            "total_return": _num(h2_off.get("total_return")),
            "max_drawdown": _num(h2_off.get("max_drawdown")),
            "win_rate": _num(h2_off.get("win_rate")),
        },
        "h2_on": {
            "total_return": _num(h2_on.get("total_return")),
            "max_drawdown": _num(h2_on.get("max_drawdown")),
            "win_rate": _num(h2_on.get("win_rate")),
        },
        "h2_status": h2_status,
        "h2_reason": h2_reason,
    }

    if arms_identical:
        status, reason = "insufficient", "arms_identical"
    elif rounds < 20 or corr is None:
        status, reason = "insufficient", "rounds_or_sample_insufficient"
    elif int(on.get("rounds", 0) or 0) != rounds:
        status, reason = "insufficient", "rounds_mismatch"
    elif not (
        corr > 0.98
        and float(on.get("total_return", 0.0)) >= float(off.get("total_return", 0.0))
        and float(on.get("max_drawdown", 0.0)) >= float(off.get("max_drawdown", 0.0))
    ):
        status, reason = "fail", "below_threshold"
    elif h2_status == "pass":
        status, reason = "pass", "meets_threshold"
    elif h2_status == "insufficient":
        status, reason = "insufficient", "h2_rounds_insufficient"
    else:
        status, reason = "fail", "h2_below_threshold"
    return {
        "status": status,
        "reason": reason,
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
        "arms_identical": arms_identical,
        "time_split": time_split,
    }


def _build_hypotheses(acceptance: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    q_map = {(r["key"], r["nd"]): r.get("q") for r in result["primary"]}
    qc_map = {(r["key"], r["nd"]): r.get("q_cluster") for r in result["primary"]}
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
            "p_cluster": _num(t1.get("p_cluster")),
            "q_cluster": _num(qc_map.get((key, row["nd"]))),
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


def _apply_auto_config(record: dict[str, Any], *, yaml_path: Path | str | None = None) -> dict[str, Any]:
    """按确定性 recommendations 修改 rsi.yaml 并同步 record 的 applied/config/pending。"""
    kwargs: dict[str, Any] = {}
    if yaml_path is not None:
        kwargs["yaml_path"] = yaml_path
    result = apply_record_recommendations(record, **kwargs)
    if result.get("changed"):
        reload_config("rsi.yaml")
        record["config"] = _config_fingerprint()
        new_applied = _applied()
        new_pending = _pending_actions(new_applied, record.get("recommendations") or {})
        record["applied"] = new_applied
        record["pending_action"] = bool(new_pending)
        record["pending_actions"] = new_pending
    return result


def _base_record(
    *,
    config: dict[str, str],
    evidence: dict[str, Any],
    hypotheses: dict[str, Any],
    scoring_gate: dict[str, Any],
    applied: dict[str, Any],
    recommendations: dict[str, Any],
    notes: list[str],
) -> dict[str, Any]:
    pending = _pending_actions(applied, recommendations)
    return {
        "schema_version": RECORD_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generator": "scripts/rsi_iteration.py",
        "git": _git_info(),
        "config": config,
        "decision_rule_version": DECISION_RULE_VERSION,
        "evidence": evidence,
        "hypotheses": hypotheses,
        "scoring_gate": scoring_gate,
        "adaptive": {
            "status": "not_evaluated",
            "recommendation": "keep_disabled",
            "reason": "adaptive 需要独立 OOS；当前事件层仍固定 30/70",
        },
        "applied": applied,
        "recommendations": recommendations,
        "pending_action": bool(pending),
        "pending_actions": pending,
        "history": [],
        "notes": notes,
    }


def run_evidence(
    snapshot_path: str | Path,
    *,
    hold: tuple[int, ...] = DEFAULT_HOLD,
    warmup: int = DEFAULT_WARMUP,
    split_day: str = DEFAULT_SPLIT_DAY,
    score_hold: int = DEFAULT_SCORE_HOLD,
    score_top: int = DEFAULT_SCORE_TOP,
    skip_score: bool = False,
    source: str = "external-snapshot",
    bundled: bool | None = None,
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
    codes = _universe_codes(payload)
    if not codes:
        raise EvidenceError(f"快照没有任何股票标的：{p}")
    if bundled is None:
        bundled = _is_bundled(p)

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
        else _score_gate(bars, env_by_date, hold=score_hold, top=score_top, split_day=split_day)
    )
    hypotheses = _build_hypotheses(acceptance, result)

    if skip_score:
        scoring_recommendation = "not_evaluated"
    elif score.get("status") == "pass":
        scoring_recommendation = "hold_for_oos" if require_oos else "enable_candidate"
    else:
        scoring_recommendation = "keep_disabled"
    applied = _applied()

    manifest = build_manifest(payload, source=source, snapshot_path=p)
    manifest.update(
        {
            "bundled": bool(bundled),
            "artifact_status": "bundled" if bundled else "external-not-bundled",
            "universe_fingerprint": _universe_fingerprint(codes),
            "codes": codes,
            "params": _params(
                warmup=warmup,
                hold=hold,
                split_day=split_day,
                score_hold=score_hold,
                score_top=score_top,
                n_pools=1,
                require_oos=require_oos,
                skip_score=skip_score,
            ),
        }
    )
    evidence: dict[str, Any] = {
        **manifest,
        "n_pools": 1,
        "n_stocks": summary["n_stocks"],
        "n_bars": summary["n_bars"],
        "date_range": summary["date_range"],
        "split_warning": split_warning,
        "env": {k: v for k, v in env_meta.items() if k in ("impl", "days", "index_range")},
    }
    record = _base_record(
        config=_config_fingerprint(),
        evidence=evidence,
        hypotheses=hypotheses,
        scoring_gate={**score, "recommendation": scoring_recommendation},
        applied=applied,
        recommendations={
            "scoring_enabled": scoring_recommendation,
            "trend_pullback": hypotheses.get("trend_pullback", {}).get("mode", "display_only"),
            "bottom_divergence": hypotheses.get("div_bot", {}).get("mode", "display_only"),
            "adaptive_enabled": "keep_disabled",
        },
        notes=[
            "单池证据不得直接改默认；升级默认需 §8.4 的 ≥2 池 OOS。",
            "真实行情快照不随仓库分发；用 scripts/rsi_evidence.py pack 交付外部 evidence pack。",
            "--check 会从 evidence.params 恢复参数逐字段对账；参数/数值/建议漂移即 exit 1。",
            "主假设验收同时要求 BH-FDR q≤0.1 与按信号日聚类 bootstrap 的 q_cluster≤0.1。",
        ],
    )
    return record


def _aggregate_status(statuses: list[str]) -> str:
    """多池聚合：任一 fail → fail（失败优先）；否则任一 insufficient/no_data/skipped → insufficient；全 pass 才 pass。"""
    clean = [s for s in statuses if s]
    if not clean:
        return "no_data"
    if any(s == "fail" for s in clean):
        return "fail"
    if any(s in {"insufficient", "no_data", "skipped"} for s in clean):
        return "insufficient"
    if all(s == "pass" for s in clean):
        return "pass"
    return "no_data"


def _aggregate_reason(status: str) -> str:
    return {
        "pass": "all_pools_pass",
        "fail": "some_pool_failed",
        "insufficient": "insufficient_evidence",
        "no_data": "no_data",
    }.get(status, status)


def _weighted(members: list[dict[str, Any]], field: str) -> float | None:
    den = sum(int(m.get("n") or 0) for m in members)
    if den <= 0:
        return None
    num = sum(float(m.get(field) or 0.0) * int(m.get("n") or 0) for m in members)
    return _num(num / den)


def _validate_pool_identity(shas: list[str], fingerprints: list[str], universes: list[set[str]]) -> None:
    """拒绝「同一份快照传两次」或「同码不同文件」冒充双池（不依赖是否已跑完）。"""
    if len(set(shas)) != len(shas):
        raise EvidenceError("证据池重复：同一快照不得重复作为多个池（各 --bars-json 必须不同）")
    if len(set(fingerprints)) != len(fingerprints):
        raise EvidenceError(f"证据池股票宇宙重复（fingerprint={fingerprints}），不能作为独立池")
    for i in range(len(universes)):
        for j in range(i + 1, len(universes)):
            overlap = _jaccard(universes[i], universes[j])
            if overlap >= _JACCARD_MAX:
                raise EvidenceError(
                    f"证据池 {i + 1} 与 {j + 1} 股票重合度过高（Jaccard={overlap:.2f} ≥ {_JACCARD_MAX}），"
                    "不是独立宇宙，不能作为双池 OOS"
                )


def _precheck_pools(paths: list[Path]) -> None:
    """跑池之前先做身份校验：重复/高重合快照立即拒绝，不浪费一次完整回测。"""
    shas: list[str] = []
    fingerprints: list[str] = []
    universes: list[set[str]] = []
    for path in paths:
        payload = load_snapshot(path)
        codes = _universe_codes(payload)
        shas.append(sha256_file(path))
        fingerprints.append(_universe_fingerprint(codes))
        universes.append(set(codes))
    _validate_pool_identity(shas, fingerprints, universes)


def _validate_pool_independence(records: list[dict[str, Any]]) -> None:
    """记录级复核（防实现漂移；主拒绝路径在 _precheck_pools）。"""
    _validate_pool_identity(
        [str((rec.get("evidence") or {}).get("sha256") or "") for rec in records],
        [str((rec.get("evidence") or {}).get("universe_fingerprint") or "") for rec in records],
        [set((rec.get("evidence") or {}).get("codes") or []) for rec in records],
    )


def run_pools(
    snapshot_paths: list[str | Path],
    *,
    hold: tuple[int, ...] = DEFAULT_HOLD,
    warmup: int = DEFAULT_WARMUP,
    split_day: str = DEFAULT_SPLIT_DAY,
    score_hold: int = DEFAULT_SCORE_HOLD,
    score_top: int = DEFAULT_SCORE_TOP,
    skip_score: bool = False,
    require_oos: bool = True,
    source: str | None = None,
) -> dict[str, Any]:
    """跑 ≥2 个独立证据池并聚合为一条决策记录。

    - 每个池独立跑完整事件研究 + 评分门槛；
    - 池间 sha256 / 股票宇宙指纹必须互不相同，且任两池 Jaccard < 0.8；
    - 假设仅在**所有池** pass 时聚合为 pass；任一池 fail → fail；否则 insufficient；
    - 两池（≥2）全部 pass 时评分门槛才给 `enable_candidate`（仍需人工改配置）；
    - 单池仍只给 `hold_for_oos`，与 run_evidence 的单池语义一致。
    """
    paths = [Path(p) for p in snapshot_paths]
    if not paths:
        raise EvidenceError("多池验证至少需要 1 个快照")
    if len(paths) >= 2:
        _precheck_pools(paths)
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
    _validate_pool_independence(records)
    n_pools = len(records)
    pool_evidence: list[dict[str, Any]] = []
    for i, rec in enumerate(records):
        ev = dict(rec["evidence"])
        ev["pool"] = f"pool-{i + 1}"
        pool_evidence.append(ev)

    combined_sha = hashlib.sha256("|".join(str(p.get("sha256", "")) for p in pool_evidence).encode()).hexdigest()
    combined_fp = _combined_fingerprint([str(p.get("universe_fingerprint") or "") for p in pool_evidence])
    dates = [d for p in pool_evidence for d in (p.get("date_range") or []) if d]
    params = _params(
        warmup=warmup,
        hold=hold,
        split_day=split_day,
        score_hold=score_hold,
        score_top=score_top,
        n_pools=n_pools,
        require_oos=require_oos,
        skip_score=skip_score,
    )
    all_bundled = all(bool(p.get("bundled")) for p in pool_evidence)
    if source is None:
        source = "bundled-multi-pool" if all_bundled else "external-multi-pool"
    elif not isinstance(source, str):
        raise EvidenceError("source 必须是字符串")
    evidence: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": source,
        "n_pools": n_pools,
        "pools": pool_evidence,
        "sha256": combined_sha,
        "universe_fingerprint": combined_fp,
        "codes": sorted({code for p in pool_evidence for code in (p.get("codes") or [])}),
        "n_stocks": sum(int(p.get("n_stocks") or 0) for p in pool_evidence),
        "n_bars": sum(int(p.get("n_bars") or 0) for p in pool_evidence),
        "n_bars_total": sum(int(p.get("n_bars_total") or 0) for p in pool_evidence),
        "date_range": [min(dates), max(dates)] if dates else [],
        "artifact_status": "bundled" if all_bundled else "external-not-bundled",
        "bundled": all_bundled,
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
                    "p_cluster": h.get("p_cluster"),
                    "q_cluster": h.get("q_cluster"),
                    "h1_pp": h.get("h1_pp"),
                    "h2_pp": h.get("h2_pp"),
                }
            )
        if not members:
            continue
        status = _aggregate_status([str(m["status"]) for m in members])
        hypotheses[key] = {
            "label": labels[0] if labels else key,
            "nd": 10 if key != "trend_pullback" else 20,
            "status": status,
            "reason": _aggregate_reason(status),
            "n": sum(int(m.get("n") or 0) for m in members),
            "excess_pp": _weighted(members, "excess_pp"),
            "q": None,
            "p_cluster": None,
            "q_cluster": None,
            "h1_pp": _weighted(members, "h1_pp"),
            "h2_pp": _weighted(members, "h2_pp"),
            "mode": _mode_for({"key": key, "status": status}),
            "criterion": "多池聚合；全部池通过才升级（h1/h2 为 n 加权，q/q_cluster 见各池明细）",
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
    arms_identical = bool(score_records) and all(bool(s.get("arms_identical")) for s in score_records)
    h2_status = _aggregate_status([str((s.get("time_split") or {}).get("h2_status") or "") for s in score_records])
    scoring_gate: dict[str, Any] = {
        "status": score_status,
        "reason": _aggregate_reason(score_status),
        "recommendation": score_recommendation,
        "n_pools": n_pools,
        "hold": score_hold,
        "top": score_top,
        "arms_identical": arms_identical,
        "time_split": {"h2_status": h2_status, "split_day": split_day},
        "pools": [
            {
                "snapshot": rec["evidence"].get("snapshot"),
                "status": s.get("status"),
                "reason": s.get("reason"),
                "arms_identical": s.get("arms_identical"),
                "time_split": s.get("time_split"),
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
    record = _base_record(
        config=_config_fingerprint(),
        evidence=evidence,
        hypotheses=hypotheses,
        scoring_gate=scoring_gate,
        applied=applied,
        recommendations={
            "scoring_enabled": score_recommendation,
            "trend_pullback": hypotheses.get("trend_pullback", {}).get("mode", "display_only"),
            "bottom_divergence": hypotheses.get("div_bot", {}).get("mode", "display_only"),
            "adaptive_enabled": "keep_disabled",
        },
        notes=[
            f"多池验证：{n_pools} 个独立快照（sha256/宇宙指纹互异、Jaccard<{_JACCARD_MAX}）；全部 pass 才升级。",
            "单池/多池都不会自动改 rsi.yaml；人工确认后 --update-record 并提交配置。",
            "真实行情快照不随仓库分发；用 scripts/rsi_evidence.py pack 交付外部 evidence pack。",
            "--check 会从 evidence.params 恢复参数逐字段对账；参数/数值/建议漂移即 exit 1。",
        ],
    )
    record["pool_results"] = {
        f"pool-{i + 1}": {
            "snapshot": rec["evidence"].get("snapshot"),
            "sha256": rec["evidence"].get("sha256"),
            "universe_fingerprint": rec["evidence"].get("universe_fingerprint"),
            "hypotheses": {k: {"status": v.get("status"), "mode": v.get("mode")} for k, v in rec["hypotheses"].items()},
            "scoring_gate": {
                "status": rec["scoring_gate"].get("status"),
                "reason": rec["scoring_gate"].get("reason"),
                "arms_identical": rec["scoring_gate"].get("arms_identical"),
            },
        }
        for i, rec in enumerate(records)
    }
    return record


def _fmt_evidence(record: dict[str, Any]) -> list[str]:
    ev = record["evidence"]
    pools = ev.get("pools") or []
    if len(pools) > 1:
        lines = [
            f"- 来源：`{ev.get('source')}` · 证据池：**{ev.get('n_pools')} 个**",
            f"- 聚合 sha256：`{ev.get('sha256', '—')}` · 宇宙指纹：`{ev.get('universe_fingerprint', '—')}`",
            f"- 合计样本：{ev.get('n_stocks')} 股 × {ev.get('n_bars')} 根（{ev.get('date_range')}）",
            f"- 产物位置：**{ev.get('artifact_status')}**（bundled={ev.get('bundled')}）",
        ]
        for i, pool in enumerate(pools, 1):
            lines.append(
                f"- pool-{i}：`{pool.get('snapshot')}` · sha256 `{pool.get('sha256')}` · "
                f"指纹 `{pool.get('universe_fingerprint')}` · {pool.get('n_stocks')} 股 × {pool.get('n_bars')} 根"
            )
        return lines
    return [
        f"- 来源：`{ev.get('source')}` · 文件：`{ev.get('snapshot', '—')}`",
        f"- sha256：`{ev.get('sha256', '—')}` · 宇宙指纹：`{ev.get('universe_fingerprint', '—')}`",
        f"- 样本：{ev.get('n_stocks')} 股 × {ev.get('n_bars')} 根（{ev.get('date_range')}）",
        f"- 产物位置：**{ev.get('artifact_status')}**（bundled={ev.get('bundled')}）",
    ]


def _reproduce_command(record: dict[str, Any]) -> str:
    pools = record["evidence"].get("pools") or []
    params = record["evidence"].get("params") or {}

    def _path(pool: dict[str, Any]) -> str:
        name = str(pool.get("snapshot") or "<snapshot>")
        prefix = "tests/fixtures/rsi" if pool.get("bundled") else "<artifact>"
        return f"{prefix}/{name}"

    args: list[str] = []
    if len(pools) > 1:
        args.extend(f"--bars-json {_path(p)}" for p in pools)
    else:
        snapshot = record["evidence"].get("snapshot")
        if snapshot:
            prefix = "tests/fixtures/rsi" if record["evidence"].get("bundled") else "<artifact>"
            args.append(f"--bars-json {prefix}/{snapshot}")
        sha = record["evidence"].get("sha256")
        if sha:
            args.append(f"--sha256 {sha}")
    hold = ",".join(str(h) for h in params.get("hold") or [])
    args.extend(
        [
            f"--hold {hold}",
            f"--warmup {params.get('warmup')}",
            f"--split-day {params.get('split_day')}",
            f"--score-hold {params.get('score_hold')}",
            f"--score-top {params.get('score_top')}",
        ]
    )
    if params.get("skip_score"):
        args.append("--skip-score")
    return "python3 scripts/rsi_iteration.py " + " ".join(args) + " --check --strict"


def render_markdown(record: dict[str, Any]) -> str:
    hyps = record["hypotheses"]
    score = record["scoring_gate"]
    ev = record["evidence"]
    lines = [
        "# RSI 自我迭代决策记录",
        "",
        f"> 生成：{record['generated_at']} · 代码：`{record['git']['commit']}`"
        f"{'（工作区有未提交改动）' if record['git'].get('dirty') else ''}"
        f" · 规则版本：v{record.get('decision_rule_version', 1)}",
        "> 口径：t 日收盘确认 → t+1 开盘入场；"
        + ("多池全部通过才升级（§8.4）。" if ev.get("n_pools", 1) > 1 else "单池证据不直接改默认（§8.4）。"),
        "> 复现：参数与数值均参与 `--check` 对账，记录中的 `params` 是唯一参数来源。",
        "",
        "## 证据",
        "",
        *_fmt_evidence(record),
        f"- 配置指纹：`{json.dumps(record.get('config', {}), ensure_ascii=False)}`",
        f"- 参数：`{json.dumps(ev.get('params', {}), ensure_ascii=False)}`",
    ]
    if ev.get("split_warning"):
        lines += [f"> ⚠️ {ev['split_warning']}"]
    lines += [
        "",
        "## 验收结论",
        "",
        "| 假设 | 状态 | n | 超额 | q | H1/H2 | 决策模式 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for key in _HYPOTHESIS_KEYS:
        h = hyps.get(key)
        if not h:
            continue
        lines.append(
            f"| {h['label']} | {_status_text(h['status'])} | {h.get('n', '—')} | "
            f"{_pct(h.get('excess_pp'))} | {h.get('q') if h.get('q') is not None else '—'} | "
            f"{_pct(h.get('h1_pp'))}/{_pct(h.get('h2_pp'))} | `{h['mode']}` |"
        )
    if ev.get("n_pools", 1) > 1:
        lines += ["", "### 分池明细", ""]
        for i, pool in enumerate(ev.get("pools") or [], 1):
            lines.append(
                f"- **pool-{i}** `{pool.get('snapshot')}`：{pool.get('n_stocks')} 股 × {pool.get('n_bars')} 根"
                f" · 指纹 `{pool.get('universe_fingerprint')}`"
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
        f"- 状态：**{_status_text(score.get('status', 'insufficient'))}**"
        f"（{score.get('reason', '—')}）；hold={score.get('hold')} / top={score.get('top')}"
        f"；两臂相同：`{score.get('arms_identical')}`",
    ]
    split = score.get("time_split") or {}
    if split:
        lines.append(
            f"- 时间分段（H2 ≥ {split.get('split_day')}）：{_status_text(str(split.get('h2_status')))}"
            f"（{split.get('h2_rounds', 0)} 轮）；关={split.get('h2_off')}；开={split.get('h2_on')}"
        )
    if ev.get("n_pools", 1) > 1:
        for i, pool in enumerate(score.get("pools") or [], 1):
            lines.append(
                f"- pool-{i} `{pool.get('snapshot')}`：{_status_text(str(pool.get('status')))}"
                f"（{pool.get('reason')}）；相关={pool.get('score_corr')}；"
                f"两臂相同={pool.get('arms_identical')}；"
                f"H2={_status_text(str((pool.get('time_split') or {}).get('h2_status')))}；"
                f"关={pool.get('off')}；开={pool.get('on')}"
            )
    else:
        lines += [
            f"- 评分相关：`{score.get('score_corr')}`",
            f"- 门槛关：总收益 {score.get('off', {}).get('total_return')}% / 回撤 {score.get('off', {}).get('max_drawdown')}%",
            f"- 门槛开：总收益 {score.get('on', {}).get('total_return')}% / 回撤 {score.get('on', {}).get('max_drawdown')}%",
        ]
    lines += [
        f"- 建议：`{score.get('recommendation')}`",
        "",
        "## 决策与配置",
        "",
        f"- 记录 applied：`{json.dumps(record['applied'], ensure_ascii=False)}`",
        f"- 待执行动作：`{json.dumps(record.get('pending_actions', {}), ensure_ascii=False)}`",
        f"- 建议：`{json.dumps(record['recommendations'], ensure_ascii=False)}`",
        f"- 迭代历史：{len(record.get('history') or [])} 条（append-only）",
        "",
        "## 复跑",
        "",
        "```bash",
        _reproduce_command(record),
        "```",
        "",
    ]
    return "\n".join(lines)


def _record_problems(record: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not isinstance(record, dict):
        return ["决策记录不是 JSON 对象"]
    if record.get("schema_version") != RECORD_SCHEMA_VERSION:
        problems.append(f"schema_version={record.get('schema_version')!r}，期望 {RECORD_SCHEMA_VERSION}")
    applied = record.get("applied")
    if not isinstance(applied, dict) or not {"scoring_enabled", "adaptive_enabled"} <= set(applied):
        problems.append("缺少 applied 配置快照（需含 scoring_enabled/adaptive_enabled）")
    config = record.get("config")
    if not isinstance(config, dict) or not {"rsi", "rsi_pools"} <= set(config):
        problems.append("缺少 config 配置指纹（需含 rsi/rsi_pools）")
    evidence = record.get("evidence")
    if not isinstance(evidence, dict):
        problems.append("缺少 evidence 证据段")
    else:
        if not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("sha256") or "")):
            problems.append("evidence.sha256 缺失或不是 64 位十六进制")
        if not evidence.get("universe_fingerprint"):
            problems.append("evidence.universe_fingerprint 缺失")
        if not evidence.get("codes"):
            problems.append("evidence.codes 缺失（无法复算宇宙指纹）")
        params = evidence.get("params")
        if not isinstance(params, dict):
            problems.append("evidence.params 缺失（不可复现）")
        else:
            missing = [key for key in _PARAM_KEYS if key not in params]
            if missing:
                problems.append(f"evidence.params 缺少字段：{', '.join(missing)}")
        n_pools = int(evidence.get("n_pools") or 0)
        if n_pools < 1:
            problems.append("evidence.n_pools 必须 ≥ 1")
        pools = evidence.get("pools") or []
        if n_pools > 1 and len(pools) != n_pools:
            problems.append(f"evidence.pools 数量 {len(pools)} 与 n_pools={n_pools} 不一致")
    hypotheses = record.get("hypotheses")
    if not isinstance(hypotheses, dict) or not hypotheses:
        problems.append("缺少 hypotheses")
    if not isinstance(record.get("scoring_gate"), dict):
        problems.append("缺少 scoring_gate")
    if not isinstance(record.get("recommendations"), dict):
        problems.append("缺少 recommendations")
    if not isinstance(record.get("pending_action"), bool):
        problems.append("pending_action 必须是布尔值")
    if not isinstance(record.get("pending_actions"), dict):
        problems.append("缺少 pending_actions（双向待办动作）")
    if not isinstance(record.get("history"), list):
        problems.append("history 必须是列表")
    return problems


def _diff_json(old: Any, new: Any, path: str = "") -> list[str]:
    """record(old) ↔ fresh(new) 逐字段对账；排除易变字段，浮点带容差。"""
    if isinstance(old, dict) and isinstance(new, dict):
        diffs: list[str] = []
        for key in sorted(set(old) | set(new)):
            if key in _VOLATILE_KEYS or (not path and key in _DEDICATED_KEYS):
                continue
            child = f"{path}.{key}" if path else key
            if key not in old:
                diffs.append(f"{child} 缺失：fresh 有值 {new[key]!r}")
            elif key not in new:
                diffs.append(f"{child} 多出：fresh 无此字段（record={old[key]!r}）")
            else:
                diffs.extend(_diff_json(old[key], new[key], child))
        return diffs
    if isinstance(old, list) and isinstance(new, list):
        if len(old) != len(new):
            return [f"{path} 长度漂移：record={len(old)} fresh={len(new)}"]
        diffs = []
        for i, (left, right) in enumerate(zip(old, new)):
            diffs.extend(_diff_json(left, right, f"{path}[{i}]"))
        return diffs
    if isinstance(old, bool) or isinstance(new, bool):
        return [] if old is new else [f"{path} 漂移：record={old!r} fresh={new!r}"]
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        if abs(float(old) - float(new)) > _NUM_TOL:
            return [f"{path} 漂移：record={old!r} fresh={new!r}"]
        return []
    if old != new:
        return [f"{path} 漂移：record={old!r} fresh={new!r}"]
    return []


def _diffable(record: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in record.items() if k not in _DEDICATED_KEYS}


def _param_override(args: argparse.Namespace) -> dict[str, Any]:
    """把 CLI 显式传入的参数转成覆盖断言（None/False 表示未显式指定）。"""
    out: dict[str, Any] = {}
    if args.hold is not None:
        out["hold"] = [int(x) for x in str(args.hold).replace(" ", "").split(",") if x]
    if args.warmup is not None:
        out["warmup"] = int(args.warmup)
    if args.split_day is not None:
        out["split_day"] = str(args.split_day)
    if args.score_hold is not None:
        out["score_hold"] = int(args.score_hold)
    if args.score_top is not None:
        out["score_top"] = int(args.score_top)
    if args.require_oos is not None:
        out["require_oos"] = bool(args.require_oos)
    if args.skip_score:
        out["skip_score"] = True
    return out


def check_record(
    record: dict[str, Any],
    *,
    snapshot_path: str | Path | list[str | Path] | None = None,
    strict: bool = False,
    params: dict[str, Any] | None = None,
    require_clean: bool = False,
) -> tuple[list[str], list[str]]:
    """返回 (errors, warnings)。errors 非空即 exit 1。

    - 无快照：校验 schema、applied、配置指纹、pending 自洽（`--strict` 时报缺证据）。
    - 有快照：从 `record["evidence"]["params"]` 恢复参数重跑，除
      `generated_at`/`git`/`history` 外逐字段对账；CLI 显式参数只作「必须与记录一致」的断言。
    - `require_clean=True`：记录必须生成于干净工作区（`git.dirty=false`），否则视为错误；
      默认只给 warning（本地迭代期间 dirty 是常态，发布门禁显式开启）。
    """
    errors = _record_problems(record)
    warnings: list[str] = []
    if errors:
        return errors, warnings

    if (record.get("git") or {}).get("dirty"):
        message = (
            "记录生成于 dirty 工作区（git.dirty=true，patch_sha256="
            f"{(record.get('git') or {}).get('patch_sha256') or '—'})，代码状态无法用 commit 复现，"
            "不能作为 canonical 证据；发布前应在干净树重跑 --update-record"
        )
        if require_clean:
            errors.append(message)
        else:
            warnings.append(message)

    current = _applied()
    applied = record.get("applied") or {}
    for key, value in current.items():
        if applied.get(key) != value:
            errors.append(f"applied.{key} 漂移：record={applied.get(key)!r} current={value!r}")

    current_config = _config_fingerprint()
    recorded_config = record.get("config") or {}
    for key, value in current_config.items():
        if recorded_config.get(key) != value:
            errors.append(
                f"config.{key} 指纹漂移：record={recorded_config.get(key)!r} current={value!r}"
                "（rsi.yaml / rsi_pools.json 的语义配置已变，需重跑证据并 --update-record）"
            )

    pending = _pending_actions(applied, record.get("recommendations") or {})
    if bool(record.get("pending_action")) is not bool(pending):
        errors.append(f"pending_action 漂移：record={record.get('pending_action')!r} recomputed={bool(pending)!r}")
    if (record.get("pending_actions") or {}) != pending:
        errors.append(f"pending_actions 漂移：record={record.get('pending_actions')!r} recomputed={pending!r}")

    if snapshot_path is None:
        if strict:
            errors.append("--strict 需要提供 --bars-json/--fixture 以重新验证证据")
        else:
            warnings.append(
                "未提供证据快照：已校验 schema/applied/配置指纹/pending 自洽；证据未重跑（用 --strict 强制）"
            )
        return errors, warnings

    try:
        recorded_params = _params_from_record(record)
    except EvidenceError as exc:
        errors.append(str(exc))
        return errors, warnings
    if params:
        for key, value in params.items():
            if recorded_params.get(key) != value:
                errors.append(f"参数覆盖与记录不一致：{key} record={recorded_params.get(key)!r} cli={value!r}")

    paths = [snapshot_path] if isinstance(snapshot_path, (str, Path)) else list(snapshot_path)
    record_pools = (record.get("evidence") or {}).get("pools") or []
    record_n = int((record.get("evidence") or {}).get("n_pools") or len(record_pools) or 1)
    if len(paths) != record_n:
        errors.append(f"证据池数量不一致：record={record_n} provided={len(paths)}")
        return errors, warnings
    if record_n == 1:
        recorded_bundled = bool((record.get("evidence") or {}).get("bundled"))
        if recorded_bundled != _is_bundled(paths[0]):
            errors.append(
                f"evidence.bundled 与快照位置不一致：record={recorded_bundled} "
                f"expected={_is_bundled(paths[0])}（bundled 必须等于「快照位于 tests/fixtures」）"
            )
    else:
        for i, path in enumerate(paths):
            recorded_bundled = bool((record_pools[i] or {}).get("bundled"))
            if recorded_bundled != _is_bundled(path):
                errors.append(
                    f"evidence.pools[{i}].bundled 与快照位置不一致：record={recorded_bundled} "
                    f"expected={_is_bundled(path)}"
                )

    hold = tuple(int(h) for h in recorded_params["hold"])
    warmup = int(recorded_params["warmup"])
    split_day = str(recorded_params["split_day"])
    score_hold = int(recorded_params["score_hold"])
    score_top = int(recorded_params["score_top"])
    skip_score = bool(recorded_params.get("skip_score"))
    require_oos = bool(recorded_params.get("require_oos", True))
    source = str((record.get("evidence") or {}).get("source") or "external-snapshot")
    if len(paths) == 1 and record_n == 1:
        bundled = bool((record.get("evidence") or {}).get("bundled"))
        fresh = run_evidence(
            paths[0],
            hold=hold,
            warmup=warmup,
            split_day=split_day,
            score_hold=score_hold,
            score_top=score_top,
            skip_score=skip_score,
            source=source,
            bundled=bundled,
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
            source=source,
        )
    errors.extend(_diff_json(_diffable(record), _diffable(fresh)))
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


def _history_entry(record: dict[str, Any]) -> dict[str, Any]:
    ev = record.get("evidence") or {}
    return {
        "generated_at": record.get("generated_at"),
        "git": record.get("git"),
        "evidence": {"sha256": ev.get("sha256"), "n_pools": ev.get("n_pools")},
        "params": ev.get("params"),
        "scoring_gate": {
            "status": (record.get("scoring_gate") or {}).get("status"),
            "recommendation": (record.get("scoring_gate") or {}).get("recommendation"),
        },
        "applied": record.get("applied"),
        "pending_actions": record.get("pending_actions"),
    }


def _with_history(record: dict[str, Any], record_path: Path) -> dict[str, Any]:
    """append-only 迭代轨迹：保留旧记录 history 并追加本次摘要。"""
    previous: list[Any] = []
    if record_path.is_file():
        try:
            old = json.loads(record_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            old = None
        if isinstance(old, dict) and isinstance(old.get("history"), list):
            previous = list(old["history"])
    record["history"] = previous + [_history_entry(record)]
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSI 自我迭代驱动（证据→决策→配置对账）")
    src = parser.add_mutually_exclusive_group(required=False)
    src.add_argument(
        "--bars-json",
        action="append",
        default=[],
        help="离线证据快照路径（可重复；≥2 个为多池 OOS，池间必须独立）",
    )
    src.add_argument("--fixture", action="store_true", help="使用 tests/fixtures/rsi 的合成 fixture（CI 自检）")
    parser.add_argument("--sha256", default="", help="期望快照 sha256（不匹配则拒绝运行）")
    parser.add_argument("--record", default=str(DEFAULT_RECORD), help="决策记录 JSON 路径")
    parser.add_argument("--update-record", action="store_true", help="把本次决策写入 --record")
    parser.add_argument(
        "--auto-apply-config",
        action="store_true",
        help="应用确定性 recommendations 到 rsi.yaml（需与 --update-record 同用；开启要求 ≥2 池 OOS + 干净记录）",
    )
    parser.add_argument("--check", action="store_true", help="只校验记录/配置；带快照则复核证据")
    parser.add_argument("--strict", action="store_true", help="--check 时必须提供快照并重跑")
    parser.add_argument(
        "--require-clean",
        action="store_true",
        help="要求 git 工作区干净（发布门禁）：运行/写入记录时 dirty 即 exit 2；--check 时记录必须 git.dirty=false",
    )
    parser.add_argument(
        "--require-oos",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="单池过线只给 hold_for_oos（默认开启；--check 时用于断言记录参数）",
    )
    parser.add_argument("--hold", default=None, help="事件研究持有期（默认 1,3,5,10,20）")
    parser.add_argument("--warmup", type=int, default=None, help="预热根数（默认 70）")
    parser.add_argument("--split-day", default=None, help="H1/H2 切分日（默认 2025-08-01）")
    parser.add_argument("--score-hold", type=int, default=None, help="评分门槛再平衡天数（默认 10）")
    parser.add_argument("--score-top", type=int, default=None, help="评分门槛 top N（默认 5）")
    parser.add_argument("--skip-score", action="store_true", help="跳过评分门槛回测（更快，但决策不完整）")
    parser.add_argument("--out-md", default="", help="运行报告输出路径")
    parser.add_argument("--out-json", default="", help="运行 JSON 输出路径（默认同名前缀）")
    args = parser.parse_args(argv)

    overrides = _param_override(args)
    record_path = resolve_path(args.record)
    snapshot_paths: list[str] = [str(DEFAULT_FIXTURE)] if args.fixture else list(args.bars_json)
    if args.sha256 and len(snapshot_paths) > 1:
        print("[error] --sha256 只支持单快照；多池请分别校验后再合并", file=sys.stderr)
        return 2
    if args.auto_apply_config and not args.update_record:
        print(
            "[error] --auto-apply-config 需要同时提供 --update-record（否则配置变更无法写入记录对账）", file=sys.stderr
        )
        return 2

    try:
        if args.check:
            if not record_path.is_file():
                print(f"[error] 决策记录不存在：{record_path}", file=sys.stderr)
                return 2
            if args.strict and not snapshot_paths:
                print("[error] --strict 需要提供 --bars-json/--fixture 以重新验证证据", file=sys.stderr)
                return 2
            for path in snapshot_paths:
                if not resolve_path(path).is_file():
                    print(f"[error] 证据快照不存在：{path}", file=sys.stderr)
                    return 2
            record = json.loads(record_path.read_text(encoding="utf-8"))
            errors, warnings = check_record(
                record,
                snapshot_path=snapshot_paths or None,
                strict=args.strict,
                params=overrides or None,
                require_clean=args.require_clean,
            )
            for warning in warnings:
                print(f"[warn] {warning}", file=sys.stderr)
            for error in errors:
                print(f"[error] {error}", file=sys.stderr)
            print(json.dumps({"ok": not errors, "errors": errors, "warnings": warnings}, ensure_ascii=False, indent=2))
            return 1 if errors else 0

        git_info = _git_info()
        if args.require_clean and git_info.get("dirty"):
            print(
                f"[error] 工作区有未提交改动（patch_sha256={git_info.get('patch_sha256') or '—'}），"
                "--require-clean 拒绝生成记录；请先提交后再跑",
                file=sys.stderr,
            )
            return 2
        if git_info.get("dirty"):
            print(
                f"[warn] 工作区有未提交改动（patch_sha256={git_info.get('patch_sha256') or '—'}）；"
                "记录将标记 git.dirty=true，不能作为 canonical 证据",
                file=sys.stderr,
            )
        if not snapshot_paths:
            print(
                "[error] 需要 --bars-json 或 --fixture；真实快照可用 rsi_event_study --dump-bars 生成", file=sys.stderr
            )
            return 2
        for path in snapshot_paths:
            if not resolve_path(path).is_file():
                print(f"[error] 证据快照不存在：{path}", file=sys.stderr)
                return 2
        hold = tuple(
            int(x) for x in str(args.hold or ",".join(str(h) for h in DEFAULT_HOLD)).replace(" ", "").split(",") if x
        )
        warmup = int(args.warmup) if args.warmup is not None else DEFAULT_WARMUP
        split_day = str(args.split_day) if args.split_day is not None else DEFAULT_SPLIT_DAY
        score_hold = int(args.score_hold) if args.score_hold is not None else DEFAULT_SCORE_HOLD
        score_top = int(args.score_top) if args.score_top is not None else DEFAULT_SCORE_TOP
        require_oos = True if args.require_oos is None else bool(args.require_oos)
        if len(snapshot_paths) == 1:
            source = (
                "synthetic-fixture"
                if args.fixture
                else ("bundled-market-data" if _is_bundled(snapshot_paths[0]) else "external-snapshot")
            )
            record = run_evidence(
                snapshot_paths[0],
                hold=hold,
                warmup=warmup,
                split_day=split_day,
                score_hold=score_hold,
                score_top=score_top,
                skip_score=args.skip_score,
                source=source,
                bundled=None,
                expected_sha256=args.sha256,
                require_oos=require_oos,
            )
        else:
            record = run_pools(
                snapshot_paths,
                hold=hold,
                warmup=warmup,
                split_day=split_day,
                score_hold=score_hold,
                score_top=score_top,
                skip_score=args.skip_score,
                require_oos=require_oos,
            )
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2

    if args.auto_apply_config:
        try:
            applied_result = _apply_auto_config(record)
        except (OSError, ValueError) as exc:
            print(f"[error] 自动应用配置失败：{exc}", file=sys.stderr)
            return 1
        if applied_result.get("changed"):
            paths = ", ".join(str(c.get("path")) for c in applied_result.get("changes") or [])
            print(f"已自动应用配置变更：{paths} → applied={record.get('applied')}")
        for item in applied_result.get("skipped") or []:
            print(f"[info] 自动配置跳过 {item.get('key')}: {item.get('reason')}")

    today = datetime.now().strftime("%Y-%m-%d")
    out_json = Path(args.out_json) if args.out_json else PROJECT_ROOT / "reports" / f"rsi-iteration-{today}.json"
    out_md = Path(args.out_md) if args.out_md else out_json.with_suffix(".md")
    if args.update_record:
        record = _with_history(record, record_path)
        _write_json(record_path, record)
        print(f"决策记录已更新：{record_path}")
    _write_json(out_json, record)
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(record), encoding="utf-8")

    print(f"证据：{record['evidence'].get('n_stocks')} 股 × {record['evidence'].get('n_bars')} 根")
    for key, h in record["hypotheses"].items():
        print(f"  {key}: {_status_text(h['status'])}（n={h.get('n')}，excess={_pct(h.get('excess_pp'))}）→ {h['mode']}")
    print(
        f"评分门槛：{record['scoring_gate'].get('status')}（{record['scoring_gate'].get('reason')}）"
        f" → {record['scoring_gate'].get('recommendation')}"
    )
    print(f"待办动作：{json.dumps(record.get('pending_actions', {}), ensure_ascii=False)}")
    print(f"报告：{out_md}")
    print(f"JSON：{out_json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
