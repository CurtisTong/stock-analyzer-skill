"""技术指标计算器（TechnicalInput + _compute_all）。

从 technical.py 下沉：供 technical.py CLI 与 portfolio/manager.py 共用，
避免 manager 用 importlib 加载顶层模块的同名包 hack。
"""

import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

from common import (
    board_type,
    normalize_quote_code,
    normalize_finance_code,
    to_float,
)
from kline import fetch as fetch_kline
from quote import fetch_batch

# 从 technical 包导入所有公开函数（显式导入，避免通配符污染命名空间）
from technical.core import _parse_records, filter_records
from technical.moving_average import ma_system
from technical.macd import macd_full
from technical.kdj import kdj_full
from technical.boll import bollinger
from technical.rsi import is_st_name, rsi_features
from technical.volume import volume_analysis
from technical.candlestick import detect_candle_patterns
from technical.trend import (
    support_resistance,
    box_detection,
    breakout_check,
    wave_state,
)
from technical.astock import limit_analysis
from technical.bamboo import bamboo_node
from technical.ma_stop import ma_stop_buy
from technical.scoring import (
    composite_score,
    detect_market_environment,
    _market_weight_adjustments,
)
from technical.report import render_report, render_quick
from technical.moving_average import incremental_ma
from common.exceptions.silent_fallback import log_silent_fallback


def _index_market_features(market_index: str, window: int = 5) -> tuple:
    """拉取指数日 K，产出市场环境判定所需的（recent_quotes, kline_features）。

    - recent_quotes：近 window 日涨跌幅列表（不含当日），供多日窗口判定。
      实盘原先只传单日行情，scoring.detect_market_environment 的 recent_quotes
      多日窗口分支从未被触达，判定退化为当日涨跌幅（单日噪声大）。
    - kline_features：{ma20, volumes}，供 detect_market_state 走 MA20/量比
      判定（无宽度数据时的退化规则），替代单日涨跌幅 fallback。
    change_pct 从收盘价自算（部分源 pct_chg 恒为 0）；失败返回 (None, None)，
    调用方退化为单日涨跌幅判定。
    """
    try:
        # kline.fetch 返回 dict 列表（兼容旧接口），非 KlineBar
        bars = fetch_kline(normalize_quote_code(market_index), 240, 35) or []
        closes = [to_float(b.get("close", 0)) for b in bars if isinstance(b, dict)]
        volumes = [to_float(b.get("volume", 0)) for b in bars if isinstance(b, dict)]
        if len(closes) < 2 or any(c <= 0 for c in closes):
            return None, None
        recent = [
            {"change_pct": round((closes[i] / closes[i - 1] - 1) * 100, 2)}
            for i in range(max(1, len(closes) - window), len(closes))
        ]
        # v1.27.0 修复：补 turnover（换手率）字段。
        # 原实现 recent_quotes 只有 change_pct，scoring 的多日窗口分支从
        # recent_quotes 取 avg_turnover → 恒为 0 → "高换手率/极度缩量"
        # 及其派生的"亢奋/冰点"状态在 CLI 路径**永不触发**（未接线的修复）。
        # 换手率来自指数行情接口（K 线只有成交量 volume，不是换手率）。
        # 只挂在**末项（当日）**：历史各日换手率无数据源，
        # 不得用当日值伪装成历史均值——scoring 侧按"有值才计入"求均值。
        try:
            from data import get_quote

            _q = get_quote(normalize_quote_code(market_index))
            _turnover = to_float(getattr(_q, "turnover", 0)) if _q else 0.0
        except Exception as exc:
            log_silent_fallback("analyzer._index_market_features", exc)
            _turnover = 0.0
        if _turnover > 0 and recent:
            recent[-1]["turnover"] = _turnover
        kline = None
        if len(closes) >= 20:
            kline = {
                "ma20": round(sum(closes[-20:]) / 20, 2),
                # compute_volume_ratio 只需最近 10 根，多备 5 根防缺失
                "volumes": volumes[-15:],
            }
        return recent, kline
    except Exception as e:
        log_silent_fallback("analyzer._index_market_features", e)
        logger.debug("指数K线获取失败，市场环境退化为单日判定: %s", e)
        return None, None


