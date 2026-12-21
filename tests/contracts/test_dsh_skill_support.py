"""DeepSeek Harness（DSH）技能发现契约。

DSH 的 filesystem provider 以 `<projectRoot>/.dsh/skills/<name>/SKILL.md` 作为
项目级技能入口（优先级最高，rank 100），并允许该入口是指向 skills/ 的符号链接。
本测试用 unittest 编写（CI 的 pytest 可收集），无需 pytest 即可本地执行：

    python3 -m unittest tests.contracts.test_dsh_skill_support -v

解析器行为对齐 DSH 自带文档：frontmatter 必填 name / description，name 必须符合
kebab-case；disable-model-invocation / user-invocable 只接受严格布尔值；旧的驼峰键
（disableModelInvocation / modelInvocable / userInvocable）会让整个 skill 被丢弃。
其余字段（如 Claude Code 的 model / allowed-tools）被忽略，不参与校验。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILLS = (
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
)
DSH_ROOT = ROOT / ".dsh" / "skills"
SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
LEGACY_INVOCATION_KEYS = ("disableModelInvocation", "modelInvocable", "userInvocable")
TRUE_STRINGS = {"true", "yes", "on", "1"}
FALSE_STRINGS = {"false", "no", "off", "0"}

# npm 分发包必须包含的文档化运行时入口（skills/stock/SKILL.md 的 debate 量化基线 / 批量取数）
NPM_REQUIRED_DEV_ENTRYPOINTS = {
    "scripts/dev/__init__.py",
    "scripts/dev/clock.py",
    "scripts/dev/experts_cli.py",
    "scripts/dev/multi_fetch.py",
}


def _npm_pack_file_list(root: Path = ROOT) -> set[str]:
    """真实执行 `npm pack --dry-run --json`，返回 tarball 内的文件路径集合。

    P1-4 回归核心：旧测试只断言 package.json.files 文本含 `.dsh/`，而 npm 不打包
    符号链接目录、`.npmignore`/`files` 也可能把 scripts/dev 整目录排除——文本断言
    绿但真实产物缺文件。这里以 npm 的真实打包清单为准。
    """
    npm = shutil.which("npm")
    if npm is None:
        raise unittest.SkipTest("未找到 npm，无法校验真实 tarball 清单")
    with tempfile.TemporaryDirectory(prefix="npm-pack-cache-") as cache:
        env = os.environ.copy()
        # 隔离 npm 缓存：本机/CI 的 ~/.npm 可能属主或权限不匹配（P1-4 复现即用临时 cache）
        env["npm_config_cache"] = cache
        proc = subprocess.run(
            [npm, "pack", "--ignore-scripts", "--dry-run", "--json"],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0:
        raise AssertionError(f"npm pack --dry-run 失败（rc={proc.returncode}）:\n{proc.stderr}")
    payload = json.loads(proc.stdout)
    if isinstance(payload, dict):  # 兼容旧版 npm 的对象形态
        payload = list(payload.values())
    if not payload:
        raise AssertionError("npm pack --dry-run --json 未返回包信息")
    return {item["path"] for item in payload[0]["files"]}


def _parse_frontmatter(path: Path) -> dict:
    """复刻 DSH parseFrontmatter：只允许文件开头/结尾的裸 `---` 分隔线。"""
    raw = path.read_text(encoding="utf-8")
    lines = raw.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        raise AssertionError(f"{path}: 缺少首行 YAML frontmatter 分隔符")
    closing = None
    for idx in range(1, len(lines)):
        if lines[idx].rstrip("\r\n") == "---":
            closing = idx
            break
    if closing is None:
        raise AssertionError(f"{path}: 缺少 frontmatter 结束分隔符")
    data = yaml.safe_load("".join(lines[1:closing]))
    if not isinstance(data, dict):
        raise AssertionError(f"{path}: frontmatter 必须是映射")
    return data


def _check_invocation_bool(data: dict, key: str) -> None:
    if key not in data:
        return
    value = data[key]
    if isinstance(value, bool):
        return
    if isinstance(value, int) and value in (0, 1):
        return
    if isinstance(value, str) and value.lower() in TRUE_STRINGS | FALSE_STRINGS:
        return
    raise AssertionError(f"{data.get('name')}: {key} 不是 DSH 接受的布尔值: {value!r}")


class TestDshSkillLinks(unittest.TestCase):
    def test_dsh_root_has_exactly_twelve_skill_bundles(self):
        self.assertTrue(DSH_ROOT.is_dir(), f"缺少 DSH 项目级技能根目录: {DSH_ROOT}")
        entries = sorted(p.name for p in DSH_ROOT.iterdir())
        self.assertEqual(entries, sorted(SKILLS), "DSH 技能入口必须与 skills/ 源一一对应")

    def test_each_entry_is_a_relative_symlink_to_the_source_skill(self):
        for name in SKILLS:
            link = DSH_ROOT / name
            self.assertTrue(link.is_symlink(), f"{name}: DSH 入口应为符号链接")
            self.assertEqual(
                Path.readlink(link).as_posix(),
                f"../../skills/{name}",
                f"{name}: 必须使用仓库内相对链接，便于移动仓库",
            )
            skill_md = link / "SKILL.md"
            self.assertTrue(skill_md.is_file(), f"{name}: SKILL.md 不可解析")
            self.assertEqual(
                skill_md.resolve(),
                ROOT / "skills" / name / "SKILL.md",
                f"{name}: 链接必须指向 skills/ 权威源",
            )

    def test_every_skill_frontmatter_is_accepted_by_dsh(self):
        for name in SKILLS:
            data = _parse_frontmatter(ROOT / "skills" / name / "SKILL.md")
            self.assertEqual(data.get("name"), name, f"{name}: frontmatter name 必须与目录一致")
            description = data.get("description")
            self.assertIsInstance(description, str)
            self.assertTrue(description.strip(), f"{name}: description 不能为空")
            self.assertRegex(data["name"], SKILL_NAME_RE, f"{name}: 不是 kebab-case")
            for legacy in LEGACY_INVOCATION_KEYS:
                self.assertNotIn(legacy, data, f"{name}: DSH 拒绝旧键 {legacy}")
            for key in ("disable-model-invocation", "user-invocable"):
                _check_invocation_bool(data, key)

    def test_source_frontmatter_stays_shared_with_other_runtimes(self):
        """DSH 链接指向同一文件；Claude/Codex 的 frontmatter 不应被 DSH 适配破坏。"""
        for name in SKILLS:
            data = _parse_frontmatter(ROOT / "skills" / name / "SKILL.md")
            self.assertEqual(data.get("version"), "1.40.0", f"{name}: 版本须经 sync_version 同步")


class TestDshPackaging(unittest.TestCase):
    def test_install_script_refreshes_and_checks_dsh_links(self):
        script = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertIn('DSH_LOCAL="$PKG_ROOT/.dsh/skills"', script)
        self.assertIn("创建项目级 .dsh/skills/ 链接", script)
        # 实际链接目标和冲突保护由 test_skill_onboarding.py 在隔离副本中验证。
        self.assertIn('install_links "$DSH_LOCAL" ../../skills', script)
        self.assertIn('check_links "$DSH_LOCAL"', script)
        self.assertIn("[3/7]", script)
        self.assertIn("[4/7]", script)

    def test_npm_tarball_contains_documented_runtime_entrypoints(self):
        """P1-4：以 npm 真实 tarball 清单为准，而非 package.json 文本。"""
        pkg = json.loads((ROOT / "package.json").read_text(encoding="utf-8"))
        self.assertIn("deepseek-harness", pkg["keywords"])
        self.assertEqual(
            pkg["scripts"].get("postinstall"),
            "node install-plugin.js",
            "npm 安装后必须执行 install-plugin.js 才能生成 .dsh/skills",
        )
        self.assertNotIn(
            ".dsh/",
            pkg["files"],
            "npm 不打包符号链接目录；.dsh/skills 由 install-plugin.js 在 postinstall 生成",
        )

        files = _npm_pack_file_list()
        dev_files = {path for path in files if path.startswith("scripts/dev/")}
        self.assertEqual(
            dev_files,
            NPM_REQUIRED_DEV_ENTRYPOINTS,
            "tarball 仅携带两个运行入口、包初始化文件和必需的市场时钟",
        )
        for name in SKILLS:
            self.assertIn(f"skills/{name}/SKILL.md", files, f"tarball 缺 skill 源: {name}")
        self.assertIn("install-plugin.js", files, "postinstall 生成逻辑必须随包分发")
        self.assertIn("bin/stock-analyzer", files, "便携启动器必须随 npm 分发包分发")
        # 符号链接不会进 tarball；若未来改为真实目录分发，需同步改本断言与 install-plugin.js
        self.assertFalse(
            {path for path in files if path.startswith(".dsh/")},
            ".dsh/skills 不应依赖 npm 打包符号链接",
        )

    def test_npm_excludes_private_runtime_files_even_in_dirty_tree(self):
        private = {
            "scripts/data/portfolio.json",
            "scripts/data/portfolio_virtual.json",
            "scripts/data/portfolio.json.bak-20261215",
            "scripts/data/trade_log.json.bak.20261215",
            "scripts/data/.portfolio-accounts/custom/trade_log.json",
            "scripts/data/.portfolio.lock",
            "scripts/data/user_profile.yaml",
            "scripts/data/securities_codes.txt",
            "scripts/data/market_snapshot.json",
            "scripts/data/local-notes.json",
            "data/screen_8principles/report.md",
            "data/expert_calibration.json",
            "data/decision_journal.jsonl",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for config in ("package.json", ".npmignore"):
                shutil.copyfile(ROOT / config, root / config)
            public = {"scripts/data/portfolio_example.json", "scripts/data/__init__.py", "data/a_share_holidays.json"}
            for name in private | public:
                file = root / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("{}", encoding="utf-8")
            files = _npm_pack_file_list(root)
            self.assertFalse(private & files, "本地运行数据不可分发")
            self.assertFalse(public - files, "示例与运行资源必须保留")

    def test_packaged_python_imports_without_checkout(self):
        """只复制 npm 实际选择的 Python 模块，隔离源码路径、用户配置和持仓。"""
        files = _npm_pack_file_list()
        self.assertIn("pyproject.toml", files)
        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            for name in files:
                if name == "pyproject.toml" or name.endswith(".py"):
                    target = package / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ROOT / name, target)
            code = """
