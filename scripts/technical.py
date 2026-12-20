#!/usr/bin/env python3
"""
兼容入口：import technical 包后转发 CLI。
用法:
  technical.py sh600989                    # 完整技术分析报告
  technical.py sh600989 --quick            # 快速摘要
  technical.py sh600989 --scale 60         # 60分钟K线
  technical.py sh600989 -j                 # JSON 输出
  technical.py sh600989 --quick -j         # JSON 快速摘要
  technical.py sh600989 --classify         # 含个股分类+缠论+本土战法+市场自适应
  technical.py sh600989 --classify --no-chan  # 跳过缠论
"""

import argparse
import json
import logging
import os
import sys
from dataclasses import dataclass
from datetime import datetime

logger = logging.getLogger(__name__)

# 项目根（experts/*.py 包位于仓库根，--classify 的市场环境判定会导入它）
# 与 market_breadth.py/backtest.py/portfolio_web.py 保持一致的 sys.path 口径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common.cli_base import attach_disclaimer, create_parser, emit_error, handle_errors
from common.kline_quality import check_daily_kline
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
from technical.rsi import rsi_features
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
from technical.factions import support_broken
from technical.moving_average import incremental_ma

from technical.analyzer import TechnicalInput, _compute_all
from technical.core import stale_trading_days


def _kline_field(records, key: str, default: str = "") -> str:
    """从 kline.fetch() 返回的 dict 列表里取字段（兼容 dict / KlineBar）。"""
    if not records:
        return default
    first = records[0]
    if isinstance(first, dict):
        return str(first.get(key) or default)
    return str(getattr(first, key, default) or default)


def _build_kline_quality(records, scale: int = 240, *, valid_count: int | None = None) -> dict:
    """日线逐根检查，分钟线允许同日多根，沿用原有判定。"""
    source = _kline_field(records, "source")
    if scale == 240:
        return {"source": source, **check_daily_kline(records, valid_count=valid_count)}

    adjust = _kline_field(records, "adjust")
    degraded: list[str] = []
    if adjust in ("none", "raw"):
        degraded.append("raw_adjust")
    elif adjust in ("", "unknown"):
        degraded.append("unknown_adjust")
    # 注意：K 线按时间升序返回，陈旧度看**最后一根**（最新），不能用 records[0]（最旧）。
    data_date = ""
    if records:
        last = records[-1]
        data_date = str(last.get("day") if isinstance(last, dict) else getattr(last, "day", "")) or ""
    stale_days = stale_trading_days(data_date) if data_date else 0
    if stale_days and stale_days > 3:
        degraded.append("stale")
    return {
        "source": source,
        "adjust": adjust or "unknown",
        "count": len(records),
        "degraded": degraded,
        "stale_days": stale_days,
    }


