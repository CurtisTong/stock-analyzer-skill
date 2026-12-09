#!/usr/bin/env bash
# release.sh - 一键发版（兼容包装）
#
# 实际实现已迁移到 Python（scripts/dev/release.py）：门禁清单/版本同步/日期同步
# 都在那里单源维护，本脚本只负责找到合适的解释器并透传参数，避免旧文档里的
# `./scripts/dev/release.sh <version>` 断掉。
#
# 用法:
#   ./scripts/dev/release.sh 1.36.0 --dry-run
#   ./scripts/dev/release.sh 1.36.0
#
# 需要 Python 3.11+：优先 $PYTHON，其次 python3.13/3.12/3.11，最后裸 python3
# （macOS 自带 python3 常为 3.9，release.py 会给出明确报错）。

set -euo pipefail
cd "$(dirname "$0")/../.."

PYTHON_BIN="${PYTHON:-}"
if [ -z "$PYTHON_BIN" ]; then
  for candidate in python3.13 python3.12 python3.11 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
      PYTHON_BIN="$candidate"
      break
    fi
  done
fi

if [ -z "$PYTHON_BIN" ]; then
  echo "❌ 未找到 Python 3.11+ 解释器；请设置 PYTHON=/path/to/python3.12" >&2
  exit 1
fi

exec "$PYTHON_BIN" scripts/dev/release.py "$@"
