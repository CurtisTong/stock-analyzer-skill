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
    python3 scripts/dev/check_doc_numbers.py --fix      # 自动回写 drift 类实测值（见下）

``--fix`` 的回写策略（review 2026-11-30 §14.5-5 / §15.5-6：把"手工维护历史实测值"变成自动回写）：
  - **只回写 ``drift`` 类**：它们是"某次实测的历史记录"（positioning 的"实测 N 项"、
    README 的"全量 N passed / M skipped"、N 个测试文件），回写即刷新为当次实测，语义不变；
  - **``floor`` 不回写**：``3800+`` 是对外下限承诺，自动把它抬到当次实测会让承诺随测试数
    单调上升、随后任何回退都变红；下限只由 ``--check`` 判定（增长通过、跌破失败）；
  - **``exact`` 不回写**：fetcher 结构数 / docs 份数 / INDEX 链接数是清单类事实，变化必须
    人工确认口径后同步，脚本只报错。
  - **带日期的 drift 声明同步刷新日期**：规则声明了 ``date_pattern`` 时（如
    "实测 N 项，2026-11-30"、"全量 N passed / M skipped，2026-11-30"），``--fix`` 会把
    声明数字**之后**同一行里的日期改写为本次实测日期（北京时间 ``YYYY-MM-DD``）。
    无日期的 drift 声明不会凭空补日期；exact/floor 即使带日期也不动。
    日期用固定 UTC+8（中国无夏令时），便于测试注入 ``today`` 做跨日模拟。
  - ``--fix`` 需要精确的 "passed / skipped" 口径，会额外跑一次全量 ``pytest tests/ -q``
    （只用于回写，不进 ``--check`` 门禁）；``--check`` 仍以 ``--collect-only`` 为快速代理。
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
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
FETCHERS_DIR = REPO_ROOT / "scripts" / "fetchers"
TESTS_DIR = REPO_ROOT / "tests"
DOCS_DIR = REPO_ROOT / "docs"
INDEX_FILE = DOCS_DIR / "INDEX.md"

# 声明日期字段模板（北京时间 YYYY-MM-DD）。只在 --fix 回写时使用，--check 不校验日期，
# 否则跨日 CI 会无故变红；日期字段由 --fix 随数字一起刷新。
DATE_PATTERN = re.compile(r"(\d{4}-\d{2}-\d{2})")
# 北京时间固定 UTC+8（中国无夏令时），不依赖系统时区/tzdata。
BEIJING_TZ = timezone(timedelta(hours=8))

# ---- metric keys ----
FETCHER_TOTAL = "fetcher_total"
FETCHER_CORE = "fetcher_core"
TESTS_COLLECTED = "tests_collected"
TESTS_PASSED = "tests_passed"
TESTS_SKIPPED = "tests_skipped"
TEST_FILES = "test_files"
DOCS_TOTAL = "docs_total"
DOCS_ACTIVE = "docs_active"
DOCS_ARCHIVE = "docs_archive"
DOCS_LINKS = "docs_links"

# 这些指标只在 --fix 模式（跑全量 pytest）采集，--check 门禁不采集（保持快速、无执行副作用）
FIX_ONLY_METRICS = frozenset({TESTS_PASSED, TESTS_SKIPPED})

