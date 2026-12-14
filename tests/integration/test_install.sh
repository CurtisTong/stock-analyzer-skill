#!/usr/bin/env bash
# 保留 CI 的脚本入口，复用 pytest 也能收集的隔离测试。
set -e
TEST_DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 -I -B "$TEST_DIR/test_skill_onboarding.py" -v
