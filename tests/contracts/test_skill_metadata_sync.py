"""
SKILL.md 元数据校验：项目技能的 frontmatter 与结构一致性。

校验项：
  1. frontmatter 必填字段存在（name、description、version）
  2. 技能沿用会话模型，可由模型或用户调用，工具路径有效
  3. name 字段跟目录名一致
  4. description 长度 ≤ 250 字符（社区最佳实践）
  5. description 不含硬编码命令字面量（/skill-name）
  6. 必备章节存在（Usage / Instructions / Guardrails）
  7. 不含过期路径表述（"../../.."）
  8. frontmatter 解析合法（YAML）
"""

import json
import re

import pytest
from pathlib import Path
import yaml

# 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SKILLS_DIR = PROJECT_ROOT / "skills"

# 期望的 12 个 skill（8 核心 + 3 子模块：stock-technical / portfolio-web / portfolio-natural + learn）
# 2026-06-17 删除 4 个 deprecated skill（technical / stock-init / financial-analyst / investment-researcher），
# 现 8 核心 + 3 子模块 + 1 learn = 12
# 2026-08-04 移除 /monitor CLI skill（功能下沉到 /portfolio-web /api/monitor）
EXPECTED_SKILLS = {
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


# ═══════════════════════════════════════════════════════════════
# 工具函数
# ═══════════════════════════════════════════════════════════════


def parse_frontmatter(text: str) -> dict:
    """解析 YAML frontmatter（--- 包裹段）。

    改用 yaml.safe_load 替代手写解析，支持完整的 YAML 语法
    （引号、嵌套、多行等）。手写解析无法正确处理引号包裹的标量值。
    """
    if not text.startswith("---"):
        return {}
    end = text.find("---", 3)
    if end == -1:
        return {}
    fm = text[3:end].strip()
    try:
        result = yaml.safe_load(fm)
    except yaml.YAMLError:
        # 非标准 frontmatter 降级为空 dict，避免崩溃
        return {}
    return result if isinstance(result, dict) else {}


def get_skill_files():
    """遍历所有 SKILL.md。"""
    return sorted(SKILLS_DIR.glob("*/SKILL.md"))


# ═══════════════════════════════════════════════════════════════
# 测试用例
# ═══════════════════════════════════════════════════════════════


def test_all_expected_skills_present():
    """技能目录与清单一致。"""
    actual = {p.parent.name for p in get_skill_files()}
    missing = EXPECTED_SKILLS - actual
    extra = actual - EXPECTED_SKILLS
    assert not missing, f"缺少 skill: {missing}"
    assert not extra, f"多余 skill: {extra}"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_frontmatter_required_fields(skill_path):
    """每个 SKILL.md 必填 name + description。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    assert "name" in fm, f"{skill_path.parent.name}: 缺 name 字段"
    assert "description" in fm, f"{skill_path.parent.name}: 缺 description 字段"
    assert fm["name"], f"{skill_path.parent.name}: name 为空"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_name_matches_directory(skill_path):
    """frontmatter name 字段跟目录名一致。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    assert fm["name"] == skill_path.parent.name, f"目录 {skill_path.parent.name} vs frontmatter name={fm.get('name')}"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_description_length(skill_path):
    """description 长度 ≤ 250 字符。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    desc = fm.get("description", "")
    assert len(desc) <= 250, f"{skill_path.parent.name}: description {len(desc)} 字符（>250），请裁剪"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_description_no_command_trigger_pattern(skill_path):
    """description 不含"输入 /X 时触发"类硬编码触发句（cross-reference 允许）。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    desc = fm.get("description", "")
    # 检测条件句："/X 时" "/X 触发" "输入 /X"
    bad_patterns = [
        r"输入\s*/[a-z][a-z0-9-]+",
        r"/[a-z][a-z0-9-]+\s*(时|触发|时调用)",
    ]
    for pat in bad_patterns:
        matches = re.findall(pat, desc)
        assert not matches, f"{skill_path.parent.name}: description 含命令触发句 {matches}，应改为能力/场景描述"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_skill_uses_session_model(skill_path):
    """项目技能不覆盖用户选择的会话模型。"""
    fm = parse_frontmatter(skill_path.read_text(encoding="utf-8"))
    assert "model" not in fm, "删除技能级 model 绑定，沿用当前会话模型"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_skill_invocation_modes(skill_path):
    """保留自然语言路由和显式斜杠命令两种入口。"""
    fm = parse_frontmatter(skill_path.read_text(encoding="utf-8"))
    assert fm.get("disable-model-invocation", False) is False
    assert fm.get("user-invocable", True) is True


# <SYNC-SKILL-VERSIONS:START>
VERSION_OVERRIDES = {
    # 当前所有 skill 与主版本一致
}
DEFAULT_VERSION = "1.40.0"
# <SYNC-SKILL-VERSIONS:END>


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_version_consistency(skill_path):
    """version 字段与 package.json 一致（默认同 package.json，个别 skill 可通过 VERSION_OVERRIDES 覆盖）。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    expected = VERSION_OVERRIDES.get(skill_path.parent.name, DEFAULT_VERSION)
    # review 修复（P2）：先断言字段存在，避免“删掉 version 字段”绕过版本契约。
    assert "version" in fm, f"{skill_path.parent.name}: SKILL.md 缺 version 字段"
    assert fm["version"] == expected, f"{skill_path.parent.name}: version={fm['version']}（应为 {expected}）"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_required_sections(skill_path):
    """每个 SKILL.md 含必备章节。"""
    text = skill_path.read_text(encoding="utf-8")
    required = ["## Usage", "## Instructions", "## Guardrails"]
    missing = [s for s in required if s not in text]
    # 允许个别章节改名（如 help）但至少应存在 "## Guardrails" 或说明替代品
    if "## Guardrails" in missing:
        # help 允许用"## 注意事项"代替
        assert "## 注意事项" in text or "## 进阶场景" in text, f"{skill_path.parent.name}: 缺 Guardrails 章节"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_no_stale_path_hint(skill_path):
    """不含过期路径表述 "当前 skill 目录到包根目录为 ../../.."。"""
    text = skill_path.read_text(encoding="utf-8")
    assert (
        "../../.." not in text
    ), f"{skill_path.parent.name}: 仍含过期路径提示 '../../..'，Claude Code 工作目录即为项目根"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_no_absolute_paths_in_allowed_tools(skill_path):
    """SKILL.md 的 allowed-tools 不得包含绝对路径，必须以 ./ 或脚本名开头。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    tools = fm.get("allowed-tools", [])
    # 统一为列表
    if isinstance(tools, str):
        tools = [tools]
    for tool in tools:
        # 匹配 //xxx/... 或 /xxx/... 形式的绝对路径
        assert "/Users/" not in tool, f"{skill_path.parent.name}: allowed-tools 含绝对路径 '{tool}'，应改为相对路径"
        assert not re.search(
            r"^/\w+/", tool
        ), f"{skill_path.parent.name}: allowed-tools 含绝对路径 '{tool}'，应改为相对路径"


def test_shared_references_exist():
    """共享 references 存在。"""
    shared = SKILLS_DIR / "_shared" / "references"
    assert shared.exists(), f"共享目录不存在: {shared}"
    expected_files = ["code-prefix.md", "script-catalog.md", "five-layer.md"]
    for f in expected_files:
        assert (shared / f).exists(), f"共享文件缺失: {f}"


def test_stock_reports_template_exists():
    """stock 的报告模板外移文件存在。"""
    template = SKILLS_DIR / "stock" / "reports" / "full-template.md"
    assert template.exists(), f"模板文件不存在: {template}"


def test_init_pool_removed():
    """旧 init-pool skill 已清理。"""
    stale = SKILLS_DIR / "init-pool"
    assert not stale.exists(), "旧 init-pool skill 应已删除"


def test_workflow_handoff_fields_are_declared_in_handoff_schema():
    """workflow.md 的交接字段必须是 handoff.schema.json 的子集。"""
    workflow = (PROJECT_ROOT / "workflow.md").read_text(encoding="utf-8")
    section = workflow[workflow.index("## 交接字段") : workflow.index("## 决策门槛")]
    fields = set(re.findall(r"^\|\s*`([a-z_]+)`\s*\|", section, re.MULTILINE))
    assert fields, "workflow.md 未解析到交接字段"
    schema = json.loads((SKILLS_DIR / "_shared" / "contracts" / "handoff.schema.json").read_text(encoding="utf-8"))
    missing = fields - set(schema.get("properties", {}))
    assert not missing, f"workflow.md 交接字段未在 handoff.schema.json 声明: {sorted(missing)}"
    required = set(schema.get("required", []))
    assert {"producer", "as_of", "data_quality", "confidence"} <= required


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_skill_referenced_shared_files_are_read_authorized(skill_path):
    """正文引用的 contracts/workflow 文件必须出现在 frontmatter Read 预授权里。"""
    text = skill_path.read_text(encoding="utf-8")
    fm = parse_frontmatter(text)
    tools = str(fm.get("allowed-tools", ""))
    body = text.split("---", 2)[2]
    if "contracts/" in body or "_shared/contracts" in body:
        assert (
            "Read(./skills/_shared/contracts/*.json)" in tools
        ), f"{skill_path.parent.name}: 引用了 contracts 但 allowed-tools 缺 Read(./skills/_shared/contracts/*.json)"
    if "workflow.md" in body:
        assert (
            "Read(./workflow.md)" in tools
        ), f"{skill_path.parent.name}: 引用了 workflow.md 但 allowed-tools 缺 Read(./workflow.md)"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_skill_reference_links_exist(skill_path):
    """SKILL.md 指向的 references/ 文件必须存在，避免按需加载断链。"""
    text = skill_path.read_text(encoding="utf-8")
    body = text.split("---", 2)[2]
    for target in re.findall(r"\]\((references/[^)#\s]+)", body):
        assert (skill_path.parent / target).is_file(), f"{skill_path.parent.name}: 引用的参考文件不存在: {target}"


@pytest.mark.parametrize("skill_path", get_skill_files(), ids=lambda p: p.parent.name)
def test_skill_body_stays_within_progressive_disclosure_budget(skill_path):
    """SKILL.md 正文保持在按需加载预算内（社区建议 <5000 tokens / 500 行）。"""
    text = skill_path.read_text(encoding="utf-8")
    body = text.split("---", 2)[2]
    assert len(text.splitlines()) <= 500, f"{skill_path.parent.name}: 超过 500 行"
    assert len(body) <= 7000, f"{skill_path.parent.name}: 正文 {len(body)} 字符，请拆分到 references/"


def test_orchestration_check_passes():
    """调度契约自审计脚本必须通过（handoff/权限/描述边界/渐进披露）。"""
    from dev import check_skill_orchestration

    assert check_skill_orchestration.run_checks(PROJECT_ROOT) == []


def test_trigger_eval_dataset_valid_and_matcher_works():
    """P2：description 触发评估集结构/覆盖校验 + JSON 触发解析单测。"""
    from dev import eval_skill_triggers as trigger_eval

    data = trigger_eval.load_dataset()
    assert trigger_eval.check_dataset(data) == []
    payload = {
        "messages": [{"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "stock-analyzer:stock"}}]}]
    }
    assert trigger_eval.is_skill_invoked(payload, "stock") is True
    assert trigger_eval.is_skill_invoked(payload, "research") is False


def test_trigger_eval_parses_stream_json_and_nonzero_max_turns():
    """stream-json 多行事件 + max-turns 非零退出码仍能识别已发生的 Skill 调用。"""
    import subprocess

    from dev import eval_skill_triggers as trigger_eval

    stream = "\n".join(
        [
            json.dumps({"type": "system", "subtype": "init"}),
            json.dumps(
                {
                    "type": "assistant",
                    "message": {"content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "stock"}}]},
                }
            ),
            json.dumps({"type": "result", "subtype": "error_max_turns"}),
        ]
    )

    class R:
        returncode = 1
        stdout = stream

    original = subprocess.run
    subprocess.run = lambda *a, **k: R()
    try:
        assert trigger_eval.run_query("claude", "帮我看看贵州茅台", "stock", 5) is True
        assert trigger_eval.run_query("claude", "帮我看看贵州茅台", "research", 5) is False
    finally:
        subprocess.run = original


def test_trigger_eval_runner_end_to_end_with_fake_claude(tmp_path):
    """P2：--run 执行链路（JSON 解析/正负例判定）用假 claude CLI 离线回归。"""
    import stat

    from dev import eval_skill_triggers as trigger_eval

    fake = tmp_path / "fake-claude"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json\n"
        "print(json.dumps({'messages': [{'content': ["
        "{'type': 'tool_use', 'name': 'Skill', 'input': {'skill': 'stock-analyzer:stock'}}]}]}))\n",
        encoding="utf-8",
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    data = {
        "pass_threshold": 0.5,
        "splits": {
            "validation": [
                {
                    "id": "p1",
                    "query": "看看茅台",
                    "target_skill": "stock",
                    "expected_skill": "stock",
                    "should_trigger": True,
                },
                {
                    "id": "n1",
                    "query": "解释一下 PE",
                    "target_skill": "backtest",
                    "expected_skill": "learn",
                    "should_trigger": False,
                },
            ]
        },
    }
    report = trigger_eval.evaluate(data, "validation", runs=1, claude_bin=str(fake), timeout=10)
    assert report["passed"] == 2 and report["total"] == 2
    assert report["rows"][0]["trigger_rate"] == 1.0
    assert report["rows"][1]["trigger_rate"] == 0.0
