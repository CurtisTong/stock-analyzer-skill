#!/usr/bin/env python3
"""校准数据 GitHub Gist 双向同步。

用法：
  python3 scripts/calibration_sync.py --pull    # 从 gist 拉取校准数据
  python3 scripts/calibration_sync.py --push    # 推送本地校准数据到 gist
  python3 scripts/calibration_sync.py --auto    # 自动同步（先拉后推）
  python3 scripts/calibration_sync.py --status  # 查看同步状态
  python3 scripts/calibration_sync.py --status -j   # 同上，输出结构化 JSON

需要 gh CLI 已登录（gh auth login）。
Gist 文件名：expert_calibration.json

JSON 契约（review-2026-11-27 §4.11 P1）：本脚本通过 create_parser 继承了全局
`-j/--json`，但此前全文件 0 处 `if args.json_output`——`-j` 被**接受却忽略**，
`--status -j` 仍打中文表格 rc=0（"接受却忽略"比报错更危险）。现在四个子命令
都返回结构化结果，`-j` 时 stdout 只有合法 JSON。
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from common.cli_base import create_parser, handle_errors

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_CALIBRATION_FILE = _PROJECT_ROOT / "data" / "expert_calibration.json"
_GIST_DESC = "stock-analyzer-skill calibration data"
_GIST_FILENAME = "expert_calibration.json"


def _run_gh(args: list[str], input_data: str | None = None) -> tuple[int, str, str]:
    """运行 gh CLI 命令。"""
    cmd = ["gh"] + args
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            input=input_data,
            timeout=30,
        )
        return result.returncode, result.stdout, result.stderr
    except FileNotFoundError:
        return 1, "", "gh CLI 未安装。请先安装: brew install gh"
    except subprocess.TimeoutExpired:
        return 1, "", "gh 命令超时"


def _find_gist() -> str | None:
    """查找已存在的校准数据 gist。"""
    code, stdout, stderr = _run_gh(["gist", "list", "--limit", "100", "--json", "id,description,files"])
    if code != 0:
        return None

    try:
        gists = json.loads(stdout)
    except json.JSONDecodeError:
        return None

    for gist in gists:
        desc = gist.get("description", "")
        if _GIST_DESC in desc:
            return gist["id"]
        # 兼容旧描述
        if "calibration" in desc.lower() and "stock" in desc.lower():
            return gist["id"]

    return None


def _get_gist_content(gist_id: str) -> dict | None:
    """从 gist 读取校准数据。"""
    code, stdout, stderr = _run_gh(["gist", "view", gist_id, "--filename", _GIST_FILENAME])
    if code != 0:
        return None

    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        return None


def _create_gist(data: dict) -> str | None:
    """创建新 gist。"""
    import tempfile

    content = json.dumps(data, ensure_ascii=False, indent=2)

    # gh gist create 需要文件路径作为参数；序列化 JSON 后通过 NamedTemporaryFile 中转
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as f:
        f.write(content)
        tmp_path = f.name

    try:
        code, stdout, stderr = _run_gh(
            [
                "gist",
                "create",
                tmp_path,
                "--desc",
                _GIST_DESC,
                "--filename",
                _GIST_FILENAME,
            ]
        )
        if code != 0:
            print(f"❌ 创建 gist 失败: {stderr}", file=sys.stderr)
            return None

        # stdout 格式: https://gist.github.com/xxx/yyy
        gist_url = stdout.strip()
        gist_id = gist_url.split("/")[-1]
        return gist_id
    finally:
        os.unlink(tmp_path)


def _update_gist(gist_id: str, data: dict) -> bool:
    """更新已有 gist。"""
    import tempfile

    content = json.dumps(data, ensure_ascii=False, indent=2)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8") as f:
        f.write(content)
        tmp_path = f.name

    try:
        code, stdout, stderr = _run_gh(
            [
                "gist",
                "edit",
                gist_id,
                "--filename",
                _GIST_FILENAME,
                "--file",
                tmp_path,
            ]
        )
        return code == 0
    finally:
        os.unlink(tmp_path)


def pull(json_output: bool = False) -> dict:
    """从 gist 拉取校准数据到本地。

    Args:
        json_output: True 时不打印人类可读进度（由 main 统一输出 JSON）

    Returns:
        {"command": "pull", "ok": bool, "gist_id", "predictions",
         "experts_with_data", "backup", "error"?}
    """
    result: dict = {"command": "pull", "ok": False, "gist_id": None}
    gist_id = _find_gist()
    if not gist_id:
        if not json_output:
            print("⚠️  未找到远程校准数据 gist。")
        result["error"] = "未找到远程校准数据 gist"
        return result
    result["gist_id"] = gist_id

    remote_data = _get_gist_content(gist_id)
    if not remote_data:
        if not json_output:
            print("❌ 无法读取远程校准数据。")
        result["error"] = "无法读取远程校准数据"
        return result

    # P2-H4: 校验远程数据结构，避免远程损坏/篡改覆盖本地有效数据
    if not isinstance(remote_data, dict) or "predictions" not in remote_data:
        if not json_output:
            print("❌ 远程数据结构无效（缺少 predictions 字段），拒绝写入。")
        result["error"] = "远程数据结构无效（缺少 predictions 字段）"
        return result

    # 深度 schema 校验：predictions 必须是 list，每个元素是 dict
    predictions = remote_data.get("predictions")
    if not isinstance(predictions, list):
        if not json_output:
            print("❌ 远程数据结构无效（predictions 不是 list），拒绝写入。")
        result["error"] = "远程数据结构无效（predictions 不是 list）"
        return result
    for i, pred in enumerate(predictions):
        if not isinstance(pred, dict):
            if not json_output:
                print(f"❌ 远程数据结构无效（predictions[{i}] 不是 dict），拒绝写入。")
            result["error"] = f"远程数据结构无效（predictions[{i}] 不是 dict）"
            return result
        # 预测记录应含 stock/direction/expert_scores 等键（record_prediction 产出）
        if "stock" not in pred or "expert_scores" not in pred:
            if not json_output:
                print(f"❌ 远程数据结构无效（predictions[{i}] 缺少 stock/expert_scores 键），拒绝写入。")
            result["error"] = f"远程数据结构无效（predictions[{i}] 缺少 stock/expert_scores 键）"
            return result

    # 空数据防护：远程 predictions 和 experts 均为空时拒绝覆盖本地
    experts = remote_data.get("experts", {})
    if not predictions and not experts:
        if not json_output:
            print("❌ 远程数据为空（无 predictions 且无 experts），拒绝覆盖本地数据。")
        result["error"] = "远程数据为空（无 predictions 且无 experts）"
        return result

    # 备份本地数据
    backup_name = None
    if _CALIBRATION_FILE.exists():
        backup = _CALIBRATION_FILE.with_suffix(".json.bak")
        backup.write_text(_CALIBRATION_FILE.read_text(encoding="utf-8"), encoding="utf-8")
        backup_name = backup.name
        if not json_output:
            print(f"📦 本地数据已备份到 {backup.name}")

    # 原子写入远程数据（tempfile + os.replace，避免崩溃时文件损坏）
    from common import atomic_write_json

    # （v1.26.0）取校准库的排他锁——pull 整体覆盖文件，与本地
    # record/verify 的"读-改-写"并发时后者会丢更新。锁与
    # experts.calibration 用同一个 lock 文件。
    from experts.calibration import _calibration_lock

    with _calibration_lock():
        atomic_write_json(_CALIBRATION_FILE, remote_data)

    pred_count = len(remote_data.get("predictions", []))
    expert_count = sum(1 for v in remote_data.get("experts", {}).values() if v.get("events", 0) > 0)
    if not json_output:
        print(f"✅ 拉取成功：{pred_count} 条预测，{expert_count} 位专家有数据")
    result.update(
        {
            "ok": True,
            "predictions": pred_count,
            "experts_with_data": expert_count,
            "backup": backup_name,
        }
    )
    return result


def push(json_output: bool = False) -> dict:
    """推送本地校准数据到 gist。

    Returns:
        {"command": "push", "ok": bool, "gist_id", "action": "updated"|"created",
         "predictions", "error"?}
    """
    result: dict = {"command": "push", "ok": False, "gist_id": None, "action": None}
    if not _CALIBRATION_FILE.exists():
        if not json_output:
            print("⚠️  本地无校准数据。")
        result["error"] = "本地无校准数据"
        return result

    local_data = json.loads(_CALIBRATION_FILE.read_text(encoding="utf-8"))
    result["predictions"] = len(local_data.get("predictions", []))
    result["visibility"] = "secret"
    if not json_output:
        print("⚠️  校准库含个人预测历史；仅使用私人 Gist（GitHub Gist 默认 secret），请勿手动改为 public。")
    gist_id = _find_gist()

    if gist_id:
        # 更新已有 gist
        if _update_gist(gist_id, local_data):
            if not json_output:
                print(f"✅ 已更新 gist: {gist_id}")
            result.update({"ok": True, "gist_id": gist_id, "action": "updated"})
            return result
        else:
            if not json_output:
                print("❌ 更新 gist 失败。")
            result["error"] = "更新 gist 失败"
            return result
    else:
        # 创建新 gist
        new_id = _create_gist(local_data)
        if new_id:
            if not json_output:
                print(f"✅ 已创建 gist: {new_id}")
            result.update({"ok": True, "gist_id": new_id, "action": "created"})
            return result
        else:
            if not json_output:
                print("❌ 创建 gist 失败。")
            result["error"] = "创建 gist 失败"
            return result


class SyncConflictError(ValueError):
    """本地与远端校准数据存在不可自动合并的分叉。"""


def _prediction_key(pred: dict) -> tuple:
    pid = pred.get("id")
    if pid:
        return ("id", str(pid))
    return (
        "tuple",
        str(pred.get("stock", "")),
        str(pred.get("date", "")),
        str(pred.get("direction", "")),
        str(pred.get("composite_score", "")),
    )


def _merge_prediction(local: dict, remote: dict, conflicts: list[str]) -> dict:
    """合并同一条预测：结算更完整的一侧优先；同窗口结果不同则记冲突。"""
    import copy

    merged = copy.deepcopy(local)
    key = _prediction_key(local)[-1] if _prediction_key(local)[0] == "id" else str(_prediction_key(local))
    for field in (
        "stock",
        "date",
        "direction",
        "expert_scores",
        "composite_score",
        "market_state",
        "horizon",
        "source",
        "confidence",
        "probabilities",
        "abstained_experts",
        "rubric_version",
        "model_version",
        "verify_after",
        "expert_horizons",
        "thresholds",
    ):
        lv = local.get(field)
        rv = remote.get(field)
        if lv in (None, "", {}, []) and rv not in (None, "", {}, []):
            merged[field] = copy.deepcopy(rv)
        elif lv not in (None, "", {}, []) and rv not in (None, "", {}, []) and lv != rv:
            if field in ("stock", "date", "direction", "expert_scores", "composite_score"):
                conflicts.append(f"预测 {key} 字段 {field} 冲突")

    local_windows = local.get("window_results") or {}
    remote_windows = remote.get("window_results") or {}
    merged_windows = copy.deepcopy(local_windows)
    for end, window in remote_windows.items():
        if end not in merged_windows:
            merged_windows[end] = copy.deepcopy(window)
            continue
        existing = merged_windows[end]
        if existing == window:
            continue
        same_outcome = all(
            existing.get(field) == window.get(field) for field in ("actual_return", "actual_direction", "correct")
        )
        if not same_outcome:
            conflicts.append(f"预测 {key} 窗口 {end} 结算结果冲突")
            continue
        # 同结果但专家明细各有补充 → 取并集；同一专家结果冲突则报错。
        existing_experts = dict(existing.get("experts") or {})
        incoming_experts = window.get("experts") or {}
        for name, detail in incoming_experts.items():
            if name in existing_experts and existing_experts[name] != detail:
                conflicts.append(f"预测 {key} 窗口 {end} 专家 {name} 结果冲突")
            else:
                existing_experts[name] = detail
        new_window = dict(existing)
        new_window["experts"] = existing_experts
        merged_windows[end] = new_window
    merged["window_results"] = merged_windows

    local_settled = set(local.get("settled_experts") or [])
    remote_settled = set(remote.get("settled_experts") or [])
    settled = local_settled | remote_settled
    merged["settled_experts"] = sorted(settled)
    merged["verified"] = bool(local.get("verified") or remote.get("verified"))
    marked = (set(local.get("marked_experts") or []) | set(remote.get("marked_experts") or [])) - settled
    if marked:
        merged["marked_experts"] = sorted(marked)
    else:
        merged.pop("marked_experts", None)
    merged["revision"] = max(int(local.get("revision", 1) or 1), int(remote.get("revision", 1) or 1))
    superseded = []
    seen = set()
    for item in list(local.get("superseded") or []) + list(remote.get("superseded") or []):
        marker = json.dumps(item, ensure_ascii=False, sort_keys=True)
        if marker not in seen:
            seen.add(marker)
            superseded.append(item)
    merged["superseded"] = superseded[-10:]
    if local.get("window_thresholds") or remote.get("window_thresholds"):
        merged["window_thresholds"] = {
            **(local.get("window_thresholds") or {}),
            **(remote.get("window_thresholds") or {}),
        }
    if local.get("window_scored_returns") or remote.get("window_scored_returns"):
        merged["window_scored_returns"] = {
            **(local.get("window_scored_returns") or {}),
            **(remote.get("window_scored_returns") or {}),
        }
    if local.get("window_benchmark_returns") or remote.get("window_benchmark_returns"):
        merged["window_benchmark_returns"] = {
            **(local.get("window_benchmark_returns") or {}),
            **(remote.get("window_benchmark_returns") or {}),
        }
    return merged


def _replay_expert_counters(predictions: list[dict]) -> dict[str, dict]:
    """从 window_results 重新统计每位专家的基础计数（用于多端合并去重）。"""
    from experts.calibration import _directional_return, _prediction_is_synthetic

    counters: dict[str, dict] = {}
    for pred in predictions:
        if not isinstance(pred, dict) or _prediction_is_synthetic(pred):
            continue
        windows = pred.get("window_results")
        if not isinstance(windows, dict):
            continue
        for end, window in windows.items():
            if not isinstance(window, dict) or _prediction_is_synthetic(window):
                continue
            actual_return = window.get("actual_return")
            for name, detail in (window.get("experts") or {}).items():
                if not isinstance(detail, dict) or not isinstance(detail.get("correct"), bool):
                    continue
                rec = counters.setdefault(
                    name,
                    {
                        "events": 0,
                        "correct": 0,
                        "slug_win_sum": 0.0,
                        "slug_win_n": 0,
                        "slug_loss_sum": 0.0,
                        "slug_loss_n": 0,
                        "direction_return_sum": 0.0,
                        "direction_return_n": 0,
                        "max_adverse_return": None,
                    },
                )
                correct = detail["correct"]
                rec["events"] += 1
                rec["correct"] += int(correct)
                direction = detail.get("direction")
                if (
                    isinstance(direction, str)
                    and direction not in ("中性", "弃权")
                    and isinstance(actual_return, (int, float))
                ):
                    r = _directional_return(float(actual_return), direction)
                    rec["direction_return_sum"] += r
                    rec["direction_return_n"] += 1
                    rec["max_adverse_return"] = (
                        r if rec["max_adverse_return"] is None else min(rec["max_adverse_return"], r)
                    )
                    if correct:
                        rec["slug_win_sum"] += r
                        rec["slug_win_n"] += 1
                    elif r < 0:
                        rec["slug_loss_sum"] += r
                        rec["slug_loss_n"] += 1
    return counters


def _merge_experts(
    local_experts: dict,
    remote_experts: dict,
    local_preds: list[dict],
    remote_preds: list[dict],
    merged_preds: list[dict],
) -> dict:
    """合并专家累计字段：以合并后的窗口重算为准，再补回旧格式差额。"""
    local_replay = _replay_expert_counters(local_preds)
    remote_replay = _replay_expert_counters(remote_preds)
    merged_replay = _replay_expert_counters(merged_preds)
    names = set(local_experts) | set(remote_experts) | set(merged_replay) | set(local_replay) | set(remote_replay)
    out: dict = {}
    numeric_fields = (
        "slug_win_sum",
        "slug_win_n",
        "slug_loss_sum",
        "slug_loss_n",
        "direction_return_sum",
        "direction_return_n",
        "max_adverse_return",
    )
    for name in sorted(names):
        lraw = local_experts.get(name)
        rraw = remote_experts.get(name)
        lrec: dict = lraw if isinstance(lraw, dict) else {}
        rrec: dict = rraw if isinstance(rraw, dict) else {}
        if not lrec and not rrec:
            base = dict(merged_replay.get(name) or {})
            out[name] = {"events": 0, "correct": 0, **base}
            continue
        merged_base: dict = dict(lrec if len(lrec) >= len(rrec) else rrec)
        rebuild: dict = dict(merged_replay.get(name) or {})
        lreb: dict = local_replay.get(name) or {}
        rreb: dict = remote_replay.get(name) or {}
        legacy_events = max(
            int(lrec.get("events", 0) or 0) - int(lreb.get("events", 0) or 0),
            int(rrec.get("events", 0) or 0) - int(rreb.get("events", 0) or 0),
            0,
        )
        legacy_correct = max(
            int(lrec.get("correct", 0) or 0) - int(lreb.get("correct", 0) or 0),
            int(rrec.get("correct", 0) or 0) - int(rreb.get("correct", 0) or 0),
            0,
        )
        merged_base["events"] = int(rebuild.get("events", 0)) + legacy_events
        merged_base["correct"] = min(merged_base["events"], int(rebuild.get("correct", 0)) + legacy_correct)
        for field in numeric_fields:
            if field in ("max_adverse_return",):
                vals = [
                    v for v in (lreb.get(field), rreb.get(field), rebuild.get(field)) if isinstance(v, (int, float))
                ]
                if vals:
                    merged_base[field] = min(vals)
                continue
            legacy_value = max(
                float(lrec.get(field, 0) or 0) - float(lreb.get(field, 0) or 0),
                float(rrec.get(field, 0) or 0) - float(rreb.get(field, 0) or 0),
                0.0,
            )
            if isinstance(lrec.get(field), int) and isinstance(rrec.get(field), int):
                merged_base[field] = int(float(rebuild.get(field, 0) or 0) + legacy_value)
            else:
                merged_base[field] = round(float(rebuild.get(field, 0) or 0) + legacy_value, 4)
        lessons = []
        seen_lessons = set()
        for item in list(lrec.get("lessons") or []) + list(rrec.get("lessons") or []):
            marker = json.dumps(item, ensure_ascii=False, sort_keys=True)
            if marker not in seen_lessons:
                seen_lessons.add(marker)
                lessons.append(item)
        lessons.sort(key=lambda item: str(item.get("date", "")))
        if lessons:
            merged_base["lessons"] = lessons[-5:]
        else:
            merged_base.pop("lessons", None)
        dates = [str(v) for v in (lrec.get("last_updated"), rrec.get("last_updated")) if v]
        if dates:
            merged_base["last_updated"] = max(dates)
        for field in ("synthetic_events", "synthetic_correct"):
            vals = [int(lrec.get(field, 0) or 0), int(rrec.get(field, 0) or 0)]
            if max(vals) > 0:
                merged_base[field] = max(vals)
        out[name] = merged_base
    return out


def merge_calibration_data(local_data: dict, remote_data: dict) -> dict:
    """合并本地/远端校准库（review P0-5）：按预测 ID 取并集，冲突拒绝自动写入。"""
    if not isinstance(local_data, dict) or not isinstance(remote_data, dict):
        raise SyncConflictError("本地或远端校准数据不是对象")
    if not isinstance(local_data.get("predictions", []), list) or not isinstance(
        remote_data.get("predictions", []), list
    ):
        raise SyncConflictError("predictions 不是列表")
    conflicts: list[str] = []
    merged_by_key: dict[tuple, dict] = {}
    order: list[tuple] = []
    for side in (local_data.get("predictions", []), remote_data.get("predictions", [])):
        for pred in side:
            if not isinstance(pred, dict):
                continue
            key = _prediction_key(pred)
            if key not in merged_by_key:
                merged_by_key[key] = pred
                order.append(key)
            else:
                merged_by_key[key] = _merge_prediction(merged_by_key[key], pred, conflicts)
    if conflicts:
        raise SyncConflictError("；".join(conflicts[:10]))
    merged_predictions = [merged_by_key[key] for key in order]
    merged = {k: v for k, v in remote_data.items() if k not in ("predictions", "experts")}
    for k, v in local_data.items():
        if k not in ("predictions", "experts"):
            merged[k] = v
    merged["predictions"] = merged_predictions
    local_experts_raw = local_data.get("experts")
    remote_experts_raw = remote_data.get("experts")
    local_experts: dict = local_experts_raw if isinstance(local_experts_raw, dict) else {}
    remote_experts: dict = remote_experts_raw if isinstance(remote_experts_raw, dict) else {}
    merged["experts"] = _merge_experts(
        local_experts,
        remote_experts,
        local_data.get("predictions", []),
        remote_data.get("predictions", []),
        merged_predictions,
    )
    return merged


def _validate_remote_data(remote_data: dict) -> str | None:
    """校验远端校准数据基本结构，返回错误信息或 None。"""
    if not isinstance(remote_data, dict) or "predictions" not in remote_data:
        return "远程数据结构无效（缺少 predictions 字段），拒绝写入。"
    predictions = remote_data.get("predictions")
    if not isinstance(predictions, list):
        return "远程数据结构无效（predictions 不是 list），拒绝写入。"
    for i, pred in enumerate(predictions):
        if not isinstance(pred, dict):
            return f"远程数据结构无效（predictions[{i}] 不是 dict），拒绝写入。"
        if "stock" not in pred or "expert_scores" not in pred:
            return f"远程数据结构无效（predictions[{i}] 缺少 stock/expert_scores 键），拒绝写入。"
    experts = remote_data.get("experts", {})
    if not predictions and not experts:
        return "远程数据为空（无 predictions 且无 experts），拒绝覆盖本地数据。"
    return None


def auto(json_output: bool = False) -> dict:
    """自动同步（review P0-5）：拉取+合并+推送，不再用条数比较覆盖任一侧。"""
    from common import atomic_write_json
    from experts.calibration import _calibration_lock

    if not json_output:
        print("🔄 自动同步（合并模式）...")
    local_exists = _CALIBRATION_FILE.exists()
    local_data = json.loads(_CALIBRATION_FILE.read_text(encoding="utf-8")) if local_exists else None
    local_preds = len(local_data.get("predictions", [])) if isinstance(local_data, dict) else 0
    gist_id = _find_gist()
    if not gist_id:
        if local_data is None:
            return {
                "command": "auto",
                "ok": False,
                "pull": None,
                "push": None,
                "decision": "no_local_data",
                "error": "本地无校准数据且远端无 gist",
            }
        if not json_output:
            print("📤 无远程 gist，创建新的...")
        push_result = push(json_output=json_output)
        return {
            "command": "auto",
            "ok": bool(push_result.get("ok")),
            "pull": None,
            "push": push_result,
            "decision": "created",
            "local_predictions": local_preds,
            "remote_predictions": 0,
        }

    remote_data = _get_gist_content(gist_id)
    if remote_data is None:
        return {
            "command": "auto",
            "ok": False,
            "pull": None,
            "push": None,
            "decision": "remote_unreadable",
            "error": "无法读取远程校准数据，未写入任何一侧",
        }
    validation_error = _validate_remote_data(remote_data)
    if validation_error:
        return {
            "command": "auto",
            "ok": False,
            "pull": None,
            "push": None,
            "decision": "invalid_remote",
            "error": validation_error,
        }
    remote_preds = len(remote_data.get("predictions", []))
    if local_data is None:
        with _calibration_lock():
            atomic_write_json(_CALIBRATION_FILE, remote_data)
        return {
            "command": "auto",
            "ok": True,
            "pull": {"command": "pull", "ok": True, "gist_id": gist_id, "predictions": remote_preds},
            "push": None,
            "decision": "pulled",
            "local_predictions": remote_preds,
            "remote_predictions": remote_preds,
        }

    try:
        merged = merge_calibration_data(local_data, remote_data)
    except SyncConflictError as exc:
        if not json_output:
            print(f"❌ 检测到同步冲突，已中止自动写入：{exc}", file=sys.stderr)
        return {
            "command": "auto",
            "ok": False,
            "pull": None,
            "push": None,
            "decision": "conflict",
            "error": str(exc),
            "local_predictions": local_preds,
            "remote_predictions": remote_preds,
        }

    merged_preds = len(merged.get("predictions", []))
    local_changed = merged != local_data
    remote_changed = merged != remote_data
    if local_changed:
        if _CALIBRATION_FILE.exists():
            backup = _CALIBRATION_FILE.with_suffix(".json.bak")
            backup.write_text(_CALIBRATION_FILE.read_text(encoding="utf-8"), encoding="utf-8")
        with _calibration_lock():
            atomic_write_json(_CALIBRATION_FILE, merged)
    result_push: dict | None = None
    if remote_changed:
        if _update_gist(gist_id, merged):
            result_push = {"command": "push", "ok": True, "gist_id": gist_id, "action": "updated"}
        else:
            return {
                "command": "auto",
                "ok": False,
                "pull": None,
                "push": {"command": "push", "ok": False, "gist_id": gist_id, "error": "更新 gist 失败"},
                "decision": "push_failed",
                "error": "本地已合并但远程推送失败",
                "local_predictions": merged_preds,
                "remote_predictions": remote_preds,
            }
    decision = "merged" if (local_changed or remote_changed) else "unchanged"
    if not json_output:
        print(f"✅ 自动同步完成（{decision}）：本地 {local_preds} → {merged_preds} 条，远程 {remote_preds} 条")
    return {
        "command": "auto",
        "ok": True,
        "pull": {"command": "pull", "ok": True, "gist_id": gist_id, "predictions": remote_preds},
        "push": result_push,
        "decision": decision,
        "local_predictions": merged_preds,
        "remote_predictions": merged_preds,
        "local_changed": local_changed,
        "remote_changed": remote_changed,
    }


def status(json_output: bool = False) -> dict:
    """查看同步状态。

    Returns:
        {"command": "status", "local": {...}, "remote": {...}}
    """
    if not json_output:
        print("📊 校准数据同步状态")
        print("=" * 40)

    local_info: dict = {"exists": _CALIBRATION_FILE.exists()}
    # 本地状态
    if _CALIBRATION_FILE.exists():
        local_data = json.loads(_CALIBRATION_FILE.read_text(encoding="utf-8"))
        local_preds = len(local_data.get("predictions", []))
        local_verified = sum(1 for p in local_data.get("predictions", []) if p.get("verified"))
        local_experts = sum(1 for v in local_data.get("experts", {}).values() if v.get("events", 0) > 0)
        local_info.update({"predictions": local_preds, "verified": local_verified, "experts_with_data": local_experts})
        if not json_output:
            print(f"本地: {local_preds} 条预测（{local_verified} 已验证），{local_experts} 位专家有数据")
    else:
        if not json_output:
            print("本地: 无数据")

    # 远程状态
    gist_id = _find_gist()
    remote_info: dict = {"gist_id": gist_id, "readable": False}
    if gist_id:
        remote_data = _get_gist_content(gist_id)
        if remote_data:
            remote_preds = len(remote_data.get("predictions", []))
            remote_verified = sum(1 for p in remote_data.get("predictions", []) if p.get("verified"))
            remote_info.update({"readable": True, "predictions": remote_preds, "verified": remote_verified})
            if not json_output:
                print(f"远程: {remote_preds} 条预测（{remote_verified} 已验证），gist: {gist_id}")
        else:
            if not json_output:
                print(f"远程: gist {gist_id} 存在但无法读取")
    else:
        if not json_output:
            print("远程: 无 gist")

    return {"command": "status", "local": local_info, "remote": remote_info}


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 解析器（抽出为函数，测试可直接断言参数契约）。"""
    parser = create_parser(description="校准数据 GitHub Gist 双向同步")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pull", action="store_true", help="从 gist 拉取校准数据")
    group.add_argument("--push", action="store_true", help="推送本地校准数据到 gist")
    group.add_argument("--auto", action="store_true", help="自动同步")
    group.add_argument("--status", action="store_true", help="查看同步状态")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    json_output = bool(getattr(args, "json_output", False))

    if args.pull:
        result = pull(json_output=json_output)
    elif args.push:
        result = push(json_output=json_output)
    elif args.auto:
        result = auto(json_output=json_output)
    else:
        result = status(json_output=json_output)

    # review §4.11：`-j` 此前被继承却从不输出 JSON（`--status -j` 打中文表格 rc=0）。
    # 现在统一在 main 出口输出结构化结果，stdout 只有合法 JSON。
    if json_output:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
