"""
选股管线编排模块。

提供 run_screening、analyze_code、analyze_code_phase1 等管线编排函数。
从 screening_service.py 拆分，保持所有公开 API 不变。
"""

import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import List, Dict, Any, Optional, Callable

from common import (
    normalize_finance_code,
    normalize_quote_code,
)
from data.helpers import (
    fetch_finance_first,
    fetch_batch_dicts,
    prefetch_finance_all,
)
from data.dividend import enrich_finance_with_dividend
from classifier import infer_industry
from common.industry_taxonomy import canonical_industry
from strategies import get_strategy

from business.screening_service import (
    ScreeningService,
    AnalyzeContext,
    compute_features,
    compute_factor_parts,
    compute_phase1_parts,
    compute_weighted_score,
    apply_factor_normalization,
    enrich_deferred_event_scores,
    build_result_row,
    prefetch_kline_after_close,
    ResultRowContext,
)
from business.universe_loader import (
    load_universe,
    pre_screen_quotes,
    apply_portfolio_constraints,
)

from common.exceptions.silent_fallback import log_silent_fallback

logger = logging.getLogger(__name__)

# ScreeningService 模块级缓存：避免循环中重复创建实例
_screening_service_instance = None


class CloseSnapshotUnavailableError(RuntimeError):
    """显式要求消费 close_snapshot 但快照缺失/过期/日期不符/regime 不可用。"""


# market_anchor 的 regime 枚举 → strategies.regime.RegimeState 值映射。
# sideways/defensive 都落到 range（均衡权重），euphoria 与 bull 同向；
# 快照 confidence/degraded 信息原样写入 regime_source 供输出标注。
_SNAPSHOT_REGIME_MAP = {
    "bull": "bull",
    "bear": "bear",
    "panic": "panic",
    "sideways": "range",
    "euphoria": "bull",
    "defensive": "bear",
}


def resolve_close_snapshot_regime(args, *, now=None):
    """从同日 close_snapshot 读取并映射 regime，返回 (RegimeState, regime_source)。

    仅替换 screener 的市场状态 overlay 口径；因子/K 线/宏观闸门仍按本次运行
    独立计算。快照不可用时抛 CloseSnapshotUnavailableError（不静默回退到实时检测）。
    """
    from data.close_snapshot import load_close_snapshot
    from dev.clock import market_now
    from strategies.regime import RegimeState

    if now is not None:
        now_dt = now if hasattr(now, "hour") else datetime.combine(now, datetime.min.time())
    else:
        now_dt = market_now().replace(tzinfo=None)
    expected = os.environ.get("TARGET_DATE") or now_dt.date().isoformat()
    snap = load_close_snapshot(getattr(args, "close_snapshot", None), now=now_dt, expected_date=expected)
    if not snap["ok"]:
        raise CloseSnapshotUnavailableError(f"close_snapshot 不可用: {snap['reason']}")
    payload = snap.get("payload") or {}
    raw_regime = str(payload.get("regime") or "").lower()
    mapped = _SNAPSHOT_REGIME_MAP.get(raw_regime)
    if mapped is None:
        raise CloseSnapshotUnavailableError(f"close_snapshot regime 不可用: {raw_regime or 'missing'}")
    regime = RegimeState(mapped)
    dq = payload.get("data_quality") or {}
    source = {
        "source": "close_snapshot",
        "snapshot_path": snap.get("path", ""),
        "target_date": snap.get("target_date", ""),
        "captured_at": snap.get("captured_at", ""),
        "snapshot_regime": raw_regime,
        "snapshot_regime_label_zh": payload.get("regime_label_zh"),
        "snapshot_regime_confidence": payload.get("regime_confidence"),
        "snapshot_degraded_fields": list(dq.get("degraded_fields") or []) if isinstance(dq, dict) else [],
        "mapped_regime": regime.value,
        "mapped_regime_label": regime.label,
    }
    return regime, source


def _attach_dividend_data(quotes, finance_cache) -> None:
    """把本地缓存中的真实分红快照补进财务记录（缺失保持 None，PE 代理已移除）。"""
    if not finance_cache:
        return
    for quote in quotes:
        code = normalize_quote_code(quote.get("code", ""))
        records = finance_cache.get(code)
        if not records:
            continue
        enriched = enrich_finance_with_dividend(code, quote, records[0], allow_network=False)
        if enriched is not records[0]:
            finance_cache[code] = [enriched, *records[1:]]


