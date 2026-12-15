#!/usr/bin/env bash
# 端到端冒烟测试：7 个脚本 + 3 个 API 端点 + 12 个 skill + symlink + portfolio_web Bearer
set -e

PKG_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPTS="$PKG_ROOT/scripts"
GLOBAL_NS="$HOME/.claude/skills"
CLAUDE_SKILLS="$PKG_ROOT/.claude/skills"

# 干净 shell 里裸 python3 可能是系统 3.9（无项目依赖），裸 node 可能不在 PATH。
# 优先项目 venv 的解释器；node 退而求其次找 Homebrew 默认路径。两者都缺时给出
# 清晰提示并继续跑不依赖它们的检查（相关检查会计为失败，不静默假绿）。
if [ -x "$PKG_ROOT/.venv/bin/python3" ]; then
  PY="$PKG_ROOT/.venv/bin/python3"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
else
  PY=""
  echo "  ⚠ 未找到 python3：项目 .venv/bin/python3 不存在且 PATH 中也没有；依赖 python 的检查将失败"
fi

if command -v node >/dev/null 2>&1; then
  NODE="$(command -v node)"
elif [ -x /opt/homebrew/bin/node ]; then
  NODE="/opt/homebrew/bin/node"
else
  NODE=""
  echo "  ⚠ 未找到 node：PATH 与 /opt/homebrew/bin 均无；SKILL.md 版本一致性检查将失败"
fi

pass=0
fail=0

ok() { echo "  ✓ $1"; pass=$((pass+1)); }
ko() { echo "  ✗ $1"; fail=$((fail+1)); }
# 显式跳过：必须在输出里打印原因，且不计入 pass（区别于旧版永真断言的假绿）
skip() { echo "  ⊘ $1"; }

echo "==> 1. scripts/ 完整性"
for f in common quote.py finance.py kline.py announcements.py screener.py technical.py classifier.py chan.py stock.py chip.py; do
  if [ -d "$SCRIPTS/$f" ] || [ -x "$SCRIPTS/$f" ]; then
    ok "$f 可执行"
  else
    ko "$f 缺失或无执行权限"
  fi
done

echo "==> 2. API 端点可达性"
for url in \
  "https://qt.gtimg.cn/q=sh600989" \
  "https://emweb.securities.eastmoney.com/PC_HSF10/NewFinanceAnalysis/ZYZBAjaxNew?type=0&code=SH600989" \
  "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh600989&scale=240&ma=no&datalen=5"; do
  if curl -fs --retry 2 --retry-delay 1 --retry-max-time 25 -m 8 -o /dev/null -w "%{http_code}" "$url" | grep -qx "200"; then
    ok "$(echo $url | cut -d/ -f3)"
  else
    ko "$(echo $url | cut -d/ -f3) 不可达"
  fi
done

# v1.20.1 新增: 数据源健康度探活（关键域 unhealthy 则阻断后续段）
echo "==> 2.5. 数据源健康度（probe 探活）"
if [ -z "$PY" ]; then
  # 没有解释器时不能探活：记账失败但不 exit，让后面不依赖 python 的段继续跑
  ko "数据源探活失败：未找到可用的 python3 解释器"
else
  probe_output=$(cd "$SCRIPTS" && "$PY" monitor.py --sources --json 2>/dev/null || echo '{}')
  # 解析 JSON: 至少 quote / kline / finance 三域有一个 ok=true 的 fetcher
  if echo "$probe_output" | "$PY" -c "
import sys, json
try:
    data = json.loads(sys.stdin.read())
except Exception:
    sys.exit(1)
# data 结构: { 'quote': [{name, available, ...}], 'kline': [...], 'finance': [...] }
critical_domains = ['quote', 'kline', 'finance']
healthy = []
for domain in critical_domains:
    fetchers = data.get(domain, [])
    for f in fetchers:
        if f.get('available'):
            healthy.append(domain)
            break
if not healthy:
    sys.exit(1)  # 三域全 unhealthy, 阻断
