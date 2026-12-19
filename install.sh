#!/usr/bin/env bash
# 将 stock-analyzer-skill 包的 skills 同步到 Claude Code、Codex 和 DeepSeek Harness
#
# Claude Code 扫描: ~/.claude/skills/ (全局) 和 .claude/skills/ (项目级)
# Codex 扫描: ~/.codex/skills/ (全局) 和 .codex/skills/ (项目级)
# DeepSeek Harness 扫描: <projectRoot>/.dsh/skills/（项目级；随仓库追踪，install.sh 幂等刷新）
#
# 技能源目录: skills/ (最新版本)

set -e
: "${HOME:?请先设置 HOME}"

PKG_ROOT="$(cd "$(dirname "$0")" && pwd)"

# 技能源目录 (最新版本)
SRC_SKILLS="$PKG_ROOT/skills"

# Claude 全局目录
CLAUDE_GLOBAL="$HOME/.claude/skills"

# Codex 全局目录
CODEX_GLOBAL="$HOME/.codex/skills"

# 项目级目录
CLAUDE_LOCAL="$PKG_ROOT/.claude/skills"
CODEX_LOCAL="$PKG_ROOT/.codex/skills"
DSH_LOCAL="$PKG_ROOT/.dsh/skills"

# 12 个 skill（v1.17.0 移除 monitor，v1.20.0 起稳定）
SKILLS=(stock stock-technical market sector portfolio portfolio-web portfolio-natural screener backtest research learn stock-help)

conflicts=0

# 用末尾标记保留目标名中的换行，避免命令替换后误判。
link_matches() {
  [ -L "$1" ] && [ "$(readlink -n "$1" && printf .)" = "$2." ]
}

# 只补空位。悬空链接也可能属于其他项目，不能用 -e 单独判断。
install_links() {
  local dir="$1" target_root="$2" s dst target
  if [ -L "${dir%/*}" ] || [ -L "$dir" ] || ! mkdir -p "$dir"; then
    echo "  跳过 $dir（父路径是链接或目录无法创建）" >&2
    conflicts=$((conflicts + 1))
    return
  fi
  for s in "${SKILLS[@]}"; do
    dst="$dir/$s"
    target="$target_root/$s"
    if [ ! -f "$SRC_SKILLS/$s/SKILL.md" ]; then
      echo "  跳过 $s（缺少 $SRC_SKILLS/$s/SKILL.md）" >&2
      conflicts=$((conflicts + 1))
      continue
    fi
    if link_matches "$dst" "$target"; then
      continue
    fi
    if [ -L "$dst" ] || [ -e "$dst" ]; then
      echo "  冲突，已保留并跳过 $dst" >&2
      conflicts=$((conflicts + 1))
      continue
    fi
    ln -s "$target" "$dst"
    echo "  ✓ $s -> $target"
  done
}

echo "==> [1/7] 创建项目级 .claude/skills/ 链接 (Claude 项目级技能)"
install_links "$CLAUDE_LOCAL" ../../skills

echo
echo "==> [2/7] 创建项目级 .codex/skills/ 链接 (Codex 项目级技能)"
install_links "$CODEX_LOCAL" ../../skills

echo
echo "==> [3/7] 创建项目级 .dsh/skills/ 链接 (DeepSeek Harness 项目级技能)"
install_links "$DSH_LOCAL" ../../skills

echo
echo "==> [4/7] 校验项目级链接完整性（12 个有效链接、无悬空）"
check_links() {
  local dir="$1"
  local s valid=0
  if [ -L "${dir%/*}" ] || [ -L "$dir" ]; then
    return
  fi
  for s in "${SKILLS[@]}"; do
    if link_matches "$dir/$s" "../../skills/$s" && [ -f "$dir/$s/SKILL.md" ]; then
      valid=$((valid + 1))
    fi
  done
  echo "  $dir 有效项目链接 $valid/${#SKILLS[@]}"
}
check_links "$CLAUDE_LOCAL"
check_links "$CODEX_LOCAL"
check_links "$DSH_LOCAL"