def _get_screening_service() -> ScreeningService:
    """获取 ScreeningService 单例（缓存复用，避免循环中重复创建）。"""
    global _screening_service_instance
    if _screening_service_instance is None:
        _screening_service_instance = ScreeningService()
    return _screening_service_instance


def analyze_code(
    quote,
    strategy,
    args,
    finance_cache=None,
    regime=None,
    kline_cache=None,
):
    """分析单只股票（CLI 友好入口，接受 quote dict）。

    委托给 ScreeningService._analyze_stock()，消除重复逻辑。
    """
    code = quote["code"]
    quote_code = normalize_quote_code(code)
    if finance_cache is not None:
        records = finance_cache.get(quote_code, [])
        fin = records[0] if records else {}
    else:
        fin = fetch_finance_first(normalize_finance_code(quote_code))
    # 复用预拉 K 线，避免每只股票独立 get_kline
    if kline_cache is not None and quote_code in kline_cache:
        kline_bars = kline_cache[quote_code]
    else:
        # Phase 1：无预拉 K 线时传空列表（而非 None），避免 compute_features
        # 触发逐只 get_kline 网络请求导致全市场模式卡死。空列表 -> 技术指标为
        # 默认值，Phase 2 会为 Top N 重新拉 K 线精排。
        kline_bars = []

    filters = {
        "min_amount": args.min_amount,
        "min_cap": args.min_cap,
        "exclude_loss": args.exclude_loss,
        # v1.x: 板块模式（--no-board-strict）放宽容差，主题池不被砍光
        "board_relax": getattr(args, "board_strict", True) is False,
    }
    ctx = AnalyzeContext(
        code=quote_code,
        quote=quote,
        fin_records=[fin] if fin else [],
        strategy=strategy,
        filters=filters,
        kline_bars=kline_bars,
        phase1=True,
        regime=regime,
        no_chip=getattr(args, "no_chip", False),
        include_event=getattr(args, "include_event", True),
    )
    return _get_screening_service()._analyze_stock(ctx)


def analyze_code_phase1(quote, args, finance_cache=None, regime=None):
    """Phase 1：仅算 quality/valuation/liquidity/chip（不依赖 K 线）。"""
    code = quote["code"]
    quote_code = normalize_quote_code(code)
    if finance_cache is not None:
        records = finance_cache.get(quote_code, [])
        fin = records[0] if records else {}
    else:
        fin = fetch_finance_first(normalize_finance_code(quote_code))

    filters = {
        "min_amount": args.min_amount,
        "min_cap": args.min_cap,
        "exclude_loss": args.exclude_loss,
        # v1.x: 板块模式（--no-board-strict）放宽容差
        "board_relax": getattr(args, "board_strict", True) is False,
    }
    svc = _get_screening_service()
    # _hard_filter 返回 (reasons, warnings)
    rejected, filter_warnings = svc._hard_filter(quote, fin, filters, code=quote_code)
    industry = infer_industry(quote.get("name", ""), quote_code, fetcher_industry=quote.get("industry", ""))
    industry_standard = canonical_industry(industry, quote.get("name", ""), quote_code)
    features = {
        "ret20": 0,
        "rsi": 50,
        "macd_signal": 0,
        "vol_price_signal": 0,
        "trend": 0,
    }
    if rejected:
        # Phase 1 被硬过滤剔除的标的不计算因子分，score 必须为 0，
        # 避免正分把拒绝股送进 Phase 2 短名单占用真实候选名额。
        return build_result_row(
            ResultRowContext(
                code=quote_code,
                quote_dict=quote,
                fin=fin,
                features=features,
                industry=industry,
                industry_standard=industry_standard,
                total=0.0,
                parts={},
                rejected=rejected,
                warnings=filter_warnings,
            )
        )
    parts = compute_phase1_parts(
        fin,
        quote,
        industry,
        weights=get_strategy(args.strategy),
        include_chip=not getattr(args, "no_chip", False),
    )
    total = compute_weighted_score(parts, args.strategy, regime=regime)
    return build_result_row(
        ResultRowContext(
            code=quote_code,
            quote_dict=quote,
            fin=fin,
            features=features,
            industry=industry,
            industry_standard=industry_standard,
            total=total,
            parts=parts,
            rejected=rejected,
            warnings=filter_warnings,
        )
    )


def _apply_factor_normalization(rows, strategy, regime=None, industry_neutral=False):
    """对所有候选股的因子做截面归一化并重新计算 score（委托共享实现）。"""
    apply_factor_normalization(rows, strategy, regime=regime, industry_neutral=industry_neutral)