@dataclass
class TechnicalInput:
    """_compute_all 的参数封装。"""

    closes: list
    opens: list
    highs: list
    lows: list
    volumes: list
    records: list
    board: str
    quote: dict
    args: object = None


def _compute_all(inp: TechnicalInput):
    """计算所有技术指标。args 为 CLI 参数，用于控制可选模块。"""
    closes = inp.closes
    highs = inp.highs
    lows = inp.lows
    volumes = inp.volumes
    records = inp.records
    board = inp.board
    quote = inp.quote
    args = inp.args
    features = {}

    # M3: 统一过滤零值记录，确保 records（供形态/涨跌停/缠论/战法使用）
    # 与 _parse_records 解析出的 OHLCV 数组索引对齐
    records = filter_records(records)

    features["ma_system"] = ma_system(closes)
    features["macd"] = macd_full(closes)
    features["kdj"] = kdj_full(closes, highs, lows, board=board)
    features["bollinger"] = bollinger(closes, highs=highs, lows=lows) or {}
    features["rsi"] = rsi_features(
        closes,
        bars=records,
        code=quote.get("code", ""),
        board=board,
        is_st=is_st_name(quote.get("name", "")),
    )
    features["volume"] = volume_analysis(closes, volumes) or {}
    features["patterns"] = detect_candle_patterns(records)
    features["support_resistance"] = support_resistance(closes, highs, lows, features["ma_system"]) or {}
    features["box"] = box_detection(highs, lows, closes)
    # 突破检测：目标是现价下方最近的摆动高点（"突破前高"），
    # 而非 nearest_resistance（恒在现价上方，传入会导致突破分支不可达）。
    breakout_target = features["support_resistance"].get("breakout_target")
    features["breakout"] = breakout_check(closes, highs, volumes, breakout_target) if breakout_target else {}
    features["wave"] = wave_state(closes, highs, lows)
    features["limit_analysis"] = limit_analysis(records, board, quote)
    features["bamboo"] = bamboo_node(highs, lows, closes) or {}
    features["ma_stop_buy"] = ma_stop_buy(closes, highs, lows, features["ma_system"]) or {}

    # ── 可选增强模块（--classify 时启用）──
    do_classify = args and getattr(args, "classify", False)

    # 均线序列（供本土战法使用）— O(N) 增量计算
    mas = {f"ma{p}": incremental_ma(closes, p) for p in [5, 10, 20, 60]}

    # 本土战法（始终运行，计算成本低）
    try:
        from strategies.patterns import detect_all_local_patterns, PatternInput

        local_result = detect_all_local_patterns(
            PatternInput(
                records=records,
                closes=closes,
                highs=highs,
                lows=lows,
                volumes=volumes,
                mas=mas,
                code=quote.get("code", ""),
            )
        )
        features["local_patterns"] = local_result
    except Exception as exc:
        log_silent_fallback("analyzer._compute_all", exc)
        logger.debug("本土战法计算失败", exc_info=True)
        features["local_patterns"] = {
            "patterns": [],
            "summary": "本土战法计算失败",
            "count": 0,
        }

    # 个股分类（需要财务数据）
    fin_record = None
    if do_classify:
        try:
            from classifier import classify_stock

            try:
                from finance import fetch as fetch_finance

                fn_code = normalize_finance_code(quote.get("code", ""))
                fin_data = fetch_finance(fn_code)
                fin_record = fin_data[0] if fin_data else None
            except Exception as e:
                log_silent_fallback("analyzer._compute_all", e)
                logger.debug("财务数据获取失败: %s", e)
            features["classification"] = classify_stock(fin_record, quote, records)
        except Exception as e:
            log_silent_fallback("analyzer._compute_all", e)
            logger.debug("个股分类计算失败: %s", e)
            features["classification"] = {
                "type": "普通股",
                "confidence": "低",
                "reasons": ["分类计算失败"],
                "priority_indicators": [],
                "deprioritized": [],
            }

    # 缠论分析（需要较长K线历史）
    do_chan = do_classify and not (args and getattr(args, "no_chan", False))
    if do_chan and len(records) >= 30:
        try:
            from chan import chan_full_analysis

            features["chan_theory"] = chan_full_analysis(records)
        except Exception as e:
            log_silent_fallback("analyzer._compute_all", e)
            logger.debug("缠论计算失败: %s", e)
            features["chan_theory"] = {"valid": False, "error": "缠论计算失败"}
    else:
        features["chan_theory"] = {
            "valid": False,
            "error": "未启用" if not do_classify else "数据不足",
        }

    # 估值数据（供 signals.py 估值信号使用）
    pe = to_float(quote.get("pe"))
    pb = to_float(quote.get("pb"))
    # 行业识别：用于 PE 行业相对分位与估值评分
    try:
        from classifier import profile_stock

        industry = profile_stock(quote).get("industry", "默认")
    except Exception as e:
        log_silent_fallback("analyzer._compute_all", e)
        logger.debug("行业识别失败，使用默认行业: %s", e)
        industry = "默认"
    # PE 行业相对分位 — 统一实现（strategies.factors.score_utils.pe_percentile，
    # 与 stock_analysis.py 同源，修复双实现不一致：亏损股 85 vs 50）
    from strategies.factors.score_utils import pe_percentile

    pe_pct = pe_percentile(pe, industry)
    # PEG
    growth = to_float(quote.get("net_profit_yoy", 0))
    peg = (pe / growth) if (pe > 0 and growth > 0) else 0
    features["valuation"] = {
        "pe": pe,
        "pb": pb,
        "pe_percentile": round(pe_pct, 1),
        # 口径标签：本字段是"行业相对分位"，与行情接口可能给出的历史分位不是同一把尺子。
        # 两套口径同场出现时必须分别标注，不能拿同名字段互相印证（历史事故：估值底/顶结论打架）。
        "pe_percentile_caliber": "industry_relative",
        "peg": round(peg, 2),
    }
    # 估值因子评分（供 scoring.py composite_score 使用，与 stock_analysis.py 同源）。
    # 修复：原实现直接把 pe_pct 当评分，方向与"便宜=高分"相反（昂贵股反而得分更高），
    # 且与 stock_analysis.py 的 strategies.factors.valuation.valuation_score 不一致。
    try:
        from strategies.factors.valuation import valuation_score

        features["valuation_score"] = valuation_score(quote, fin_record or {}, industry)
    except Exception as e:
        log_silent_fallback("analyzer._compute_all", e)
        logger.debug("估值评分失败，使用中性 50: %s", e)
        features["valuation_score"] = 50

    # 市场环境
    if do_classify:
        market_index = getattr(args, "market_index", None)
        if market_index:
            try:
                idx_quotes = fetch_batch([normalize_quote_code(market_index)])
                idx_quote = idx_quotes[0] if idx_quotes else None
                recent_quotes, index_kline = _index_market_features(market_index)
                features["market_environment"] = detect_market_environment(
                    idx_quote, recent_quotes=recent_quotes, index_kline=index_kline
                )
            except Exception as e:
                log_silent_fallback("analyzer._compute_all", e)
                logger.debug("市场指数获取失败，使用默认检测: %s", e)
                features["market_environment"] = detect_market_environment()
        else:
            features["market_environment"] = detect_market_environment()
    else:
        features["market_environment"] = {
            "state": "震荡",
            "confidence": "低",
            "signals": ["未启用市场检测"],
            "weight_adjustments": _market_weight_adjustments("震荡"),
        }

    # 派别状态聚合（段子式"支撑位阵亡名单"）——纯增量，不改变任何既有字段。
    # 用 try 包裹：聚合依赖缺口/形态等可选计算，任何异常都不应影响主分析流程。
    try:
        from technical.factions import aggregate_factions

        _price = to_float(quote.get("price")) or (closes[-1] if closes else 0.0)
        features["factions"] = aggregate_factions(features, closes, inp.opens, highs, lows, _price)
    except Exception as exc:
        log_silent_fallback("analyzer._compute_all.factions", exc)
        logger.debug("派别状态聚合失败", exc_info=True)

    return features
