#!/usr/bin/env python3
"""RSI P1 T+1 事件研究：t 日收盘确认 → t+1 开盘入场（无前瞻）。

设计依据：docs/design/rsi-scheme-design.md §8.3（事件研究）/ §8.5（T+1 对照 / 验收指标）。

两种入场口径并列输出：
  * T+1   ：t 日收盘确认信号，**t+1 开盘价**买入，t+N 收盘价卖出（主口径）；
  * close ：t 日收盘确认信号，t 日收盘价买入，t+N 收盘价卖出（E1 旧口径，只作上界对照）。

两者差异恰好是隔夜缺口 open[t+1]/close[t]-1，对每个 N 相同：
  (1+r_t1) = (1+r_close) / (1+gap)  →  r_t1 ≈ r_close - gap
因此「T+1 相对 t 收盘的乐观偏差」可以直接用信号日的隔夜缺口解释。

复现（离线快照；reports/ 已 gitignore；推荐用 rsi_iteration.py 一条命令）：
  PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py \
    --bars-json <snapshot.json[.gz]> --sha256 <sha256>

联网取数（默认；34 只标的 × datalen 根前复权日线）：
  PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py --datalen 800

固化快照（让本次结果可离线精确复跑；建议随报告一起归档）：
  PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py --datalen 800 \
    --dump-bars reports/rsi-empirical-<日期>-scripts/bars.json

口径说明（2026-11-30 修复）：背离检测直接委托上线实现 `technical.rsi.detect_divergence`
（含 bottom_context_rsi<40 / top_context_rsi>60 过滤与事件级 cooldown），不再维护本地副本。
因此本脚本今天的输出**不可**与 2026-11-29 的旧报告逐项对比（旧报告用的是无过滤检测器）。

输出：
  reports/rsi-t1-study-<YYYY-MM-DD>.md   （默认，可用 --out-md 覆盖）
  reports/rsi-t1-study-<YYYY-MM-DD>.json （默认，可用 --out-json 覆盖）
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import random
import statistics
import sys
import time
import traceback
from collections import defaultdict
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(PROJECT_ROOT / "scripts"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SCRIPT_VERSION = "1.0.0"
INDEX_CODE = "sh000001"
WARMUP = 70  # RSI24 + MA60 + 背离 60 窗口
HOLD = (1, 3, 5, 10, 20)
SPLIT_DAY = "2025-08-01"  # H1 < SPLIT_DAY <= H2
LOOKBACK = 60  # 背离尾部窗口
SWING_WINDOW = 5
MIN_GAP = 8
MAX_DIST = 5
COST_ROUND_TRIP_PCT = 0.20  # 佣金+印花税+滑点一档敏感性（单边约 0.10%）
ENV_ORDER = ("强势", "震荡", "弱势")

# 34 只标的（与 reports/rsi-empirical-2026-11-29-scripts/fetch.py 一致），联网模式用
POOL = [
    ("sh600989", "宝丰能源", "能源化工"),
    ("sh600276", "恒瑞医药", "医药"),
    ("sh600519", "贵州茅台", "白酒"),
    ("sz300750", "宁德时代", "新能源"),
    ("sh600036", "招商银行", "银行"),
    ("sz000858", "五粮液", "白酒"),
    ("sh603288", "海天味业", "食品"),
    ("sz000568", "泸州老窖", "白酒"),
    ("sz300760", "迈瑞医疗", "医疗器械"),
    ("sh603259", "药明康德", "CXO"),
    ("sz000538", "云南白药", "中药"),
    ("sh601318", "中国平安", "保险"),
    ("sh601398", "工商银行", "银行"),
    ("sh600030", "中信证券", "券商"),
    ("sh601012", "隆基绿能", "光伏"),
    ("sz002594", "比亚迪", "汽车"),
    ("sh688599", "天合光能", "光伏"),
    ("sh688981", "中芯国际", "半导体"),
    ("sh603501", "韦尔股份", "半导体"),
    ("sz002415", "海康威视", "安防电子"),
    ("sz300059", "东方财富", "互联网金融"),
    ("sh601138", "工业富联", "电子制造"),
    ("sh601899", "紫金矿业", "有色"),
    ("sh600309", "万华化学", "化工"),
    ("sh601088", "中国神华", "煤炭"),
    ("sh600585", "海螺水泥", "建材"),
    ("sz000333", "美的集团", "家电"),
    ("sz000651", "格力电器", "家电"),
    ("sh600031", "三一重工", "机械"),
    ("sh600941", "中国移动", "通信"),
    ("sh601728", "中国电信", "通信"),
    ("sh600893", "航发动力", "军工"),
    ("sz000876", "新希望", "农业"),
    ("sh000001", "上证指数", "INDEX"),
]

# (key, label, direction)；direction=bull 表示「收益>0 为成功」，bear 表示「收益<0 为成功」
SIGNALS = [
    ("os30", "RSI14<30（超卖）", "bull"),
    ("os20", "RSI14<20（极度超卖）", "bull"),
    ("ob70", "RSI14>70（超买）", "bear"),
    ("ob80", "RSI14>80（极度超买）", "bear"),
    ("div_bot", "RSI 底背离（confirm=True）", "bull"),
    ("div_top", "RSI 顶背离（confirm=True）", "bear"),
    ("trend_pullback", "RSI14<40 & MA5>MA20（趋势回调）", "bull"),
    ("mp_all_low", "rsi6/12/24 全<30（多周期超卖）", "bull"),
    ("mp_all_high", "rsi6/12/24 全>70（多周期超买）", "bear"),
]
LABEL = {key: label for key, label, _direction in SIGNALS}
DIRN = {key: direction for key, _label, direction in SIGNALS}
SHORT = {
    "os30": "RSI<30",
    "os20": "RSI<20",
    "ob70": "RSI>70",
    "ob80": "RSI>80",
    "div_bot": "底背离",
    "div_top": "顶背离",
    "trend_pullback": "趋势回调",
    "mp_all_low": "多周期全<30",
    "mp_all_high": "多周期全>70",
}

# 预注册主假设（§8.3 多重比较）：6 个 (key, N) 检验
PRIMARY_PAIRS = [
    ("div_bot", 10),
    ("div_bot", 20),
    ("trend_pullback", 10),
    ("trend_pullback", 20),
    ("os30", 10),
    ("ob70", 10),
]

IMPORT_WARNINGS: list[str] = []

# ────────────────────────────────────────────────────────────────────────────
# 项目实现（可用则复用；并行改动导致导入失败时退回本地同口径实现）
# ────────────────────────────────────────────────────────────────────────────
try:  # RSI 唯一真源（签名不变）
    from technical.rsi import _rsi_wilder as _project_rsi_wilder
except ImportError as _exc:
    _project_rsi_wilder = None
    IMPORT_WARNINGS.append(f"technical.rsi 导入失败，使用本地同口径实现：{_exc!r}")

try:
    from technical.core import _find_swing_points as _project_find_swing
except ImportError as _exc:
    _project_find_swing = None
    IMPORT_WARNINGS.append(f"technical.core 导入失败，使用本地同口径实现：{_exc!r}")

try:
    from technical.macd import _nearest_point as _project_nearest_point
except ImportError as _exc:
    _project_nearest_point = None
    IMPORT_WARNINGS.append(f"technical.macd 导入失败，使用本地同口径实现：{_exc!r}")

try:
    from technical.scoring import detect_market_environment as _project_env
except ImportError as _exc:
    _project_env = None
    IMPORT_WARNINGS.append(f"technical.scoring 导入失败，环境判定使用本地同口径实现：{_exc!r}")

try:  # 背离单点检测唯一真源：与上线 rsi_features 共用同一函数
    from technical.rsi import detect_divergence as _project_detect_divergence
except ImportError as _exc:
    _project_detect_divergence = None
    IMPORT_WARNINGS.append(f"technical.rsi.detect_divergence 导入失败（证据口径无法保证）：{_exc!r}")

try:  # 背离事件（含 cooldown / 确认日对齐）唯一入口，研究侧禁止本地副本
    from technical.rsi import rsi_divergence_events as _project_divergence_events
except ImportError as _exc:
    _project_divergence_events = None
    IMPORT_WARNINGS.append(f"technical.rsi.rsi_divergence_events 导入失败（证据口径无法保证）：{_exc!r}")

try:
    from config.rsi import get_rsi_config as _project_get_rsi_config
except ImportError:
    _project_get_rsi_config = None

_RSI_CFG = _project_get_rsi_config() if _project_get_rsi_config else None
# cooldown 已收进 technical.rsi.rsi_divergence_events()，研究侧只读取用于报告展示，
# 不再自行实现事件级节流（旧副本与上线口径不同，会让实证数字无法复现）。
DIV_COOLDOWN = int(((_RSI_CFG or {}).get("divergence") or {}).get("cooldown", 10))


# ────────────────────────────────────────────────────────────────────────────
# 基础工具
# ────────────────────────────────────────────────────────────────────────────
def _mean(vals):
    return statistics.mean(vals) if vals else float("nan")


def _median(vals):
    return statistics.median(vals) if vals else float("nan")


def norm_cdf(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def pval(win, base, n):
    """成功率 vs 基准的两侧二项正态近似 p 值（与 E1 同口径；忽略自相关，偏乐观）。"""
    if not n or not (0 < base < 1):
        return float("nan")
    z = (win - base) / math.sqrt(base * (1 - base) / n)
    return 2 * (1 - norm_cdf(abs(z)))


def bh_fdr(pvals, alpha=0.1):
    """Benjamini-Hochberg FDR：返回与输入同序的 q 值列表（None 保持 None）。"""
    idx = [i for i, p in enumerate(pvals) if p is not None and not math.isnan(p)]
    m = len(idx)
    q = [None] * len(pvals)
    if not m:
        return q
    order = sorted(idx, key=lambda i: pvals[i])
    prev = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        val = pvals[i] * m / rank
        prev = min(prev, val)
        q[i] = min(prev, 1.0)
    return q


def _percentile(sorted_vals, q):
    """线性插值分位数（输入必须已升序）。"""
    if not sorted_vals:
        return float("nan")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def clustered_bootstrap(evs, key, nd, ret_field, baseline, *, n_boot=500, seed=20261203):
    """按交易日聚类的确定性 bootstrap 诊断（只作稳健性展示，不改验收判定）。

    背景：事件研究里的 ``pval`` 用的是独立同分布二项正态近似，但同一交易日的
    多只股票事件受共同市场因子影响、同一股票相邻事件的前瞻窗口也可能重叠，
    因此独立 p 值偏乐观。社区常用做法是按「事件簇」重采样（cluster bootstrap）：
    这里以信号日 ``day`` 为簇，同一天的全部事件一起有放回抽样，重复 ``n_boot``
    次，得到成功率的标准误、95% 置信区间与聚类稳健 p 值。返回字段：
    ``n_clusters / cluster_se / win_ci_low / win_ci_high / p_cluster``。
    """
    if not evs or not baseline:
        return None
    direction = DIRN.get(key, "bull")
    clusters = defaultdict(lambda: [0, 0])
    for ev in evs:
        rets = ev.get(ret_field) or {}
        if nd not in rets:
            continue
        win = rets[nd] > 0 if direction == "bull" else rets[nd] < 0
        day = ev.get("day", ev.get("t"))
        clusters[day][0] += int(win)
        clusters[day][1] += 1
    items = [(w, t) for w, t in clusters.values() if t]
    total_n = sum(t for _w, t in items)
    if not items or total_n == 0:
        return None
    win = sum(w for w, _t in items) / total_n
    base_up = sum(1 for v in baseline if v > 0) / len(baseline)
    base = base_up if direction == "bull" else 1 - base_up
    rng = random.Random(seed)
    boot = []
    k = len(items)
    for _ in range(max(1, int(n_boot))):
        sw = st = 0
        for idx in rng.choices(range(k), k=k):
            w, t = items[idx]
            sw += w
            st += t
        if st:
            boot.append(sw / st)
    if not boot:
        return None
    boot.sort()
    se = statistics.stdev(boot) if len(boot) > 1 else 0.0
    p_cluster = float("nan")
    if se > 0 and 0 < base < 1:
        z = (win - base) / se
        p_cluster = 2 * (1 - norm_cdf(abs(z)))
    return {
        "n_clusters": k,
        "cluster_se": _round(se),
        "win_ci_low": _round(_percentile(boot, 0.025)),
        "win_ci_high": _round(_percentile(boot, 0.975)),
        "p_cluster": _round(p_cluster),
    }


def win_rate(vals, direction):
    """方向化成功率：bull 取收益>0 占比，bear 取收益<0 占比（平盘按失败处理）。"""
    if not vals:
        return float("nan")
    up = sum(1 for v in vals if v > 0) / len(vals)
    return up if direction == "bull" else 1 - up


def _fmt(x, spec):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "—"
    return format(x, spec)


def _num(x):
    """JSON 里的 NaN 转 None（严格 JSON）。"""
    if isinstance(x, float) and math.isnan(x):
        return None
    return x


def _round(x, nd=4):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(x, nd)


# ────────────────────────────────────────────────────────────────────────────
# 指标（与 technical 包同口径；本地实现用于容错与自检）
# ────────────────────────────────────────────────────────────────────────────
def wilder_series(closes, period):
    """Wilder RSI 滚动序列，只用 ≤i 数据；与 technical.rsi._rsi_wilder 同口径。"""
    n = len(closes)
    out = [None] * n
    if n < period + 1:
        return out
    gains = [max(closes[i] - closes[i - 1], 0.0) for i in range(1, n)]
    losses = [max(closes[i - 1] - closes[i], 0.0) for i in range(1, n)]

    def val(ag, al):
        if al == 0:
            return 100.0 if ag > 0 else 50.0
        return 100 - 100 / (1 + ag / al)

    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    out[period] = val(ag, al)
    for i in range(period, len(gains)):
        ag = (ag * (period - 1) + gains[i]) / period
        al = (al * (period - 1) + losses[i]) / period
        out[i + 1] = val(ag, al)
    return out


def ma_series(closes, period):
    out = [None] * len(closes)
    s = 0.0
    for i, c in enumerate(closes):
        s += c
        if i >= period:
            s -= closes[i - period]
        if i >= period - 1:
            out[i] = s / period
    return out


def _local_find_swing_points(values, window=5, confirm=True):
    """与 technical.core._find_swing_points 完全同语义（confirm=True 需右侧 window 根确认）。"""
    if len(values) < window + 1:
        return [], []
    highs, lows = [], []
    for i in range(window, len(values)):
        left = values[i - window : i]
        right = values[i + 1 : i + window + 1]
        is_high = values[i] >= max(left)
        is_low = values[i] <= min(left)
        if confirm:
            if i >= len(values) - window and len(right) < window:
                continue  # 右侧窗口不足 → 等待确认，不标记
            if right:
                is_high = is_high and values[i] > max(right)
                is_low = is_low and values[i] < min(right)
        if is_high:
            highs.append(i)
        if is_low:
            lows.append(i)
    return highs, lows


def _local_nearest_point(peaks, target, max_dist=None):
    if not peaks:
        return None
    if max_dist is None:
        return min(peaks, key=lambda p: abs(p - target))
    candidates = [p for p in peaks if abs(p - target) <= max_dist]
    if not candidates:
        return None
    return min(candidates, key=lambda p: abs(p - target))


_FIND_SWING = _project_find_swing or _local_find_swing_points
_NEAREST = _project_nearest_point or _local_nearest_point
SWING_IMPL = "technical.core/technical.macd" if (_project_find_swing and _project_nearest_point) else "local-copy"
RSI_IMPL = "technical.rsi._rsi_wilder(rolling同口径)" if _project_rsi_wilder else "local rolling wilder_series"


def detect_div(closes, osc, t):
    """单点背离形态查询（**委托上线实现** `technical.rsi.detect_divergence`）。

    仅用于验证/调试：判断"截至 t 是否已能检测出背离形态"。它**不含 cooldown**，
    也不是事件流入口——研究统计与主循环必须通过
    `technical.rsi.rsi_divergence_events()` 取事件（含确认日对齐与 cooldown）。

    2026-11-30 修复：旧版本地复刻了 `analyze.py` 原型，缺少上线实现的
    `bottom_context_rsi<40` / `top_context_rsi>60` 过滤与 cooldown，导致
    "n=75、q=0.087" 等实证数字对应的其实是另一个检测器。

    只使用 closes[0..t]；`confirm=True` 要求极值右侧 window 根确认，
    因此形态成立到可确认存在真实的 window 根延迟，非未来函数。
    返回 "bottom" / "top" / None。
    """
    if _project_detect_divergence is None or _RSI_CFG is None:
        raise RuntimeError(
            "rsi_event_study 必须使用上线实现 technical.rsi.detect_divergence（禁止本地副本，"
            "否则实证口径与上线信号分叉）；请检查 PYTHONPATH=scripts:. 与 PyYAML 依赖"
        )
    div = _project_detect_divergence(closes[: t + 1], osc[: t + 1], config=_RSI_CFG)
    if not div:
        return None
    return "bottom" if "底背离" in div["type"] else "top"


# ────────────────────────────────────────────────────────────────────────────
# 市场环境：上证指数逐日重放 detect_market_environment（复刻 compute_market_env）
# ────────────────────────────────────────────────────────────────────────────
def _local_env(change_pct, recent_changes):
    """detect_market_environment 在「只有指数行情 + 近 5 日涨跌」路径下的等价实现。"""
    if recent_changes and len(recent_changes) > 1:
        avg = sum(recent_changes) / len(recent_changes)
        if avg > 1.5:
            return "强势"
        if avg < -1.5:
            return "弱势"
        if avg > 0.5:
            return "强势"
        if avg < -0.5:
            return "弱势"
    # 多日均值在 ±0.5% 内时不覆盖，落到单日涨跌幅 fallback：>0.5 强、<-0.5 弱、否则震荡
    if change_pct > 0.5:
        return "强势"
    if change_pct < -0.5:
        return "弱势"
    return "震荡"


def replay_environment(index_rows):
    """返回 (env_by_date, meta)。env_by_date 只含 t>=6 的指数交易日。"""
    closes = [float(r["close"]) for r in index_rows]
    dates = [r["day"] for r in index_rows]
    pcts = [0.0] + [
        round((closes[i] / closes[i - 1] - 1) * 100, 2) if closes[i - 1] else 0.0 for i in range(1, len(closes))
    ]
    env_by_date, counts = {}, defaultdict(int)
    mism = 0
    project_ok = _project_env is not None
    for t in range(len(closes)):
        if t < 6:
            continue
        recent = [{"change_pct": p} for p in pcts[max(0, t - 5) : t]]
        local = _local_env(pcts[t], [q["change_pct"] for q in recent])
        state = local
        if project_ok:
            try:
                state = _project_env(
                    {"price": closes[t], "change_pct": pcts[t], "turnover": 0},
                    recent_quotes=recent,
                )["state"]
            except Exception:
                logger.warning("项目环境判定失败，退回本地实现", exc_info=True)
                state = local
            if state != local:
                mism += 1
        env_by_date[dates[t]] = state
        counts[state] += 1
    meta = {
        "impl": "project" if project_ok else "local-fallback",
        "days": dict(counts),
        "local_vs_project_mismatch": mism,
        "index_days": len(dates),
        "index_range": [dates[0], dates[-1]] if dates else [],
    }
    return env_by_date, meta


# ────────────────────────────────────────────────────────────────────────────
# 数据加载
# ────────────────────────────────────────────────────────────────────────────
def _norm_rows(rows):
    out = []
    for r in rows:
        try:
            day = r.get("day") or r.get("date")
            o, c = float(r["open"]), float(r["close"])
            if not day or o <= 0 or c <= 0:
                continue
            out.append(
                {
                    "day": str(day),
                    "open": o,
                    "close": c,
                    "high": float(r.get("high") or c),
                    "low": float(r.get("low") or c),
                    "volume": float(r.get("volume") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    out.sort(key=lambda x: x["day"])
    return out


def load_bars_offline(path: Path):
    """加载离线快照（支持 .json / .json.gz）；缺文件时抛 EvidenceError 而不是 traceback。"""
    from rsi_evidence import load_snapshot

    data = load_snapshot(path)
    bars = {}
    for code, meta in data.items():
        if not isinstance(meta, dict):
            IMPORT_WARNINGS.append(f"{code} 不是对象，跳过")
            continue
        rows = _norm_rows(meta.get("rows") or [])
        if len(rows) < WARMUP + 25:
            IMPORT_WARNINGS.append(f"{code} 清洗后仅 {len(rows)} 根，跳过")
            continue
        bars[code] = {"name": meta.get("name") or code, "ind": meta.get("ind") or "-", "rows": rows}
    return bars


POOL_FILE = PROJECT_ROOT / "scripts" / "config" / "rsi_pools.json"


def load_pool(name: str = "core", pool_file: str | Path | None = None) -> list[tuple[str, str, str]]:
    """加载命名的股票池；core 保持原 POOL 的名称/行业，扩展池从 rsi_pools.json 读取。"""
    if not pool_file and name == "core":
        return list(POOL)
    path = Path(pool_file) if pool_file else POOL_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取股票池文件：{path}（{exc}）") from exc
    entry = (data.get("pools") or {}).get(name) if isinstance(data, dict) else None
    if entry is None and isinstance(data, dict) and "stocks" in data:
        entry = data
    if not isinstance(entry, dict) or not isinstance(entry.get("stocks"), list):
        raise ValueError(f"股票池 {name!r} 不存在或 stocks 不是列表：{path}")
    out: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for item in entry["stocks"]:
        if isinstance(item, str):
            code, label, ind = item, item, entry.get("description") or f"pool:{name}"
        elif isinstance(item, (list, tuple)) and len(item) >= 1:
            code = str(item[0])
            label = str(item[1]) if len(item) > 1 else code
            ind = str(item[2]) if len(item) > 2 else (entry.get("description") or f"pool:{name}")
        else:
            continue
        if code in seen:
            continue
        seen.add(code)
        out.append((code, label, ind))
    if INDEX_CODE not in seen:
        out.append(("sh000001", "上证指数", "INDEX"))
    return out


def load_bars_online(
    datalen: int,
    pool: list[tuple[str, str, str]] | None = None,
    *,
    allow_unknown_adjust: bool = False,
):
    from data import get_kline  # 延迟导入，避免离线模式依赖数据层

    bars = {}
    for code, name, ind in pool or POOL:
        try:
            records = get_kline(code, scale=240, datalen=datalen, adjust="qfq")
        except Exception as exc:
            logger.warning("取数失败 code=%s: %r", code, exc, exc_info=True)
            print(f"[warn] {code} 取数失败：{exc!r}", file=sys.stderr)
            continue
        actual_adjust = str(getattr(records[0], "adjust", "") or "").lower() if records else ""
        if actual_adjust != "qfq" and not allow_unknown_adjust:
            print(
                f"[warn] {code} 复权口径={actual_adjust or 'unknown'}，跳过（证据要求 qfq；"
                "仅查看可用 --allow-unknown-adjust，但不得作为决策证据）",
                file=sys.stderr,
            )
            continue
        rows = _norm_rows([r.to_dict() if hasattr(r, "to_dict") else r for r in records or []])
        if len(rows) < WARMUP + 25:
            print(f"[warn] {code} 仅 {len(rows)} 根，跳过", file=sys.stderr)
            continue
        bars[code] = {"name": name, "ind": ind, "rows": rows}
        time.sleep(0.05)
    return bars


# ────────────────────────────────────────────────────────────────────────────
# 事件构建（T+1 与 t 收盘双口径 + 同口径基准）
# ────────────────────────────────────────────────────────────────────────────
def _limit_threshold(code: str) -> float:
    num = code[2:] if len(code) > 2 and code[:2].isalpha() else code
    return 19.8 if (num.startswith("300") or num.startswith("301") or num.startswith("688")) else 9.8


def build_study(bars, env_by_date, warmup=WARMUP, hold=HOLD, split_day=SPLIT_DAY):
    events = defaultdict(list)
    base_t1 = defaultdict(list)
    base_close = defaultdict(list)
    base_t1_half = defaultdict(lambda: defaultdict(list))
    base_close_half = defaultdict(lambda: defaultdict(list))
    base_env_t1 = defaultdict(lambda: defaultdict(list))
    base_env_close = defaultdict(lambda: defaultdict(list))
    base_cond_up520_t1 = defaultdict(list)  # 仅 MA5>MA20 的个股-日（趋势回调的严格基准）
    base_cond_up520_close = defaultdict(list)
    base_stk_t1 = defaultdict(lambda: defaultdict(list))

    gap_stat = defaultdict(lambda: {"n": 0, "sum": 0.0, "pos": 0, "limup": 0, "limdn": 0})
    rsi_check = {"points": 0, "mismatch": 0, "max_abs_diff": 0.0}
    tradability = {
        "baseline_days_skipped": 0,
        "event_edges_total": 0,
        "event_edges_tradable": 0,
        "event_edges_untradable": 0,
        "reasons": defaultdict(int),
    }
    per_stock = []

    for code, meta in bars.items():
        if code == INDEX_CODE:
            continue
        rows = meta["rows"]
        dates = [r["day"] for r in rows]
        opens = [r["open"] for r in rows]
        closes = [r["close"] for r in rows]
        highs = [r.get("high", r["close"]) for r in rows]
        lows = [r.get("low", r["close"]) for r in rows]
        volumes = [r.get("volume", 0.0) for r in rows]
        n = len(closes)
        if n < warmup + len(hold) + 2:
            continue
        r6 = wilder_series(closes, 6)
        r12 = wilder_series(closes, 12)
        r14 = wilder_series(closes, 14)
        r24 = wilder_series(closes, 24)
        m5, m20 = ma_series(closes, 5), ma_series(closes, 20)
        lim = _limit_threshold(code)

        # 口径校验：滚动序列 == 实盘 _rsi_wilder（抽样 5 点）
        if _project_rsi_wilder is not None:
            step = max(1, (n - warmup) // 5)
            for i in range(warmup, n, step):
                pv = _project_rsi_wilder(closes[: i + 1], 14)
                if pv is None:
                    continue
                rsi_check["points"] += 1
                diff = abs(pv - r14[i])
                rsi_check["max_abs_diff"] = max(rsi_check["max_abs_diff"], diff)
                if diff > 1e-9:
                    rsi_check["mismatch"] += 1

        prev_fired: set[str] = set()
        counts = defaultdict(int)
        # 背离事件统一由生产入口产生（确认日对齐 + cooldown），研究侧只消费结果，
        # 不再用 fired 边沿 + 本地 cooldown 复制一套口径。
        if _project_divergence_events is None or _RSI_CFG is None:
            raise RuntimeError(
                "rsi_event_study 必须使用 technical.rsi.rsi_divergence_events（禁止本地 cooldown 副本）；"
                "请检查 PYTHONPATH=scripts:. 与 PyYAML 依赖"
            )
        div_days = {ev["index"]: ev["type"] for ev in _project_divergence_events(closes, config=_RSI_CFG, series=r14)}
        for t in range(warmup, n):
            v = r14[t]
            if v is None:
                continue
            c = closes[t]
            half = "H1" if dates[t] < split_day else "H2"
            env = env_by_date.get(dates[t])
            o1 = opens[t + 1] if t + 1 < n else None
            # T+1 买入端可成交过滤（与 rsi_score_backtest._round_returns 同口径）：
            # 停牌 volume<=0、一字板 high==low（开盘即封死无法成交）都不计入 T+1 收益；
            # t 收盘口径不受影响，仍作为旧口径上界对照。
            if t + 1 >= n:
                tradable_reason = "no_next_bar"
            elif volumes[t + 1] <= 0:
                tradable_reason = "suspended"
            elif highs[t + 1] == lows[t + 1]:
                tradable_reason = "one_word_limit"
            elif o1 is None or o1 <= 0:
                tradable_reason = "invalid_open"
            else:
                tradable_reason = ""
            entry_tradable = not tradable_reason
            if not entry_tradable and t + 1 < n:
                tradability["baseline_days_skipped"] += 1
                tradability["reasons"][tradable_reason] += 1
            # ── 同口径基准：T+1（open[t+1]→close[t+N]）与 t 收盘（close[t]→close[t+N]）──
            if o1 is not None and o1 > 0:
                for nd in hold:
                    if t + nd >= n:
                        continue
                    rc = (closes[t + nd] / c - 1) * 100
                    base_close[nd].append(rc)
                    base_close_half[nd][half].append(rc)
                    if env:
                        base_env_close[env][nd].append(rc)
                    if entry_tradable:
                        rt1 = (closes[t + nd] / o1 - 1) * 100
                        base_t1[nd].append(rt1)
                        base_t1_half[nd][half].append(rt1)
                        base_stk_t1[code][nd].append(rt1)
                        if env:
                            base_env_t1[env][nd].append(rt1)
                        if m5[t] is not None and m20[t] is not None and m5[t] > m20[t]:
                            base_cond_up520_t1[nd].append(rt1)
                    if m5[t] is not None and m20[t] is not None and m5[t] > m20[t]:
                        base_cond_up520_close[nd].append(rc)

            # ── 信号状态与边沿触发（状态持续期只记首次）──
            fired: set[str] = set()
            if v < 30:
                fired.add("os30")
            if v < 20:
                fired.add("os20")
            if v > 70:
                fired.add("ob70")
            if v > 80:
                fired.add("ob80")
            if r6[t] is not None and r12[t] is not None and r24[t] is not None:
                if r6[t] < 30 and r12[t] < 30 and r24[t] < 30:
                    fired.add("mp_all_low")
                if r6[t] > 70 and r12[t] > 70 and r24[t] > 70:
                    fired.add("mp_all_high")
            if v < 40 and m5[t] is not None and m20[t] is not None and m5[t] > m20[t]:
                fired.add("trend_pullback")
            _div_type = div_days.get(t)
            if _div_type == "divergence_bottom_confirmed":
                fired.add("div_bot")
            elif _div_type == "divergence_top_confirmed":
                fired.add("div_top")

            edges = fired - prev_fired
            if edges:
                gap = (o1 / c - 1) * 100 if (o1 is not None and o1 > 0) else None
                rets_t1, rets_close = {}, {}
                for nd in hold:
                    if entry_tradable and o1 is not None and o1 > 0 and t + nd < n:
                        rets_t1[nd] = (closes[t + nd] / o1 - 1) * 100
                    if t + nd < n:
                        rets_close[nd] = (closes[t + nd] / c - 1) * 100
                ev = {
                    "code": code,
                    "name": meta["name"],
                    "ind": meta["ind"],
                    "t": t,
                    "day": dates[t],
                    "env": env,
                    "half": half,
                    "gap": gap,
                    "tradable_t1": entry_tradable,
                    "untradable_reason": tradable_reason,
                    "rets_t1": rets_t1,
                    "rets_close": rets_close,
                }
                for key in edges:
                    events[key].append(ev)
                    counts[key] += 1
                    tradability["event_edges_total"] += 1
                    if entry_tradable:
                        tradability["event_edges_tradable"] += 1
                    else:
                        tradability["event_edges_untradable"] += 1
                if gap is not None:
                    for key in edges:
                        g = gap_stat[key]
                        g["n"] += 1
                        g["sum"] += gap
                        if gap > 0:
                            g["pos"] += 1
                        if gap >= lim:
                            g["limup"] += 1
                        if gap <= -lim:
                            g["limdn"] += 1
            prev_fired = fired

        per_stock.append(
            {
                "code": code,
                "name": meta["name"],
                "ind": meta["ind"],
                "bars": n,
                "range": [dates[0], dates[-1]],
                "counts": dict(counts),
            }
        )

    per_stock.sort(key=lambda x: x["code"])
    return {
        "events": events,
        "base": {
            "t1": base_t1,
            "close": base_close,
            "t1_half": base_t1_half,
            "close_half": base_close_half,
            "env_t1": base_env_t1,
            "env_close": base_env_close,
            "cond_up520_t1": base_cond_up520_t1,
            "cond_up520_close": base_cond_up520_close,
            "stk_t1": base_stk_t1,
        },
        "gap_stat": gap_stat,
        "rsi_check": rsi_check,
        "tradability": {
            **tradability,
            "reasons": dict(tradability["reasons"]),
        },
        "per_stock": per_stock,
    }


# ────────────────────────────────────────────────────────────────────────────
# 统计
# ────────────────────────────────────────────────────────────────────────────
def summarize(evs, key, nd, ret_field, baseline):
    """返回 {n, nstk, win, base, excess, mean, med, base_mean, mean_excess, p}；空样本返回 None。"""
    vals = [ev[ret_field][nd] for ev in evs if nd in ev[ret_field]]
    if not vals or not baseline:
        return None
    direction = DIRN[key]
    win = win_rate(vals, direction)
    base_up = sum(1 for v in baseline if v > 0) / len(baseline)
    base = base_up if direction == "bull" else 1 - base_up
    bmean = _mean(baseline)
    return {
        "n": len(vals),
        "nstk": len({ev["code"] for ev in evs if nd in ev[ret_field]}),
        "win": win,
        "base": base,
        "excess": (win - base) * 100,
        "mean": _mean(vals),
        "med": _median(vals),
        "base_mean": bmean,
        "mean_excess": _mean(vals) - bmean,
        "p": pval(win, base, len(vals)),
    }


def dedup_events(evs, nd, gap):
    """同股事件间隔 ≥gap 交易日去重（保留更早者），压缩前瞻窗口自相关。"""
    by = defaultdict(list)
    for ev in evs:
        if nd in ev["rets_t1"]:
            by[ev["code"]].append(ev)
    out = []
    for lst in by.values():
        last = -(10**9)
        for ev in sorted(lst, key=lambda e: e["t"]):
            if ev["t"] - last >= gap:
                out.append(ev)
                last = ev["t"]
    return out


def per_stock_consistency(evs, key, nd):
    """逐股一致性：至少 2 个事件的股票里，跑赢自身基准的股票数与横截面中位胜率。"""
    by = defaultdict(list)
    for ev in evs:
        if nd in ev["rets_t1"]:
            by[ev["code"]].append(ev["rets_t1"][nd])
    if not by:
        return None
    base_stk = _CTX["base"]["stk_t1"]
    elig = {c: v for c, v in by.items() if len(v) >= 2}
    if not elig:
        return None
    wins, beat = [], 0
    for c, v in elig.items():
        b = base_stk.get(c, {}).get(nd) or []
        if not b:
            continue
        w_sig = win_rate(v, DIRN[key])
        base_up = sum(1 for r in b if r > 0) / len(b)
        w_base = base_up if DIRN[key] == "bull" else 1 - base_up
        wins.append(w_sig)
        if w_sig > w_base:
            beat += 1
    total = sum(len(v) for v in by.values())
    max_share = max(len(v) for v in by.values()) / total if total else float("nan")
    return {"stocks": len(elig), "beat": beat, "median_win": _median(wins), "max_share": max_share}


_CTX: dict = {}  # per_stock_consistency 需要基准表；由 main 填充


# ────────────────────────────────────────────────────────────────────────────
# 主分析：组装统计结果
# ────────────────────────────────────────────────────────────────────────────
def analyze(study, hold, split_day):
    events = study["events"]
    base = study["base"]
    result = {"signals": {}, "baselines": {}, "primary": [], "exploratory": []}

    # 基准
    for tag, field in (("t1", "t1"), ("close", "close")):
        result["baselines"][tag] = {
            str(nd): {
                "n": len(base[field][nd]),
                "win": win_rate(base[field][nd], "bull"),
                "mean": _mean(base[field][nd]),
                "med": _median(base[field][nd]),
            }
            for nd in hold
        }
    result["baselines"]["t1_half"] = {
        h: {str(nd): {"n": len(base["t1_half"][nd][h]), "win": win_rate(base["t1_half"][nd][h], "bull")} for nd in hold}
        for h in ("H1", "H2")
    }
    result["baselines"]["env_t1"] = {
        e: {
            str(nd): {
                "n": len(base["env_t1"][e][nd]),
                "win": win_rate(base["env_t1"][e][nd], "bull"),
                "mean": _mean(base["env_t1"][e][nd]),
            }
            for nd in hold
        }
        for e in ENV_ORDER
    }
    result["baselines"]["cond_up520_t1"] = {
        str(nd): {
            "n": len(base["cond_up520_t1"][nd]),
            "win": win_rate(base["cond_up520_t1"][nd], "bull"),
            "mean": _mean(base["cond_up520_t1"][nd]),
        }
        for nd in hold
    }
    result["baselines"]["cond_up520_close"] = {
        str(nd): {
            "n": len(base["cond_up520_close"][nd]),
            "win": win_rate(base["cond_up520_close"][nd], "bull"),
            "mean": _mean(base["cond_up520_close"][nd]),
        }
        for nd in hold
    }

    for key, label, direction in SIGNALS:
        evs = events.get(key, [])
        sig = {"label": label, "direction": direction, "n_events": len(evs), "by_hold": {}}
        for nd in hold:
            cell = {}
            for tag, field in (("t1", "t1"), ("close", "close")):
                s = summarize(evs, key, nd, f"rets_{field}", base[field][nd])
                if s:
                    for h in ("H1", "H2"):
                        sub = [ev for ev in evs if ev["half"] == h]
                        cell[f"{tag}_{h}"] = summarize(sub, key, nd, f"rets_{field}", base[f"{field}_half"][nd][h])
                cell[tag] = s
            sig["by_hold"][str(nd)] = cell
        # 环境分层（T+1），信号日环境标签
        sig["env"] = {}
        for e in ENV_ORDER:
            sub = [ev for ev in evs if ev.get("env") == e]
            sig["env"][e] = {str(nd): summarize(sub, key, nd, "rets_t1", base["env_t1"][e][nd]) for nd in hold}
        # 趋势回调的严格基准：仅 MA5>MA20 的个股-日
        if key == "trend_pullback":
            sig["cond_up520"] = {str(nd): summarize(evs, key, nd, "rets_t1", base["cond_up520_t1"][nd]) for nd in hold}
            sig["cond_up520_close"] = {
                str(nd): summarize(evs, key, nd, "rets_close", base["cond_up520_close"][nd]) for nd in hold
            }
        # 隔夜缺口 / 可交易性
        g = study["gap_stat"].get(key, {"n": 0, "sum": 0.0, "pos": 0, "limup": 0, "limdn": 0})
        sig["gap"] = {
            "n": g["n"],
            "mean": (g["sum"] / g["n"]) if g["n"] else float("nan"),
            "pos_ratio": (g["pos"] / g["n"]) if g["n"] else float("nan"),
            "limit_up_ratio": (g["limup"] / g["n"]) if g["n"] else float("nan"),
            "limit_dn_ratio": (g["limdn"] / g["n"]) if g["n"] else float("nan"),
        }
        # 乐观偏差：t 收盘盈利但 T+1 亏损（方向化），N=5/10/20
        sig["optimism"] = {}
        for nd in (5, 10, 20):
            pairs = [
                (ev["rets_close"][nd], ev["rets_t1"][nd])
                for ev in evs
                if nd in ev["rets_close"] and nd in ev["rets_t1"]
            ]
            if not pairs:
                sig["optimism"][str(nd)] = None
                continue
            dirn = DIRN[key]

            def _w(r):
                return r > 0 if dirn == "bull" else r < 0

            close_wins = sum(1 for rc, rt in pairs if _w(rc))
            degraded = sum(1 for rc, rt in pairs if _w(rc) and not _w(rt))
            improved = sum(1 for rc, rt in pairs if (not _w(rc)) and _w(rt))
            sig["optimism"][str(nd)] = {
                "n": len(pairs),
                "mean_diff": _mean([rt - rc for rc, rt in pairs]),
                "degraded_ratio": degraded / close_wins if close_wins else float("nan"),
                "improved_ratio": improved / len(pairs) if pairs else float("nan"),
            }
        # 去重叠
        sig["dedup"] = {}
        for nd in (5, 10, 20):
            sig["dedup"][str(nd)] = {}
            for gap in (5, 10):
                dd = dedup_events(evs, nd, max(gap, nd))
                for tag, field in (("t1", "t1"), ("close", "close")):
                    sig["dedup"][str(nd)][f"{tag}_gap{gap}"] = summarize(dd, key, nd, f"rets_{field}", base[field][nd])
        # 逐股一致性
        sig["per_stock"] = {str(nd): per_stock_consistency(evs, key, nd) for nd in (5, 10, 20)}
        result["signals"][key] = sig

    # ── 多重比较：主假设 + 探索性检验 ──
    primary = []
    for key, nd in PRIMARY_PAIRS:
        cell = result["signals"][key]["by_hold"][str(nd)]
        primary.append(
            {
                "key": key,
                "nd": nd,
                "t1": cell["t1"],
                "close": cell["close"],
                "h1": cell.get("t1_H1"),
                "h2": cell.get("t1_H2"),
            }
        )
    qs = bh_fdr([r["t1"]["p"] if r["t1"] else None for r in primary])
    for r, q in zip(primary, qs):
        r["q"] = q
        if r["t1"]:
            diag = clustered_bootstrap(
                events.get(r["key"], []),
                r["key"],
                r["nd"],
                "rets_t1",
                base["t1"][r["nd"]],
            )
            if diag:
                r["t1"].update(diag)
    qs_cluster = bh_fdr([r["t1"].get("p_cluster") if r["t1"] else None for r in primary])
    for r, qc in zip(primary, qs_cluster):
        r["q_cluster"] = qc
    result["primary"] = primary

    primary_set = set(PRIMARY_PAIRS)
    exploratory = []
    for key, _label, _dirn in SIGNALS:
        for nd in hold:
            if (key, nd) in primary_set:
                continue
            s = result["signals"][key]["by_hold"][str(nd)]["t1"]
            if s and not math.isnan(s["p"]):
                exploratory.append({"key": key, "nd": nd, "p": s["p"], "excess": s["excess"], "n": s["n"]})
    qs2 = bh_fdr([r["p"] for r in exploratory])
    for r, q in zip(exploratory, qs2):
        r["q"] = q
    result["exploratory"] = exploratory
    return result


def judge_acceptance(result):
    """§8.5 验收自动判定（T+1 口径 + t 收盘对照；polarity 区分「越显著越好」与「维持保守」）。

    2026-12-03 起：主假设（PRIMARY_PAIRS 内的信号）追加 BH-FDR **q≤0.1 显著性门槛**，
    并统一最小样本量（默认 30；底背离/超卖/超买沿用 60）。原因：旧规则只看 +10pp 与
    H1/H2 同向，n 很小或 p 不显著时也可能 pass；q 已在 `analyze()` 里按主假设族做 BH 校正。
    n 不足仍判 `insufficient`（不是 fail），避免把「没证据」写成「证伪」。
    2026-12-19 起：主假设同时要求按信号交易日聚类的 bootstrap BH-FDR **q_cluster≤0.1**
    （同日多股票共享市场因子 + 重叠持有期会让独立二项 p 偏乐观）；q 或 q_cluster 缺失
    均判 `insufficient`。
    """
    qmap = {(r["key"], r["nd"]): r.get("q") for r in result.get("primary") or []}
    qcmap = {(r["key"], r["nd"]): r.get("q_cluster") for r in result.get("primary") or []}

    def row(key, nd, rule, min_n=30, require_q=False):
        sig = result["signals"][key]
        cell = sig["by_hold"][str(nd)]
        t1, close = cell["t1"], cell["close"]
        h1, h2 = cell.get("t1_H1"), cell.get("t1_H2")
        q = qmap.get((key, nd))
        q_cluster = qcmap.get((key, nd))
        significant = (
            not require_q
            or (q is not None and q <= 0.1 and q_cluster is not None and q_cluster <= 0.1)
        )
        pass_t1 = bool(t1) and rule(t1, h1, h2) and significant
        if not t1:
            status, reason = "no_data", "no_events"
        elif t1["n"] < min_n:
            status, reason = "insufficient", "n_below_min"
        elif h1 is None or h2 is None:
            status, reason = "insufficient", "missing_half"
        elif require_q and q is None:
            status, reason = "insufficient", "missing_q"
        elif require_q and q_cluster is None:
            status, reason = "insufficient", "missing_q_cluster"
        elif pass_t1:
            status, reason = "pass", "meets_threshold"
        else:
            status, reason = "fail", "below_threshold"
        return {
            "key": key,
            "label": SHORT[key],
            "nd": nd,
            "t1": t1,
            "close": close,
            "h1": h1,
            "h2": h2,
            "close_h1": cell.get("close_H1"),
            "close_h2": cell.get("close_H2"),
            "q": q,
            "q_cluster": q_cluster,
            "p_cluster": (t1 or {}).get("p_cluster"),
            "require_q": require_q,
            "min_n": min_n,
            "status": status,
            "reason": reason,
            "pass_t1": pass_t1,
            "pass_close": bool(close) and rule(close, cell.get("close_H1"), cell.get("close_H2")),
        }

    def div_rule(s, h1, h2):
        return (
            s["excess"] >= 10
            and s["n"] >= 60
            and h1 is not None
            and h2 is not None
            and h1["excess"] > 0
            and h2["excess"] > 0
        )

    def trend_rule(s, h1, h2):
        return s["excess"] >= 10 and h1 is not None and h2 is not None and h1["excess"] > 0 and h2["excess"] > 0

    rows = [
        (
            "底背离（辅助加分）",
            row("div_bot", 10, div_rule, min_n=60, require_q=True),
            "10 日 ≥ 基准 +10pp；n≥60；H1/H2 同向；BH-FDR q≤0.1 且 聚类q_cluster≤0.1",
            "positive",
        ),
        (
            "趋势回调（入场过滤）",
            row("trend_pullback", 20, trend_rule, min_n=30, require_q=True),
            "20 日 ≥ 基准 +10pp；n≥30；H1/H2 同向；BH-FDR q≤0.1 且 聚类q_cluster≤0.1",
            "positive",
        ),
        (
            "超卖单独（不得单独买入）",
            row("os30", 10, div_rule, min_n=60, require_q=True),
            "10 日显著优于基准才需改口径 → 否则维持「需确认」；n≥60；H1/H2 同向；q≤0.1 且 聚类q_cluster≤0.1",
            "conservative",
        ),
        (
            "超买（不得中期卖出）",
            row("ob70", 10, div_rule, min_n=60, require_q=True),
            "10 日显著优于基准才需改口径 → 否则维持「不追高」；n≥60；H1/H2 同向；q≤0.1 且 聚类q_cluster≤0.1",
            "conservative",
        ),
        ("多周期全<30", row("mp_all_low", 10, trend_rule, min_n=30), "10 日 ≥ +10pp 且 H1/H2 同向（n≥30）", "positive"),
        ("顶背离", row("div_top", 10, trend_rule, min_n=30), "10 日 ≥ +10pp 且 H1/H2 同向（n≥30）", "positive"),
    ]
    return [{"hypothesis": h, **r, "criterion": c, "polarity": pol} for h, r, c, pol in rows]


def _s_cell(s, kind):
    """统计单元格式化：kind=win|ex|mean|med|n。"""
    if not s:
        return "—"
    if kind == "win":
        return f"{s['win']:.1%}"
    if kind == "ex":
        return f"{s['excess']:+.1f}"
    if kind == "mean":
        return f"{s['mean']:+.2f}%"
    if kind == "med":
        return f"{s['med']:+.2f}%"
    if kind == "n":
        return f"{s['n']}"
    return "—"


def _key_findings(result, acceptance):
    """按验收结果生成「关键结论」；所有判断都由 status / 实际数值驱动。

    2026-12-02 修复：旧实现把「仍成立 / q<0.1 / n=75 / 三档均为正」写死在 f-string 里，
    即使验收表已经 ❌，开头仍会给出相反结论。本函数禁止出现固定结论词，必须走
    ``acceptance`` 的 status（pass/fail/insufficient/no_data）。
    """
    sig = result["signals"]
    rows = {(r["key"], r["nd"]): r for r in acceptance}
    q_map = {(r["key"], r["nd"]): r.get("q") for r in result["primary"]}

    status_text = {"pass": "通过", "fail": "未通过", "insufficient": "样本不足", "no_data": "无事件"}

    def row(key, nd):
        return rows.get((key, nd)) or {}

    def cell(key, nd, tag="t1"):
        return sig[key]["by_hold"][str(nd)].get(tag) or {}

    def half_ex(key, nd, which, tag="t1"):
        half = sig[key]["by_hold"][str(nd)].get(f"{tag}_{which}") or {}
        return _fmt(half.get("excess"), "+.1f")

    def q_of(key, nd):
        return _fmt(q_map.get((key, nd)), ".3f")

    def status_of(key, nd):
        return status_text.get(row(key, nd).get("status", "no_data"), "无事件")

    out: list[str] = []

    drow = row("div_bot", 10)
    d, dc = cell("div_bot", 10), cell("div_bot", 10, "close")
    if d:
        out.append(
            f"- **底背离（辅助加分）— {status_of('div_bot', 10)}**：10 日成功率 {d['win']:.1%} vs 基准 {d['base']:.1%}"
            f"（{d['excess']:+.1f}pp，n={d['n']}）；H1/H2 超额 {half_ex('div_bot', 10, 'H1')}/{half_ex('div_bot', 10, 'H2')}pp，"
            f"BH q={q_of('div_bot', 10)}；t 收盘上界 {dc.get('win', float('nan')):.1%}（{_fmt(dc.get('excess'), '+.1f')}pp）。"
            + (
                "结论：过线，但仍只作辅助加分/展示，不升级为主买点。"
                if drow.get("status") == "pass"
                else "结论：仅展示/风险提示，不升级为主买点。"
            )
        )
    d20 = cell("div_bot", 20)
    if d20:
        out.append(
            f"- **底背离 20 日（参考）**：超额 {d20['excess']:+.1f}pp（n={d20['n']}，q={q_of('div_bot', 20)}），"
            f"H1/H2 {half_ex('div_bot', 20, 'H1')}/{half_ex('div_bot', 20, 'H2')}pp。"
        )

    t20row = row("trend_pullback", 20)
    t20, t20c = cell("trend_pullback", 20), cell("trend_pullback", 20, "close")
    if t20:
        strict = sig["trend_pullback"].get("cond_up520", {}).get(str(20)) or {}
        out.append(
            f"- **趋势回调（入场过滤）— {status_of('trend_pullback', 20)}**：20 日成功率 {t20['win']:.1%} vs 基准 {t20['base']:.1%}"
            f"（{t20['excess']:+.1f}pp，n={t20['n']}），H1/H2 {half_ex('trend_pullback', 20, 'H1')}/{half_ex('trend_pullback', 20, 'H2')}pp，"
            f"BH q={q_of('trend_pullback', 20)}；t 收盘上界 {_fmt(t20c.get('excess'), '+.1f')}pp，"
            f"严格基准（MA5>MA20）超额 {_fmt(strict.get('excess'), '+.1f')}pp。"
            + (
                "结论：过线；但单池不得升级为入场过滤，需 §8.4 的 ≥2 池 OOS。"
                if t20row.get("status") == "pass"
                else "结论：仅展示，不作为入场过滤。"
            )
        )
    tp10 = cell("trend_pullback", 10)
    if tp10:
        out.append(f"- **趋势回调 10 日**：T+1 超额 {tp10['excess']:+.1f}pp（n={tp10['n']}）。")

    os10 = cell("os30", 10)
    if os10:
        out.append(
            f"- **超卖单独 — {status_of('os30', 10)}**：RSI<30 10 日超额 {os10['excess']:+.1f}pp（n={os10['n']}），"
            f"N=1 的 T+1 超额 {_fmt(cell('os30', 1).get('excess'), '+.1f')}pp → "
            + (
                "证据支持复核口径，但仍需人工确认。"
                if row("os30", 10).get("status") == "pass"
                else "维持「需确认、不得单独买入」。"
            )
        )

    mp10 = cell("mp_all_low", 10)
    if mp10:
        out.append(
            f"- **多周期全<30 — {status_of('mp_all_low', 10)}**：10 日超额 {mp10['excess']:+.1f}pp（n={mp10['n']}），"
            "仅展示，不作买入信号。"
        )
    ob10 = cell("ob70", 10)
    if ob10:
        out.append(
            f"- **超买 RSI>70 — {status_of('ob70', 10)}**：10 日「下跌占比」超额 {ob10['excess']:+.1f}pp（n={ob10['n']}，"
            f"均值 {ob10['mean']:+.2f}%）→ 仍不作中期卖出，只作「不追高」。"
        )
    dt10 = cell("div_top", 10)
    if dt10:
        out.append(
            f"- **顶背离 — {status_of('div_top', 10)}**：10 日超额 {dt10['excess']:+.1f}pp（n={dt10['n']}）→ 仅展示/风险提示，不作卖出触发。"
        )

    gaps = "、".join(
        f"{SHORT[k]} {_fmt(sig[k]['gap']['mean'], '+.2f')}%"
        for k in ("div_bot", "trend_pullback", "os30", "ob70", "ob80", "mp_all_high")
    )
    gap = sig["div_bot"]["gap"]["mean"]
    bias = "正缺口，t 收盘口径偏乐观" if gap > 0 else "缺口不为正，t 收盘口径不构成系统性上界"
    out.append(f"- **乐观偏差量化**：逐信号隔夜缺口 {gaps}；底背离为{bias}。")

    env_s = sig["div_bot"]["env"]
    env_cells = {k: env_s[k].get("10") for k in ENV_ORDER if env_s.get(k, {}).get("10")}
    if len(env_cells) == len(ENV_ORDER):
        exs = [v["excess"] for v in env_cells.values()]
        tone = "三档均为正" if all(x > 0 for x in exs) else "存在非正档，不能宣称三档均正"
        detail = "、".join(f"{k} {v['excess']:+.1f}pp(n={v['n']})" for k, v in env_cells.items())
        out.append(f"- **底背离环境分层（T+1, 10 日）**：{detail} —— {tone}。")

    et20 = sig["trend_pullback"]["env"]
    if et20["震荡"].get("20") and et20["弱势"].get("20"):
        out.append(
            f"- **趋势回调环境分层（T+1, 20 日）**：弱势 {et20['弱势']['20']['excess']:+.1f}pp(n={et20['弱势']['20']['n']})、"
            f"震荡 {et20['震荡']['20']['excess']:+.1f}pp(n={et20['震荡']['20']['n']})、"
            f"强势 {_fmt(et20['强势']['20'].get('excess'), '+.1f')}pp(n={et20['强势']['20'].get('n', 0)}†) —— "
            "环境分层只作线索，是否门控以验收结果为准。"
        )
    return out


def render_report(meta, result, study, acceptance):
    L: list[str] = []
    ap = L.append
    sig = result["signals"]
    base = result["baselines"]
    hold = meta["hold"]

    ap(f"# RSI P1 T+1 事件研究（{meta['n_stocks']} 标的，A 股日线）")
    ap("")
    ap(
        f"> 生成时间：{meta['generated_at']}　|　脚本：`scripts/rsi_event_study.py` v{SCRIPT_VERSION}　|　"
        f"设计依据：`docs/design/rsi-scheme-design.md` §8.3 / §8.5"
    )
    ap(">")
    ap(
        "> **核心口径**：信号在 t 日收盘确认（只用 ≤t 数据），**t+1 开盘价入场**，t+N 收盘价出场"
        "（N=1/3/5/10/20）；同时并列 E1 的 t 日收盘入场口径作为上界对照。"
        "两者差异恒等于**隔夜缺口** `open[t+1]/close[t]-1`（见 §5）。"
    )
    ap(">")
    ap("> 复现：")
    ap("> ```bash")
    if meta.get("data_source") == "online":
        pool = meta.get("pool", "core")
        pool_arg = f" --pool {pool}" if pool and pool != "core" else ""
        ap(
            f"> PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py "
            f"--datalen {meta.get('datalen', 800)}{pool_arg}"
        )
    else:
        extra = f" --sha256 {meta['snapshot_sha256']}" if meta.get("snapshot_sha256") else ""
        ap(f"> PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py --bars-json {meta['data_path']}{extra}")
    ap("> ```")
    ap("")

    # ── 0 关键结论（先读） ──
    ap("## 0 关键结论（先读）")
    ap("")
    for line in _key_findings(result, acceptance):
        ap(line)
    ap("")

    # ── 0.1 §8.5 验收对照 ──
    ap("## 0.1 §8.5 验收对照（T+1 口径）")
    ap("")
    ap("| 假设 | 口径 | N | n | 成功率 | 基准 | 超额pp | H1 超额 | H2 超额 | 判定 |")
    ap("|------|------|----|---|--------|------|--------|---------|---------|------|")
    for r in acceptance:
        for tag, name in (("t1", "**T+1**"), ("close", "t收盘")):
            s_stat = r[tag]
            h1 = r.get("h1") if tag == "t1" else r.get("close_h1")
            h2 = r.get("h2") if tag == "t1" else r.get("close_h2")
            passed = r["pass_t1"] if tag == "t1" else r["pass_close"]
            if not s_stat:
                ap(f"| {r['hypothesis']} | {name} | {r['nd']} | 0 | — | — | — | — | — | 样本不足 |")
                continue
            if tag == "t1" and r["status"] == "insufficient":
                verdict = "⚠️ 样本不足"
            elif r["polarity"] == "conservative":
                verdict = "⚠️ 意外显著，需复核" if passed else "✅ 维持保守结论"
            else:
                verdict = "✅ 达阈值" if passed else "❌ 未达阈值"
            ap(
                f"| {r['hypothesis']} | {name} | {r['nd']} | {s_stat['n']}({s_stat['nstk']}) | "
                f"{s_stat['win']:.1%} | {s_stat['base']:.1%} | {s_stat['excess']:+.1f} | "
                f"{_s_cell(h1, 'ex') if h1 else '—'} | {_s_cell(h2, 'ex') if h2 else '—'} | {verdict} |"
            )
    ap("")
    ap("验收标准（§8.5 原文）：")
    ap("")
    for r in acceptance:
        if r["polarity"] == "conservative":
            if r["status"] == "pass":
                note = "⚠️ 达到显著阈值（需复核是否升级）"
            elif r["status"] == "insufficient":
                note = "⚠️ 样本不足，不能判定"
            else:
                note = "未达阈值 → **维持保守结论**（仅状态/展示字段，不作买入/卖出触发）"
            ap(f"- {r['hypothesis']}：{r['criterion']}；T+1 = {note}。")
        else:
            t1_note = {"pass": "通过", "insufficient": "样本不足", "no_data": "无事件"}.get(r["status"], "未通过")
            ap(
                f"- {r['hypothesis']}：{r['criterion']}；T+1 → **{t1_note}**（t 收盘上界 → "
                f"{'达阈值' if r['pass_close'] else '不达阈值'}）。"
            )
    ap("")

    # ── 1 方法与口径 ──
    ap("## 1 方法与口径")
    ap("")
    ap(
        f"- **数据**：`{meta['data_path']}`（{meta['n_stocks']} 只 A 股 + 上证指数，共 "
        f"{meta['n_bars']} 根日线；窗口 {meta['date_range'][0]} → {meta['date_range'][1]}；前复权）。"
        "离线快照缺失时用 `--datalen` 联网取数（`data.get_kline(..., adjust='qfq')`）。"
    )
    ap(
        f"- **无前瞻**：所有状态量只用 `closes[0..t]`；前 {meta['warmup']} 根预热不产生事件；"
        "**事件边沿触发**（同一状态持续期只记首次，`fired - prev_fired`）。"
    )
    ap(
        f"- **背离**：直接调用上线实现 `technical.rsi.detect_divergence`（尾随 {LOOKBACK} 根、"
        f"`_find_swing_points(window={SWING_WINDOW}, confirm=True)` 右侧确认、两低点间距≥{MIN_GAP}、"
        f"`_nearest_point(max_dist={MAX_DIST})` 配对，外加 bottom_context_rsi<40 / top_context_rsi>60 过滤）；"
        f"背离事件经 technical.rsi.rsi_divergence_events 统一确认（cooldown={DIV_COOLDOWN} 根，"
        f"与上线事件流同源）。价格新低而 RSI 未新低 → 底背离（反向为顶背离）。"
        f"实现来源：technical.rsi（唯一真源）。"
    )
    ap(
        "- **收益率**：T+1 = `close[t+N]/open[t+1]-1`；对照 close = `close[t+N]/close[t]-1`（×100）。"
        "n 为有效收益事件数（受样本末端约束）；n(股票) 为覆盖标的数。"
    )
    trad = study.get("tradability") or {}
    ap(
        "- **T+1 可成交过滤**：与 `rsi_score_backtest._round_returns` 同口径，t+1 停牌（volume≤0）"
        "或一字板（high==low，开盘无法成交）不计入 T+1 收益与 T+1 基准，也不进入多重比较样本；"
        "t 收盘口径不受影响仍作上界对照。"
        f"本次跳过基准日 {trad.get('baseline_days_skipped', 0)} 个，事件边沿 "
        f"{trad.get('event_edges_total', 0)} 个中不可成交 {trad.get('event_edges_untradable', 0)} 个"
        f"（{trad.get('reasons', {})}）。"
    )
    ap("- **成功率**：多头信号=收益>0 占比；空头信号=收益<0 占比（平盘算失败），与 E1 兼容。")
    ap(
        "- **基准**：**同口径个股-日级随机基准**（T+1 基准同样是 `close[t+N]/open[t+1]-1`，与信号样本同一"
        "股票池/日期池）；环境分层用同环境个股-日基准；H1/H2 用**分半段基准**（比 E1 用全样本基准更严格）。"
    )
    ap(
        f"- **市场环境**：上证指数逐日重放 `technical.scoring.detect_market_environment`（近 5 日窗口、"
        f"换手率=0）；实现 {meta['env']['impl']}，与本地等价实现逐日比对不一致 {meta['env']['local_vs_project_mismatch']} 天。"
    )
    ap(
        f"- **样本切分**：H1 < {meta['split_day']} ≤ H2（按信号日）；有效天数：强势 "
        f"{meta['env']['days'].get('强势', 0)}、震荡 {meta['env']['days'].get('震荡', 0)}、"
        f"弱势 {meta['env']['days'].get('弱势', 0)}。"
    )
    ap(
        f"- **成本**：一档敏感性 = 单边 0.10%（佣金 0.025%×2 + 印花税 0.05% + 滑点约 0.10% → 往返 "
        f"{COST_ROUND_TRIP_PCT:.2f}%），仅在 §12 扣除。"
    )
    ap(
        "- **统计口径局限**：p 值为同基准二项正态近似、忽略重叠窗口自相关 → **偏乐观**；"
        "因此正文同时给 H1/H2 稳定性、去重叠（§10）与 BH-FDR（§13）；§13 另给出按交易日聚类的 "
        "bootstrap 置信区间/聚类稳健 p 值作为稳健性诊断（不改变验收判定口径）。"
    )
    ap("")
    if meta["import_warnings"]:
        ap("> ⚠️ 导入告警（已用本地同口径实现兜底）：" + "；".join(meta["import_warnings"]))
        ap("")

    # ── 2 基准 ──
    ap("## 2 同口径基准（全部个股-日）")
    ap("")
    ap("| N | T+1 n | T+1 上涨率 | T+1 均值 | t收盘 n | t收盘 上涨率 | t收盘 均值 |")
    ap("|---|-------|-----------|----------|---------|-------------|-----------|")
    for nd in hold:
        a, b = base["t1"][str(nd)], base["close"][str(nd)]
        ap(
            f"| {nd} | {a['n']} | {a['win']:.1%} | {a['mean']:+.2f}% | "
            f"{b['n']} | {b['win']:.1%} | {b['mean']:+.2f}% |"
        )
    ap("")
    ap("### 2.1 环境基准（T+1）")
    ap("")
    ap("| 环境 | 1日 | 3日 | 5日 | 10日 | 20日 |")
    ap("|------|-----|-----|-----|------|------|")
    for e in ENV_ORDER:
        cells = []
        for nd in hold:
            b = base["env_t1"][e][str(nd)]
            cells.append(f"{b['win']:.1%}(n={b['n']})")
        ap(f"| {e} | " + " | ".join(cells) + " |")
    ap("")
    ap("### 2.2 条件基准（T+1，仅 MA5>MA20 的个股-日，趋势回调的严格对照）")
    ap("")
    ap("| 条件 | 1日 | 5日 | 10日 | 20日 |")
    ap("|------|-----|-----|------|------|")
    cs = []
    for nd in (1, 5, 10, 20):
        b = base["cond_up520_t1"][str(nd)]
        cs.append(f"{b['win']:.1%}(n={b['n']})")
    ap("| MA5>MA20 | " + " | ".join(cs) + " |")
    ap("")

    # ── 3 主结果 ──
    ap("## 3 主结果：T+1 vs t 收盘（同一事件集，配对比较）")
    ap("")
    ap(
        "成功率按方向化（空头信号=下跌占比）；超额 = 信号成功率 − **同口径**基准；"
        "「均值差」= T+1 均值 − t收盘 均值，恒等于 −隔夜缺口均值。"
    )
    ap("")
    ap(
        "| 信号 | N | n(股票) | T+1 成功率 | T+1 基准 | T+1 超额 | T+1 均值 | T+1 中位 | "
        "t收盘 成功率 | t收盘 基准 | t收盘 超额 | t收盘 均值 | 超额差 | 均值差 |"
    )
    ap(
        "|------|----|---------|-----------|----------|----------|----------|----------|"
        "-------------|------------|------------|------------|--------|--------|"
    )
    for key, label, _dirn in SIGNALS:
        for nd in hold:
            c = sig[key]["by_hold"][str(nd)]
            a, b = c["t1"], c["close"]
            if not a or not b:
                ap(f"| {SHORT[key]} | {nd} | 0 | — | — | — | — | — | — | — | — | — | — | — |")
                continue
            ap(
                f"| {SHORT[key]} | {nd} | {a['n']}({a['nstk']}) | {a['win']:.1%} | {a['base']:.1%} | "
                f"{a['excess']:+.1f} | {a['mean']:+.2f}% | {a['med']:+.2f}% | {b['win']:.1%} | "
                f"{b['base']:.1%} | {b['excess']:+.1f} | {b['mean']:+.2f}% | "
                f"{a['excess']-b['excess']:+.1f} | {a['mean']-b['mean']:+.2f}% |"
            )
    ap("")

    # ── 4 前后半段 ──
    ap("## 4 前后半段稳定性（T+1，分半段基准）")
    ap("")
    ap("| 信号 | N | H1 n | H1 成功率 | H1 超额 | H1 均值 | H2 n | H2 成功率 | H2 超额 | H2 均值 | 同向 |")
    ap("|------|----|------|-----------|---------|---------|------|-----------|---------|---------|------|")
    for key, _label, _dirn in SIGNALS:
        for nd in hold:
            c = sig[key]["by_hold"][str(nd)]
            h1, h2 = c.get("t1_H1"), c.get("t1_H2")
            if not h1 or not h2:
                continue
            same = "✅" if (h1["excess"] > 0) == (h2["excess"] > 0) else "❌"
            ap(
                f"| {SHORT[key]} | {nd} | {h1['n']} | {h1['win']:.1%} | {h1['excess']:+.1f} | "
                f"{h1['mean']:+.2f}% | {h2['n']} | {h2['win']:.1%} | {h2['excess']:+.1f} | "
                f"{h2['mean']:+.2f}% | {same} |"
            )
    ap("")

    # ── 5 乐观偏差 / 隔夜缺口 ──
    ap("## 5 隔夜缺口与 t 收盘口径的乐观偏差")
    ap("")
    ap(
        "数学恒等：`(1+r_t1) = (1+r_close) / (1+gap)`，gap = `open[t+1]/close[t]-1`。"
        "因此 t 收盘口径相对 T+1 的「乐观偏差」= 信号日均值隔夜缺口，且**对每个 N 相同**。"
        "下表的「由盈转亏」为方向化口径（多头：t收盘赚、T+1 亏；空头：t收盘跌、T+1 不跌）。"
    )
    ap("")
    ap("| 信号 | 事件数 | 隔夜缺口均值 | 缺口>0 占比 | t+1 开盘涨停占比 | 由盈转亏(N=10) | 均值差(N=10) |")
    ap("|------|--------|--------------|-------------|------------------|----------------|--------------|")
    for key, _label, _dirn in SIGNALS:
        g, o = sig[key]["gap"], sig[key]["optimism"].get("10")
        opt = "—"
        md = "—"
        if o:
            opt = f"{o['degraded_ratio']:.0%}"
            md = f"{o['mean_diff']:+.2f}%"
        if not g["n"]:
            ap(f"| {SHORT[key]} | 0 | — | — | — | {opt} | {md} |")
            continue
        ap(
            f"| {SHORT[key]} | {g['n']} | {g['mean']:+.2f}% | {g['pos_ratio']:.0%} | "
            f"{g['limit_up_ratio']:.1%} | {opt} | {md} |"
        )
    ap("")
    ap(
        "判读：隔夜缺口为正（信号日收盘后高开）时，t 收盘入场系统性占优；缺口为负时 T+1 反而更优。"
        "`t+1 开盘涨停占比` 表示多头信号在入场日开盘即涨停、实际上无法成交的比例（流动性/可交易性折价）。"
    )
    ap("")

    # ── 6 底背离专题 ──
    ap("## 6 底背离 / 顶背离（confirm=True）")
    ap("")
    for key in ("div_bot", "div_top"):
        g = sig[key]["gap"]
        ap(
            f"### {SHORT[key]}（{sig[key]['direction']} 向；事件 {sig[key]['n_events']} 次，"
            f"隔夜缺口均值 {g['mean']:+.2f}%）"
        )
        ap("")
        ap(
            "| N | n(股票) | T+1 成功率 | T+1 基准 | T+1 超额 | T+1 均值 | T+1 中位 | "
            "t收盘 成功率 | t收盘 超额 | t收盘 均值 | p(T+1) |"
        )
        ap(
            "|---|---------|-----------|----------|----------|----------|----------|"
            "-------------|------------|------------|--------|"
        )
        for nd in hold:
            c = sig[key]["by_hold"][str(nd)]
            a, b = c["t1"], c["close"]
            if not a:
                continue
            ap(
                f"| {nd} | {a['n']}({a['nstk']}) | {a['win']:.1%} | {a['base']:.1%} | {a['excess']:+.1f} | "
                f"{a['mean']:+.2f}% | {a['med']:+.2f}% | {b['win']:.1%} | {b['excess']:+.1f} | "
                f"{b['mean']:+.2f}% | {a['p']:.3f} |"
            )
        ap("")

    # ── 7 趋势回调专题 ──
    tp = sig["trend_pullback"]
    ap("## 7 趋势回调（RSI14<40 & MA5>MA20）")
    ap("")
    ap(
        "「全样本超额」对全部个股-日基准；「严格超额」对 **MA5>MA20 条件基准**"
        "（剔除「上涨趋势本身贡献」，检验 RSI<40 是否还有增量）。"
    )
    ap("")
    ap(
        "> 与 E1 对齐说明：E1 报告里趋势回调的 +17.9pp（20 日）/ +13.2pp（10 日）用的是 **MA5>MA20 条件基准**"
        "（`tables.md` §6.2 的 `base_cond[up520]`，t 收盘口径），并非全样本基准；本表「严格超额(t收盘)」"
        "即该口径，可直接与 E1 对照。"
    )
    ap("")
    ap(
        "| N | n(股票) | T+1 成功率 | 全样本基准 | T+1 超额 | 严格基准(T+1) | 严格超额(T+1) | 严格超额(t收盘) | T+1 均值 | t收盘 超额 |"
    )
    ap(
        "|---|---------|-----------|------------|----------|---------------|---------------|-----------------|----------|------------|"
    )
    for nd in hold:
        c = tp["by_hold"][str(nd)]
        a, b = c["t1"], c["close"]
        strict = tp.get("cond_up520", {}).get(str(nd))
        strict_c = tp.get("cond_up520_close", {}).get(str(nd))
        if not a:
            continue
        ap(
            f"| {nd} | {a['n']}({a['nstk']}) | {a['win']:.1%} | {a['base']:.1%} | {a['excess']:+.1f} | "
            f"{strict['base']:.1%} | {strict['excess']:+.1f} | {strict_c['excess']:+.1f} | "
            f"{a['mean']:+.2f}% | {b['excess']:+.1f} |"
        )
    ap("")

    # ── 8 环境分层 ──
    ap("## 8 环境分层（T+1；格式：成功率(n) / 超额pp / 均值）")
    ap("")
    for nd in (5, 10, 20):
        ap(f"### N = {nd} 日")
        ap("")
        ap("| 信号 | 强势 | 震荡 | 弱势 |")
        ap("|------|------|------|------|")
        for key, _label, _dirn in SIGNALS:
            parts = []
            for e in ENV_ORDER:
                s = sig[key]["env"][e][str(nd)]
                if not s:
                    parts.append("—")
                else:
                    star = "†" if s["n"] < 8 else ""
                    parts.append(f"{s['win']:.1%}({s['n']}){star} / {s['excess']:+.1f} / {s['mean']:+.2f}%")
            ap(f"| {SHORT[key]} | " + " | ".join(parts) + " |")
        ap("")
    ap("† = n<8，不下结论。")
    ap("")

    # ── 9 多周期 ──
    ap("## 9 多周期组合（T+1）")
    ap("")
    ap("| 信号 | N | n(股票) | T+1 成功率 | T+1 基准 | T+1 超额 | T+1 均值 | t收盘 超额 | H1/H2 同向 |")
    ap("|------|----|---------|-----------|----------|----------|----------|------------|-----------|")
    for key in ("mp_all_low", "mp_all_high"):
        for nd in hold:
            c = sig[key]["by_hold"][str(nd)]
            a, b = c["t1"], c["close"]
            h1, h2 = c.get("t1_H1"), c.get("t1_H2")
            if not a:
                continue
            same = "—" if not (h1 and h2) else ("✅" if (h1["excess"] > 0) == (h2["excess"] > 0) else "❌")
            ap(
                f"| {SHORT[key]} | {nd} | {a['n']}({a['nstk']}) | {a['win']:.1%} | {a['base']:.1%} | "
                f"{a['excess']:+.1f} | {a['mean']:+.2f}% | {b['excess']:+.1f} | {same} |"
            )
    ap("")

    # ── 10 去重叠 ──
    ap("## 10 去重叠稳健性（T+1；同股事件间隔 ≥N 交易日）")
    ap("")
    ap("| 信号 | N | 原始 n | 原始成功率 | 去重叠 n | 去重叠成功率 | 基准 | 去重叠超额 |")
    ap("|------|----|--------|------------|----------|--------------|------|------------|")
    for key in ("div_bot", "trend_pullback", "os30", "ob70", "mp_all_low"):
        for nd in (5, 10, 20):
            d = sig[key]["dedup"].get(str(nd), {}).get(f"t1_gap{nd}")
            if not d:
                continue
            a = sig[key]["by_hold"][str(nd)]["t1"]
            ap(
                f"| {SHORT[key]} | {nd} | {a['n']} | {a['win']:.1%} | {d['n']} | {d['win']:.1%} | "
                f"{d['base']:.1%} | {d['excess']:+.1f} |"
            )
    ap("")

    # ── 11 逐股一致性 ──
    ap("## 11 逐股一致性（T+1；有 ≥2 个事件的股票）")
    ap("")
    ap("| 信号 | N | 有事件股票 | 跑赢自身基准的股票 | 横截面中位胜率 | 单股最大事件占比 |")
    ap("|------|----|------------|--------------------|----------------|------------------|")
    for key in ("div_bot", "trend_pullback", "os30", "ob70", "mp_all_low"):
        for nd in (5, 10, 20):
            ps = sig[key]["per_stock"].get(str(nd))
            if not ps:
                ap(f"| {SHORT[key]} | {nd} | — | — | — | — |")
                continue
            ap(
                f"| {SHORT[key]} | {nd} | {ps['stocks']} | {ps['beat']}/{ps['stocks']} | "
                f"{ps['median_win']:.1%} | {ps['max_share']:.1%} |"
            )
    ap("")

    # ── 12 成本 ──
    ap(f"## 12 交易成本敏感性（T+1，往返 {COST_ROUND_TRIP_PCT:.2f}%）")
    ap("")
    ap("| 信号 | N | 毛均值 | 净均值 | 毛成功率 | p |")
    ap("|------|----|--------|--------|----------|----|")
    for key in ("div_bot", "trend_pullback", "os30", "ob70", "mp_all_low"):
        for nd in (5, 10, 20):
            a = sig[key]["by_hold"][str(nd)]["t1"]
            if not a:
                continue
            ap(
                f"| {SHORT[key]} | {nd} | {a['mean']:+.2f}% | {a['mean'] - COST_ROUND_TRIP_PCT:+.2f}% | "
                f"{a['win']:.1%} | {a['p']:.3f} |"
            )
    ap("")

    # ── 13 多重比较 ──
    ap("## 13 多重比较（BH-FDR q<0.1）")
    ap("")
    ap(f"- 预注册主假设 **{len(PRIMARY_PAIRS)} 个 (信号, N) 检验**：底背离 10/20、趋势回调 10/20、超卖 10、超买 10。")
    ap("")
    ap("| 主假设 | N | n | 聚类数 | T+1 超额pp | p | BH q | 聚类 p | 聚类 q | 判定 |")
    ap("|--------|----|---|--------|------------|----|------|--------|--------|------|")
    for r in result["primary"]:
        s = r["t1"]
        if not s:
            continue
        passed = r["q"] is not None and r["q"] < 0.1
        p_cl = s.get("p_cluster")
        q_cl = r.get("q_cluster")
        p_cl_text = f"{p_cl:.4f}" if isinstance(p_cl, (int, float)) else "—"
        q_cl_text = f"{q_cl:.4f}" if isinstance(q_cl, (int, float)) else "—"
        ap(
            f"| {SHORT[r['key']]} | {r['nd']} | {s['n']} | {s.get('n_clusters', '—')} | {s['excess']:+.1f} | {s['p']:.4f} | "
            f"{r['q']:.4f} | {p_cl_text} | {q_cl_text} | {'✅ q<0.1' if passed else '❌ 不显著'} |"
        )
    ap("")
    ap(
        "- 聚类 p/q：按信号交易日聚类、500 次确定性 bootstrap 的稳健性诊断（同一天多股票事件共享市场因子，"
        "独立二项 p 偏乐观）；如果聚类结论与主判定背离，应以更保守者为准。"
    )
    exp = result["exploratory"]
    exp_sig = [r for r in exp if r["q"] is not None and r["q"] < 0.1]
    ap(
        f"- 探索性检验 **{len(exp)} 个**（其余 信号×N），BH q<0.1 的有 **{len(exp_sig)} 个**。"
        "探索性结论只作为线索，不作实盘规则依据。"
    )
    if exp_sig:
        top = sorted(exp_sig, key=lambda r: r["q"])[:8]
        ap(
            "- 探索性 q<0.1："
            + "；".join(f"{SHORT[r['key']]}@{r['nd']}日 {r['excess']:+.1f}pp(n={r['n']},q={r['q']:.3f})" for r in top)
        )
    ap("")

    # ── 14 数据校验 ──
    ap("## 14 数据与实现校验")
    ap("")
    rc = study["rsi_check"]
    ap(
        f"- RSI 口径：滚动 `wilder_series` vs `technical.rsi._rsi_wilder` 抽样 {rc['points']} 点，"
        f"不一致 {rc['mismatch']} 点（最大绝对差 {rc['max_abs_diff']:.2e}）。实现：{RSI_IMPL}。"
    )
    ap(
        f"- 市场环境实现：{meta['env']['impl']}；与本地等价实现逐日比对不一致 {meta['env']['local_vs_project_mismatch']} 天。"
    )
    parity = meta.get("e1_parity")
    if parity:
        ap("- **t 收盘口径复现 E1**（同一快照 `reports/rsi-empirical-2026-11-29-scripts/events.json`）：")
        ap("")
        ap("| 信号 | E1 事件数 | 本脚本事件数 | n 差分 | 胜率最大差(pp) | 均值最大差 | 中位最大差 |")
        ap("|------|-----------|--------------|--------|----------------|------------|------------|")
        for k, v in parity.items():
            if not v.get("ref"):
                continue
            ap(
                f"| {k} | {v['ref']} | {v['mine']} | {v['mine']-v['ref']:+d} | "
                f"{v['win_max_diff_pp']:.2f} | {v['mean_max_diff_pct']:.3f}pp | {v['med_max_diff_pct']:.3f}pp |"
            )
        ap("")
        bad = [k for k, v in parity.items() if v.get("n_mismatch")]
        worst = max((v["win_max_diff_pp"] for v in parity.values() if v.get("ref")), default=0.0)
        if bad:
            ap(f"> ⚠️ 事件数/有效 n 不一致：{bad}（检查 warmup/边沿/背离窗口）。")
        elif worst < 0.05:
            ap(
                "> ✅ 事件数、逐 N 有效 n、胜率/均值/中位与 E1 **完全一致**（最大差 <0.05pp）→ "
                "t 收盘对照列可直接与 E1 报告逐项比对，差异仅来自 T+1 口径本身。"
            )
        else:
            ap(f"> ⚠️ 事件数一致但指标最大差 {worst:.2f}pp，需检查基准/浮点口径。")
        ap("")
    else:
        ap("- 未找到同目录 `events.json`，跳过 E1 事件数复现校验。")
    ap("")

    # ── 15 结论 ──
    ap("## 15 结论（T+1 口径）")
    ap("")

    def _line(key, nd):
        s = sig[key]["by_hold"][str(nd)]["t1"]
        c = sig[key]["by_hold"][str(nd)]["close"]
        if not s:
            return f"- {SHORT[key]}@{nd}日：样本不足（n={sig[key]['n_events']}）。"
        h1, h2 = sig[key]["by_hold"][str(nd)].get("t1_H1"), sig[key]["by_hold"][str(nd)].get("t1_H2")
        dbg = f"，t收盘同口径 {c['win']:.1%}/{c['excess']:+.1f}pp" if c else ""
        return (
            (
                f"- {SHORT[key]}@{nd}日：T+1 成功率 **{s['win']:.1%}** vs 基准 {s['base']:.1%}"
                f"（**{s['excess']:+.1f}pp**），均值 {s['mean']:+.2f}%、中位 {s['med']:+.2f}%，"
                f"n={s['n']}({s['nstk']} 股)，H1/H2 超额 {h1['excess']:+.1f}/{h2['excess']:+.1f}pp"
                f"{dbg}。"
            )
            if h1 and h2
            else (
                f"- {SHORT[key]}@{nd}日：n={s['n']}，成功率 {s['win']:.1%} vs 基准 {s['base']:.1%}"
                f"（{s['excess']:+.1f}pp），均值 {s['mean']:+.2f}%。"
            )
        )

    for key, nd in (
        ("div_bot", 10),
        ("div_bot", 20),
        ("trend_pullback", 20),
        ("os30", 10),
        ("ob70", 10),
        ("mp_all_low", 10),
        ("div_top", 10),
    ):
        ap(_line(key, nd))
    ap("")
    ap(
        "**乐观偏差结论**：`(1+r_t1) = (1+r_close)/(1+gap)`，"
        "因此 t 日收盘均值 − T+1 均值 = 隔夜缺口均值（**对每个 N 相同、不随持有期放大**）。"
        "底背离/超买/多周期全>70 的缺口为正 → t 收盘数字是上界；趋势回调/超卖的缺口≈0 → t 收盘口径基本无偏。"
    )
    ap("")

    # ── 16 局限 ──
    ap("## 16 局限")
    ap("")
    ap(
        f"- {meta['n_stocks']} 只标的 × {meta['n_bars']} 根日线"
        f"（{meta['date_range'][0]}→{meta['date_range'][1]}），跨 {meta['industries']} 个行业，"
        "但仍是**单一样本池**；未做北交所/ST 分层，未做跨池 OOS。"
    )
    if meta.get("split_warning"):
        ap(f"- ⚠️ H1/H2 切分异常：{meta['split_warning']}")
    ap(
        "- 收益按 t+1 开盘价成交、t+N 收盘价成交，除 §12 外未计滑点/费率；"
        "t+1 开盘涨停的多头信号实际不可成交（§5 已列占比）。"
    )
    ap("- p 值为二项近似，重叠窗口自相关使显著性偏乐观；已在 §4/§10/§13 用 H1/H2、去重叠、BH-FDR 复核。")
    ap(
        "- 背离为「价格摆动点 vs RSI 摆动点」近似移植，非 MACD 同款，样本量小；"
        "confirm=True 的真实延迟（5 根）已包含在 t 日信号内，但形态本身滞后。"
    )
    ap("- 环境判定为指数逐日重放的简化路径（换手率=0，不触发冰点/亢奋）。")
    ap(
        "- §8.3 的波动率三分位分层、MACD 背离重叠率（§8.5 要求 <60%）、涨跌停/复权失真标记"
        "不在本脚本范围（本脚本只报 t+1 开盘涨停占比作可交易性提示）；这些留待 P2 评分改造时补。"
    )
    ap("- 本报告所有汇总数字由脚本生成；事件明细与逐信号统计见同名 `.json`（可直接被 P2/复核脚本读取）。")
    ap("")

    # ── 附录 ──
    ap("## 附录 A 逐股事件数")
    ap("")
    ap("| 股票 | 板块 | 根数 | 区间 | RSI<30 | RSI>70 | 底背离 | 顶背离 | 趋势回调 | 多周期全<30 |")
    ap("|------|------|------|------|--------|--------|--------|--------|----------|--------------|")
    for ps in study["per_stock"]:
        c = ps["counts"]
        ap(
            f"| {ps['name']}({ps['code']}) | {ps['ind']} | {ps['bars']} | {ps['range'][0]}→{ps['range'][1]} | "
            f"{c.get('os30', 0)} | {c.get('ob70', 0)} | {c.get('div_bot', 0)} | {c.get('div_top', 0)} | "
            f"{c.get('trend_pullback', 0)} | {c.get('mp_all_low', 0)} |"
        )
    ap("")
    return "\n".join(L) + "\n"


# ────────────────────────────────────────────────────────────────────────────
# E1 事件数复现校验（可选）
# ────────────────────────────────────────────────────────────────────────────
def check_e1_parity(events, bars_path: Path):
    """可选的 E1 复现校验：同目录 events.json 存在时，比对事件数与 t 收盘口径指标。"""
    ref_path = bars_path.parent / "events.json"
    if not ref_path.exists():
        return None
    try:
        ref = json.loads(ref_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    key_map = {
        "os30": "os30",
        "os20": "os20",
        "ob70": "ob70",
        "ob80": "ob80",
        "div_bot": "div_bot",
        "div_top": "div_top",
        "trend_pullback": "os40_up520",
        "mp_all_low": "mp_res_low",
        "mp_all_high": "mp_res_high",
    }
    out = {}
    for key, ref_key in key_map.items():
        mine_evs = events.get(key, [])
        ref_evs = ref.get(ref_key, [])
        item = {
            "ref": len(ref_evs),
            "mine": len(mine_evs),
            "n_mismatch": [],
            "win_max_diff_pp": 0.0,
            "mean_max_diff_pct": 0.0,
            "med_max_diff_pct": 0.0,
        }
        if not ref_evs:
            out[key] = item
            continue
        for nd in HOLD:
            mine_vals = [ev["rets_close"][nd] for ev in mine_evs if nd in ev["rets_close"]]
            ref_vals = [ev["rets"][str(nd)] for ev in ref_evs if str(nd) in (ev.get("rets") or {})]
            if len(mine_vals) != len(ref_vals):
                item["n_mismatch"].append(f"N={nd}: {len(mine_vals)} vs {len(ref_vals)}")
            if not mine_vals or not ref_vals:
                continue
            item["win_max_diff_pp"] = max(
                item["win_max_diff_pp"], abs(win_rate(mine_vals, DIRN[key]) - win_rate(ref_vals, DIRN[key])) * 100
            )
            item["mean_max_diff_pct"] = max(item["mean_max_diff_pct"], abs(_mean(mine_vals) - _mean(ref_vals)))
            item["med_max_diff_pct"] = max(item["med_max_diff_pct"], abs(_median(mine_vals) - _median(ref_vals)))
        out[key] = item
    return out


# ────────────────────────────────────────────────────────────────────────────
# main
# ────────────────────────────────────────────────────────────────────────────
def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="RSI P1 T+1 事件研究（t 日收盘确认 → t+1 开盘入场）",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--bars-json", default="", help="离线快照路径（34 标的 × dict rows，支持 .json.gz）；省略则联网取数"
    )
    parser.add_argument("--sha256", default="", help="离线快照期望 sha256（不匹配则拒绝运行）")
    parser.add_argument("--datalen", type=int, default=800, help="联网模式每只标的日线根数")
    parser.add_argument(
        "--pool", default="core", help="联网模式股票池：core / extended（见 scripts/config/rsi_pools.json）"
    )
    parser.add_argument("--pool-file", default="", help="自定义股票池 JSON（覆盖 --pool）")
    parser.add_argument(
        "--allow-unknown-adjust",
        action="store_true",
        help="允许复权口径未知的标的（仅查看；不得作为证据/决策依据）",
    )
    parser.add_argument("--hold", default="1,3,5,10,20", help="持有期（逗号分隔）")
    parser.add_argument("--warmup", type=int, default=WARMUP, help="预热根数（不产生事件）")
    parser.add_argument("--split-day", default=SPLIT_DAY, help="H1/H2 切分日（H1 < split <= H2）")
    parser.add_argument("--out-md", default="", help="报告输出路径（默认 reports/rsi-t1-study-<日期>.md）")
    parser.add_argument("--out-json", default="", help="JSON 输出路径（默认同名前缀 .json）")
    parser.add_argument("--dump-bars", default="", help="把本次取到的 bars 固化为离线快照（供 --bars-json 精确复跑）")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    t0 = time.time()
    hold = tuple(int(x) for x in str(args.hold).replace(" ", "").split(",") if x)
    today = datetime.now().strftime("%Y-%m-%d")
    out_md = Path(args.out_md) if args.out_md else PROJECT_ROOT / "reports" / f"rsi-t1-study-{today}.md"
    out_json = Path(args.out_json) if args.out_json else out_md.with_suffix(".json")
    out_md.parent.mkdir(parents=True, exist_ok=True)

    # 数据
    snapshot_sha = ""
    if args.bars_json:
        data_path = Path(args.bars_json)
        if not data_path.is_absolute():
            data_path = (PROJECT_ROOT / data_path) if not data_path.exists() else data_path
        from rsi_evidence import EvidenceError, sha256_file

        if not data_path.is_file():
            print(
                f"[error] 证据快照不存在：{data_path}\n"
                "  生成：PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py --datalen 800 --dump-bars <path>",
                file=sys.stderr,
            )
            return 2
        if args.sha256:
            actual = sha256_file(data_path)
            if actual != args.sha256.lower():
                print(
                    f"[error] 快照 sha256 不匹配：expected={args.sha256.lower()} actual={actual}\n  path={data_path}",
                    file=sys.stderr,
                )
                return 3
        try:
            bars = load_bars_offline(data_path)
        except EvidenceError as exc:
            print(f"[error] {exc}", file=sys.stderr)
            return 2
        data_source = "offline-snapshot"
        snapshot_sha = sha256_file(data_path)
    else:
        try:
            pool = load_pool(args.pool, args.pool_file or None)
        except ValueError as exc:
            print(f"[error] {exc}", file=sys.stderr)
            return 2
        bars = load_bars_online(args.datalen, pool, allow_unknown_adjust=args.allow_unknown_adjust)
        data_path = Path(f"online:data.get_kline(datalen={args.datalen},pool={args.pool},adjust=qfq)")
        data_source = "online"
    if not bars:
        print("❌ 无可用数据（离线文件为空或联网全部失败）", file=sys.stderr)
        return 2
    if INDEX_CODE not in bars:
        print(f"❌ 缺少指数 {INDEX_CODE}，无法做环境分层", file=sys.stderr)
        return 2

    if args.dump_bars:
        dump_path = Path(args.dump_bars)
        if not dump_path.is_absolute():
            dump_path = PROJECT_ROOT / dump_path if not dump_path.exists() else dump_path
        dump_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {code: {"name": m["name"], "ind": m.get("ind", "-"), "rows": m["rows"]} for code, m in bars.items()}
        dump_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        from rsi_evidence import sha256_file

        snapshot_sha = sha256_file(dump_path)
        sidecar = Path(str(dump_path) + ".sha256")
        sidecar.write_text(snapshot_sha + "\n", encoding="utf-8")
        print(f"离线快照已固化：{dump_path}（{len(payload)} 标的，sha256={snapshot_sha}）")
        print(f"校验文件：{sidecar}（复跑加 --sha256 {snapshot_sha[:12]}…）")

    env_by_date, env_meta = replay_environment(bars[INDEX_CODE]["rows"])
    stocks_for_stats = {c: m for c, m in bars.items() if c != INDEX_CODE}
    all_dates = [r["day"] for m in stocks_for_stats.values() for r in m["rows"]]
    study = build_study(bars, env_by_date, warmup=args.warmup, hold=hold, split_day=args.split_day)
    _CTX["base"] = study["base"]
    result = analyze(study, hold, args.split_day)
    acceptance = judge_acceptance(result)
    parity = check_e1_parity(study["events"], data_path) if data_source == "offline-snapshot" else None
    halves = {ev["half"] for evs in study["events"].values() for ev in evs}
    split_warning = ""
    if halves and ("H1" not in halves or "H2" not in halves):
        split_warning = (
            f"H1/H2 有一侧无事件（实际 halves={sorted(halves)}）；"
            "验收中的半段稳定性会判为 insufficient，请调整 --split-day 或增加 --datalen"
        )
        print(f"[warn] {split_warning}", file=sys.stderr)
    elif not halves:
        split_warning = "样本内没有任何事件；请检查快照长度、预热与 split-day"
        print(f"[warn] {split_warning}", file=sys.stderr)

    meta = {
        "script_version": SCRIPT_VERSION,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_source": data_source,
        "data_path": str(data_path),
        "pool": args.pool if data_source == "online" else "snapshot",
        "datalen": args.datalen,
        "snapshot_sha256": snapshot_sha,
        "n_stocks": len(stocks_for_stats),
        "n_bars": sum(len(m["rows"]) for m in stocks_for_stats.values()),
        "date_range": [min(all_dates), max(all_dates)],
        "industries": len({m["ind"] for m in stocks_for_stats.values()}),
        "warmup": args.warmup,
        "split_day": args.split_day,
        "split_warning": split_warning,
        "hold": list(hold),
        "cost_round_trip_pct": COST_ROUND_TRIP_PCT,
        "env": env_meta,
        "rsi_impl": RSI_IMPL,
        "swing_impl": SWING_IMPL,
        "import_warnings": IMPORT_WARNINGS,
        "e1_parity": parity,
        "elapsed_sec": None,
    }
    meta["elapsed_sec"] = round(time.time() - t0, 1)

    report = render_report(meta, result, study, acceptance)
    out_md.write_text(report, encoding="utf-8")

    # JSON（stats + 事件明细，便于复核）
    def _clean(obj):
        if isinstance(obj, dict):
            return {k: _clean(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_clean(v) for v in obj]
        if isinstance(obj, float):
            return _num(obj)
        return obj

    payload = _clean(
        {
            "meta": meta,
            "acceptance": acceptance,
            "tradability": study.get("tradability"),
            "baselines": result["baselines"],
            "signals": result["signals"],
            "primary_tests": result["primary"],
            "exploratory_top": sorted([r for r in result["exploratory"] if r["q"] is not None], key=lambda r: r["q"])[
                :20
            ],
            "exploratory_tests": len(result["exploratory"]),
            "events": {
                k: [
                    {
                        "code": ev["code"],
                        "day": ev["day"],
                        "t": ev["t"],
                        "env": ev["env"],
                        "half": ev["half"],
                        "gap": _round(ev["gap"]),
                        "tradable_t1": ev.get("tradable_t1", True),
                        "untradable_reason": ev.get("untradable_reason", ""),
                        "rets_t1": {str(n): _round(v) for n, v in ev["rets_t1"].items()},
                        "rets_close": {str(n): _round(v) for n, v in ev["rets_close"].items()},
                    }
                    for ev in evs
                ]
                for k, evs in study["events"].items()
            },
        }
    )
    out_json.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    # 控制台摘要
    print(f"数据：{data_source} {meta['data_path']}")
    print(
        f"样本：{meta['n_stocks']} 股 × {meta['n_bars']} 根，{meta['date_range'][0]}→{meta['date_range'][1]}；"
        f"环境实现 {env_meta['impl']}，天数 {env_meta['days']}"
    )
    print(f"事件数：{ {k: len(v) for k, v in study['events'].items()} }")
    print("主假设（T+1）：")
    for r in result["primary"]:
        s = r["t1"]
        if not s:
            print(f"  {SHORT[r['key']]}@{r['nd']}: n=0")
            continue
        print(
            f"  {SHORT[r['key']]}@{r['nd']}日: n={s['n']} 成功率={s['win']:.1%} 基准={s['base']:.1%} "
            f"超额={s['excess']:+.1f}pp 均值={s['mean']:+.2f}% p={s['p']:.4f} q={r['q']:.4f}"
        )
    print(f"报告：{out_md}")
    print(f"JSON：{out_json}")
    print(f"耗时：{meta['elapsed_sec']}s")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        logger.warning("rsi_event_study 执行失败", exc_info=True)
        traceback.print_exc()
        sys.exit(1)