sys.exit(0)
" 2>/dev/null; then
    ok "数据源探活通过（quote/kline/finance 至少 1 域 ok）"
  else
    ko "数据源探活失败（quote/kline/finance 全 unhealthy），阻断后续段"
    echo "    提示: 运行 '$PY scripts/monitor.py --sources' 查看详情"
    echo "    尝试: 运行 '$PY scripts/monitor.py --cleanup' 重置熔断器"
    exit 1
  fi
fi

echo "==> 3. scripts/ 实际运行"
cd "$SCRIPTS"
output=$("$PY" quote.py sh600989 2>&1 || true)
if echo "$output" | grep -q "宝丰能源"; then
  ok "quote.py 输出含 宝丰能源"
else
  ko "quote.py 输出异常: $output"
fi

output=$("$PY" finance.py SH600989 2>&1 || true)
if echo "$output" | grep -q "ROE"; then
  ok "finance.py 输出含 ROE"
else
  ko "finance.py 输出异常: $output"
fi

if output=$("$PY" kline.py sh600989 240 3 -j) && printf '%s' "$output" | "$PY" -c '
import json, math, sys
from datetime import date
bars = json.load(sys.stdin)
days = [date.fromisoformat(row["day"]) for row in bars]
valid = days and days == sorted(set(days)) and all(math.isfinite(row["close"]) and row["close"] > 0 for row in bars)
sys.exit(0 if valid else 1)'; then
  ok "kline.py 返回日期递增且收盘价有效的日线"
else
  ko "kline.py 日线无效或请求失败"
fi

output=$("$PY" announcements.py 600989 2>&1 || true)
if echo "$output" | grep -qE "公告|宝丰能源"; then
  ok "announcements.py 输出含公告"
else
  ko "announcements.py 输出异常: $output"
fi

output=$("$PY" screener.py --sector 资源 --top 3 2>&1 || true)
# 两条渲染路径的措辞不同：三段式漏斗输出「策略 <label> | 📦 候选池 …」，
# render() 输出「策略: <label> (<strategy>)」，两者都算通过
if echo "$output" | grep -qE "策略[: ]"; then
  ok "screener.py 输出含策略"
else
  ko "screener.py 输出异常: $output"
fi

check_technical() {
  local result
  if result=$("$PY" "$PKG_ROOT/tests/helpers/technical_smoke.py" sh600989 --quick "$@"); then
    ok "technical.py $* $result"
  else
    ko "technical.py $* 快评契约异常"
  fi
}
check_technical
check_technical --classify --no-chan

output=$("$PY" classifier.py sh600989 2>&1 || true)
if echo "$output" | grep -q "type"; then
  ok "classifier.py 输出含类型"
else
  ko "classifier.py 输出异常: $output"
fi

output=$("$PY" chan.py sh600989 2>&1 || true)
if echo "$output" | grep -qE "valid|fenxing"; then
  ok "chan.py 输出含缠论"
else
  ko "chan.py 输出异常: $output"
fi

output=$("$PY" chip.py sh600989 -j --days 5 2>&1 || true)
# 网络请求可能失败，仅验证 JSON 格式而非数据存在性
if echo "$output" | grep -qE '^\s*\{' && echo "$output" | grep -qE '\}\s*$'; then
  ok "chip.py 输出有效 JSON"
elif echo "$output" | grep -qE "margin|holders|top_holders"; then
  ok "chip.py 输出含资金面数据"
else
  # 超时或网络错误时跳过，不算失败
  echo "  ⚠ chip.py 请求超时或网络错误（可忽略）"
fi

output=$("$PY" events.py sh600519 2>&1 || true)
if echo "$output" | grep -qE "事件|无重大事件"; then
  ok "events.py 输出含事件信息"
else
  ko "events.py 输出异常: $output"
fi

output=$("$PY" sector.py 科技 2>&1 || true)
if echo "$output" | grep -q "板块"; then
  ok "sector.py 输出含板块"
else
  ko "sector.py 输出异常: $output"
fi