echo
echo "==> [5/7] 同步到 Claude 全局 skills: $CLAUDE_GLOBAL"
install_links "$CLAUDE_GLOBAL" "$SRC_SKILLS"

echo
echo "==> [6/7] 同步到 Codex 全局 skills: $CODEX_GLOBAL"
install_links "$CODEX_GLOBAL" "$SRC_SKILLS"

echo
echo "==> 安装 stock-analyzer 启动器到 ~/.local/bin（任意 cwd 调用）"
install_wrapper() {
  local src="$1" dst_dir="$2" dst
  if [ ! -f "$src" ]; then
    echo "  - 未找到 $src，跳过启动器安装"
    return
  fi
  dst="$dst_dir/stock-analyzer"
  if [ -L "$dst" ] && [ "$(readlink -n "$dst" && printf .)" = "$src." ]; then
    echo "  ✓ $dst 已存在"
    return
  fi
  if [ -L "$dst" ] || [ -e "$dst" ]; then
    echo "  冲突，已保留并跳过 $dst" >&2
    conflicts=$((conflicts + 1))
    return
  fi
  if [ -L "${dst_dir%/*}" ] || [ -L "$dst_dir" ] || ! mkdir -p "$dst_dir"; then
    echo "  跳过 $dst_dir（父路径是链接或目录无法创建）" >&2
    conflicts=$((conflicts + 1))
    return
  fi
  ln -s "$src" "$dst"
  echo "  ✓ $dst -> $src"
}
install_wrapper "$PKG_ROOT/bin/stock-analyzer" "$HOME/.local/bin"
case ":$PATH:" in
  *":$HOME/.local/bin:"*) ;;
  *) echo "  ⚠ 未在 PATH 中检测到 $HOME/.local/bin，请加入 PATH 后重启终端才能用 stock-analyzer 启动器" >&2 ;;
esac

echo
echo "==> [7/7] 初始化股票池"
INIT_SCRIPT="$PKG_ROOT/scripts/init_pool.py"
if command -v python3 &>/dev/null; then
  # PyYAML 是脚本硬依赖（scripts/config/loader.py 顶层 import）。
  # macOS 系统自带 python3 通常没有 PyYAML——缺失时给出安装指引，
  # 而不是让 init_pool.py 裸报 ImportError 且 set -e 中断整个安装
  # （此前全新机器 100% 卡在这一步，连"安装完成"都打印不出来）。
  if python3 -c "import yaml" 2>/dev/null; then
    python3 "$INIT_SCRIPT"
  else
    echo "  ⚠ Python3 缺少 PyYAML，跳过股票池初始化（其余安装不受影响）"
    echo "    └ 安装命令: python3 -m pip install PyYAML"
    echo "    └ 装好后重跑: python3 $INIT_SCRIPT"
  fi
else
  echo "  ⚠ Python3 未安装，跳过初始化"
fi

echo
if [ "$conflicts" -gt 0 ]; then
  echo "部分安装完成，已跳过 $conflicts 处。请核对上方路径，确认技能来源后再使用。" >&2
else
  echo "✓ 安装完成！"
fi
echo ""
echo "本包提供的技能:"
for s in "${SKILLS[@]}"; do
  echo "  /$s"
done
echo ""
echo "Claude Code / Codex 重启后生效；DeepSeek Harness 打开本项目即自动发现 .dsh/skills/。"
echo "可直接描述任务，例如“回测均衡策略近 60 天”，也可输入 /backtest。"
echo ""
echo "🚀 3 步快速上手："
echo ""
echo "  1️⃣  持仓体检:  /portfolio health         # 每天 10 分钟，先看有没有事"
echo "  2️⃣  盘前复盘:  /market quick             # 市场情绪 + 板块热度"
echo "  3️⃣  单股研究:  /stock sh600519 quick     # 单屏研判，约 1 分钟"
echo ""
echo "📚 完整文档: /stock-help"
