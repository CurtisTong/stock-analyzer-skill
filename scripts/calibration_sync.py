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


def auto(json_output: bool = False) -> dict:
    """自动同步：先拉取，再推送（本地数据更多时覆盖远程）。

    Returns:
        {"command": "auto", "ok": bool, "pull": {...}, "push": {...},
         "decision": "pushed"|"skipped"|"no_remote", "error"?}
    """
    if not json_output:
        print("🔄 自动同步...")
    pull_result = pull(json_output=json_output)

    if not _CALIBRATION_FILE.exists():
        return {
            "command": "auto",
            "ok": False,
            "pull": pull_result,
            "push": None,
            "decision": "no_local_data",
            "error": "拉取后本地仍无校准数据",
        }

    local_data = json.loads(_CALIBRATION_FILE.read_text(encoding="utf-8"))
    local_preds = len(local_data.get("predictions", []))

    gist_id = _find_gist()
    if gist_id:
        remote_data = _get_gist_content(gist_id)
        remote_preds = len(remote_data.get("predictions", [])) if remote_data else 0

        if local_preds >= remote_preds:
            if not json_output:
                print(f"📤 本地数据更多（{local_preds} vs {remote_preds}），推送到远程...")
            push_result = push(json_output=json_output)
            return {
                "command": "auto",
                "ok": bool(push_result.get("ok")),
                "pull": pull_result,
                "push": push_result,
                "decision": "pushed",
                "local_predictions": local_preds,
                "remote_predictions": remote_preds,
            }
        else:
            if not json_output:
                print(f"📥 远程数据更多（{remote_preds} vs {local_preds}），跳过推送。")
            return {
                "command": "auto",
                "ok": True,
                "pull": pull_result,
                "push": None,
                "decision": "skipped",
                "local_predictions": local_preds,
                "remote_predictions": remote_preds,
            }
    else:
        if not json_output:
            print("📤 无远程 gist，创建新的...")
        push_result = push(json_output=json_output)
        return {
            "command": "auto",
            "ok": bool(push_result.get("ok")),
            "pull": pull_result,
            "push": push_result,
            "decision": "created",
            "local_predictions": local_preds,
            "remote_predictions": 0,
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