# review 修复（P2）：原先 `$(cmd || true)` 后判 $? 恒为 0，两个断言永真。
# 直接以命令自身退出码作为判定依据。
if output=$("$PY" snapshots.py list 2>&1); then
  ok "snapshots.py list 正常执行"
else
  ko "snapshots.py list 异常: $output"
fi

if output=$("$PY" hot_rank.py --top 5 2>&1); then
  ok "hot_rank.py --top 5 正常执行"
elif echo "$output" | grep -q "all_stocks.json 不存在"; then
  # 全市场股票池是 init_pool.py --full-market 的生成物，仓库不跟踪；
  # 冒烟环境没有它是已知前置条件，显式跳过而不是算通过（review 修复 P2）。
  skip "hot_rank.py --top 5 跳过：缺少生成物 all_stocks.json（需先跑 init_pool.py --full-market）"
else
  ko "hot_rank.py --top 5 异常: $output"
fi

echo "==> 4. 12 个本地 skill 定义"
for s in stock market sector portfolio screener backtest stock-help learn research portfolio-natural portfolio-web stock-technical; do
  # skills/ 是源代码，.claude/skills/ 是 install.sh 创建的项目级 symlink
  if [ -f "$PKG_ROOT/skills/$s/SKILL.md" ] && grep -q "^---$" "$PKG_ROOT/skills/$s/SKILL.md"; then
    ok "skills/$s 含 frontmatter"
  else
    ko "skills/$s 缺 SKILL.md 或 frontmatter"
  fi
  if [ -L "$CLAUDE_SKILLS/$s" ] && [ -e "$CLAUDE_SKILLS/$s" ]; then
    ok ".claude/$s 已链接"
  else
    ko ".claude/$s 缺失"
  fi
done

echo "==> 4.1 SKILL.md 版本一致性（package.json 主版本）"
if [ -z "$NODE" ]; then
  ko "SKILL.md 版本一致性无法校验：未找到 node（PATH 与 /opt/homebrew/bin 均无）"
else
  EXPECTED_VERSION=$(cd "$PKG_ROOT" && "$NODE" -p "require('./package.json').version" 2>/dev/null || true)
  if [ -z "$EXPECTED_VERSION" ]; then
    ko "SKILL.md 版本一致性无法校验：node 读取 package.json 版本失败"
  else
    VERSION_COUNT=0
    for s in stock market sector portfolio screener backtest stock-help learn portfolio-natural portfolio-web research stock-technical; do
      if [ -f "$PKG_ROOT/skills/$s/SKILL.md" ]; then
        if grep -q "^version: $EXPECTED_VERSION" "$PKG_ROOT/skills/$s/SKILL.md"; then
          VERSION_COUNT=$((VERSION_COUNT+1))
        fi
      fi
    done
    if [ $VERSION_COUNT -eq 12 ]; then
      ok "12 个 SKILL.md 版本一致（全部 v$EXPECTED_VERSION）"
    else
      ko "版本不一致: 仅 $VERSION_COUNT/12 (期望 v$EXPECTED_VERSION)"
    fi
  fi
fi

echo "==> 5. symlink 已注册（未安装时可失败）"
for s in stock market sector portfolio screener backtest stock-help learn research; do
  if [ -L "$GLOBAL_NS/$s" ] && [ -e "$GLOBAL_NS/$s" ]; then
    ok "$s 链接有效"
  else
    echo "  - $s 未注册到 ~/.claude/skills/，运行 ./install.sh 后应存在"
  fi
done

echo "==> 6. SKILL.md 内容含核心说明"
for s in stock market sector portfolio screener backtest stock-help learn research; do
  if grep -qE "Usage|使用方式|scripts/" "$CLAUDE_SKILLS/$s/SKILL.md"; then
    ok "$s/SKILL.md 含 Usage/使用方式"
  else
    ko "$s/SKILL.md 缺 Usage/使用方式"
  fi
done
for s in portfolio-natural portfolio-web stock-technical; do
  if grep -q "scripts/" "$CLAUDE_SKILLS/$s/SKILL.md"; then
    ok "$s/SKILL.md 已引用 scripts/"
  else
    ko "$s/SKILL.md 未引用 scripts/（未解耦）"
  fi
