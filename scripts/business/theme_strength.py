"""板块多周期主题强度分析（启动 / 主升 / 退潮 / 超跌反弹 / 震荡）。

回流自实战脚本 ``plan/tools/theme_strength.py``（A2），并升级为项目标准多源架构：
1. 基准指数（默认沪深 300 ``sh000300``）走 ``data.get_kline`` 多源故障转移；
2. 板块历史优先走同花顺行业指数（``akshare.stock_board_industry_index_ths``），
   不可用或失败时自动降级到行业代理 ETF 日线（``data.get_kline``）；
3. 输出标准 ``data_quality``，缺失时用 ``None`` 占位（绝不用 0 占位）。
"""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any, Callable, Sequence

from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

DEFAULT_THEME_SECTORS: tuple[str, ...] = (
    "半导体",
    "消费",
    "医药",
    "新能源",
    "金融",
    "军工",
    "煤炭",
    "化工",
)

# 常用行业名 → 代理 ETF 映射（与 sector_etf_strength 保持一致并补充常见同花顺行业别名）
_FALLBACK_SECTOR_ETF: dict[str, str] = {
    "消费": "sh512690",
    "白酒": "sh512690",
    "医药": "sh512010",
    "半导体": "sh512480",
    "新能源": "sh515030",
    "光伏": "sh515790",
    "军工": "sh512660",
    "科技": "sh512480",
    "机器人": "sh562500",
    "电机": "sh562500",
    "自动化设备": "sh562500",
    "PCB/AI算力": "sh515980",
    "人工智能": "sh515980",
    "IT服务": "sh515980",
    "金融": "sh512800",
    "银行": "sh512800",
    "证券": "sh512880",
    "资源": "sh518880",
    "电力": "sz159611",
    "化工": "sh516020",
    "石化": "sh516020",
    "煤炭": "sh515220",
    "煤炭开采加工": "sh515220",
    "家电": "sz159996",
    "通信": "sh515880",
    "通信设备": "sh515880",
    "游戏": "sh516010",
    "传媒": "sh516010",
    "影视院线": "sh516010",
    "旅游及酒店": "sh512690",
}


def calc_period_return(closes: Sequence[float], n: int) -> float | None:
    """计算近 n 个交易日涨跌幅（%），样本不足或基期为 0 返回 None。"""
    if n <= 0 or len(closes) <= n:
        return None
    base = float(closes[-1 - n])
    last = float(closes[-1])
    if base <= 0:
        return None
    return round((last / base - 1.0) * 100.0, 2)


def classify_theme_stage(
    ret_5d_pct: float | None,
    ret_20d_pct: float | None,
    vs_bench_20d_pct: float | None,
) -> str:
    """判定主题生命周期阶段。

    口径：
    - 主升：5日 > +3% 且 20日相对基准超额 > +3%
    - 启动/延续：5日 > +1% 且 20日相对基准超额 > 0%
    - 退潮：5日 < -3% 且 20日 < 0%
    - 超跌反弹：20日 < 0% 且 5日 > 0%
    - 震荡：其余有效数据情况
    - 数据不足：缺少 5 日或 20 日涨跌幅
    """
    if ret_5d_pct is None or ret_20d_pct is None:
        return "数据不足"
    exc20 = vs_bench_20d_pct if vs_bench_20d_pct is not None else 0.0
    if ret_5d_pct > 3.0 and exc20 > 3.0:
        return "主升"
    if ret_5d_pct > 1.0 and exc20 > 0.0:
        return "启动/延续"
    if ret_5d_pct < -3.0 and ret_20d_pct < 0.0:
        return "退潮"
    if ret_20d_pct < 0.0 and ret_5d_pct > 0.0:
        return "超跌反弹"
    return "震荡"


def _resolve_proxy_etf(sector: str) -> str | None:
    if sector in _FALLBACK_SECTOR_ETF:
        return _FALLBACK_SECTOR_ETF[sector]
    for key, etf in _FALLBACK_SECTOR_ETF.items():
        if key in sector or sector in key:
            return etf
    return None


