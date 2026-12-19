"""RSI 配置自动落盘（yaml 注释保留）。

把 `rsi_iteration` 的 recommendations 映射到 `scripts/config/rsi.yaml` 的可开关项：

- `scoring_enabled`: `enable_candidate` → true；`keep_disabled` → false；
  `hold_for_oos` / `not_evaluated` 等非确定性建议 → 不自动改；
- `adaptive_enabled`: 同上（当前证据层始终建议 `keep_disabled`）。

安全约束：
- 只接受 `git.dirty=false` 的决策记录（自动化在干净提交树生成记录后才可改默认）；
- 开启（true）额外要求 `evidence.n_pools >= 2`，单池过线只给 `hold_for_oos`，不得绕过；
- 只改目标 `enabled:` 行，保留注释与其他内容；写入前用 YAML 解析校验「恰好只改了目标键」；
- 返回 skipped 原因，便于自动化报告审计。

默认 CLI 不会调用本模块；只有显式 `rsi_iteration --auto-apply-config` 或定时刷新脚本才启用。
"""

from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Any

import yaml

from config.rsi import get_rsi_config

RSI_YAML_PATH = Path(__file__).resolve().parent / "rsi.yaml"

# recommendation key -> (section, field, applied key)
_SWITCH_MAP: dict[str, tuple[str, str, str]] = {
    "scoring_enabled": ("scoring", "enabled", "scoring_enabled"),
    "adaptive_enabled": ("adaptive", "enabled", "adaptive_enabled"),
}


