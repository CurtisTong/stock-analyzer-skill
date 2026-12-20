#!/usr/bin/env python3
"""Skill description 触发评估工具。

数据集在 skills/_shared/evals/trigger_queries.json：
  - train / validation 各 20 条（10 正例 + 10 近义负例/越界例）；
  - 每条查询跑 runs_per_query=3 次，按 pass_threshold 判定该条通过；
  - 正例：目标 skill 被调用；负例：目标 skill 不被调用。

离线模式 --check-dataset 只校验结构/覆盖，不调用模型或网络。
真实 runner 需要本机有 `claude` CLI（`claude -p <query> --output-format stream-json`，
只挂载 Skill 工具并限制 1 轮，避免触发后继续执行耗时的业务脚本）。
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
DATASET_PATH = PKG_ROOT / "skills" / "_shared" / "evals" / "trigger_queries.json"
SKILL_NAMES = frozenset(
    {
        "stock",
        "stock-technical",
        "market",
        "sector",
        "portfolio",
        "portfolio-web",
        "portfolio-natural",
        "screener",
        "backtest",
        "research",
        "learn",
        "stock-help",
    }
)


def load_dataset(path: Path = DATASET_PATH) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def check_dataset(data: dict) -> list[str]:
    """返回结构/覆盖错误列表；为空表示通过。"""
    errors: list[str] = []
    if data.get("runs_per_query") != 3:
        errors.append(f"runs_per_query 应为 3，实际 {data.get('runs_per_query')!r}")
    threshold = data.get("pass_threshold")
    if not isinstance(threshold, (int, float)) or not 0 < threshold < 1:
        errors.append(f"pass_threshold 应在 (0,1)，实际 {threshold!r}")
    splits = data.get("splits")
    if not isinstance(splits, dict) or set(splits) != {"train", "validation"}:
        errors.append("splits 必须只包含 train 与 validation")
        return errors
    seen_ids: set[str] = set()
    positive_skills: set[str] = set()
    for split_name, queries in splits.items():
        if not isinstance(queries, list) or len(queries) != 20:
            errors.append(f"{split_name}: 应包含 20 条查询")
            continue
        positives = [q for q in queries if q.get("should_trigger") is True]
        negatives = [q for q in queries if q.get("should_trigger") is False]
        if len(positives) != 10 or len(negatives) != 10:
            errors.append(f"{split_name}: 应为 10 正例 + 10 负例，实际 {len(positives)}/{len(negatives)}")
        for q in queries:
            qid = q.get("id")
            if not qid or qid in seen_ids:
                errors.append(f"{split_name}: 缺少或重复 id: {qid!r}")
            seen_ids.add(str(qid))
            if not q.get("query", "").strip():
                errors.append(f"{split_name}/{qid}: query 为空")
            target = q.get("target_skill")
            if target not in SKILL_NAMES:
                errors.append(f"{split_name}/{qid}: target_skill 非法: {target!r}")
            expected = q.get("expected_skill")
            if expected is not None and expected not in SKILL_NAMES:
                errors.append(f"{split_name}/{qid}: expected_skill 非法: {expected!r}")
            if not isinstance(q.get("should_trigger"), bool):
                errors.append(f"{split_name}/{qid}: should_trigger 必须为布尔值")
            if q.get("should_trigger") is True and target in SKILL_NAMES:
                positive_skills.add(target)
    missing = SKILL_NAMES - positive_skills
    if missing:
        errors.append(f"正例未覆盖以下 skill: {sorted(missing)}")
    return errors


def is_skill_invoked(payload: object, target: str) -> bool:
    """递归检查 Claude Code JSON 输出中是否调用了 Skill 工具且目标匹配。"""
    if isinstance(payload, dict):
        if payload.get("type") == "tool_use" and payload.get("name") == "Skill":
            data = payload.get("input") or {}
            invoked = data.get("skill") or data.get("name") or data.get("command") or ""
            if isinstance(invoked, str) and invoked.split(":")[-1] == target:
                return True
        return any(is_skill_invoked(v, target) for v in payload.values())
    if isinstance(payload, list):
        return any(is_skill_invoked(v, target) for v in payload)
    return False


def parse_claude_output(stdout: str) -> object | None:
    """解析 Claude Code 输出：兼容单 JSON（旧版）与 stream-json 多行事件。"""
    try:
        return json.loads(stdout)
    except json.JSONDecodeError:
        pass
    events = []
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return events or None


def run_query(claude_bin: str, query: str, target: str, timeout: int) -> bool:
    try:
        proc = subprocess.run(
            [
                claude_bin,
                "-p",
                query,
                "--output-format",
                "stream-json",
                "--verbose",
                "--max-turns",
                "1",
                "--tools",
                "Skill",
            ],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    # --max-turns 1 在已捕获 tool_use 事件后可能以非零码结束（error_max_turns）；
    # 触发判定只看事件流中是否出现目标 Skill 调用，认证/启动失败仍解析不到 tool_use。
    payload = parse_claude_output(proc.stdout)
    if payload is None:
        return False
    return is_skill_invoked(payload, target)


def evaluate(data: dict, split: str, runs: int, claude_bin: str, timeout: int) -> dict:
    queries = data["splits"][split]
    threshold = float(data.get("pass_threshold", 0.5))
    rows = []
    for q in queries:
        target = q["target_skill"]
        triggers = sum(1 for _ in range(runs) if run_query(claude_bin, q["query"], target, timeout))
        rate = triggers / runs
        passed = rate >= threshold if q["should_trigger"] else rate < threshold
        rows.append(
            {
                "id": q["id"],
                "query": q["query"],
                "target_skill": target,
                "expected_skill": q.get("expected_skill"),
                "should_trigger": q["should_trigger"],
                "triggers": triggers,
                "runs": runs,
                "trigger_rate": round(rate, 3),
                "passed": passed,
            }
        )
    passed_count = sum(1 for r in rows if r["passed"])
    return {
        "split": split,
        "runs_per_query": runs,
        "pass_threshold": threshold,
        "passed": passed_count,
        "total": len(rows),
        "pass_rate": round(passed_count / len(rows), 3) if rows else 0.0,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill description 触发评估")
    parser.add_argument("--dataset", default=str(DATASET_PATH))
    parser.add_argument("--check-dataset", action="store_true", help="只校验数据集结构（离线）")
    parser.add_argument("--run", action="store_true", help="调用真实 claude CLI 运行评估")
    parser.add_argument("--split", choices=["train", "validation", "all"], default="validation")
    parser.add_argument("--runs", type=int, help="每查询运行次数（默认取数据集 runs_per_query）")
    parser.add_argument("--claude-bin", default="claude")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--out", help="把评估报告写入 JSON 文件")
    args = parser.parse_args(argv)

    try:
        data = load_dataset(Path(args.dataset))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"❌ 无法读取数据集: {exc}", file=sys.stderr)
        return 1
    errors = check_dataset(data)
    if errors:
        print("❌ 触发评估数据集校验失败：", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    if args.check_dataset or not args.run:
        total = sum(len(v) for v in data["splits"].values())
        print(f"✅ 触发评估数据集通过：train/validation 各 20 条，共 {total} 条，runs={data['runs_per_query']}")
        return 0

    claude_bin = shutil.which(args.claude_bin) or (args.claude_bin if Path(args.claude_bin).is_file() else None)
    if not claude_bin:
        print(f"❌ 未找到 claude CLI（{args.claude_bin}），无法执行真实评估", file=sys.stderr)
        return 2
    splits = ["train", "validation"] if args.split == "all" else [args.split]
    runs = args.runs or int(data.get("runs_per_query", 3))
    reports = [evaluate(data, split, runs, claude_bin, args.timeout) for split in splits]
    for report in reports:
        print(
            f"{report['split']}: {report['passed']}/{report['total']} passed "
            f"(pass_rate={report['pass_rate']}, runs={report['runs_per_query']})"
        )
        for row in report["rows"]:
            if not row["passed"]:
                print(f"  FAIL {row['id']} {row['target_skill']} rate={row['trigger_rate']} :: {row['query']}")
    if args.out:
        Path(args.out).write_text(json.dumps({"reports": reports}, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all(r["pass_rate"] == 1.0 for r in reports) else 1


if __name__ == "__main__":
    sys.exit(main())