def _bars_to_series(bars: Sequence[Any]) -> tuple[list[str], list[float]]:
    dates: list[str] = []
    closes: list[float] = []
    for bar in bars:
        if isinstance(bar, dict):
            day = str(bar.get("day") or bar.get("date") or "")
            close_val = bar.get("close")
        else:
            day = str(getattr(bar, "day", "") or "")
            close_val = getattr(bar, "close", None)
        if close_val is None:
            continue
        try:
            c = float(close_val)
        except (TypeError, ValueError):
            continue
        if c > 0:
            dates.append(day[:10])
            closes.append(c)
    return dates, closes


def _fetch_kline_series(code: str, datalen: int = 35) -> tuple[list[str], list[float], str]:
    from data import get_kline

    bars = get_kline(code, scale=240, datalen=datalen)
    if not bars:
        return [], [], ""
    dates, closes = _bars_to_series(bars)
    source = str(getattr(bars[-1], "source", "") or (bars[-1].get("source", "") if isinstance(bars[-1], dict) else ""))
    return dates, closes, source or "kline"


def _fetch_ths_industry_series(sector: str, start_date: str, end_date: str) -> tuple[list[str], list[float]]:
    import akshare as ak

    df = ak.stock_board_industry_index_ths(symbol=sector, start_date=start_date, end_date=end_date)
    if df is None or len(df) == 0:
        return [], []
    dates = [str(x)[:10] for x in df["日期"].tolist()]
    closes = [float(x) for x in df["收盘价"].tolist()]
    return dates, closes


def _build_metrics_row(
    sector: str,
    dates: Sequence[str],
    closes: Sequence[float],
    source: str,
    proxy_etf: str | None = None,
    fallback_used: bool = False,
) -> dict[str, Any]:
    return {
        "sector": sector,
        "source": source,
        "proxy_etf": proxy_etf,
        "fallback_used": fallback_used,
        "last_date": dates[-1] if dates else "",
        "close": round(float(closes[-1]), 4) if closes else None,
        "bars_count": len(closes),
        "ret_1d_pct": calc_period_return(closes, 1),
        "ret_5d_pct": calc_period_return(closes, 5),
        "ret_10d_pct": calc_period_return(closes, 10),
        "ret_20d_pct": calc_period_return(closes, 20),
        "vs_bench_20d_pct": None,
        "stage": "数据不足",
    }


