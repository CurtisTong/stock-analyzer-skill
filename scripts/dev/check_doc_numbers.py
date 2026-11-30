#!/usr/bin/env python3
"""文档声明数字单源校验（review 2026-11-30 §13.5-5 / role-maint A-5）。

背景：对外声称的"39/37 个 fetcher""3800+ / 3869 项测试""247 个测试文件""docs/
共 87 份 Markdown / 51 活跃 + 36 归档"等数字分散在 docs/positioning.md、README.md、
docs/product-architecture.md、docs/INDEX.md 中，历史上手工维护多次漂移（审查报告
§3.1/audit-eng §4 对账表）。本脚本把"实测值"与"文档声明值"放在一次对账里，作为
pre-commit / CI 门禁，防止大范围漂移无人发现。

实测值来源（全部现场计算，不读缓存）：
  - fetcher 类总数 / 核心链：AST 扫描 ``scripts/fetchers/`` 下的 ``ClassDef``。
    口径与 docs/product-architecture.md §2.1 一致——``BaseFetcher`` 直接子类
    （不含抽象基类 ``BaseBulkQuoteFetcher``）为 **核心链 37**；再加
    ``BaseBulkQuoteFetcher`` 的 2 个间接子类（akshare_quote / efinance_quote）为
    对外总数 **39**；
  - pytest 收集测试数：``python -m pytest --collect-only -q`` 解析 "N tests collected"；
  - tests/ 测试文件数：``tests/**/test_*.py`` 文件数；
  - docs/ Markdown 份数：``docs/**/*.md``（活跃 = 非 archive/，归档 = archive/ 下）；
  - docs/INDEX.md 相对链接数：复用 ``check_docs_links.parse_links`` 的解析口径。

判定规则（三类，写在 ``RULES`` 里逐条声明）：
  1. ``exact`` 精确相等——结构/清单类数字（fetcher 数、docs 份数、INDEX 链接条数）。
     代码结构或文档清单变化时必须显式同步，不允许静默漂移；
  2. ``floor`` 下限——文档里的 "N+ / N 以上" 承诺（如 "3800+ 项自动化测试"）。
     实测 ≥ 声明即通过，测试增长不会让门禁变红，只有规模跌破承诺才失败；
  3. ``drift`` 允许区间——带日期的历史实测量（如 "实测 3869 项，2026-11-30"、
     "全量 3857 passed"、"247 个测试文件"）。这类数字天然随测试增减而变，
     允许 ``tolerance``（默认 ±10%，测试文件数 ±5%）的漂移；超出才提示更新文档，
     避免"每次新增一个测试就红"。

用法::

    python3 scripts/dev/check_doc_numbers.py            # 只打印对账报告，exit 0
    python3 scripts/dev/check_doc_numbers.py --check    # 不一致时 exit 1（门禁）
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FETCHERS_DIR = REPO_ROOT / "scripts" / "fetchers"
TESTS_DIR = REPO_ROOT / "tests"
DOCS_DIR = REPO_ROOT / "docs"
INDEX_FILE = DOCS_DIR / "INDEX.md"

# ---- metric keys ----
FETCHER_TOTAL = "fetcher_total"
FETCHER_CORE = "fetcher_core"
TESTS_COLLECTED = "tests_collected"
TEST_FILES = "test_files"
DOCS_TOTAL = "docs_total"
DOCS_ACTIVE = "docs_active"
DOCS_ARCHIVE = "docs_archive"
DOCS_LINKS = "docs_links"

METRIC_LABELS = {
    FETCHER_TOTAL: "fetcher 类总数（AST：直接子类 + 2 个间接子类）",
    FETCHER_CORE: "fetcher 核心链（AST：直接继承 BaseFetcher）",
    TESTS_COLLECTED: "pytest 收集测试数（--collect-only）",
    TEST_FILES: "tests/ 下测试文件数（test_*.py）",
    DOCS_TOTAL: "docs/ Markdown 总数",
    DOCS_ACTIVE: "docs/ 活跃 Markdown（非 archive/）",
    DOCS_ARCHIVE: "docs/ 归档 Markdown（archive/）",
    DOCS_LINKS: "docs/INDEX.md 相对链接数",
}


# ---------------------------------------------------------------------------
# 声明规则表：文档 → 指标 → 正则（group 1 为声明数字）→ 判定类型
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Rule:
    doc: str
    metric: str
    pattern: re.Pattern[str]
    kind: str  # "exact" | "floor" | "drift"
    tolerance: float = 0.0


def _r(pattern: str) -> re.Pattern[str]:
    return re.compile(pattern)


RULES: tuple[Rule, ...] = (
    # === fetcher 结构数：exact（代码结构变化必须显式同步文档）===
    Rule("docs/positioning.md", FETCHER_TOTAL, _r(r"(\d+)\s*个\s*fetcher\s*类"), "exact"),
    Rule("docs/positioning.md", FETCHER_TOTAL, _r(r"(\d+)\s*fetcher\s*故障转移"), "exact"),
    Rule("docs/positioning.md", FETCHER_CORE, _r(r"其中\s*(\d+)\s*个在核心"), "exact"),
    Rule("docs/positioning.md", FETCHER_CORE, _r(r"核心链\s*(\d+)"), "exact"),
    Rule("README.md", FETCHER_TOTAL, _r(r"(\d+)\s*个\s*fetcher\s*类"), "exact"),
    Rule("README.md", FETCHER_CORE, _r(r"核心链\s*(\d+)"), "exact"),
    Rule("README.md", FETCHER_CORE, _r(r"核心故障转移链\s*(\d+)\s*个"), "exact"),
    Rule("docs/product-architecture.md", FETCHER_TOTAL, _r(r"(\d+)\s*个\s*fetcher\s*类"), "exact"),
    Rule("docs/product-architecture.md", FETCHER_TOTAL, _r(r"具体类共\s*\**\s*(\d+)\s*个"), "exact"),
    Rule("docs/product-architecture.md", FETCHER_TOTAL, _r(r"(\d+)\s*个实测\s*fetcher"), "exact"),
    Rule("docs/product-architecture.md", FETCHER_TOTAL, _r(r"\*\*合计\*\*\s*\|\s*\*\*(\d+)\*\*"), "exact"),
    Rule("docs/product-architecture.md", FETCHER_CORE, _r(r"对外口径\s*(\d+)"), "exact"),
    Rule("docs/product-architecture.md", FETCHER_CORE, _r(r"核心链\s*(\d+)"), "exact"),
    # === 测试规模：floor 承诺 + drift 历史实测量 ===
    Rule("docs/positioning.md", TESTS_COLLECTED, _r(r"(\d+)\+\s*项自动化测试"), "floor"),
    # positioning 的 "实测 3869 项" 为带日期的 collect-only 历史实测
    Rule("docs/positioning.md", TESTS_COLLECTED, _r(r"实测\s*(\d+)\s*项"), "drift", 0.10),
    # README 的 "全量 N passed" 以收集总数为上界做 ±10% 漂移判定（passed ≤ collected）
    Rule("README.md", TESTS_COLLECTED, _r(r"全量\s*(\d+)\s*passed"), "drift", 0.10),
    # product-architecture 只校验 "测试 N+" 下限；其 "3365 passed" 是 2026-11-21
    # 审查时点的历史记录，不参与漂移门禁（避免与 collect-only 口径混用）
    Rule("docs/product-architecture.md", TESTS_COLLECTED, _r(r"测试\s*(\d+)\+"), "floor"),
    Rule("docs/positioning.md", TEST_FILES, _r(r"(\d+)\s*个测试文件"), "drift", 0.05),
    # === 文档计数：exact（INDEX 是文档清单的单一事实源）===
    Rule("docs/INDEX.md", DOCS_TOTAL, _r(r"共\s*\**\s*(\d+)\s*份\*\*\s*Markdown"), "exact"),
    Rule("docs/INDEX.md", DOCS_ACTIVE, _r(r"活跃\s*\**\s*(\d+)\s*份\*\*"), "exact"),
    Rule("docs/INDEX.md", DOCS_ARCHIVE, _r(r"历史归档\s*\**\s*(\d+)\s*份\*\*"), "exact"),
    Rule("docs/INDEX.md", DOCS_LINKS, _r(r"本索引\s*\**\s*(\d+)\s*条相对链接"), "exact"),
)


# ---------------------------------------------------------------------------
# 实测值采集
# ---------------------------------------------------------------------------


def count_fetcher_classes(fetchers_dir: Path = FETCHERS_DIR) -> tuple[int, int]:
    """AST 统计 fetcher 类数，返回 (对外总数, 核心链数)。"""
    direct: list[str] = []
    indirect: list[str] = []
    for py_file in sorted(Path(fetchers_dir).rglob("*.py")):
        if "_common" in py_file.parts:
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            bases = {ast.unparse(base) for base in node.bases}
            if "BaseBulkQuoteFetcher" in bases:
                indirect.append(node.name)
            elif "BaseFetcher" in bases and node.name != "BaseBulkQuoteFetcher":
                direct.append(node.name)
    return len(direct) + len(indirect), len(direct)


class CollectionError(RuntimeError):
    """pytest 收集失败 / 输出无法解析，测试数不可信。"""


def count_collected_tests(repo_root: Path = REPO_ROOT) -> int:
    """运行 pytest --collect-only 并解析收集数（不执行测试）。"""
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)  # 不继承调用方的 -k/-m 等过滤参数
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=600,
        env=env,
    )
    output = f"{proc.stdout}\n{proc.stderr}"
    errors = re.search(r"(\d+)\s+errors?\b", output)
    match = re.search(r"(\d+)\s+tests?\s+collected", output)
    if match is None:
        tail = "\n".join(output.strip().splitlines()[-12:])
        raise CollectionError(f"pytest 收集失败（无法解析 'N tests collected'）:\n{tail}")
    if errors and int(errors.group(1)) > 0:
        raise CollectionError(f"pytest 收集存在 {errors.group(1)} 个错误，测试数不可信（先修收集错误再跑本门禁）")
    return int(match.group(1))


def count_test_files(tests_dir: Path = TESTS_DIR) -> int:
    """tests/ 下 test_*.py 测试文件数（与 positioning.md "N 个测试文件" 口径一致）。"""
    return sum(1 for path in Path(tests_dir).rglob("test_*.py") if path.is_file())


def count_docs(docs_dir: Path = DOCS_DIR) -> tuple[int, int, int]:
    """返回 (Markdown 总数, 活跃数, 归档数)；归档 = archive/ 子目录下。"""
    archive_dir = Path(docs_dir) / "archive"
    files = [path for path in Path(docs_dir).rglob("*.md") if path.is_file()]
    archived = sum(1 for path in files if archive_dir in path.parents)
    return len(files), len(files) - archived, archived


def _load_sibling_module(name: str):
    """按文件路径加载同目录脚本，避免 sys.path 污染（也便于测试 importlib 加载）。"""
    path = Path(__file__).resolve().with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - 文件缺失即部署错误
        raise RuntimeError(f"无法加载同目录脚本: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def count_index_links(index_file: Path = INDEX_FILE) -> int:
    """docs/INDEX.md 相对链接条数（口径复用 check_docs_links）。"""
    module = _load_sibling_module("check_docs_links")
    return len(module.parse_links(Path(index_file)))


def collect_actuals(repo_root: Path = REPO_ROOT) -> tuple[dict[str, int | None], list[str]]:
    """采集全部实测值；无法采集的指标记为 None 并附错误说明。"""
    repo_root = Path(repo_root)
    actuals: dict[str, int | None] = {}
    errors: list[str] = []

    total, core = count_fetcher_classes(repo_root / "scripts" / "fetchers")
    actuals[FETCHER_TOTAL] = total
    actuals[FETCHER_CORE] = core

    try:
        actuals[TESTS_COLLECTED] = count_collected_tests(repo_root)
    except (CollectionError, subprocess.TimeoutExpired) as exc:
        actuals[TESTS_COLLECTED] = None
        errors.append(str(exc))

    actuals[TEST_FILES] = count_test_files(repo_root / "tests")

    docs_total, docs_active, docs_archive = count_docs(repo_root / "docs")
    actuals[DOCS_TOTAL] = docs_total
    actuals[DOCS_ACTIVE] = docs_active
    actuals[DOCS_ARCHIVE] = docs_archive

    try:
        actuals[DOCS_LINKS] = count_index_links(repo_root / "docs" / "INDEX.md")
    except FileNotFoundError as exc:
        actuals[DOCS_LINKS] = None
        errors.append(f"docs/INDEX.md 缺失: {exc}")

    return actuals, errors


# ---------------------------------------------------------------------------
# 声明提取与判定
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Declaration:
    rule: Rule
    line: int
    declared: int


@dataclass(frozen=True)
class Finding:
    message: str


def iter_declarations(doc: str, pattern: re.Pattern[str], repo_root: Path = REPO_ROOT) -> list[tuple[int, int]]:
    """在文档中逐行匹配声明，返回 [(行号, 声明数字)]。"""
    path = Path(repo_root) / doc
    text = path.read_text(encoding="utf-8")
    found: list[tuple[int, int]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for match in pattern.finditer(line):
            found.append((lineno, int(match.group(1))))
    return found


def collect_declarations(
    repo_root: Path = REPO_ROOT,
) -> tuple[list[Declaration], list[Finding]]:
    """按 RULES 提取全部声明；规则一条都没匹配到时返回 Finding（防止文档改写后静默失效）。"""
    declarations: list[Declaration] = []
    missing: list[Finding] = []
    for rule in RULES:
        hits = iter_declarations(rule.doc, rule.pattern, repo_root)
        if not hits:
            missing.append(
                Finding(
                    f"声明缺失: {rule.doc} 中未找到 {METRIC_LABELS.get(rule.metric, rule.metric)} "
                    f"的声明（规则正则为 {rule.pattern.pattern!r}；文档改写后需同步更新本脚本规则）"
                )
            )
        for lineno, declared in hits:
            declarations.append(Declaration(rule=rule, line=lineno, declared=declared))
    return declarations, missing


def rule_verdict(rule: Rule, declared: int, actual: int) -> tuple[bool, str]:
    """单条声明的判定，返回 (是否通过, 结论文本)。"""
    if rule.kind == "exact":
        return declared == actual, f"实测 {actual}"
    if rule.kind == "floor":
        return actual >= declared, f"实测 {actual}（下限 {declared}）"
    if rule.kind == "drift":
        if actual <= 0:  # pragma: no cover - 防御性分支
            return False, f"实测 {actual} 无法计算漂移"
        drift = abs(actual - declared) / actual
        ok = drift <= rule.tolerance + 1e-9
        return ok, f"实测 {actual}，漂移 {drift:.1%}（允许 {rule.tolerance:.0%}）"
    raise ValueError(f"未知判定类型: {rule.kind}")  # pragma: no cover


def evaluate(declarations: list[Declaration], actuals: dict[str, int | None]) -> list[Finding]:
    """对全部声明做实测对账，返回不一致项。"""
    findings: list[Finding] = []
    for decl in declarations:
        rule = decl.rule
        actual = actuals.get(rule.metric)
        if actual is None:
            findings.append(
                Finding(
                    f"{rule.doc}:{decl.line} 声明 {decl.declared}，但 {METRIC_LABELS.get(rule.metric, rule.metric)} "
                    "实测值采集失败，无法对账"
                )
            )
            continue
        ok, verdict = rule_verdict(rule, decl.declared, actual)
        if not ok:
            findings.append(
                Finding(
                    f"{rule.doc}:{decl.line} 声明 {decl.declared} 与实测不一致（{verdict}，"
                    f"判定 {rule.kind}）→ 请同步更新文档数字"
                )
            )
    return findings


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def check(repo_root: Path = REPO_ROOT) -> int:
    """执行对账并打印报告；存在不一致 / 采集失败 / 声明缺失时返回 1。"""
    repo_root = Path(repo_root)
    actuals, errors = collect_actuals(repo_root)
    declarations, missing = collect_declarations(repo_root)
    collection_findings = errors_to_findings(errors) + missing
    mismatch_findings = evaluate(declarations, actuals)
    findings = collection_findings + mismatch_findings

    print("📊 文档声明数字单源对账")
    print(f"   仓库根: {repo_root}")
    print("\n实测值（AST / pytest --collect-only / 文件系统 / 链接解析）：")
    for metric, label in METRIC_LABELS.items():
        value = actuals.get(metric)
        shown = "采集失败" if value is None else str(value)
        print(f"   {label:<48} {shown}")

    print("\n声明数字对账：")
    ok_count = 0
    for decl in declarations:
        actual = actuals.get(decl.rule.metric)
        if actual is None:
            print(f"   ❌ {decl.rule.doc}:{decl.line} 声明 {decl.declared} → 实测值采集失败")
            continue
        ok, verdict = rule_verdict(decl.rule, decl.declared, actual)
        mark = "✓" if ok else "❌"
        ok_count += int(ok)
        label = METRIC_LABELS.get(decl.rule.metric, decl.rule.metric)
        print(f"   {mark} {label} = {decl.declared} @ {decl.rule.doc}:{decl.line}（{verdict}）")

    # 采集失败 / 规则未命中的问题单独列出（逐条声明的 ❌ 已在上方给出 verdict）
    for finding in collection_findings:
        print(f"   ❌ {finding.message}")

    total = len(declarations)
    print(f"\n合计: {ok_count}/{total} 条声明通过，{len(findings)} 项不一致")
    if findings:
        print("修复方法: 更新文档声明数字（或按新口径调整本脚本 RULES）；改口径后重跑本命令")
        return 1
    print("✅ 全部声明数字与实测一致（exact/floor/drift 规则见本脚本 docstring）")
    return 0


def errors_to_findings(errors: list[str]) -> list[Finding]:
    return [Finding(f"实测值采集失败: {error}") for error in errors]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--check",
        action="store_true",
        help="门禁模式：数字不一致时 exit 1（默认只打印对账报告，exit 0）",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="仓库根目录（默认自动定位到本脚本所在仓库）",
    )
    args = parser.parse_args(argv)

    rc = check(args.repo_root)
    if args.check:
        return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
