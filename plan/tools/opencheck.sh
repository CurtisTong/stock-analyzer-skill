#!/usr/bin/env bash
# 开盘快速检查（09:30 / 13:00 用）：指数 + 持仓 + 观察池一屏看完
# 用法：bash plan/tools/opencheck.sh
set -u
cd "$(dirname "$0")/../.." || exit 1
echo "########## 开盘检查 $(date '+%Y-%m-%d %H:%M:%S %A') ##########"
echo
echo "── 指数 ─────────────────────────────"
python3 plan/tools/px.py sh000001,sh000300,sz399006,sh000688 2>/dev/null | sed -n '2,8p'
echo
echo "── 持仓 ─────────────────────────────"
POS=$(python3 - <<'PY'
import json
try:
    s=json.load(open("plan/state.json"))
    print(",".join(p["code"] for p in s.get("positions",[])))
except Exception:
    print("")
PY
)
if [ -n "$POS" ]; then python3 plan/tools/px.py "$POS" 2>/dev/null | sed -n '2,8p'; else echo "当前无持仓"; fi
echo
echo "── 观察池 ───────────────────────────"
python3 plan/tools/px.py sh601100,sz000888,sz000776,sz002979,sh562500,sh512480 2>/dev/null | sed -n '2,9p'
echo
echo "── 关键位速查 ───────────────────────"
echo "沪深300：MA20≈4003（收盘站上=转强）；今日低 3981；熔断 3900"
echo "陕西煤业：MA10≈27.79 / 止损 27.40 / 目标 32.00"
echo "卫星化学：MA10≈24.39 / 止损 23.90 / 目标 29.00"
echo "恒立液压：买点 100-103.5 / 止损 96.50；峨眉山：买点 11.20-11.70 / 止损 10.70"
echo
echo "数据源：腾讯 qt.gtimg.cn（无缓存）。本工具为量化研判参考，不构成投资建议。"