def analyze_theme_strength(
    sectors: Sequence[str] | None = None,
    *,
    days: int = 45,
    benchmark_code: str = "sh000300",
    benchmark_name: str = "沪深300",
    as_of: date | None = None,
    ths_fetcher: Callable[[str, str, str], tuple[list[str], list[float]]] | None = None,
    kline_fetcher: Callable[[str, int], tuple[list[str], list[float], str]] | None = None,
) -> dict[str, Any]:
    """计算一组板块的多周期强度与主题生命周期阶段。

    支持依赖注入（``ths_fetcher`` / ``kline_fetcher``）便于离线单测。
    """
    target_sectors = [s.strip() for s in (sectors or DEFAULT_THEME_SECTORS) if s and s.strip()]
    if as_of is None:
        try:
            from dev.clock import market_now

            as_of = market_now().date()
        except ImportError:
            as_of = date.today()
    start = as_of - timedelta(days=max(days, 35))
    s_start, s_end = start.strftime("%Y%m%d"), as_of.strftime("%Y%m%d")
    datalen = max(30, int(days * 0.85) + 10)

    ths_fn = ths_fetcher or _fetch_ths_industry_series
    kline_fn = kline_fetcher or _fetch_kline_series

    # 1. 获取基准指数多周期收益
    benchmark: dict[str, Any] = {
        "code": benchmark_code,
        "name": benchmark_name,
        "last_date": "",
        "ret_1d_pct": None,
        "ret_5d_pct": None,
        "ret_10d_pct": None,
        "ret_20d_pct": None,
        "source": "",
    }
    bench_ok = False
    try:
        b_dates, b_closes, b_src = kline_fn(benchmark_code, datalen)
        if b_closes:
            benchmark.update(
                {
                    "last_date": b_dates[-1] if b_dates else "",
                    "ret_1d_pct": calc_period_return(b_closes, 1),
                    "ret_5d_pct": calc_period_return(b_closes, 5),
                    "ret_10d_pct": calc_period_return(b_closes, 10),
                    "ret_20d_pct": calc_period_return(b_closes, 20),
                    "source": b_src,
                }
            )
            bench_ok = benchmark["ret_20d_pct"] is not None
    except Exception as exc:
        log_silent_fallback("theme_strength.benchmark", exc)

    # 2. 逐板块计算多周期强弱（主源同花顺行业指数 → 自动降级代理 ETF 日 K）
    rows: list[dict[str, Any]] = []
    degraded_sectors: list[str] = []
    missing_sectors: list[str] = []
    sources_used: set[str] = set()

    for sec in target_sectors:
        row: dict[str, Any] | None = None
        ths_err = ""
        try:
            dates, closes = ths_fn(sec, s_start, s_end)
            if closes:
                row = _build_metrics_row(sec, dates, closes, source="ths_industry", fallback_used=False)
                sources_used.add("ths_industry")
        except Exception as exc:
            log_silent_fallback(f"theme_strength.ths.{sec}", exc)
            ths_err = f"{type(exc).__name__}: {exc}"

        if row is None:
            proxy_etf = _resolve_proxy_etf(sec)
            if proxy_etf:
                try:
                    e_dates, e_closes, e_src = kline_fn(proxy_etf, datalen)
                    if e_closes:
                        row = _build_metrics_row(
                            sec,
                            e_dates,
                            e_closes,
                            source=f"etf_proxy:{e_src}",
                            proxy_etf=proxy_etf,
                            fallback_used=True,
                        )
                        degraded_sectors.append(sec)
                        sources_used.add(f"etf_proxy:{e_src}")
                except Exception as exc:
                    log_silent_fallback(f"theme_strength.etf.{sec}", exc)

        if row is None:
            missing_sectors.append(sec)
            rows.append(
                {
                    "sector": sec,
                    "source": "none",
                    "proxy_etf": _resolve_proxy_etf(sec),
                    "fallback_used": False,
                    "last_date": "",
                    "close": None,
                    "bars_count": 0,
                    "ret_1d_pct": None,
                    "ret_5d_pct": None,
                    "ret_10d_pct": None,
                    "ret_20d_pct": None,
                    "vs_bench_20d_pct": None,
                    "stage": "数据不足",
                    "error": ths_err[:120] if ths_err else "同花顺与代理 ETF 均无有效日线",
                }
            )
            continue

        bench_20 = benchmark.get("ret_20d_pct")
        if row["ret_20d_pct"] is not None and bench_20 is not None:
            row["vs_bench_20d_pct"] = round(row["ret_20d_pct"] - bench_20, 2)
        row["stage"] = classify_theme_stage(row["ret_5d_pct"], row["ret_20d_pct"], row["vs_bench_20d_pct"])
        rows.append(row)

    # 按 20 日超额收益（降序）再按 5 日涨幅排序，无数据沉底
    rows.sort(
        key=lambda r: (
            r["vs_bench_20d_pct"] is not None,
            r["vs_bench_20d_pct"] if r["vs_bench_20d_pct"] is not None else -1e9,
            r["ret_5d_pct"] if r["ret_5d_pct"] is not None else -1e9,
        ),
        reverse=True,
    )

    total = len(target_sectors)
    covered = total - len(missing_sectors)
    if total == 0 or covered == 0:
        status = "failed"
    elif missing_sectors or not bench_ok:
        status = "partial" if missing_sectors else "degraded"
    elif degraded_sectors:
        status = "degraded"
    else:
        status = "ok"

    # guardrails：不将降级来源伪装成独立验证。任一板块走 ETF 代理降级时不给方向性结论，
    # 只报告事实与缺口（行级 source/fallback_used 仍保留供下游核查）。
    conclusions_allowed = status == "ok" and bench_ok and covered > 0
    degraded_fields: list[str] = []
    if not bench_ok:
        degraded_fields.append("benchmark")
    if missing_sectors:
        degraded_fields.append("missing_sectors")
    if degraded_sectors:
        degraded_fields.append("etf_proxy_fallback")

    return {
        "as_of": as_of.isoformat(),
        "benchmark": benchmark,
        "rows": rows,
        "data_quality": {
            "status": status,
            "conclusions_allowed": conclusions_allowed,
            "coverage": f"{covered}/{total}",
            "sources": sorted(sources_used),
            "benchmark_ok": bench_ok,
            "degraded_sectors": degraded_sectors,
            "missing_sectors": missing_sectors,
            "degraded_fields": degraded_fields,
        },
        "disclaimer": "本工具为量化研判参考，不构成投资建议，据此操作风险自负。",
    }