def plan_config_changes(record: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """从决策记录推导需要修改的配置项，返回 (changes, skipped)。"""
    changes: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    git = record.get("git") or {}
    if git.get("dirty"):
        return [], [{"key": "*", "reason": "record_dirty"}]
    evidence = record.get("evidence") or {}
    n_pools = int(evidence.get("n_pools") or 1)
    applied = record.get("applied") or {}
    recommendations = record.get("recommendations") or {}
    for rec_key, advice in recommendations.items():
        if rec_key not in _SWITCH_MAP:
            skipped.append({"key": rec_key, "recommendation": advice, "reason": "no_config_switch"})
            continue
        section, field, applied_key = _SWITCH_MAP[rec_key]
        if advice == "enable_candidate":
            desired = True
        elif advice == "keep_disabled":
            desired = False
        else:
            skipped.append({"key": rec_key, "recommendation": advice, "reason": "not_decisive"})
            continue
        if desired and n_pools < 2:
            skipped.append({"key": rec_key, "recommendation": advice, "reason": "requires_2_pools_oos"})
            continue
        current = bool(applied.get(applied_key, False))
        if current == desired:
            continue
        changes.append(
            {
                "key": rec_key,
                "section": section,
                "field": field,
                "path": f"rsi.{section}.{field}",
                "from": current,
                "to": desired,
            }
        )
    return changes, skipped


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _set_yaml_bool(text: str, section: str, field: str, desired: bool) -> str:
    """只改 `rsi.<section>.<field>` 这一个布尔值，保留其余文本与注释。"""
    lines = text.splitlines()
    had_trailing_newline = text.endswith("\n")
    rsi_idx = next((i for i, line in enumerate(lines) if re.match(r"^rsi:\s*(#.*)?$", line)), None)
    if rsi_idx is None:
        raise ValueError("rsi.yaml 缺少顶层 rsi: 配置段")
    sec_idx: int | None = None
    sec_indent = 0
    for i in range(rsi_idx + 1, len(lines)):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = _indent_of(raw)
        if indent == 0:
            break
        if re.match(rf"^\s+{re.escape(section)}\s*:\s*(#.*)?$", raw):
            sec_idx = i
            sec_indent = indent
            break
    if sec_idx is None:
        raise ValueError(f"rsi.yaml 缺少 {section}: 配置段")
    block_end = len(lines)
    for i in range(sec_idx + 1, len(lines)):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if _indent_of(raw) <= sec_indent:
            block_end = i
            break
    # 子项缩进：取该段内第一条非空、非注释、非列表行的缩进
    child_indent: int | None = None
    for i in range(sec_idx + 1, block_end):
        stripped = lines[i].strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            continue
        child_indent = _indent_of(lines[i])
        break
    if child_indent is None:
        child_indent = sec_indent + 2
    target_idx: int | None = None
    for i in range(sec_idx + 1, block_end):
        if _indent_of(lines[i]) != child_indent:
            continue
        if re.match(rf"^\s*{re.escape(field)}\s*:\s*[^#]*?(?:#.*)?$", lines[i]):
            target_idx = i
            break
    value_text = "true" if desired else "false"
    if target_idx is None:
        new_line = " " * child_indent + f"{field}: {value_text}"
        lines.insert(block_end, new_line)
    else:
        line = lines[target_idx]
        comment = ""
        # 保留行尾注释
        if "#" in line:
            comment = "  " + line.split("#", 1)[1]
            comment = "  #" + line.split("#", 1)[1]
        lines[target_idx] = " " * child_indent + f"{field}: {value_text}" + comment
    out = "\n".join(lines)
    if had_trailing_newline:
        out += "\n"
    return out


def patch_rsi_yaml_text(text: str, changes: list[dict[str, Any]]) -> str:
    """按 changes 生成新 YAML 文本（不写盘）。"""
    new_text = text
    for change in changes:
        new_text = _set_yaml_bool(new_text, str(change["section"]), str(change["field"]), bool(change["to"]))
    return new_text


def apply_config_changes(
    changes: list[dict[str, Any]],
    *,
    yaml_path: Path | str = RSI_YAML_PATH,
    dry_run: bool = False,
) -> dict[str, Any]:
    """校验并写入 YAML 变更；写入前确认解析结果只改了目标键。"""
    path = Path(yaml_path)
    if not changes:
        return {"changed": False, "written": False, "path": str(path), "changes": []}
    original_text = path.read_text(encoding="utf-8")
    old_data = yaml.safe_load(original_text) or {}
    if not isinstance(old_data, dict) or not isinstance(old_data.get("rsi"), dict):
        raise ValueError(f"rsi.yaml 解析结果缺少 rsi 根节点：{path}")
    new_text = patch_rsi_yaml_text(original_text, changes)
    new_data = yaml.safe_load(new_text) or {}
    expected = copy.deepcopy(old_data)
    for change in changes:
        section = str(change["section"])
        field = str(change["field"])
        old_value = ((old_data.get("rsi") or {}).get(section) or {}).get(field)
        if bool(old_value) != bool(change["from"]):
            raise ValueError(
                f"rsi.yaml 当前值与变更前置条件不一致：rsi.{section}.{field} "
                f"yaml={old_value!r} expected_from={change['from']!r}"
            )
        expected.setdefault("rsi", {}).setdefault(section, {})[field] = bool(change["to"])
    if new_data != expected:
        raise ValueError("rsi.yaml 变更校验失败：除目标 enabled 键外出现其他语义变化")
    if not dry_run:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(new_text, encoding="utf-8")
        tmp.replace(path)
    return {"changed": True, "written": not dry_run, "path": str(path), "changes": changes}


def apply_record_recommendations(
    record: dict[str, Any],
    *,
    yaml_path: Path | str = RSI_YAML_PATH,
    dry_run: bool = False,
) -> dict[str, Any]:
    """从决策记录规划并应用配置变更（默认只写目标键）。"""
    changes, skipped = plan_config_changes(record)
    # 写入前与当前配置核对：若记录 applied 与 YAML 实际值不一致，拒绝静默写入
    if changes:
        current = get_rsi_config()
        for change in changes:
            actual = bool((current.get(change["section"]) or {}).get(change["field"], False))
            expected_from = bool(change["from"])
            if actual != expected_from:
                raise ValueError(
                    f"记录 applied 与 rsi.yaml 不一致：{change['path']} "
                    f"record={expected_from} yaml={actual}"
                )
    result = apply_config_changes(changes, yaml_path=yaml_path, dry_run=dry_run)
    result["skipped"] = skipped
    return result