METRIC_LABELS = {
    FETCHER_TOTAL: "fetcher 类总数（AST：直接子类 + 2 个间接子类）",
    FETCHER_CORE: "fetcher 核心链（AST：直接继承 BaseFetcher）",
    TESTS_COLLECTED: "pytest 收集测试数（--collect-only）",
    TESTS_PASSED: "pytest 全量通过数（全量运行，仅 --fix）",
    TESTS_SKIPPED: "pytest 全量跳过数（全量运行，仅 --fix）",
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
    # --fix 回写时使用的指标（默认同 metric）。例：README 的 "全量 N passed" 门禁用
    # collect-only 做代理，回写时用全量运行的 passed 精确值。
    fix_metric: str | None = None
    # True = 该指标在 --check 阶段不采集（无实际值不算不一致），仅 --fix 回写
    check_optional: bool = False
    # 日期字段模板（group 1 = YYYY-MM-DD）。声明了才在 --fix 时把声明数字之后的日期
    # 同步为本次实测日期；无日期的 drift 声明（如 "N 个测试文件"）保持不动。
    date_pattern: re.Pattern[str] | None = None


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
    # positioning 的 "实测 3869 项" 为带日期的 collect-only 历史实测（--fix 可刷新）
    # 日期字段 "实测 N 项，YYYY-MM-DD" 由 --fix 同步为本次实测日期（§15.5-6）
    Rule(
        "docs/positioning.md",
        TESTS_COLLECTED,
        _r(r"实测\s*(\d+)\s*项"),
        "drift",
        0.10,
        date_pattern=DATE_PATTERN,
    ),
    # README 的 "全量 N passed" 以收集总数为上界做 ±10% 漂移判定（passed ≤ collected）；
    # 回写时用全量运行的精确 passed（fix_metric），避免把 collected 写成 passed。
    Rule(
        "README.md",
        TESTS_COLLECTED,
        _r(r"全量\s*(\d+)\s*passed"),
        "drift",
        0.10,
        fix_metric=TESTS_PASSED,
        date_pattern=DATE_PATTERN,
    ),
    # README 的 "M skipped"：skip 数受 --run-network / 环境依赖影响，只做宽松漂移校验；
    # 该指标只在 --fix（全量运行）采集，--check 门禁不因它变慢（check_optional）。
    Rule(
        "README.md",
        TESTS_SKIPPED,
        _r(r"(\d+)\s*skipped"),
        "drift",
        0.50,
        fix_metric=TESTS_SKIPPED,
        check_optional=True,
        date_pattern=DATE_PATTERN,
    ),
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


def count_test_outcomes(repo_root: Path = REPO_ROOT) -> tuple[int, int, int]:
    """全量运行 pytest，解析 (passed, skipped, failed) 精确数；仅 --fix 回写时使用（较慢）。

    与 ``count_collected_tests`` 的区别：collect-only 是"门槛代理"（快、无执行），
    本函数真正执行测试，用于把 README 的 "全量 N passed / M skipped" 写准。
    ``failed`` 供 --fix 发出警告（有失败时 passed 数仍按实际解析，但文档口径需注意）。
    """
    env = dict(os.environ)
    env.pop("PYTEST_ADDOPTS", None)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/", "-q", "-p", "no:cacheprovider"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=1800,
        env=env,
    )
    output = f"{proc.stdout}\n{proc.stderr}"
    passed = re.search(r"(\d+)\s+passed", output)
    if passed is None:
        tail = "\n".join(output.strip().splitlines()[-12:])
        raise CollectionError(f"全量 pytest 运行失败（无法解析 'N passed'，rc={proc.returncode}）:\n{tail}")
    skipped = re.search(r"(\d+)\s+skipped", output)
    failed = re.search(r"(\d+)\s+failed", output)
    errors = re.search(r"(\d+)\s+errors?\b", output)
    return (
        int(passed.group(1)),
        int(skipped.group(1)) if skipped else 0,
        int(failed.group(1)) if failed else (int(errors.group(1)) if errors else 0),
    )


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
    """按文件路径加载同目录脚本，避免 sys.path 污染（也便于测试 importlib 加载）。

    注意：必须在 exec_module 之前把模块注册进 ``sys.modules``。Python 3.11–3.13 的
    ``dataclasses`` 在处理 ``@dataclass`` 时会查 ``sys.modules[cls.__module__]``
    （3.12.16 实测 ``_is_type`` 里 ``sys.modules.get(...).__dict__``）；未注册的模块
    会让 ``cls.__module__`` 查不到而抛 ``AttributeError: 'NoneType' object has no
    attribute '__dict__'``。``check_docs_links.py`` 顶层有 ``@dataclass(frozen=True)``，
    所以不注册会在 CI（Python 3.11/3.12/3.13）必崩，只有 3.14+ 不复现（本地 3.15
    曾因此漏检，2026-12-03 发版时由 v1.35.0 release 门禁暴露）。
    """
    path = Path(__file__).resolve().with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:  # pragma: no cover - 文件缺失即部署错误
        raise RuntimeError(f"无法加载同目录脚本: {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def count_index_links(index_file: Path = INDEX_FILE) -> int:
    """docs/INDEX.md 相对链接条数（口径复用 check_docs_links）。"""
    module = _load_sibling_module("check_docs_links")
    return len(module.parse_links(Path(index_file)))


def collect_actuals(repo_root: Path = REPO_ROOT, full_run: bool = False) -> tuple[dict[str, int | None], list[str]]:
    """采集全部实测值；无法采集的指标记为 None 并附错误说明。

    ``full_run=True``（仅 --fix 使用）额外全量执行 pytest，采集 PASSED / SKIPPED 精确数；
    默认门禁模式不跑全量（collect-only 代理已足够做漂移判定），保证 pre-commit 快速。
    """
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

    if full_run:
        try:
            passed, skipped, failed = count_test_outcomes(repo_root)
            actuals[TESTS_PASSED] = passed
            actuals[TESTS_SKIPPED] = skipped
            if failed:
                errors.append(
                    f"全量 pytest 有 {failed} 项失败/错误（passed={passed}、skipped={skipped} "
                    "仍按实际输出回写；请先修失败用例再确认文档口径）"
                )
        except (CollectionError, subprocess.TimeoutExpired) as exc:
            actuals[TESTS_PASSED] = None
            actuals[TESTS_SKIPPED] = None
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
    """对全部声明做实测对账，返回不一致项。

    ``Rule.check_optional=True`` 的声明在指标未采集时跳过（不参与 --check 门禁）。
    """
    findings: list[Finding] = []
    for decl in declarations:
        rule = decl.rule
        actual = actuals.get(rule.metric)
        if actual is None:
            if rule.check_optional:
                continue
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
# 自动回写（--fix）：只处理 drift 类"历史实测值"，exact/floor 保持人工同步
# ---------------------------------------------------------------------------

AUTO_FIX_KINDS = ("drift",)


def today_beijing() -> date:
    """当前北京时间日期（UTC+8，中国无夏令时）。"""
    return datetime.now(BEIJING_TZ).date()


def format_date(day: date) -> str:
    """把日期格式化为文档里的 ``YYYY-MM-DD``。"""
    return day.isoformat()


@dataclass(frozen=True)
class FixChange:
    doc: str
    line: int
    metric: str
    old: int
    new: int
    # 同一行若还有日期字段，一并记录（无日期则为 None）
    date_old: str | None = None
    date_new: str | None = None


def _replace_group1(text: str, pattern: re.Pattern[str], value: int) -> tuple[str, list[tuple[int, int]]]:
    """把 ``pattern`` 的 group 1 数字替换为 ``value``。

    返回 (新文本, [(行号, 旧值)])；行号基于替换前的文本（替换不改行数）。
    """
    lines = text.splitlines()
    replacements: list[tuple[int, int]] = []
    new_value = str(value)
    for idx, line in enumerate(lines):
        matches = list(pattern.finditer(line))
        if not matches:
            continue
        new_line = line
        offset = 0
        for match in matches:
            start, end = match.span(1)
            old = int(match.group(1))
            new_line = f"{new_line[: start + offset]}{new_value}{new_line[end + offset:]}"
            offset += len(new_value) - (end - start)
            if old != value:
                replacements.append((idx + 1, old))
        lines[idx] = new_line
    new_text = "\n".join(lines)
    if text.endswith("\n"):
        new_text += "\n"
    return new_text, replacements


def _replace_date_after_declaration(
    text: str,
    pattern: re.Pattern[str],
    date_pattern: re.Pattern[str],
    new_date: str,
) -> tuple[str, list[tuple[int, str, str]]]:
    """把声明数字**之后**同一行的日期替换为 ``new_date``。

    只在 ``pattern`` 命中的行上操作，且日期必须位于最后一个数字声明之后——
    避免误改同一行里声明之前的其它日期（如引用历史时点）。返回
    (新文本, [(行号, 旧日期, 新日期)])；日期未变时不记录。
    """
    lines = text.splitlines()
    replacements: list[tuple[int, str, str]] = []
    for idx, line in enumerate(lines):
        matches = list(pattern.finditer(line))
        if not matches:
            continue
        date_match = date_pattern.search(line, matches[-1].end())
        if date_match is None:
            continue
        old_date = date_match.group(1)
        if old_date == new_date:
            continue
        start, end = date_match.span(1)
        lines[idx] = f"{line[:start]}{new_date}{line[end:]}"
        replacements.append((idx + 1, old_date, new_date))
    new_text = "\n".join(lines)
    if text.endswith("\n"):
        new_text += "\n"
    return new_text, replacements


def apply_fixes(
    repo_root: Path = REPO_ROOT,
    actuals: dict[str, int | None] | None = None,
    rules: tuple[Rule, ...] = RULES,
    today: date | None = None,
) -> tuple[list[FixChange], list[str], dict[str, int | None]]:
    """按 RULES 把 drift 类声明回写为实测值（带日期的声明同步刷新日期）。

    返回 (改写清单, 警告清单, 本次使用的实测值)。``actuals=None`` 时现场采集，
    并额外全量运行 pytest 以取得精确 passed/skipped（--fix 专用，不进 --check）。
    ``today`` 用于注入实测日期（默认北京时间当天），便于测试跨日行为。
    """
    repo_root = Path(repo_root)
    today = today if today is not None else today_beijing()
    new_date = format_date(today)
    warnings: list[str] = []
    if actuals is None:
        actuals, errors = collect_actuals(repo_root, full_run=True)
        warnings.extend(errors)

    originals: dict[str, str] = {}
    texts: dict[str, str] = {}
    changes: list[FixChange] = []
    for rule in rules:
        if rule.kind not in AUTO_FIX_KINDS:
            continue  # exact：清单类事实；floor：下限承诺。均不回写（策略见 docstring）
        metric = rule.fix_metric or rule.metric
        actual = actuals.get(metric)
        if actual is None:
            warnings.append(f"跳过 {rule.doc}（{METRIC_LABELS.get(metric, metric)} 实测值采集失败）")
            continue
        path = repo_root / rule.doc
        if not path.exists():
            warnings.append(f"跳过 {rule.doc}（文件不存在）")
            continue
        if rule.doc not in texts:
            originals[rule.doc] = path.read_text(encoding="utf-8")
            texts[rule.doc] = originals[rule.doc]
        new_text, replaced = _replace_group1(texts[rule.doc], rule.pattern, actual)
        date_replaced: list[tuple[int, str, str]] = []
        if rule.date_pattern is not None:
            new_text, date_replaced = _replace_date_after_declaration(
                new_text, rule.pattern, rule.date_pattern, new_date
            )
        number_by_line = dict(replaced)
        date_by_line = {line: (old, new) for line, old, new in date_replaced}
        for line in sorted(set(number_by_line) | set(date_by_line)):
            old = number_by_line.get(line, actual)
            dates = date_by_line.get(line)
            changes.append(
                FixChange(
                    rule.doc,
                    line,
                    metric,
                    old,
                    actual,
                    date_old=dates[0] if dates else None,
                    date_new=dates[1] if dates else None,
                )
            )
        texts[rule.doc] = new_text

    for doc, text in texts.items():
        if text != originals[doc]:
            (repo_root / doc).write_text(text, encoding="utf-8")

    return changes, warnings, actuals


def fix(
    repo_root: Path = REPO_ROOT,
    actuals: dict[str, int | None] | None = None,
    rules: tuple[Rule, ...] = RULES,
    check_after: bool = True,
    today: date | None = None,
) -> int:
    """CLI ``--fix``：回写 drift 声明并（可选）复验；返回 0 表示无剩余不一致。"""
    repo_root = Path(repo_root)
    changes, warnings, actuals = apply_fixes(repo_root, actuals=actuals, rules=rules, today=today)

    print("🔧 文档声明数字自动回写（--fix）")
    print("   策略：仅 drift 类（历史实测值）回写；exact/floor 保持人工同步；带日期声明同步刷新日期")
    for change in changes:
        label = METRIC_LABELS.get(change.metric, change.metric)
        parts: list[str] = []
        if change.old != change.new or change.date_old is None:
            parts.append(f"{change.old} → {change.new}")
        if change.date_old is not None:
            parts.append(f"日期 {change.date_old} → {change.date_new}")
        print(f"   ✏️  {change.doc}:{change.line}  {label}: {'，'.join(parts)}")
    for warning in warnings:
        print(f"   ⚠️  {warning}")

    if changes:
        files = len({change.doc for change in changes})
        print(f"\n已改写 {files} 个文件 / {len(changes)} 处声明")
    else:
        print("\n无改动：drift 类声明已是当次实测值（幂等 ✅）")

    if not check_after:
        return 0

    # 回写后按同一批实测值复验：剩余不一致只可能是 exact/floor（需人工同步）
    declarations, missing = collect_declarations(repo_root)
    remaining = evaluate(declarations, actuals) + missing
    if remaining:
        print(f"\n仍有 {len(remaining)} 项非 drift 不一致需人工处理：")
        for finding in remaining:
            print(f"   ❌ {finding.message}")
        return 1
    print("✅ 回写后复验通过（drift 已是最新；exact/floor 无漂移）")
    return 0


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
        if value is None and metric in FIX_ONLY_METRICS:
            shown = "仅 --fix 采集"
        else:
            shown = "采集失败" if value is None else str(value)
        print(f"   {label:<48} {shown}")

    print("\n声明数字对账：")
    ok_count = 0
    skipped_count = 0
    for decl in declarations:
        actual = actuals.get(decl.rule.metric)
        label = METRIC_LABELS.get(decl.rule.metric, decl.rule.metric)
        if actual is None:
            if decl.rule.check_optional:
                skipped_count += 1
                print(f"   ⏭  {label} = {decl.declared} @ {decl.rule.doc}:{decl.line}（仅 --fix 采集，门禁跳过）")
                continue
            print(f"   ❌ {decl.rule.doc}:{decl.line} 声明 {decl.declared} → 实测值采集失败")
            continue
        ok, verdict = rule_verdict(decl.rule, decl.declared, actual)
        mark = "✓" if ok else "❌"
        ok_count += int(ok)
        print(f"   {mark} {label} = {decl.declared} @ {decl.rule.doc}:{decl.line}（{verdict}）")

    # 采集失败 / 规则未命中的问题单独列出（逐条声明的 ❌ 已在上方给出 verdict）
    for finding in collection_findings:
        print(f"   ❌ {finding.message}")

    total = len(declarations)
    print(f"\n合计: {ok_count}/{total} 条声明通过，{skipped_count} 条仅 --fix 校验，" f"{len(findings)} 项不一致")
    if findings:
        print("修复方法: 更新文档声明数字（drift 类可跑 `--fix` 自动回写；exact/floor 需按新口径人工同步）")
        return 1
    print("✅ 全部声明数字与实测一致（exact/floor/drift 规则见本脚本 docstring）")
    return 0


def errors_to_findings(errors: list[str]) -> list[Finding]:
    return [Finding(f"实测值采集失败: {error}") for error in errors]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check",
        action="store_true",
        help="门禁模式：数字不一致时 exit 1（默认只打印对账报告，exit 0）",
    )
    mode.add_argument(
        "--fix",
        action="store_true",
        help="自动回写 drift 类「历史实测值」（exact/floor 不回写，仍由 --check 报错）",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="仓库根目录（默认自动定位到本脚本所在仓库）",
    )
    args = parser.parse_args(argv)

    if args.fix:
        return fix(args.repo_root)

    rc = check(args.repo_root)
    if args.check:
        return rc
    return 0


if __name__ == "__main__":
    sys.exit(main())
