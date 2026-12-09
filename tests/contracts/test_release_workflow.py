"""发布工作流契约（2026-12-09 发布链路改造）。

锁定 npm + GitHub Actions 发布链路的关键不变量，防止「改回只有 NPM_TOKEN 的旧链路」
或「tokenless 配置被 .npmrc 空引用挡掉」这类发布事故复发。背景：

  - 2026-11-03 起 v1.32.0 / v1.34.0 / v1.35.0 的 Release workflow 全部失败，npm 上
    长期停留在 1.30.0；实测根因是仓库 Secret ``NPM_TOKEN`` 已失效（``npm whoami``
    401），未认证的 PUT 被 registry 以 404 回应；
  - 修复方向不是「换一个长期 token」，而是 GitHub OIDC Trusted Publishing（短期凭证
    + provenance），NPM_TOKEN 只作为过渡期兜底；
  - workflow_dispatch 补发入口用于「tag 已存在但发布不完整」的恢复场景。

这些断言直接读 ``.github/workflows/release.yml``，与 ``tests/contracts/test_ci_gates_contract.py``
（门禁覆盖）互补：那份锁「发版前必须跑什么」，这份锁「发布本身怎么发」。
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
RELEASE_YML = ".github/workflows/release.yml"


def _load() -> dict:
    return yaml.safe_load((REPO_ROOT / RELEASE_YML).read_text(encoding="utf-8"))


def _triggers(data: dict) -> dict:
    # PyYAML 按 YAML 1.1 把裸 ``on:`` 解析成布尔 True
    return data.get("on") or data.get(True) or {}


def _steps(job: dict) -> list[dict]:
    return job.get("steps", []) or []


def _joined_runs(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) for step in _steps(job) if step.get("run"))


def test_supports_tag_push_and_manual_dispatch():
    """双入口：tag push 常规发版；workflow_dispatch 补发/重跑（tag 输入必填）。"""
    triggers = _triggers(_load())

    assert "push" in triggers, "必须保留 tag push 触发"
    assert "v*" in (triggers["push"].get("tags") or []), "tag 触发模式应为 v*"

    dispatch = triggers.get("workflow_dispatch")
    assert dispatch is not None, "缺少 workflow_dispatch：tag 已存在但发布不完整时无法补发/重跑"
    inputs = dispatch.get("inputs") or {}
    assert inputs["tag"]["required"] is True, "补发必须显式输入已存在的 tag"
    assert inputs["tag"]["type"] == "string"
    assert "dry_run" in inputs, "应保留 dry_run 演练入口（首发 OIDC 配置时自检）"
    assert inputs["dry_run"].get("default") is False
    assert inputs["dry_run"].get("type") == "boolean"


def test_publish_job_grants_oidc_and_uses_provenance():
    """publish job 必须能换 OIDC 凭证（id-token: write）且发布带 provenance。"""
    job = _load()["jobs"]["publish"]
    permissions = job.get("permissions") or {}

    assert permissions.get("id-token") == "write", "OIDC Trusted Publishing / provenance 需要 id-token: write"
    assert permissions.get("contents") == "read", "publish job 不需要写仓库内容，应保持最小权限"

    runs = _joined_runs(job)
    assert "npm publish --access public --provenance" in runs, "npm publish 必须带 --provenance"


def test_publish_job_does_not_configure_registry_url():
    """回归：setup-node 的 registry-url 会写死 ${NODE_AUTH_TOKEN} 引用。

    token 缺失时 npm 在解析 .npmrc 阶段就报 ``Failed to replace env in config``，
    OIDC 路径还没开始就被挡掉——tokenless 发布必须不配 registry-url。
    """
    job = _load()["jobs"]["publish"]
    setup_node_steps = [step for step in _steps(job) if str(step.get("uses", "")).startswith("actions/setup-node")]

    assert setup_node_steps, "publish job 必须显式 actions/setup-node（不要依赖 runner 默认 Node）"
    for step in setup_node_steps:
        with_cfg = step.get("with") or {}
        assert "registry-url" not in with_cfg, f"setup-node 不得配 registry-url（{step.get('name')}）"
        node_version = with_cfg.get("node-version")
        assert node_version is not None and int(node_version) >= 22, "Trusted Publishing 需要 Node >= 22.14"


def test_publish_job_upgrades_npm_for_trusted_publishing():
    """npm CLI < 11.5.1 不识别 OIDC；Node 22 自带 npm 10，必须显式升级。"""
    runs = _joined_runs(_load()["jobs"]["publish"])
    assert "npm@^11.5.1" in runs, "缺少 npm 升级步骤：Node 22 自带 npm 10，OIDC 不生效"


def test_publish_job_has_token_fallback_written_to_npmrc():
    """过渡期兜底：NPM_TOKEN 走 ``npm config set`` 写入 registry 作用域，而不是 env 插值。"""
    job = _load()["jobs"]["publish"]
    env = job.get("env") or {}

    assert env.get("NPM_TOKEN") == "${{ secrets.NPM_TOKEN }}", "兜底 token 应从 secrets.NPM_TOKEN 注入"
    runs = _joined_runs(job)
    assert (
        'npm config set "//registry.npmjs.org/:_authToken"' in runs
    ), "token 兜底路径必须写进 .npmrc 的 registry 作用域"
    assert "token-publish.out" in runs, "兜底发布失败时应把诊断输出带出来（公共仓库日志需鉴权）"


def test_backfill_never_moves_npm_latest_backwards():
    """补发旧 tag（如 v1.34.0）时不得把 npm latest dist-tag 从新版本回退。

    工作流用 ``dist-tags.latest`` 判定：目标版本不高于 latest 时 should_publish=false，
    只补 GitHub Release；否则 ``npm publish`` 默认会把 latest 指到刚发布的旧版本。
    """
    runs = _joined_runs(_load()["jobs"]["validate"])

    assert "dist-tags.latest" in runs, "validate 必须读取 npm latest，补发旧 tag 才能避免 latest 回退"
    assert "sort -V" in runs, "版本比较需要 sort -V 之类的语义化排序（不能用字符串比较）"
    assert "避免 latest 回退" in runs


def test_publish_job_has_dry_run_and_recovery_matrix():
    """dry_run 只演练不发布；失败诊断必须给出 OIDC / token 两条修复路径。"""
    runs = _joined_runs(_load()["jobs"]["publish"])

    assert "npm publish --dry-run" in runs, "缺少 dry_run 演练路径"
    assert "Trusted publishing" in runs, "发布失败提示必须指向 OIDC 配置（首发最常见原因）"
    assert "Granular Access Token" in runs, "发布失败提示必须指向 NPM_TOKEN 兜底配置"


def test_github_release_attaches_npm_tarball():
    """GitHub Release 附件带 npm pack 产物：registry 不可用时也能离线安装。"""
    job = _load()["jobs"]["github-release"]
    assert (job.get("permissions") or {}).get("contents") == "write", "创建 Release 需要 contents: write"

    runs = _joined_runs(job)
    assert "npm pack" in runs, "Release job 必须打包 npm tarball"

    release_steps = [
        step for step in _steps(job) if str(step.get("uses", "")).startswith("softprops/action-gh-release")
    ]
    assert release_steps, "缺少 softprops/action-gh-release 步骤"
    files = release_steps[0]["with"]["files"]
    assert "steps.pack.outputs.tarball" in files, "Release 附件必须挂载 npm pack 产物"


def test_dispatch_dry_run_skips_real_publish_and_release():
    """dry_run=true 不得真正发 npm、不得创建 Release（否则「演练」会变成事故）。"""
    data = _load()
    publish_steps = _steps(data["jobs"]["publish"])
    dry_run_conditions = [str(step.get("if", "")) for step in publish_steps]
    assert any(
        "github.event.inputs.dry_run" in cond for cond in dry_run_conditions
    ), "publish 步骤必须按 dry_run 分支（演练时不真发 npm）"

    release_condition = " ".join(str(data["jobs"]["github-release"]["if"]).split())
    assert "dry_run" in release_condition, "github-release 必须在 dry_run 时跳过"


def test_same_tag_releases_are_serialized():
    """同一 tag 的发布串行化：重跑不会与进行中的发布并发（npm 版本不可覆盖）。"""
    concurrency = _load().get("concurrency") or {}
    assert str(concurrency.get("group", "")).startswith("release-"), "concurrency group 应按 tag 隔离"
    assert concurrency.get("cancel-in-progress") is False, "发布中不能被新 run 取消（避免半发布）"


def test_workflow_level_permissions_are_read_only():
    """默认只读 + job 内按需提权（OIDC / Release），遵循最小权限。"""
    permissions = _load().get("permissions") or {}
    assert permissions.get("contents") == "read"


def test_release_docs_and_script_are_linked():
    """发布手册与一键发版脚本必须存在，README 指向手册（防止文档再次靠口口相传）。"""
    doc = REPO_ROOT / "docs" / "release-process.md"
    script = REPO_ROOT / "scripts" / "dev" / "release.py"
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")

    assert doc.exists(), "缺少 docs/release-process.md 发布手册"
    text = doc.read_text(encoding="utf-8")
    assert "Trusted publishing" in text, "手册必须覆盖 OIDC Trusted Publishing 一次性配置"
    assert "Run workflow" in text, "手册必须覆盖 workflow_dispatch 补发入口"
    assert script.exists(), "缺少 scripts/dev/release.py 一键发版脚本"
    assert "docs/release-process.md" in readme, "README 发版流程必须链接到发布手册"