import sys
sys.path[:0] = sys.argv[1:3]
import finance
assert 'business.screening_service' not in sys.modules
assert 'business.stock_analysis' not in sys.modules
from common.version import __version__
assert __version__ == sys.argv[3]
from business import StockAnalysisService, ScreeningService, analyze
from business.source_health import probe_sources
from portfolio.daily import daily_review
from backtest.cli import optimize_weights
from fetchers.event.eastmoney_event import EARNINGS_URL
"""
            version = json.loads((ROOT / "package.json").read_text())["version"]
            subprocess.run(
                [sys.executable, "-I", "-c", code, str(package / "scripts"), str(package), version],
                cwd=package,
                check=True,
                timeout=30,
            )

    def test_install_plugin_generates_dsh_skill_entries(self):
        """在隔离 fixture 中执行 install-plugin.js 的真实生成逻辑（非文本断言）。"""
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("未找到 node，无法校验 install-plugin.js 生成逻辑")

        script = ROOT / "install-plugin.js"
        with tempfile.TemporaryDirectory(prefix="dsh-pack-fixture-") as tmp:
            pkg_dir = Path(tmp) / "pkg"
            for name in ("stock", "market"):
                skill_dir = pkg_dir / "skills" / name
                skill_dir.mkdir(parents=True)
                (skill_dir / "SKILL.md").write_text(f"---\nname: {name}\ndescription: fixture\n---\n", encoding="utf-8")
            (pkg_dir / "skills" / "_shared").mkdir()  # 非 skill 目录必须跳过
            dsh_dir = pkg_dir / ".dsh" / "skills"
            dsh_dir.mkdir(parents=True)
            (dsh_dir / "stale").symlink_to("../../skills/stale")  # 悬空残留必须清理

            node_code = f"""