def _apply_sector_momentum(rows: list, exclude: bool) -> list:
    """板块退潮标记/过滤。

    按行业映射到行业 ETF，板块近 5 日动量 < 阈值时给行加 sector_momentum_warning；
    exclude=True 时直接剔除退潮板块标的。动量数据不可得时静默返回原列表。
    """
    if not rows:
        return rows
    from sector_momentum import (
        SECTOR_WEAK_THRESHOLD,
        fetch_sector_momentum,
    )

    mom_map = fetch_sector_momentum(days=5)
    if not mom_map:
        return rows
    kept = []
    for r in rows:
        m = mom_map.get(r.get("industry", "默认"))
        if m:
            r["sector_momentum_ret_5d"] = m["ret_5d"]
            if m["ret_5d"] < SECTOR_WEAK_THRESHOLD:
                r["sector_momentum_warning"] = (
                    f"{r.get('industry')} 板块退潮" f"（ETF {m['etf']} 近 5 日 {m['ret_5d']:+.2f}%）"
                )
                if exclude:
                    continue
        kept.append(r)
    return kept


def _drop_not_ready_quotes(quotes: list, not_ready_codes: list[str]) -> list:
    """剔除"收盘后日 K 未刷新到收盘数据"的标的。

    2026-11-30 review §15.5-2：这些票的末根是盘中半根（或旧 bar），继续参与
    打分等于把未收线数据当收盘数据，必须从当批结果中剔除（原因见 data_warnings）。
    盘中/非交易日 not_ready_codes 恒为空 → 原样返回，行为不变。
    """
    if not not_ready_codes:
        return quotes
    blocked = set(not_ready_codes)
    return [q for q in quotes if normalize_quote_code(q.get("code", "")) not in blocked]


