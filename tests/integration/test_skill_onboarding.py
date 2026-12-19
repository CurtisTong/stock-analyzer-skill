"""在临时仓库和 HOME 验证安装边界，并核对新手示例。"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILLS = sorted(p.parent.name for p in (ROOT / "skills").glob("*/SKILL.md"))


class TestInstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.home = self.base / "home"
        self.repo = self.base / "仓库 $HOME"
        tools = self.base / "bin"
        for directory in (self.repo, self.home, tools):
            directory.mkdir()
        for name in ("install.sh", "uninstall.sh", "install-plugin.js"):
            shutil.copy2(ROOT / name, self.repo / name)
        for skill in SKILLS:
            target = self.repo / "skills" / skill
            target.mkdir(parents=True)
            shutil.copyfile(ROOT / "skills" / skill / "SKILL.md", target / "SKILL.md")
        (self.repo / "bin").mkdir()
        shutil.copy2(ROOT / "bin" / "stock-analyzer", self.repo / "bin" / "stock-analyzer")
        # 不加载真实 CLI、股票池、通知或用户配置。
        for command in ("claude", "python3"):
            stub = tools / command
            stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$HOME/' + command + '.log"\n')
            stub.chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{tools}:/usr/bin:/bin"}
        self.dsh = self.repo / ".dsh/skills"
        self.local = [self.repo / client / "skills" for client in (".claude", ".codex")]
        self.user = [self.home / client / "skills" for client in (".claude", ".codex")]
        self.dirs = [*self.local, *self.user, self.dsh]

    def run_copy(self, *command):
        return subprocess.run(
            command, cwd=self.repo, env=self.env, text=True, capture_output=True, check=True, timeout=20
        )

    def test_install_twice_and_uninstall(self):
        self.assertEqual(len(SKILLS), 12)
        self.assertTrue(os.access(self.repo / "install.sh", os.X_OK))
        for _ in range(2):
            result = self.run_copy("./install.sh")
            self.assertNotIn("跳过", result.stderr)
            for directory in self.dirs:
                self.assertEqual(sorted(p.name for p in directory.iterdir()), SKILLS)
                for skill in SKILLS:
                    link = directory / skill
                    source = self.repo / "skills" / skill
                    self.assertEqual(
                        link.readlink(), source if directory in self.user else Path("../../skills") / skill
                    )
                    self.assertTrue((link / "SKILL.md").samefile(source / "SKILL.md"))
        wrapper = self.home / ".local" / "bin" / "stock-analyzer"
        self.assertTrue(wrapper.is_symlink())
        self.assertEqual(wrapper.readlink(), self.repo / "bin" / "stock-analyzer")
        self.run_copy("./uninstall.sh")
        for directory in self.local + self.user:
            self.assertFalse(any(directory.iterdir()))
        for skill in SKILLS:
            self.assertTrue((self.dsh / skill / "SKILL.md").is_file())
        self.assertFalse(wrapper.exists() or wrapper.is_symlink())

    def test_preserve_conflicts_and_unrelated_links(self):
        other = self.base / "other"
        other.mkdir()
        for directory in self.dirs:
            directory.mkdir(parents=True)
            (directory / "market").write_text("已有文件")
            (directory / "learn").mkdir()
            (directory / "learn/notes").write_text("已有目录")
            (directory / "research").symlink_to(other)
            (directory / "stock").symlink_to(other / "missing")
            (directory / "extra").symlink_to(other)
            target_root = self.repo / "skills" if directory in self.user else Path("../../skills")
            (directory / "portfolio").symlink_to(target_root / "portfolio\n")
        for command in ("./install.sh", "./install.sh", "./uninstall.sh"):
            result = self.run_copy(command)
            for directory in self.dirs:
                if command == "./install.sh":
                    self.assertIn(str(directory / "market"), result.stderr)
                self.assertEqual((directory / "market").read_text(), "已有文件")
                self.assertEqual((directory / "learn/notes").read_text(), "已有目录")
                self.assertEqual((directory / "research").readlink(), other)
                self.assertEqual((directory / "stock").readlink(), other / "missing")
                self.assertEqual((directory / "extra").readlink(), other)
                self.assertEqual((directory / "portfolio").readlink().name, "portfolio\n")
                should_exist = command == "./install.sh" or directory == self.dsh
                self.assertEqual((directory / "backtest").is_symlink(), should_exist)
            self.assertFalse(any(other.iterdir()))

    def test_skip_redirected_skill_roots(self):
        other = self.base / "other"
        other.mkdir()
        (other / "stock").symlink_to("../../skills/stock")
        self.local[0].parent.mkdir()
        self.local[0].symlink_to(other)
        self.user[1].parent.symlink_to(other)
        for command in ("./install.sh", "./uninstall.sh"):
            self.run_copy(command)
            self.assertEqual(list(other.iterdir()), [other / "stock"])
            self.assertTrue(self.local[0].is_symlink())
            self.assertTrue(self.user[1].parent.is_symlink())

    @unittest.skipUnless(shutil.which("node"), "未安装 Node.js")
    def test_npm_entry_uses_literal_path_and_current_help(self):
        result = self.run_copy(shutil.which("node"), "install-plugin.js")
        self.assertEqual(
            (self.home / "claude.log").read_text().splitlines(),
            ["plugins", "marketplace", "add", str(self.repo), "plugins", "install", "stock-analyzer"],
        )
        self.assertIn("/stock-help", result.stdout)
        self.assertNotIn("/help", result.stdout)
        self.assertFalse(any(directory.exists() for directory in self.local + self.user))
        self.assertEqual(sorted(p.name for p in self.dsh.iterdir()), SKILLS)

    @unittest.skipUnless(shutil.which("node"), "未安装 Node.js")
    def test_npm_keeps_user_skills_and_unrelated_links(self):
        custom = self.dsh / "stock"
        custom.mkdir(parents=True)
        marker = custom / "personal.txt"
        marker.write_text("用户内容")
        unrelated = self.dsh / "unrelated"
        unrelated.symlink_to("../other")
        self.run_copy(shutil.which("node"), "install-plugin.js")
        self.assertEqual(marker.read_text(), "用户内容")
        self.assertTrue(unrelated.is_symlink())
        self.assertTrue((self.dsh / "market" / "SKILL.md").is_file())

    def test_launcher_works_from_isolated_plugin_layout(self):
        """模拟插件目录：bin/ 与 scripts/ 同处插件根目录，从其他 cwd 执行。"""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            pkg = base / "plugin-root"
            (pkg / "bin").mkdir(parents=True)
            (pkg / "scripts").mkdir()
            shutil.copy2(ROOT / "bin" / "stock-analyzer", pkg / "bin" / "stock-analyzer")
            (pkg / "scripts" / "echo_cwd.py").write_text(
                "import os, sys\nprint(os.getcwd())\nprint(' '.join(sys.argv[1:]))\n", encoding="utf-8"
            )
            elsewhere = base / "other-project"
            elsewhere.mkdir()
            proc = subprocess.run(
                [sys.executable, str(pkg / "bin" / "stock-analyzer"), "scripts/echo_cwd.py", "a", "b"],
                cwd=elsewhere,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = proc.stdout.splitlines()
            self.assertEqual(Path(lines[0]).resolve(), pkg.resolve())
            self.assertEqual(lines[1], "a b")


class TestOnboardingExamples(unittest.TestCase):
    def test_practice_stays_in_simulation(self):
        lesson = (ROOT / "skills/learn/SKILL.md").read_text()
        self.assertIn("/portfolio-web --virtual", lesson)
        self.assertNotIn("--no-notify", lesson)
        self.assertNotIn("`/portfolio-web`", lesson)
        self.assertIn("--no-record", lesson)
        self.assertNotRegex(lesson, r"/stock \S+ debate")
        self.assertIn("什么是回测", lesson)
        self.assertIn("`backtest`", lesson)

    def test_help_routes_to_the_documented_modes(self):
        for name in ("stock-help/SKILL.md", "stock-help/references/skill-catalog.md", "_shared/references/welcome.md"):
            with self.subTest(name=name):
                text = (ROOT / "skills" / name).read_text()
                self.assertIn("/sector 医药 stock 恒瑞医药", text)
                self.assertIn("/screener --sector 医药", text)
                self.assertIn("不记录预测", text)
                self.assertRegex(text, r"默认.{0,3}快评")
                self.assertRegex(text, r"/stock \S+ full")
                self.assertNotIn("自动初始化股票池", text)


if __name__ == "__main__":
    unittest.main()


class TestPortableLauncher(unittest.TestCase):
    """bin/stock-analyzer 从任意 cwd、经 symlink 调用仍能定位包根目录并执行脚本。"""

    def test_launcher_runs_from_non_repo_cwd_and_symlink(self):
        wrapper = ROOT / "bin" / "stock-analyzer"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proc = subprocess.run(
                [sys.executable, str(wrapper), "scripts/quote.py", "--help"],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("usage:", proc.stdout.lower())

            link = tmp_path / "stock-analyzer"
            link.symlink_to(wrapper)
            proc2 = subprocess.run(
                [sys.executable, str(link), "scripts/quote.py", "--help"],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc2.returncode, 0, proc2.stderr)

    def test_launcher_rejects_path_traversal_and_non_py(self):
        wrapper = ROOT / "bin" / "stock-analyzer"
        with tempfile.TemporaryDirectory() as tmp:
            for target in ("../README.md", "/etc/passwd", "scripts/not_a_script.txt"):
                proc = subprocess.run(
                    [sys.executable, str(wrapper), target],
                    cwd=tmp,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 2, f"{target}: {proc.stdout} {proc.stderr}")
                self.assertIn("scripts", proc.stderr)
