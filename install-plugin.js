#!/usr/bin/env node

/**
 * npm postinstall 脚本
 * 自动将 stock-analyzer plugin 添加到 Claude Code，并生成 DSH 项目级技能入口。
 *
 * 为什么需要生成 .dsh/skills：
 *   仓库里的 .dsh/skills/<name> 是指向 ../../skills/<name> 的相对符号链接，
 *   npm pack 不会把符号链接打进 tarball（P1-4：npm 分发包因此缺 DSH 入口）。
 *   这里在安装后按 skills/ 权威源重建链接（幂等），使 npm 安装路径与 git 克隆路径
 *   对 DeepSeek Harness 等价。
 */

const { execFileSync, spawnSync } = require("child_process");
const fs = require("fs");
const path = require("path");

const pluginDir = __dirname;

/**
 * 从 skills/ 生成项目级 .dsh/skills/ 入口（幂等、可失败降级）。
 *
 * - 只为含 SKILL.md 的子目录建链（跳过 skills/_shared 等非 skill 目录）；
 * - 已正确指向 ../../skills/<name> 的链接直接复用，不重复写盘；
 * - 符号链接创建失败时降级为目录副本（如 Windows / 受限文件系统）；
 * - 清理 skills/ 中已不存在的残留链接。
 *
 * @param {string} rootDir 包根目录（默认 install-plugin.js 所在目录）
 * @returns {string[]} 已生成的 skill 名称
 */
function ensureDshSkills(rootDir = pluginDir) {
  const skillsDir = path.join(rootDir, "skills");
  const dshDir = path.join(rootDir, ".dsh", "skills");
  if (!fs.existsSync(skillsDir)) {
    throw new Error(`skills/ 目录不存在: ${skillsDir}`);
  }
  fs.mkdirSync(dshDir, { recursive: true });

  const names = fs
    .readdirSync(skillsDir, { withFileTypes: true })
    .filter((entry) => entry.isDirectory() && fs.existsSync(path.join(skillsDir, entry.name, "SKILL.md")))
    .map((entry) => entry.name)
    .sort();

  const linked = [];
  for (const name of names) {
    const src = path.join(skillsDir, name);
    const dst = path.join(dshDir, name);
    const relTarget = ["..", "..", "skills", name].join("/");

    let alreadyLinked = false;
    try {
      alreadyLinked = fs.lstatSync(dst).isSymbolicLink() && fs.readlinkSync(dst) === relTarget;
    } catch (err) {
      // 目标不存在，继续创建
    }
    if (alreadyLinked) {
      linked.push(name);
      continue;
    }

    try {
      fs.rmSync(dst, { recursive: true, force: true });
    } catch (err) {
      // 删除失败则交给后续创建报错，由调用方降级告警
    }
    try {
      fs.symlinkSync(relTarget, dst, "dir");
    } catch (err) {
      if (typeof fs.cpSync !== "function") {
        throw err;
      }
      fs.cpSync(src, dst, { recursive: true });
    }
    linked.push(name);
  }

  // 清理残留入口（旧 skill 移除后遗留的悬空链接/目录）
  const valid = new Set(names);
  for (const entry of fs.readdirSync(dshDir)) {
    if (!valid.has(entry)) {
      try {
        fs.rmSync(path.join(dshDir, entry), { recursive: true, force: true });
      } catch (err) {
        // 清理失败不影响本次安装
      }
    }
  }
  return linked;
}

function main() {
  console.log("📦 正在安装 stock-analyzer skill 到 Claude Code...");

  // DSH 入口生成与 Claude Code 安装解耦：失败只降级告警，不阻断 npm install
  try {
    const linked = ensureDshSkills();
    console.log(`  ✓ 已生成 DSH 项目级技能入口 .dsh/skills（${linked.length} 个）`);
  } catch (error) {
    console.log("  ⚠️  生成 .dsh/skills 失败，DSH 入口可能不可用：", error.message);
  }

  try {
    // 添加 marketplace（execFile 不经过 shell，路径含 $、空格等字符也不会被展开）
    console.log("  添加 marketplace...");
    execFileSync("claude", ["plugins", "marketplace", "add", pluginDir], {
      stdio: "inherit",
      timeout: 30000,
    });

    // 安装 plugin
    console.log("  安装 plugin...");
    execFileSync("claude", ["plugins", "install", "stock-analyzer"], {
      stdio: "inherit",
      timeout: 30000,
    });

    // 尝试初始化股票池（各板块前 20 只股票）
    console.log("");
    console.log("📊 初始化股票池...");
    const initScript = path.join(pluginDir, "scripts", "init_pool.py");
    const initResult = spawnSync("python3", [initScript], {
      stdio: "inherit",
      timeout: 120000,
      cwd: pluginDir,
    });
    if (initResult.error) {
      console.log("  ⚠️  跳过初始化（Python 未安装或不可用）");
      console.log("  稍后可手动运行: python3 scripts/init_pool.py");
    }

    console.log("");
    console.log("✅ 安装完成！");
    console.log("");
    console.log("可用的 skills:");
    console.log("  /stock <代码>     - 单股分析（含 technical 子命令）");
    console.log("  /market           - 大盘复盘");
    console.log("  /sector <板块>    - 板块分析");
    console.log("  /screener         - 选股策略（含 init 子命令）");
    console.log("  /portfolio        - 持仓管理");
    console.log("  /backtest         - 策略回测");
    console.log("  /research         - 深度研究（financial/report 子命令）");
    console.log("  /stock-help       - 帮助");
    console.log("");
    console.log("使用方式：直接在 Claude Code 中输入 /skill-name 参数");
    console.log("例如：/stock 贵州茅台 quick");
    console.log("");
    console.log("🚀 新手起步：直接输入 /stock-help 看完整指引，或 /stock 贵州茅台 quick 跑通第一个分析");
  } catch (error) {
    console.error("");
    console.error("⚠️  自动安装失败，请手动执行以下命令：");
    console.error("");
    console.error(`  claude plugins marketplace add "${pluginDir}"`);
    console.error("  claude plugins install stock-analyzer");
    console.error("");
    console.error("错误信息：", error.message);
    // 不退出，让 npm install 继续
  }
}

if (require.main === module) {
  main();
}

module.exports = { ensureDshSkills };