def run_screening(args, progress_callback: Optional[Callable] = None) -> dict:
    """选股管线编排（业务层，与 CLI 输出解耦）。

    Args:
        args: CLI Namespace
        progress_callback: 可选回调，签名 callback(event: str, payload: dict) -> none。
            事件类型：init / data_prefetch / phase1 / phase2 / snapshot

    Returns:
        dict: {rows, regime, macro_state, phase_stats, snapshot_path, halted,
               data_warnings, expected_codes}
        （``data_warnings`` 为 2026-11-30 review §15.5-2 新增：收盘后日 K 未刷新
        到收盘而被剔除的标的说明；盘中/非交易日恒为空列表，向后兼容。
        ``expected_codes`` 为 2026-12-19 新增：预期进入结果行的代码集合，
        供 data_quality 识别"请求 44 只仅返回 40 只"，避免伪造 ok 40/40）
    """
    import time as _time

    from strategies.factors.registry import get_factor_failures, reset_factor_monitor

    reset_factor_monitor()

    def _cb(event, payload=None):
        if progress_callback:
            progress_callback(event, payload or {})

    # 收盘后取数告警（日 K 未刷新到收盘 → 剔除），随结果返回给 CLI 透出
    data_warnings: list[str] = []
    expected_codes: list[str] = []

    codes = load_universe(args)
    if not codes:
        _cb("init", {"halted": True, "reason": "empty_universe"})
        return {
            "rows": [],
            "regime": None,
            "regime_source": None,
            "macro_state": None,
            "phase_stats": {},
            "snapshot_path": None,
            "halted": True,
            "halted_reason": "empty_universe",
            "data_warnings": data_warnings,
            "expected_codes": expected_codes,
        }
    requested_codes = [normalize_quote_code(c) for c in codes]
    fetched_quote_codes: set[str] = set()
    universe_coverage: Dict[str, int] = {}
    kline_coverage: tuple[int, int] = (0, 0)
    finance_coverage: tuple[int, int] = (0, 0)

    t_pipeline_start = _time.perf_counter()
    phase_stats = {}

    # full_market 模式下先取行情并预筛选，再对精简后的候选池抓财务数据，
    # 避免对 ~5000 只全市场标的逐个抓财务导致长时间挂起（akshare 无超时）。
    # 进一步：预筛选后按成交额降序取 Top N 抓财务（高流动性标的优先），
    # 因为低成交额标的几乎不可能入选，且大量并发财务请求会压垮系统代理。
    # 非 full_market 模式保持原并行逻辑（池小，并行更快）。
    if args.full_market:
        _cb("data_prefetch", {"stage": "quote", "count": len(codes)})
        raw_quotes = fetch_batch_dicts(codes)
        fetched_quote_codes = {normalize_quote_code(q.get("code", "")) for q in raw_quotes if q.get("code")}
        quotes = pre_screen_quotes(raw_quotes, args)
        # 按成交额降序，仅对 Top 500 抓财务数据
        _fm_quotes_sorted = sorted(quotes, key=lambda q: float(q.get("amount", 0) or 0), reverse=True)
        _fm_fin_codes = [normalize_quote_code(q.get("code", "")) for q in _fm_quotes_sorted[:500] if q.get("code")]
        _cb("data_prefetch", {"stage": "prescreen", "count": len(quotes)})
        _cb("data_prefetch", {"stage": "finance", "count": len(_fm_fin_codes)})
        finance_cache = prefetch_finance_all(_fm_fin_codes)
    else:
        _cb("data_prefetch", {"stage": "parallel", "count": len(codes)})
        with ThreadPoolExecutor(max_workers=2) as ex:
            f_quotes = ex.submit(fetch_batch_dicts, codes)
            f_finance = ex.submit(prefetch_finance_all, codes)
            quotes = f_quotes.result()
        fetched_quote_codes = {normalize_quote_code(q.get("code", "")) for q in quotes if q.get("code")}
        finance_cache = f_finance.result()
    # 请求池中未能返回报价的代码：必须进入 data_quality 的 missing_codes/降级判定，
    # 不能让 40/44 只返回被渲染成 "ok 40/40 只报价"。
    missing_quote_codes = [c for c in requested_codes if c not in fetched_quote_codes]

    _cb(
        "data_prefetch",
        {"stage": "done", "elapsed": _time.perf_counter() - t_pipeline_start},
    )

    finance_cache = {normalize_quote_code(code): v for code, v in finance_cache.items()}
    _attach_dividend_data(quotes, finance_cache)

    # P1-4：full_market 只对成交额前500拉财务；未取得财务的标的不得按"中性质量分"
    # 混入排名，直接排除并披露覆盖率。
    if args.full_market:
        prefiltered_total = len(quotes)
        covered_quotes = [q for q in quotes if finance_cache.get(normalize_quote_code(q.get("code", "")))]
        excluded_no_fin = prefiltered_total - len(covered_quotes)
        universe_coverage = {
            "prefiltered": prefiltered_total,
            "finance_covered": len(covered_quotes),
            "finance_missing": excluded_no_fin,
        }
        if excluded_no_fin:
            data_warnings.append(
                f"全市场财务覆盖: {len(covered_quotes)}/{prefiltered_total} 只"
                f"（按成交额前500补财务，未覆盖 {excluded_no_fin} 只已排除出排名）"
            )
        quotes = covered_quotes
        # 进入排名的范围已是 covered_quotes（全都有财务），域覆盖率以实际
        # 参与排名的池子为分母；未覆盖的前 500 外标的已在 universe_coverage
        # 与 data_warnings 中披露，不能再把整个全市场结果永久判为 degraded。
        finance_coverage = (0, len(quotes))
    else:
        finance_missing = sum(1 for q in quotes if not finance_cache.get(normalize_quote_code(q.get("code", ""))))
        finance_coverage = (finance_missing, len(quotes))

    # 市场状态检测
    regime = None
    regime_source = None
    if not args.no_regime:
        if getattr(args, "from_close_snapshot", False):
            # 显式消费同日 close_snapshot：失败直接抛给 CLI（exit 2 data_not_ready），
            # 不静默回退到 detect_signals 实时检测，避免口径混用。
            regime, regime_source = resolve_close_snapshot_regime(args)
            _cb("init", {"regime": regime, "regime_source": regime_source})
        else:
            try:
                from strategies.regime import detect_signals, classify_regime

                signals = detect_signals()
                regime = classify_regime(signals)
                _cb("init", {"regime": regime})
            except Exception as e:
                log_silent_fallback("screening_pipeline._cb", e)
                print(f"⚠️ 市场状态检测失败: {e}", file=sys.stderr)
                regime = None

    # 宏观安全垫检查
    macro_state = None
    macro_position_ratio = 1.0
    if not getattr(args, "no_macro", False):
        try:
            from strategies.macro import MacroSafetyGate

            gate = MacroSafetyGate()
            macro_state, macro_msg = gate.check()
            macro_position_ratio = macro_state.position_ratio
            _cb("init", {"macro_msg": macro_msg, "macro_state": macro_state})
            if macro_state.value == "RED":
                _cb("init", {"halted": True, "reason": "macro_red"})
                return {
                    "rows": [],
                    "regime": regime,
                    "regime_source": regime_source,
                    "macro_state": macro_state,
                    "phase_stats": phase_stats,
                    "snapshot_path": None,
                    "halted": True,
                    "halted_reason": "macro_red",
                    "position_ratio": 0.0,
                    "data_warnings": data_warnings,
                    "expected_codes": expected_codes,
                }
        except Exception as e:
            log_silent_fallback("screening_pipeline._cb", e)
            print(f"⚠️ 宏观安全垫检查失败: {e}", file=sys.stderr)
            macro_state = None

    # v1.21.0 full_market 强制两阶段（Phase1 仅 quote+Top500 财务粗筛，不拉 K 线；
    # Phase2 仅 Top N×3 拉 K 线精排）。此前 full_market 默认走单阶段路径，会对预筛后
    # 全部 ~3300 只拉 K 线，整体远超 watchdog deadline 而超时。
    if args.two_stage or args.full_market:
        t_p1 = _time.perf_counter()
        rows_p1 = [analyze_code_phase1(q, args, finance_cache, regime=regime) for q in quotes]
        if not args.no_normalize and len(rows_p1) >= 3:
            _apply_factor_normalization(
                rows_p1,
                args.strategy,
                regime=regime,
                industry_neutral=getattr(args, "industry_neutral", False),
            )
        # 先配对再排序，避免 sort 后 zip 将 quote 与错误 row 配对
        pairs = list(zip(quotes, rows_p1))
        pairs.sort(key=lambda qr: qr[1].get("score", 0), reverse=True)
        top_n_phase2 = max(args.top * 3, 10)
        top_quotes = [q for q, r in pairs if not r.get("rejected") and r.get("score", 0) > 0][:top_n_phase2]
        # Phase 1 被硬过滤剔除的标的不再进入 Phase 2 逐票展示；聚合披露剔除
        # 数量与主因，避免与单阶段相比“静默消失”。
        phase1_rejected = [r for r in rows_p1 if isinstance(r, dict) and r.get("rejected")]
        if phase1_rejected:
            from collections import Counter

            reason_counts: Counter = Counter()
            for rejected_row in phase1_rejected:
                for reason in rejected_row.get("rejected") or []:
                    reason_counts[str(reason).split("(")[0].strip()] += 1
            top_reasons = " | ".join(f"{reason}({count}只)" for reason, count in reason_counts.most_common(3))
            data_warnings.append(
                f"Phase 1 硬过滤剔除 {len(phase1_rejected)} 只" + (f": {top_reasons}" if top_reasons else "")
            )
        t_p1 = _time.perf_counter() - t_p1
        _cb(
            "phase1",
            {"count_in": len(quotes), "count_out": len(top_quotes), "elapsed": t_p1},
        )

        t_p2 = _time.perf_counter()
        # §15.5-2：收盘后日 K 要求末根为当日；未刷新/取数失败标的剔除并告警
        kline_attempted = len(top_quotes)
        kline_cache, kline_warnings, not_ready_codes = prefetch_kline_after_close([q["code"] for q in top_quotes])
        data_warnings.extend(kline_warnings)
        top_quotes = _drop_not_ready_quotes(top_quotes, not_ready_codes)
        kline_coverage = (kline_attempted - len(top_quotes), kline_attempted)
        rows = [
            analyze_code(
                q,
                args.strategy,
                args,
                finance_cache,
                regime=regime,
                kline_cache=kline_cache,
            )
            for q in top_quotes
        ]
        if not args.no_normalize and len(rows) >= 3:
            _apply_factor_normalization(
                rows,
                args.strategy,
                regime=regime,
                industry_neutral=getattr(args, "industry_neutral", False),
            )
        t_p2 = _time.perf_counter() - t_p2
        t_total = _time.perf_counter() - t_pipeline_start
        phase_stats = {
            "p1_elapsed": t_p1,
            "p2_elapsed": t_p2,
            "total": t_total,
            "saved_kline": len(quotes) - len(top_quotes),
        }
        _cb(
            "phase2",
            {
                "count": len(rows),
                "elapsed": t_p2,
                "total": t_total,
                "saved_kline": len(quotes) - len(top_quotes),
            },
        )
    else:
        # §15.5-2：收盘后日 K 要求末根为当日；未刷新/取数失败标的剔除并告警
        kline_attempted = len(quotes)
        kline_cache, kline_warnings, not_ready_codes = prefetch_kline_after_close([q["code"] for q in quotes])
        data_warnings.extend(kline_warnings)
        quotes = _drop_not_ready_quotes(quotes, not_ready_codes)
        kline_coverage = (kline_attempted - len(quotes), kline_attempted)
        # 未就绪标的已被剔除，财务覆盖率分母同步收敛到实际参与打分的池子。
        finance_missing = sum(1 for q in quotes if not finance_cache.get(normalize_quote_code(q.get("code", ""))))
        finance_coverage = (finance_missing, len(quotes))
        # 事件因子延后到粗排短名单：主体因子先对全候选池打分（event 中性 50），
        # 避免默认板块池单阶段逐票触发 event_score 的 N×6 次外部事件请求。
        from types import SimpleNamespace

        bulk_args = SimpleNamespace(**vars(args))
        bulk_args.include_event = False
        rows = [
            analyze_code(
                q,
                args.strategy,
                bulk_args,
                finance_cache,
                regime=regime,
                kline_cache=kline_cache,
            )
            for q in quotes
        ]
        if not args.no_normalize and len(rows) >= 3:
            _apply_factor_normalization(
                rows,
                args.strategy,
                regime=regime,
                industry_neutral=getattr(args, "industry_neutral", False),
            )
        # 短名单补齐真实事件分：Top × 3（至少 10 只，与两阶段 Phase 2 名额同口径）
        enrich_deferred_event_scores(
            rows,
            args.strategy,
            shortlist_size=max(int(getattr(args, "top", 10) or 10) * 3, 10),
            regime=regime,
        )
        t_total = _time.perf_counter() - t_pipeline_start
        _cb("phase2", {"count": len(rows), "elapsed": t_total, "total": t_total})

    rows.sort(key=lambda r: r["score"], reverse=True)

    # v1.21.0 板块退潮标记/过滤。数据不可得时静默跳过，不阻塞主流程。
    try:
        rows = _apply_sector_momentum(rows, getattr(args, "exclude_sector_momentum", False))
    except Exception as e:
        log_silent_fallback("screening_pipeline._cb", e)
        print(f"⚠️ 板块动量检查失败（跳过）: {e}", file=sys.stderr)

    if not args.no_constraints:
        rows = apply_portfolio_constraints(
            rows,
            sector_cap=args.sector_cap,
            mark_dropped_rejected=True,
        )

    # (#12) 宏观仓位控制：YELLOW/ORANGE 时按 position_ratio 截断输出数量
    ratio = macro_position_ratio
    if isinstance(ratio, (int, float)) and ratio < 1.0 and rows:
        max_rows = max(1, int(args.top * ratio))
        rows = rows[:max_rows]

    # expected_codes 必须在所有主动过滤（退潮剔除、宏观截断）之后重建：
    # 被风控/策略主动移除的标的不是“缺报价”，只有真正取数失败（missing_quote_codes）
    # 仍计入 missing，才能避免把正常过滤误判为数据降级。
    expected_codes = sorted(
        {normalize_quote_code(r.get("code", "")) for r in rows if isinstance(r, dict) and r.get("code")}
        | set(missing_quote_codes)
    )

    snapshot_path = None
    if args.snapshot:
        try:
            from snapshots import save_snapshot

            snapshot_path = save_snapshot(
                strategy=args.strategy,
                rows=rows,
                codes=[q["code"] for q in quotes],
                regime=regime.value if regime else None,
            )
            _cb("snapshot", {"path": snapshot_path})
        except Exception as e:
            log_silent_fallback("screening_pipeline._cb", e)
            print(f"⚠️ 快照保存失败: {e}", file=sys.stderr)

    factor_failures = get_factor_failures()
    if factor_failures:
        summary = "，".join(
            f"{name} {info.get('failed', 0)}/{info.get('attempts', 0)} 次异常" for name, info in factor_failures.items()
        )
        data_warnings.append(f"因子计算降级（异常按中性50计分）: {summary}")

    return {
        "rows": rows,
        "regime": regime,
        "regime_source": regime_source,
        "macro_state": macro_state,
        "phase_stats": phase_stats,
        "snapshot_path": snapshot_path,
        "halted": False,
        "position_ratio": macro_position_ratio,
        "data_warnings": data_warnings,
        "expected_codes": expected_codes,
        "domain_coverage": {"kline": kline_coverage, "finance": finance_coverage},
        "universe_coverage": universe_coverage,
        "factor_failures": factor_failures,
    }