const fs = require("fs");
const path = require("path");
const {{ ensureDshSkills }} = require({json.dumps(str(script))});
const first = ensureDshSkills({json.dumps(str(pkg_dir))});
const second = ensureDshSkills({json.dumps(str(pkg_dir))});
const dsh = {json.dumps(str(dsh_dir))};
const links = fs
  .readdirSync(dsh)
  .sort()
  .map((name) => [name, fs.readlinkSync(path.join(dsh, name))]);
console.log(JSON.stringify({{ first, second, links }}));
"""
            proc = subprocess.run(
                [node, "-e", node_code],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(proc.returncode, 0, f"install-plugin.js 执行失败:\n{proc.stderr}")
            payload = json.loads(proc.stdout.strip().splitlines()[-1])

        self.assertEqual(payload["first"], ["market", "stock"], "应只为含 SKILL.md 的目录建入口")
        self.assertEqual(payload["second"], ["market", "stock"], "生成逻辑必须幂等")
        self.assertEqual(
            payload["links"],
            [["market", "../../skills/market"], ["stock", "../../skills/stock"]],
            "DSH 入口必须是指向 skills/ 的仓库内相对链接，且清理残留项",
        )

    def test_dsh_skills_are_tracked_not_gitignored(self):
        ignore = (ROOT / ".gitignore").read_text(encoding="utf-8")
        ignored = {line.strip().rstrip("/") for line in ignore.splitlines() if line.strip()}
        self.assertNotIn(".dsh", ignored, ".dsh/skills 必须随仓库追踪，DSH 克隆即用")


class TestInstallPluginDegradation(unittest.TestCase):
    """install-plugin.js 在无 claude CLI 时必须降级告警而非 crash（review 2026-11-30 §15.5-5）。

    离线契约：只依赖 node（不需要 npm / 网络 / 真实 claude CLI）。PATH 里只放 node
    的临时软链，模拟"只有 DSH、没装 Claude Code"的 npm 用户环境；脚本应生成
    .dsh/skills、打印降级告警、跳过联网 init_pool，并以 exit 0 结束（不阻断 npm install）。
    """

    def test_install_plugin_degrades_without_claude_cli(self):
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("未找到 node，无法校验 install-plugin.js 降级行为")
        with tempfile.TemporaryDirectory(prefix="dsh-noclaude-") as tmp:
            pkg_dir = Path(tmp) / "pkg"
            skill_dir = pkg_dir / "skills" / "stock"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text("---\nname: stock\ndescription: fixture\n---\n", encoding="utf-8")
            # 真实 postinstall 脚本 + 最小 skill fixture；隔离运行不碰仓库 .dsh/skills
            shutil.copy(ROOT / "install-plugin.js", pkg_dir / "install-plugin.js")
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            (bin_dir / "node").symlink_to(node)
            env = os.environ.copy()
            env["PATH"] = str(bin_dir)  # 只有 node：没有 claude，也没有 npx

            proc = subprocess.run(
                [node, str(pkg_dir / "install-plugin.js")],
                cwd=pkg_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=60,
            )

            output = f"{proc.stdout}\n{proc.stderr}"
            self.assertEqual(proc.returncode, 0, f"无 claude 时必须降级为 0 退出，而非 crash:\n{output}")
            self.assertIn("已生成 DSH 项目级技能入口", output, "DSH 入口生成不应依赖 claude CLI")
            self.assertIn("⚠️", output, "claude 缺失必须给出降级告警")
            self.assertIn("claude", output, "降级告警应指明缺失的 claude 命令")
            self.assertNotIn("初始化股票池", output, "claude 失败后不应再触发联网 init_pool 长任务")

            links = sorted(path.name for path in (pkg_dir / ".dsh" / "skills").iterdir())
            self.assertEqual(links, ["stock"], "降级前已生成的 DSH 入口必须完整保留")
            self.assertEqual(
                os.readlink(pkg_dir / ".dsh" / "skills" / "stock"),
                "../../skills/stock",
                "降级场景下 DSH 入口仍须指向 skills/ 权威源",
            )


if __name__ == "__main__":
    unittest.main()
