#!/usr/bin/env node

/**
 * npm postinstall 脚本
 * 自动将 stock-analyzer plugin 添加到 Claude Code
 */

const { execFileSync, spawnSync } = require("child_process");
const path = require("path");

const pluginDir = __dirname;

console.log("📦 正在安装 stock-analyzer skill 到 Claude Code...");

try {
  // 添加 marketplace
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
  console.log("  /learn            - 学习投资概念");
  console.log("  /stock-help       - 查看用法和命令清单");
  console.log("");
  console.log("使用方式：直接在 Claude Code 中输入 /skill-name 参数");
  console.log("例如：/stock 贵州茅台 quick");
  console.log("");
  console.log("输入 /stock-help 查看指引，或用 /stock 贵州茅台 获取快评。");
} catch (error) {
  console.error("");
  console.error("⚠️  自动安装失败，请手动执行以下命令：");
  console.error("");
  console.error(`  请先进入插件目录 ${pluginDir}`);
  console.error("  claude plugins marketplace add .");
  console.error("  claude plugins install stock-analyzer");
  console.error("");
  console.error("错误信息：", error.message);
  // 不退出，让 npm install 继续
}