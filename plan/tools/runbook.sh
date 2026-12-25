#!/usr/bin/env bash
# 每日取数 runbook（盘前 / 盘后通用）
# 用法：bash plan/tools/runbook.sh [--no-cache]
# 输出：终端摘要 + /tmp/planrun/<日期>/ 下的 JSON 原始文件
set -u
cd "$(dirname "$0")/../.." || exit 1
ROOT="$(pwd)"
DATE="$(date +%Y-%m-%d)"
OUT="${PLANRUN_OUT:-/tmp/planrun/$DATE}"
mkdir -p "$OUT"
QUOTE_FLAGS="-j"
SKIP_SENTIMENT=0
for arg in "$@"; do
  case "$arg" in
    --no-cache) QUOTE_FLAGS="-j --no-cache" ;;
    --skip-sentiment) SKIP_SENTIMENT=1 ;;
  esac
done

echo "########## 0) 时点 ##########"
date "+%Y-%m-%d %H:%M:%S %A"
echo

echo "########## 1) 指数（腾讯直连·无缓存） ##########"
python3 plan/tools/px.py sh000001,sz399001,sz399006,sh000300,sh000016,sh000905 2>&1 | tee "$OUT/index.txt"
echo

echo "########## 1b) 持仓实时（无缓存） ##########"
POS_CODES=$(python3 - <<'PY'
import json
try:
    s = json.load(open("plan/state.json"))
    print(",".join(p["code"] for p in s.get("positions", [])))
except Exception:
    print("")
PY
)
if [ -n "$POS_CODES" ]; then python3 plan/tools/px.py "$POS_CODES" 2>&1 | tee "$OUT/positions.txt"; else echo "当前无持仓"; fi
echo

echo "########## 2) 情绪面板 ##########"
if [ "$SKIP_SENTIMENT" = "1" ]; then
  echo "⏭️  盘前跳过情绪刷新（涨停池盘前为空）；请用昨日收盘情绪数据"
else
python3 scripts/sentiment_panel.py refresh > "$OUT/sentiment_refresh.log" 2>&1 && tail -1 "$OUT/sentiment_refresh.log"
python3 scripts/sentiment_panel.py -j show > "$OUT/sentiment.json" 2>"$OUT/sentiment.err"
python3 - "$OUT/sentiment.json" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print("⚠️ 情绪面板不可用"); sys.exit(0)
lu, ld, bk = d.get("limit_up_count"), d.get("limit_down_count"), d.get("broken_count")
sr = (d.get("market_sentiment") or {}).get("seal_rate")
print(f"涨停 {lu} | 跌停 {ld} | 炸板 {bk} | 封板率 {(sr*100 if sr is not None else float('nan')):.1f}% | 最高 {d.get('max_height')} 连板")
print("连板天梯:", d.get("height_distribution"))
print("情绪状态:", d.get("sentiment_state"))
top = list((d.get("top_sectors") or {}).items())[:8]
print("涨停集中度:", ", ".join(f"{k}{v}%" for k, v in top))
PY
fi
echo

echo "########## 3) 涨停池明细 ##########"
if [ "$SKIP_SENTIMENT" = "1" ]; then
  echo "⏭️  盘前跳过涨停池（开盘前无数据，避免误读为 0 家）"
else
python3 - > "$OUT/ztpool.txt" 2>"$OUT/ztpool.err" <<'PY'
import akshare as ak
import datetime
ROBOT = {"电机Ⅱ", "自动化设备", "通用设备", "专用设备", "机器人", "电机"}
CONSUMER = {"酒店餐饮", "旅游及景区", "影视院线", "旅游及酒店", "食品饮料", "商业百货"}
try:
    df = ak.stock_zt_pool_em(date=datetime.date.today().strftime("%Y%m%d"))
    cols = [c for c in ["代码","名称","涨跌幅","连板数","所属行业","封板资金","换手率"] if c in df.columns]
    print(f"涨停 {len(df)} 家")
    # 行业分布（条件核对用）
    if "所属行业" in df.columns:
        vc = df["所属行业"].value_counts()
        print("行业分布 Top10:", ", ".join(f"{k}{v}" for k, v in vc.head(10).items()))
        robot_n = int(df["所属行业"].isin(ROBOT).sum())
        cons_n = int(df["所属行业"].isin(CONSUMER).sum())
        print(f"条件核对: 机器人/自动化链涨停 {robot_n} 家（阈值≥3）；内需消费链涨停 {cons_n} 家（阈值≥2）")
    print(df[cols].head(40).to_string(index=False))
except Exception as e:
    print("⚠️ 涨停池不可用:", e)
PY
head -16 "$OUT/ztpool.txt"
fi
echo

echo "########## 4) 板块强弱 ##########"
python3 scripts/sector_summary.py -j --top 30 > "$OUT/sector.json" 2>"$OUT/sector.err"
python3 - "$OUT/sector.json" <<'PY'
import json, sys
try:
    d = json.load(open(sys.argv[1]))
except Exception:
    print("⚠️ 板块数据不可用"); sys.exit(0)
items = d.get("items") or []
if not items:
    print("⚠️ 板块数据为空:", d.get("data_quality", {}).get("errors")); sys.exit(0)
print(f"来源 {d.get('source')}  涨跌板块数: {len(items)}")
for it in items[:8]:
    print(f"  ▲{it.get('rank'):>2} {it.get('name'):<10} {it.get('change_pct'):>6}% 领涨 {it.get('lead_stock')} {it.get('lead_change_pct')}%")
for it in items[-3:]:
    print(f"  ▼{it.get('rank'):>2} {it.get('name'):<10} {it.get('change_pct'):>6}%")
# 关注行业（订单条件核对用）
WATCH_SECTORS = ["证券", "电机", "自动化设备", "旅游及酒店", "影视院线", "半导体", "煤炭开采加工", "银行"]
by_name = {it.get("name"): it for it in items}
print("关注行业:")
hit = False
for name in WATCH_SECTORS:
    it = by_name.get(name)
    if not it:
        continue
    hit = True
    print(f"  ☆{it.get('rank'):>2} {name:<10} {it.get('change_pct'):>6}% 涨{it.get('up_count')}/跌{it.get('down_count')} 领涨 {it.get('lead_stock')}{it.get('lead_change_pct')}%")
if not hit:
    print("  （未在板块前30中找到关注行业）")
PY
echo

echo "########## 4b) 板块多周期强度（同花顺指数，日线可能滞后1日） ##########"
python3 plan/tools/theme_strength.py 2>&1 | tee "$OUT/theme_strength.txt"
echo

echo "########## 5) 账户状态 ##########"
python3 plan/tools/tracker.py status 2>&1 | tail -18
echo

echo "########## 6) 观察池行情（无缓存） ##########"
python3 plan/tools/px.py sh601100,sz000888,sz000776,sh603025,sh603203,sz002164,sh600977,sh603103,sh562500,sh512480,sh518880 2>&1 | tee "$OUT/watch.txt"
echo
echo "✅ 原始数据目录: $OUT"