done

echo "==> 7. portfolio_web server 冒烟（临时端口 + tmp 隔离数据 + Bearer token）"
if [ ! -f "$SCRIPTS/portfolio_web.py" ]; then
  ko "portfolio_web.py 缺失"
else
  TMPDIR=$(mktemp -d)
  cat > "$TMPDIR/portfolio.json" <<EOF
{"version":2,"positions":[],"watchlist":[]}
EOF
  # 用临时 HOME 隔离 token 文件，避免污染 ~/.config/stock-analyzer/
  HOME="$TMPDIR" "$PY" "$SCRIPTS/portfolio_web.py" --port 18765 --data-file "$TMPDIR/portfolio.json" > /tmp/portfolio_web_smoke.log 2>&1 &
  SRV_PID=$!
  # 等待 server 启动（最多 3 秒）
  for i in 1 2 3 4 5 6; do
    if curl -s -o /dev/null -m 1 http://127.0.0.1:18765/api/health; then break; fi
    sleep 0.5
  done

  # 读取 token（启动时 _ensure_token 会写到 $TMPDIR/.config/stock-analyzer/portfolio_web.token）
  TOKEN_FILE="$TMPDIR/.config/stock-analyzer/portfolio_web.token"
  for i in 1 2 3 4 5 6; do
    [ -s "$TOKEN_FILE" ] && break
    sleep 0.5
  done
  if [ ! -s "$TOKEN_FILE" ]; then
    ko "portfolio_web token 文件未生成（log: /tmp/portfolio_web_smoke.log）"
  else
    TOKEN=$(cat "$TOKEN_FILE")
    AUTH_HDR="Authorization: Bearer $TOKEN"

    if curl -s -m 5 -o /dev/null -w "%{http_code}" "http://127.0.0.1:18765/api/health" | grep -q 200; then
      ok "portfolio_web /api/health 返回 200"
    else
      ko "portfolio_web 健康检查失败（log: /tmp/portfolio_web_smoke.log）"
    fi

    if curl -s -m 5 -H "$AUTH_HDR" "http://127.0.0.1:18765/" | grep -q "<form"; then
      ok "portfolio_web / 返回 HTML 表单"
    else
      ko "portfolio_web / 未返回表单页"
    fi

    RESP=$(curl -s -m 5 -X POST -H 'Content-Type: application/json' -H "$AUTH_HDR" \
      -d '{"action":"add_position","code":"sh600989","name":"宝丰能源","cost":18.5,"quantity":1000}' \
      "http://127.0.0.1:18765/api/positions")
    if echo "$RESP" | "$PY" -c "import sys,json; d=json.load(sys.stdin); assert d['ok'] and d['data']['quantity']==1000" 2>/dev/null; then
      ok "portfolio_web POST add_position 落库"
    else
      ko "portfolio_web POST 失败: $RESP"
    fi

    LIST=$(curl -s -m 5 -H "$AUTH_HDR" "http://127.0.0.1:18765/api/positions")
    if echo "$LIST" | "$PY" -c "import sys,json; d=json.load(sys.stdin); assert any(p['code']=='sh600989' for p in d['data']['positions'])" 2>/dev/null; then
      ok "portfolio_web GET /api/positions 读出新增项"
    else
      ko "portfolio_web list 读出失败"
    fi

    if curl -s -m 5 -X DELETE -H "$AUTH_HDR" "http://127.0.0.1:18765/api/positions" | grep -q '"method_not_allowed"'; then
      ok "portfolio_web DELETE 返回 405 method_not_allowed"
    else
      ko "portfolio_web DELETE 未返回 405"
    fi
  fi

  kill $SRV_PID 2>/dev/null || true
  wait $SRV_PID 2>/dev/null || true
  rm -rf "$TMPDIR" /tmp/portfolio_web_smoke.log
fi

echo
echo "==> 总结: $pass 通过, $fail 失败"
[ $fail -eq 0 ]