def main():
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    parser = create_parser(description="A 股纯技术分析")
    parser.add_argument("code", help="证券代码，如 sh600989")
    parser.add_argument(
        "--scale",
        "-s",
        type=int,
        default=240,
        help="K线周期: 240=日K, 60=60分钟, 30=30分钟, 15=15分钟, 5=5分钟",
    )
    parser.add_argument("--quick", "-q", action="store_true", help="快速摘要模式")
    parser.add_argument("--datalen", type=int, default=250, help="K线数量（默认250）")
    parser.add_argument("--classify", action="store_true", help="启用个股分类+缠论+本土战法+市场自适应")
    parser.add_argument("--no-chan", action="store_true", help="跳过缠论分析（仅与 --classify 配合）")
    parser.add_argument(
        "--market-index",
        type=str,
        default=None,
        help="市场环境参考指数（默认无，如 sh000001）",
    )
    parser.add_argument(
        "--chip",
        action="store_true",
        help="附加成本分布（筹码）：获利盘/套牢盘、主密集区、上方抛压（需额外取不复权 K 线）",
    )
    args = parser.parse_args()

    code = normalize_quote_code(args.code)
    board = board_type(code)

    # 获取数据
    # 2026-11-30 审查 §13.5 第 1 条：失败/无数据必须走 emit_error —— JSON 模式给
    # 合法 JSON（含 error/error_code）+ exit 1，不能空 stdout + sys.exit 中文串；
    # 文本模式行为保持原样（stderr 提示 + exit 1）。异常路径只在 JSON 模式收口，
    # 文本模式仍冒原始 traceback（与修复前一致）。
    try:
        records = fetch_kline(code, args.scale, args.datalen)
    except Exception as e:
        logger.warning("K 线获取失败: %s", e)
        if args.json_output:
            emit_error(f"K 线获取失败: {e}", True, code="compute_failed")
        raise
    if not records:
        emit_error(f"无法获取 {code} 的 K 线数据", args.json_output, code="no_data")

    try:
        quotes = fetch_batch([code])
    except Exception as e:
        logger.warning("实时行情获取失败: %s", e)
        if args.json_output:
            emit_error(f"实时行情获取失败: {e}", True, code="compute_failed")
        raise
    quote = quotes[0] if quotes else {}
    if not quote:
        emit_error(f"无法获取 {code} 的实时行情", args.json_output, code="no_data")

    # 保留原始序列，避免量价过滤掩盖末根复权或日期异常。
    raw_records = records
    closes, opens, highs, lows, volumes = _parse_records(records)
    if len(closes) != len(records):
        records = filter_records(records)
    if len(closes) < 10:
        emit_error(
            f"{code} K 线数据不足（需≥10根，当前{len(closes)}）",
            args.json_output,
            code="no_data",
        )

    kline_quality = _build_kline_quality(
        raw_records if args.scale == 240 else records, args.scale, valid_count=len(records)
    )

    features = {}
    score = None
    if not kline_quality["degraded"]:
        features = _compute_all(
            TechnicalInput(
                closes=closes,
                opens=opens,
                highs=highs,
                lows=lows,
                volumes=volumes,
                records=records,
                board=board,
                quote=quote,
                args=args,
            )
        )
        stock_type = "普通股"
        market_state = None
        if args.classify:
            classification = features.get("classification") or {}
            stock_type = classification.get("type", "普通股")
            market_env = features.get("market_environment") or {}
            market_state = market_env.get("state")
        score = composite_score(features, stock_type=stock_type, market_state=market_state)

    # 成本分布（筹码）——opt-in，需额外取不复权 K 线，故默认不算
    if args.chip and not kline_quality["degraded"]:
        from data.chip_dist import get_chip_distribution

        chip, chip_meta = get_chip_distribution(code)
        if chip is not None:
            features["chip_distribution"] = {**chip, "meta": chip_meta}
        else:
            features["chip_distribution"] = {"error": chip_meta.get("error", "不可用"), "meta": chip_meta}

    # 元数据
    price_num = to_float(quote.get("price"))
    data_date = kline_quality.get("last_day", records[-1].get("day", ""))
    meta = {
        "code": code,
        "name": quote.get("name", ""),
        "price": quote.get("price", "-"),
        "price_num": price_num,
        "change_pct": quote.get("change_pct", "-"),
        "board": board,
        "scale": args.scale,
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M"),
        # 数据时间戳与新鲜度（SKILL guardrail：stale >3 交易日必须警告）
        "data_date": data_date,
        "data_stale_days": kline_quality["stale_days"],
        # 2026-11-30 review §6.4 P1-17：K 线口径必须自证，供 JSON/文本消费方审计。
        "kline_source": kline_quality["source"],
        "kline_adjust": kline_quality["adjust"],
        "kline_count": len(records),
        "kline_degraded": kline_quality["degraded"],
    }
    if args.scale == 240:
        meta["kline_quality"] = kline_quality

    # 查找止损位 + 破位检测
    # 若 nearest_support >= 现价，表明股价已跌破该支撑（破位），止损位已失效。
    # 此时 stop_loss_pct 为负值，breakdown=True 供 JSON 输出和下游消费。
    sr = features.get("support_resistance", {})
    nearest_support = sr.get("nearest_support")
    if nearest_support and price_num > 0:
        stop_pct = round((price_num - nearest_support) / price_num * 100, 1)
        features["stop_loss_pct"] = stop_pct
        features["breakdown"] = support_broken(nearest_support, price_num)

    from common import data_quality as dq

    failed, degraded = dq.quote_flags([quote])
    if kline_quality["degraded"]:
        degraded += ("kline",)
    elif not features:
        failed += ("kline",)
    output = dq.envelope(
        {"meta": meta, "score": score},
        required=("quote", "kline"),
        failed=failed,
        degraded=degraded,
        # K 线本身通过复权/新鲜度/完整度校验时，备用源故障切换只披露不拦截结论。
        validated_fallback=("kline",) if "kline" not in failed + degraded else (),
        reported_sources={"quote": str(quote.get("source") or ""), "kline": kline_quality["source"]},
        conclusion_keys=("score",),
        code=code,
    )
    quality = output["data_quality"]
    if "quote" in quality["missing_domains"]:
        meta.update(price=None, price_num=None, change_pct=None)
    if args.json_output:
        feature_keys = {
            "ma_system",
            "macd",
            "kdj",
            "bollinger",
            "rsi",
            "volume",
            "patterns",
            "support_resistance",
            "factions",
            "box",
            "breakout",
            "wave",
            "limit_analysis",
            "bamboo",
            "ma_stop_buy",
            "stop_loss_pct",
            "breakdown",
            "chip_distribution",
        }
        if args.classify:
            feature_keys.update(
                {
                    "classification",
                    "chan_theory",
                    "local_patterns",
                    "market_environment",
                }
            )
        output["features"] = (
            {k: v for k, v in features.items() if k in feature_keys} if quality["conclusions_allowed"] else {}
        )
        # §13.5 第 4 条：JSON 顶层统一带免责声明（合规口径由输出层承载）。
        output = attach_disclaimer(output)
        print(json.dumps(output, ensure_ascii=False, indent=2, default=str))
        return

    print(dq.render_header(quality))
    if not quality["conclusions_allowed"]:
        age = meta["data_stale_days"]
        elapsed = f"，已过 {age} 个交易日" if age is not None else ""
        print(f"{meta['name']} ({code})，K线日期 {data_date or '未知'}{elapsed}。")
        if kline_quality.get("reason"):
            print(kline_quality["reason"])
        elif age is not None and age > 3:
            print("K线已过期，请核对数据源。")
        print("数据不完整，暂停技术判断。纯技术视角，不构成投资建议。")
    elif args.quick:
        print(render_quick(features, score, meta))
    else:
        print(render_report(features, score, {}, meta))


if __name__ == "__main__":
    main()
