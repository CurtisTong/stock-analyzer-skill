#!/usr/bin/env python3
"""Skill 调度契约自审计。

覆盖 P1 之后的调度不变量：
  1. 12 个 skill 与 handoff.schema.json / workflow.md 字段一致；
  2. 分析 skill 引用契约、Read 预授权覆盖 contracts/workflow；
  3. description 长度/边界关键词覆盖易混淆入口；
  4. references 链接存在、按需加载正文预算未回退；
  5. SKILL/references 中脚本命令均在 frontmatter 预授权内，且有 launcher 等价项；
  6. 跨 skill 依赖权限（market 读持仓、portfolio rebalance 上游脚本、screener market_anchor）；
  7. 只读/解析类 skill 不预授权 Bash。

用法：
    python3 scripts/dev/check_skill_orchestration.py --ci
    python3 scripts/dev/check_skill_orchestration.py --json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

_PKG_ROOT = Path(__file__).resolve().parent.parent.parent

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from dev.check_allowed_tools import match_command_to_allow, parse_frontmatter_patterns, parse_skill_commands

EXPECTED_SKILLS = frozenset(
    {
        "stock",
        "market",
        "sector",
        "portfolio",
        "portfolio-web",
        "portfolio-natural",
        "screener",
        "stock-technical",
        "backtest",
        "stock-help",
        "learn",
        "research",
    }
)
ANALYSIS_SKILLS = frozenset(
    {"stock", "stock-technical", "market", "sector", "portfolio", "screener", "backtest", "research"}
)
BOUNDARY_KEYWORDS = {
    "stock": ("stock-technical", "research", "portfolio"),
    "stock-technical": ("stock",),
    "research": ("stock",),
    "market": ("sector", "screener"),
    "sector": ("screener", "stock"),
    "screener": ("backtest", "stock"),
    "backtest": ("learn", "screener"),
    "portfolio": ("portfolio-natural", "portfolio-web"),
    "portfolio-natural": ("portfolio",),
    "portfolio-web": ("portfolio", "portfolio-natural"),
    "learn": ("stock-help",),
    "stock-help": ("learn",),
}
META_NO_BASH = ("learn", "stock-help", "portfolio-natural")
MAX_BODY_CHARS = 7000
MAX_LINES = 500


def _frontmatter(text: str) -> dict:
    match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not match:
        return {}
    data = yaml.safe_load(match.group(1))
    return data if isinstance(data, dict) else {}


def _body(text: str) -> str:
    return text.split("---", 2)[2] if text.startswith("---") and text.count("---") >= 2 else text


def run_checks(root: Path = _PKG_ROOT) -> list[str]:
    skills_dir = root / "skills"
    contracts_dir = skills_dir / "_shared" / "contracts"
    errors: list[str] = []

    actual = {p.parent.name for p in skills_dir.glob("*/SKILL.md")}
    if actual != EXPECTED_SKILLS:
        errors.append(
            f"skill 集合不一致: missing={sorted(EXPECTED_SKILLS - actual)} extra={sorted(actual - EXPECTED_SKILLS)}"
        )

    workflow_path = root / "workflow.md"
    workflow_text = workflow_path.read_text(encoding="utf-8")
    handoff_path = contracts_dir / "handoff.schema.json"
    try:
        handoff_schema = json.loads(handoff_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return errors + [f"handoff.schema.json 无法读取: {exc}"]
    if not {"producer", "as_of", "data_quality", "confidence"} <= set(handoff_schema.get("required", [])):
        errors.append("handoff.schema.json 缺少必填字段 producer/as_of/data_quality/confidence")
    handoff_props = set(handoff_schema.get("properties", {}))
    if "## 交接字段" in workflow_text and "## 决策门槛" in workflow_text:
        section = workflow_text[workflow_text.index("## 交接字段") : workflow_text.index("## 决策门槛")]
        fields = set(re.findall(r"^\|\s*`([a-z_]+)`\s*\|", section, re.MULTILINE))
        missing_handoff = fields - handoff_props
        if missing_handoff:
            errors.append(f"workflow.md 交接字段未在 handoff.schema.json 声明: {sorted(missing_handoff)}")
    else:
        errors.append("workflow.md 缺少交接字段/决策门槛章节")

    for name in sorted(EXPECTED_SKILLS):
        if name not in workflow_text:
            errors.append(f"workflow.md 未提及 skill: {name}")
        skill_md = skills_dir / name / "SKILL.md"
        if not skill_md.exists():
            continue
        text = skill_md.read_text(encoding="utf-8")
        fm = _frontmatter(text)
        body = _body(text)
        desc = str(fm.get("description", ""))
        if not desc:
            errors.append(f"{name}: description 为空")
        if len(desc) > 250:
            errors.append(f"{name}: description {len(desc)} 字符 >250")
        for keyword in BOUNDARY_KEYWORDS.get(name, ()):
            if keyword not in desc:
                errors.append(f"{name}: description 缺少入口边界关键词 {keyword}")
        tools = str(fm.get("allowed-tools", ""))
        lines = len(text.splitlines())
        if lines > MAX_LINES:
            errors.append(f"{name}: {lines} 行 > {MAX_LINES}")
        if len(body) > MAX_BODY_CHARS:
            errors.append(f"{name}: 正文 {len(body)} 字符 > {MAX_BODY_CHARS}，应拆分到 references/")
        if name in ANALYSIS_SKILLS and "contracts/" not in body:
            errors.append(f"{name}: 分析 skill 未引用 contracts/ 契约")
        if "contracts/" in body or "_shared/contracts" in body:
            if "Read(./skills/_shared/contracts/*.json)" not in tools:
                errors.append(f"{name}: 引用 contracts 但缺 Read(./skills/_shared/contracts/*.json)")
        if "workflow.md" in body and "Read(./workflow.md)" not in tools:
            errors.append(f"{name}: 引用 workflow.md 但缺 Read(./workflow.md)")
        if name in META_NO_BASH and "Bash(" in tools:
            errors.append(f"{name}: 只读/解析 skill 不应预授权 Bash")
        if "scripts/*" in tools and "Bash(python3 scripts/*)" in tools:
            errors.append(f"{name}: allowed-tools 禁止 scripts/* 通配")

        for target in re.findall(r"\]\((references/[^)#\s]+)", body):
            if not (skill_md.parent / target).is_file():
                errors.append(f"{name}: 引用不存在的参考文件 {target}")

        commands, _reads = parse_skill_commands(skill_md)
        fm_patterns = parse_frontmatter_patterns(skill_md)
        for cmd in commands:
            if not match_command_to_allow(cmd, fm_patterns):
                errors.append(f"{name}: 命令未在 frontmatter allowed-tools 声明: {cmd}")
        for script in re.findall(r"Bash\(python3 (scripts/[\w./-]+\.py) \*\)", tools):
            if f"Bash(stock-analyzer {script} *)" not in tools:
                errors.append(f"{name}: 脚本缺 launcher 预授权: {script}")

    # 跨 skill 权限与单一市场口径
    def _tools(name: str) -> str:
        return str(_frontmatter((skills_dir / name / "SKILL.md").read_text(encoding="utf-8")).get("allowed-tools", ""))

    for path in ("Read(./scripts/data/portfolio.json)", "Read(./scripts/data/portfolio_example.json)"):
        if path not in _tools("market"):
            errors.append(f"market: full 模式持仓读取缺 {path}")
    for script in ("market_anchor", "technical", "screener", "stock"):
        if f"Bash(python3 scripts/{script}.py *)" not in _tools("portfolio"):
            errors.append(f"portfolio: rebalance 联动缺 {script}.py 预授权")
    if "Bash(python3 scripts/market_anchor.py *)" not in _tools("screener"):
        errors.append("screener: 缺 market_anchor.py 预授权（统一 regime 口径）")
    screener_body = (skills_dir / "screener" / "SKILL.md").read_text(encoding="utf-8")
    if "python3 scripts/market_anchor.py" not in screener_body:
        errors.append("screener: Step 0 未使用 market_anchor.py")

    # market / portfolio schema 关键现实对齐
    try:
        market_schema = json.loads((contracts_dir / "market.schema.json").read_text(encoding="utf-8"))
        if "defensive" not in market_schema.get("properties", {}).get("regime", {}).get("enum", []):
            errors.append("market.schema.json regime 枚举缺少 defensive")
        portfolio_schema = json.loads((contracts_dir / "portfolio.schema.json").read_text(encoding="utf-8"))
        if not {"as_of", "positions", "data_quality"} <= set(portfolio_schema.get("required", [])):
            errors.append("portfolio.schema.json required 未对齐 health_report 输出")
    except (OSError, json.JSONDecodeError) as exc:
        errors.append(f"schema 读取失败: {exc}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill 调度契约自审计")
    parser.add_argument("--ci", action="store_true", help="有错误时 exit 1")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    errors = run_checks(_PKG_ROOT)
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, ensure_ascii=False, indent=2))
    else:
        print("=" * 60)
        print("Skill 调度契约自审计报告")
        print("=" * 60)
        if errors:
            print(f"❌ 发现问题: {len(errors)} 条")
            for e in errors:
                print(f"  - {e}")
        else:
            print("✅ 通过：handoff/workflow/预授权/描述边界/渐进披露/跨 skill 依赖一致")
    return 1 if errors and args.ci else (1 if errors else 0)


if __name__ == "__main__":
    sys.exit(main())