def render_theme_strength_markdown(report: dict[str, Any]) -> str:
    """将多周期主题强度报告渲染为紧凑终端文本。"""
    dq = report.get("data_quality") or {}
    bench = report.get("benchmark") or {}
    rows = report.get("rows") or []
    lines = [
        (
            f"[数据完整性] status={dq.get('status', 'unknown')} | 覆盖 {dq.get('coverage', '0/0')} | "
            f"基准={'正常' if dq.get('benchmark_ok') else '缺失'} | "
            f"conclusions_allowed={dq.get('conclusions_allowed', False)}"
        ),
        f"📊 板块多周期主题强度 ({report.get('as_of', '')})  基准: {bench.get('name', '沪深300')}({bench.get('code', '')})",
        "-" * 92,
        f"{'板块':<12}{'1日%':>8}{'5日%':>8}{'10日%':>8}{'20日%':>8}{'20日超额':>10}  {'阶段':<8} 来源",
    ]

    def _fmt(val: Any) -> str:
        return f"{val:+.2f}" if isinstance(val, (int, float)) else "N/A"

    for r in rows:
        src = r.get("source", "")
        if r.get("proxy_etf") and r.get("fallback_used"):
            src = f"ETF:{r['proxy_etf']}"
        lines.append(
            f"{str(r.get('sector', ''))[:10]:<12}"
            f"{_fmt(r.get('ret_1d_pct')):>8}"
            f"{_fmt(r.get('ret_5d_pct')):>8}"
            f"{_fmt(r.get('ret_10d_pct')):>8}"
            f"{_fmt(r.get('ret_20d_pct')):>8}"
            f"{_fmt(r.get('vs_bench_20d_pct')):>10}  "
            f"{str(r.get('stage', '-')):<8} {src}"
        )
    lines.append("-" * 92)
    if dq.get("degraded_sectors") or dq.get("missing_sectors"):
        parts: list[str] = []
        if dq.get("degraded_sectors"):
            parts.append(f"ETF代理降级: {','.join(dq['degraded_sectors'])}")
        if dq.get("missing_sectors"):
            parts.append(f"缺失: {','.join(dq['missing_sectors'])}")
        lines.append("⚠️ 数据降级（降级来源不构成独立验证，不给方向性结论）: " + "；".join(parts))
    if dq.get("benchmark_ok"):
        lines.append(
            f"基准 {bench.get('name', '沪深300')}({bench.get('last_date', '')})："
            f"1日 {_fmt(bench.get('ret_1d_pct'))}% / 5日 {_fmt(bench.get('ret_5d_pct'))}% / "
            f"20日 {_fmt(bench.get('ret_20d_pct'))}%"
        )
    lines.append(
        "口径：5日>3%且20日超额>3%→主升；5日>1%且超额>0→启动/延续；5日<-3%且20日<0→退潮；20日<0且5日>0→超跌反弹。"
    )
    lines.append(report.get("disclaimer", "本工具为量化研判参考，不构成投资建议，据此操作风险自负。"))
    return "\n".join(lines)
