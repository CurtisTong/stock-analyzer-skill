#!/usr/bin/env python3
"""
A 股多因子选股器。
用法:
  screener.py                         # 内置核心标的池，均衡策略
  screener.py --sector 资源 --top 5
  screener.py --strategy growth_momentum --json
  screener.py --codes sh600989,sz000807,300476
  screener.py --full-market --top 10                  # 全市场模式
  screener.py --full-market --sector 创业板 --top 5   # 全市场创业板
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import normalize_quote_code
from common.cli_base import attach_disclaimer, create_parser, emit_error, handle_errors
from data.helpers import fetch_finance_first
from strategies import (
    STRATEGIES,  # noqa: F401 — re-export（向后兼容：测试通过 screener.STRATEGIES 访问）
    get_strategy,
    list_strategies,
    quality_score,  # noqa: F401 — re-export
    valuation_score,  # noqa: F401 — re-export
    momentum_score,  # noqa: F401 — re-export
    liquidity_score,  # noqa: F401 — re-export
    volatility_from_closes,  # noqa: F401 — re-export
    dividend_score,  # noqa: F401 — re-export
)
from strategies.thresholds import get_industry_threshold, load_industry_thresholds
from business.screening_service import (
    # 模块级函数（re-export 保持向后兼容）
    compute_features,
    compute_factor_parts,
    compute_weighted_score,
    normalize_factors_batch,
    build_result_row,
    analyze_code,
    analyze_code_phase1,
    load_universe,
    load_full_market_universe,
    pre_screen_quotes,
    apply_portfolio_constraints,
    run_screening,
    ScreeningService,
)
from business.screening_pipeline import CloseSnapshotUnavailableError
from data.helpers import prefetch_finance_all, prefetch_kline_all
from common.exceptions.silent_fallback import log_silent_fallback

# 向后兼容别名（原 screener 模块级函数名）
_prefetch_kline_all = prefetch_kline_all


def hard_filter(quote, fin, args):
    """硬过滤（薄包装，委托给 ScreeningService._hard_filter）。"""
    filters = {
        "min_amount": args.min_amount,
        "min_cap": args.min_cap,
        "exclude_loss": args.exclude_loss,
    }
    return ScreeningService()._hard_filter(quote, fin, filters)


def latest_finance(code):
    """获取最新财务数据（薄包装，委托给 data.helpers）。"""
    from common import normalize_finance_code

    return fetch_finance_first(normalize_finance_code(code))


def daily_features(code):
    """计算技术指标特征（薄包装，委托给 screening_service.compute_features）。"""
    return compute_features(code)


def volume_price_features(closes, volumes):
    """量价关系分析。"""
    from technical.volume import volume_analysis

    if len(closes) < 6 or len(volumes) < 6:
        return {"signal": 0, "desc": "数据不足"}
    result = volume_analysis(closes, volumes)
    if result is None:
        return {"signal": 0, "desc": "数据不足"}
    return {
        "signal": result.get("volume_price_signal", 0),
        "desc": result.get("volume_price", "量价中性"),
    }


# A1 方案 C：JSON 输出契约版本参数。append = 裸数组（v1 默认，`jq '.[]'` 兼容）；
# envelope = {data_quality, rows, disclaimer} 信封。v2 再翻转默认，先留灰度路径。
_JSON_CONTRACTS = ("append", "envelope")

_JSON_CONTRACT_CONFLICT_MSG = (
    "--json-envelope 与 --json-contract append 冲突：--json-envelope 等价于 "
    "--json-contract envelope，要裸数组请去掉 --json-envelope"
)


class _JsonContractAction(argparse.Action):
    """记录 ``--json-contract`` 是否被显式传入。

    默认值本身就是 ``append``，仅凭 args.json_contract 无法区分"用户显式写了
    append"与"用户没写、取默认值"；而 ``--json-envelope --json-contract append``
    必须报冲突，所以需要这个显式标记。标记只用于参数校验，不影响输出。
    """

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "json_contract_explicit", True)


def _cli_usage_error(parser, message: str) -> None:
    """参数组合错误出口：有 parser 时走 argparse.error（usage + exit 2）。

    ``_run_main`` 被单测/内嵌直接调用时可能没有 parser，退化为 stderr + exit 2，
    但退出码与"参数错误"口径保持一致。
    """
    if parser is not None:
        parser.error(message)  # argparse.error 内部 sys.exit(2)
    print(f"❌ {message}", file=sys.stderr, flush=True)
    sys.exit(2)


def _resolve_json_contract(args, parser=None) -> str:
    """决定 ``-j`` 输出形状的唯一判定入口（A1 方案 C）。

    返回 ``"append"``（裸数组，默认，v1 兼容）或 ``"envelope"``
    （``{data_quality, rows, disclaimer}`` 信封）。此前判定散落在
    ``--json-envelope`` 与各调用点，新增契约参数后统一收敛到这里，避免漂移。

    语义：
      - ``append``（默认）：裸数组，逐字节保持 v1 行为（含 `_validation_status`）；
      - ``envelope``：与旧 ``--json-envelope`` 完全一致；
      - ``--json-envelope``：等价 ``--json-contract envelope``；
      - 二者同时给出且矛盾（``--json-contract append`` + ``--json-envelope``）→ 参数错误；
      - ``--json-contract`` 只在 ``-j/--json`` 下有意义，非 JSON 模式显式传入 → 参数错误
        （与 ``--eval-end-date`` 未配 ``--walk-forward`` 的既有风格一致，不静默忽略）。
    """
    contract = getattr(args, "json_contract", "append") or "append"
    explicit = bool(getattr(args, "json_contract_explicit", False))

    if explicit and not getattr(args, "json_output", False):
        _cli_usage_error(parser, "--json-contract 仅用于 -j/--json 模式")

    if getattr(args, "json_envelope", False):
        if explicit and contract == "append":
            _cli_usage_error(parser, _JSON_CONTRACT_CONFLICT_MSG)
        return "envelope"

    return contract


def _emit_json_with_validation(
    rows: list,
    strategy: str,
    envelope: bool = False,
    data_warnings: list[str] | None = None,
    expected_codes: list[str] | None = None,
    domain_coverage: dict | None = None,
    universe_coverage: dict | None = None,
    factor_failures: dict | None = None,
    regime_source: dict | None = None,
) -> None:
    """JSON 模式下打印选股结果，每行 row 透传策略验证状态。

    每行 row 附加 `_validation_status`（in_sample / oos_verified / unknown）
    与 `_validation_note`（提示文本），让消费方区分 in_sample 拟合数字与
    外样本验证过的实盘表现。字段以 `_validation_` 前缀避免与业务字段
    冲突；下游可用 `jq '.[]._validation_status'` 直接聚合。

    验证元数据从 STRATEGY_VALIDATION 读取，不与权重 dict 混合——
    权重 dict 里的非 float 字段会污染 screening_service 的因子加权计算。
    """
    from strategies.registry import get_validation  # 函数内延迟导入，避免循环

    val = (
        get_validation(strategy)
        if strategy
        else {
            "validation_status": "unknown",
            "validation_note": "",
        }
    )
    status = val["validation_status"]
    note = val["validation_note"]
    enriched = []
    for row in rows:
        if isinstance(row, dict):
            row["_validation_status"] = status
            row["_validation_note"] = note
        enriched.append(row)

    # P0-4a：行情域按 rows 里 price 的缺失比例判 failed / degraded；
    # JSON 契约默认 append 仍输出裸数组（向后兼容），envelope 契约才包
    # {data_quality, rows}。形状由 _resolve_json_contract 统一判定后传 envelope 布尔。
    payload = _json_payload_for_rows(
        enriched,
        strategy,
        data_warnings=data_warnings,
        expected_codes=expected_codes,
        domain_coverage=domain_coverage,
        universe_coverage=universe_coverage,
        factor_failures=factor_failures,
        regime_source=regime_source,
    )
    if envelope:
        # §13.5 第 4 条：信封模式顶层带免责声明。默认裸数组模式保持
        # `jq '.[]'` 向后兼容，不给数组强塞字段（数组无"顶层键"概念）。
        print(json.dumps(attach_disclaimer(payload), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(enriched, ensure_ascii=False, indent=2))


def _json_payload_for_rows(
    rows: list,
    strategy: str,
    data_warnings: list[str] | None = None,
    expected_codes: list[str] | None = None,
    domain_coverage: dict | None = None,
    universe_coverage: dict | None = None,
    factor_failures: dict | None = None,
    regime_source: dict | None = None,
) -> dict:
    """按 rows 的报价缺失比例判 quote 域 failed / degraded，产出统一信封。

    ``data_warnings``（2026-11-30 review §15.5-2）：收盘后日 K 未刷新到收盘而被
    剔除的标的说明；非空时进信封顶层，盘中/非交易日不出现该键（向后兼容）。
    ``expected_codes``：请求侧/预期进入结果行的代码集合；传入后未返回或
    无有效价格的代码计入 missing_codes，防止 "40/44 只返回" 被渲染成
    "ok 40/40 只报价"。
    """
    from common import data_quality as dq

    extra: dict = {"strategy": strategy}
    if data_warnings:
        extra["data_warnings"] = list(data_warnings)
    if regime_source:
        extra["regime_source"] = dict(regime_source)
    payload = dq.envelope_rows(
        rows,
        extra=extra,
        codes=expected_codes,
        domain_coverage=domain_coverage,
        universe_coverage=universe_coverage,
        factor_failures=factor_failures,
    )
    if expected_codes is not None:
        # envelope_rows 传 codes 时会按请求顺序重排/清洗 rows；保持调用方
        # 已排序的原始行（含 rejected/_validation_* 字段）不变。
        payload["rows"] = list(rows)
    return payload


def _print_data_warnings(data_warnings: list[str] | None) -> None:
    """把数据未就绪告警打到 stderr（JSON 模式不污染 stdout 的纯 JSON）。"""
    for message in data_warnings or []:
        print(f"⚠️ {message}", file=sys.stderr, flush=True)


def _print_silent_fallback_summary(
    json_output: bool,
    *,
    child_stats: dict[str, int] | None = None,
    child_processes: int = 0,
) -> None:
    """v1.34.0: 跑批降级汇总——把逐条 warning 收敛成一行收尾摘要。

    逐条 ``log_silent_fallback`` 已在模块内按"可选依赖永久一次 / 真实故障 60s
    窗口"去重限速，但一次全市场筛选仍会散落多条，跑完没人知道一共降级几次。
    这里补一行总量（告警条数 / 故障处数 / 可选依赖种类 / 被抑制的重复次数）。

    v1.35.0: ``--analyze`` 的子进程通过 wire 协议上报各自统计，这里合并后统一打印，
    避免"父进程汇总看不见子进程降级"。

    JSON 模式走 stderr，不污染 stdout 的 JSON 信封。
    """
    from common.exceptions.silent_fallback import (
        format_silent_fallback_summary,
        merge_fallback_stats,
        silent_fallback_stats,
    )

    stats = merge_fallback_stats(silent_fallback_stats(), child_stats)
    message = format_silent_fallback_summary(stats, child_processes=child_processes)
    if not message:
        return
    print(message, file=sys.stderr if json_output else sys.stdout, flush=True)


def _fmt_factor(row: dict, key: str) -> str:
    """因子列格式化：因子不可得时值为 None（v1.24.0 复审修复——缺失不再伪装成 50）。"""
    v = row.get(key)
    if v is None:
        return "N/A"
    try:
        return f"{float(v):.1f}"
    except (TypeError, ValueError):
        return "N/A"


SCREENER_DISCLAIMER = "📜 本输出为量化研判参考，不构成投资建议，据此操作风险自负"


def _fmt_pe(value) -> str:
    """PE 安全展示：缺失（None）显示 '-'，避免 f-string 对 None 抛 TypeError。"""
    if value is None:
        return "-"
    text = str(value)
    return "-" if text.strip() in ("", "None", "nan") else text


def _print_validation_warning(strategy: str) -> None:
    """文本模式透出 OOS 验证状态（fail-silent）。

    此前 _validation_status 仅在 -j 模式存在，文档声称"用户看到
    in_sample 警告"但默认文本路径不可达（2026-11-02 审查）。
    """
    if not strategy:
        return
    try:
        from strategies.registry import get_validation

        val = get_validation(strategy)
    except Exception as exc:
        log_silent_fallback("screener._print_validation_warning", exc)
        return
    status = val.get("validation_status")
    if status == "oos_verified":
        return
    if status == "in_sample":
        print("⚠️ 验证状态: in_sample（权重未经样本外 OOS 验证，回测数字为拟合内表现，勿当实盘预期）")
    elif status == "unknown":
        print("⚠️ 验证状态: unknown（无 OOS 验证记录）")
    note = str(val.get("validation_note") or "")
    if note and status != "oos_verified":
        print(f"   {note[:110]}")


def render(rows, strategy, top, title=None, show_chip=True, show_sentiment=False):
    accepted = [r for r in rows if not r["rejected"]]
    rejected = [r for r in rows if r["rejected"]]
    accepted.sort(key=lambda r: r["score"], reverse=True)

    label = title or get_strategy(strategy)["label"]
    print(f"策略: {label} ({strategy})")
    print(f"入选: {len(accepted)} | 剔除: {len(rejected)}")
    _print_validation_warning(strategy)
    print()

    # ROE 格式化辅助：避免 str(x)[:6] 截断效果不可预测（v1.14.2 修复）
    def _fmt_roe(v):
        try:
            return f"{float(v):.1f}"
        except (TypeError, ValueError):
            return "N/A"

    # 情绪列格式化（v1.26）：缺失（不在涨停/炸板池）显示 "-"，与 0 分区分
    def _fmt_sentiment(row):
        v = row.get("sentiment")
        if v is None:
            return "-"
        try:
            return f"{float(v):.1f}"
        except (TypeError, ValueError):
            return "-"

    # 表头：根据 show_chip / show_sentiment 决定是否显示对应列
    if show_chip:
        header = "排名 | 代码 | 名称 | 行业 | 板块 | 总分 | 质量 | 估值 | 动量 | 流动 | 筹码 | PE | ROE | RSI | 20日% | 趋势 | 量价"
    else:
        header = "排名 | 代码 | 名称 | 行业 | 板块 | 总分 | 质量 | 估值 | 动量 | 流动性 | PE | ROE | RSI | 20日% | 趋势 | 量价"
    if show_sentiment:
        header += " | 情绪  "
    print(header)
    print("-" * len(header))
    for idx, r in enumerate(accepted[:top], 1):
        macd_icon = "↑" if r.get("macd_signal", 0) > 0 else "↓" if r.get("macd_signal", 0) < 0 else "→"
        if show_chip:
            from business.risk_warning import chip_emoji

            chip_val = r.get("chip")
            chip_display = f"{chip_emoji(chip_val)}{_fmt_factor(r, 'chip'):>3}"
            print(
                f"{idx:>2} | {r['code']:<8} | {r['name']:<8} | {r.get('industry', '默认'):<4} | {r['board']:<4} | "
                f"{r['score']:>5} | {_fmt_factor(r, 'quality'):>5} | {_fmt_factor(r, 'valuation'):>5} | "
                f"{_fmt_factor(r, 'momentum'):>5} | {_fmt_factor(r, 'liquidity'):>5} | {chip_display:>5} | {_fmt_pe(r.get('pe')):>6} | "
                f"{_fmt_roe(r['roe']):>5} | {r.get('rsi', 50):>4} | {r['ret20']:>5} | {r['trend']}{macd_icon} | {r.get('vol_price', '?')}"
                + (f" | {_fmt_sentiment(r):>5}" if show_sentiment else "")
                + "\n"
            )
        else:
            print(
                f"{idx:>2} | {r['code']:<8} | {r['name']:<8} | {r.get('industry', '默认'):<4} | {r['board']:<4} | "
                f"{r['score']:>5} | {_fmt_factor(r, 'quality'):>5} | {_fmt_factor(r, 'valuation'):>5} | "
                f"{_fmt_factor(r, 'momentum'):>5} | {_fmt_factor(r, 'liquidity'):>6} | {_fmt_pe(r.get('pe')):>6} | "
                f"{_fmt_roe(r['roe']):>5} | {r.get('rsi', 50):>4} | {r['ret20']:>5} | {r['trend']}{macd_icon} | {r.get('vol_price', '?')}"
                + (f" | {_fmt_sentiment(r):>5}" if show_sentiment else "")
                + "\n"
            )
        # 退潮板块高分标的加 ⚠️ 标记
        if r.get("sector_momentum_warning"):
            print(f"  ⚠️ {r['sector_momentum_warning']}")

    if rejected:
        print()
        print("剔除样本:")
        for r in rejected[:10]:
            print(f"- {r['code']} {r['name']}: {', '.join(r['rejected'])}")
    print(SCREENER_DISCLAIMER)


def render_brief(rows, strategy, top, title=None):
    """brief 模式：一句话结论 + 精简表格 + 操作建议（<500字）。"""
    accepted = [r for r in rows if not r["rejected"]]
    rejected = [r for r in rows if r["rejected"]]
    accepted.sort(key=lambda r: r["score"], reverse=True)

    label = title or get_strategy(strategy)["label"]
    top_rows = accepted[:top]
    # v1.x: 改为原始池大小，让"总输入"反映真实漏斗
    total = len(rows)

    # 一句话结论
    if not top_rows:
        print(f"策略 {label}: 无符合条件标的（候选池 {total} 只，剔除 {len(rejected)} 只）")
        print()
        print("可能原因:")
        print("  1. 股票池未初始化 → 运行 /screener init 或 /screener init default")
        print("  2. 筛选条件过严 → 尝试其他策略（如 balanced）或加 --board-strict")
        print("  3. 市场休市无数据 → 交易时段重试")
        # 列出剔除原因TOP3
        _print_reject_reasons(rejected)
        return
    best = top_rows[0]
    # v1.x: 三段式漏斗（候选池 → 硬过滤 → 显示 Top），让"总输入"反映真实漏斗
    print(
        f"策略 {label} | 📦 候选池 {total} → 硬过滤后 {len(accepted)} → 显示 Top {len(top_rows)} | "
        f"硬过滤剔除 {len(rejected)} | 首选 {best['code']} {best['name']} (评分 {best['score']})"
    )
    _print_validation_warning(strategy)
    _print_reject_reasons(rejected)

    # 精简表格（仅核心列）
    header = "排名 | 代码 | 名称 | 总分 | 质量 | 估值 | 动量 | 趋势"
    print(header)
    print("-" * len(header))
    for idx, r in enumerate(top_rows, 1):
        macd_icon = "↑" if r.get("macd_signal", 0) > 0 else "↓" if r.get("macd_signal", 0) < 0 else "→"
        print(
            f"{idx:>2} | {r['code']:<8} | {r['name']:<8} | "
            f"{r['score']:>5} | {_fmt_factor(r, 'quality'):>5} | {_fmt_factor(r, 'valuation'):>5} | "
            f"{_fmt_factor(r, 'momentum'):>5} | {r['trend']}{macd_icon}"
        )
        # 退潮板块高分标的加 ⚠️ 标记
        if r.get("sector_momentum_warning"):
            print(f"  ⚠️ {r['sector_momentum_warning']}")

    # 操作建议（基于分数分布的相对分层）
    scores = [r["score"] for r in top_rows]
    scores_sorted = sorted(scores)
    n = len(scores_sorted)
    p75 = scores_sorted[int(n * 0.75)] if n >= 4 else scores_sorted[-1]
    p50 = scores_sorted[int(n * 0.5)] if n >= 2 else scores_sorted[0]
    strong = [r for r in top_rows if r["score"] >= max(p75, 50)]
    watch = [r for r in top_rows if max(p50, 50) <= r["score"] < max(p75, 50)]
    if strong:
        names = ", ".join(f"{r['name']}" for r in strong[:3])
        print(f"→ 观察: {names}")
    if watch:
        names = ", ".join(f"{r['name']}" for r in watch[:3])
        print(f"→ 可观望: {names}")
    # 尾行免责（user-P0-4）：screener 输出常含仓位/止损类结论，必须带免责，
    # 与 stock.py 的 format_footer 免责行保持同一措辞。
    print(SCREENER_DISCLAIMER)


def _print_reject_reasons(rejected):
    """汇总硬过滤剔除原因 TOP3，让用户清楚为什么 N 只被砍掉。

    v1.x 改进：解决"请求 top10 却只输出 2"的用户疑惑。
    """
    if not rejected:
        return
    from collections import Counter

    counter: Counter = Counter()
    for r in rejected:
        # reasons 是 list[str]，每只股票的所有剔除原因
        for reason in r.get("rejected", []):
            # 归一化：去掉括号内的阈值差异，保留主因
            key = reason.split("(")[0].strip()
            counter[key] += 1
    top3 = counter.most_common(3)
    if top3:
        parts = " | ".join(f"{reason}({n}只)" for reason, n in top3)
        print(f"剔除原因TOP3: {parts}")


def _print_mainline_deviation_warning(rows, args):
    """主线偏离警告：候选覆盖今日涨幅前 3 板块不足时输出。

    v1.x 改进：解决 2026-08-08 growth_momentum 输出与今日成长主线偏离却无提示的问题。
    """
    import sys

    accepted = [r for r in rows if not r.get("rejected")]
    if not accepted:
        return
    try:
        from quote import get_quotes
        from sector_etf_strength import _load_sector_etfs
    except Exception as exc:
        log_silent_fallback("screener._print_mainline_deviation_warning", exc)
        return

    # 拉取全部板块 ETF 今日涨跌，按涨幅排序取 top 3
    try:
        etfs_meta = _load_sector_etfs()
        codes = [etf["code"] for etf in etfs_meta if etf.get("code")]
        if not codes:
            return
        quotes = get_quotes(codes)
        quotes_sorted = sorted(quotes, key=lambda q: q.change_pct, reverse=True)
        top3 = quotes_sorted[:3]
        top3_names = [q.name for q in top3 if q.change_pct > 0]
        if not top3_names:
            return

        # 计算候选覆盖：候选股票 industry/board 与 top3 板块名匹配
        accepted_industries = {r.get("industry", "") for r in accepted} | {r.get("board", "") for r in accepted}
        # 用板块 ETF name → 行业主题关键词做宽松匹配
        covered = 0
        for name in top3_names:
            for kw in (
                "医药",
                "半导体",
                "新能源",
                "光伏",
                "军工",
                "机器人",
                "AI",
                "PCB",
            ):
                if kw in name:
                    if any(kw in ai for ai in accepted_industries):
                        covered += 1
                        break

        if top3_names and covered < max(1, len(top3_names) // 2):
            print(
                f"⚠️ 主线偏离警告: 候选仅覆盖今日涨幅前{len(top3_names)}板块的 {covered}/{len(top3_names)} "
                f"({', '.join(top3_names)})，建议加 --sector 或关注主线龙头",
                file=sys.stderr,
            )
    except Exception as exc:
        log_silent_fallback("screener._print_mainline_deviation_warning", exc)
        # 网络异常不影响主输出
        return


def _build_parser():
    """构造 screener CLI 参数解析器（V2.1 提取便于单测复用）。"""
    parser = create_parser(description="A 股多因子选股器", add_help=False)
    from common.version import __version__

    parser.add_argument("-v", "--version", action="version", version=f"screener {__version__}")
    parser.add_argument("-h", "--help", action="help", help="显示帮助")
    parser.add_argument("--strategy", choices=list_strategies(), default="balanced")
    parser.add_argument("--sector", help="内置板块名称，支持模糊匹配")
    parser.add_argument("--codes", help="逗号分隔代码列表，优先于 --sector")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--min-amount", type=float, default=5000, help="最低成交额，单位万元")
    parser.add_argument("--min-cap", type=float, default=40, help="最低总市值，单位亿元")
    parser.add_argument("--exclude-loss", action="store_true", help="剔除 EPS<=0 标的")
    parser.add_argument("--no-constraints", action="store_true", help="禁用组合约束")
    parser.add_argument("--sector-cap", type=float, default=0.30, help="单板块最高占比")
    parser.add_argument(
        "--full-market",
        action="store_true",
        help="全市场模式，从 data/all_stocks.json 加载",
    )
    parser.add_argument(
        "--board-limit",
        type=int,
        default=0,
        help="全市场模式下每板块最多保留 N 只（0=不限制）",
    )
    parser.add_argument(
        "--exclude-board",
        default="北交所",
        help="排除指定板块（如 北交所,科创板），逗号分隔，默认排除北交所",
    )
    parser.add_argument(
        "--no-normalize",
        action="store_true",
        help="禁用因子截面归一化（保留 V1 原始评分）",
    )
    parser.add_argument(
        "--industry-neutral",
        action="store_true",
        help="行业中性化：因子在行业内做截面分位归一化（行业样本<5回退全样本；需启用归一化）",
    )
    parser.add_argument(
        "--no-regime",
        action="store_true",
        help="禁用市场状态 overlay（保留 V1 固定权重）",
    )
    parser.add_argument(
        "--from-close-snapshot",
        action="store_true",
        help="读取同日 close_snapshot.json 复用 15:05 regime 口径（缺失/过期/日期不符 exit 2）",
    )
    parser.add_argument(
        "--close-snapshot",
        default=None,
        help="close_snapshot.json 路径（默认 scripts/data/close_snapshot.json；仅用于 --from-close-snapshot）",
    )
    parser.add_argument(
        "--no-chip",
        action="store_true",
        help="禁用筹码因子（chip）评分",
    )
    parser.add_argument(
        "--show-sentiment",
        action="store_true",
        help="输出情绪列（v1.26 阶段 1：情绪因子权重为 0，仅作参考列，不影响评分与排名）",
    )
    parser.add_argument(
        "--no-macro",
        action="store_true",
        help="禁用宏观安全垫检查",
    )
    parser.add_argument(
        "--snapshot",
        action="store_true",
        help="保存本次筛选快照到 data/snapshots/（review#16）",
    )
    parser.add_argument(
        "--two-stage",
        action="store_true",
        help="两阶段管线：Phase 1 无 K 线初筛 → Phase 2 仅对 Top N×3 拉 K 线精排",
    )
    parser.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        help="静默模式：禁用进度条输出（仅保留最终结果）",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="完整模式：17 列因子详情（--no-chip 为 16 列；默认为精简模式）",
    )
    # v1.x: 板块模式默认放宽容差，避免主题池 20 只被砍剩 2 只；
    # 用 --board-strict 显式恢复原阈值（全量过滤）。
    parser.add_argument(
        "--board-strict",
        dest="board_strict",
        action="store_true",
        default=False,
        help="板块模式启用严格硬过滤（默认放宽松；--no-board-strict 等价默认行为）",
    )
    parser.add_argument(
        "--no-board-strict",
        dest="board_strict",
        action="store_false",
        help="板块模式放宽硬过滤（默认行为）",
    )
    # v1.20.1: 整体任务级超时（watchdog 兜底）
    # v1.21.0 板块退潮过滤（个股行业映射到行业 ETF，近 5 日跌幅 >5% 剔除）
    parser.add_argument(
        "--exclude-sector-momentum",
        action="store_true",
        help="剔除近 5 日板块 ETF 跌幅超阈值（5%%）的退潮板块标的（否则仅加 sector_momentum_warning 标记）",
    )
    # A1 方案 C：JSON 契约版本参数（默认 append=现状裸数组），为 v2 翻转默认留灰度路径。
    # --json-envelope 保留为等价简写（= --json-contract envelope）；二者矛盾时报参数错误。
    parser.set_defaults(json_contract_explicit=False)
    parser.add_argument(
        "--json-contract",
        choices=_JSON_CONTRACTS,
        default="append",
        action=_JsonContractAction,
        help="JSON 输出契约：append=裸数组（默认，jq '.[]' 兼容）、envelope={data_quality, rows} 信封；v2 将翻转默认",
    )
    parser.add_argument(
        "--json-envelope",
        action="store_true",
        help="JSON 输出加 {data_quality, rows} 信封（等价 --json-contract envelope；默认裸数组，向后兼容）",
    )
    parser.add_argument(
        "--deadline",
        type=float,
        default=None,
        help="整体任务超时秒数（默认 1800s，也可由环境变量 STOCK_SCREENER_DEADLINE 设置）",
    )
    # v1.21.1: 一键深度分析（SKILL.md 声明恢复）——筛选完成后对 Top N 候选
    # 逐一执行 /stock 五层分析（复用 stock.py 完整流程）
    parser.add_argument(
        "--analyze",
        action="store_true",
        help="筛选完成后对 Top N 候选逐一执行五层深度分析（调 scripts/stock.py）",
    )
    parser.add_argument(
        "--analyze-top",
        type=int,
        default=3,
        help="--analyze 的候选数量（默认 3）",
    )
    return parser


def _default_progress_callback(event, payload, *, file=None):
    """默认 callback：把业务事件转 print（保持原 CLI 输出等价）。

    Args:
        file: 输出流。JSON 模式下传 sys.stderr，进度不污染 stdout 的 JSON。
    """

    def _p(*a, **k):
        k.setdefault("file", file)
        print(*a, **k)

    if event == "init":
        # empty_universe
        if payload.get("halted"):
            reason = payload.get("reason", "")
            if reason == "empty_universe":
                _p("❌ 股票池为空，无法选股。")
                _p()
                _p("请先初始化股票池:")
                _p("  /screener init          # 联网获取最新数据")
                _p("  /screener init default  # 使用预置数据（离线可用）")
            elif reason == "macro_red":
                _p("⚠️ 系统性风险，暂停选股", flush=True)
            return
        # market_regime
        regime = payload.get("regime")
        if regime:
            _p(f"📊 市场状态: {regime.label} ({regime.value})", flush=True)
            # 明确告知用户 overlay 已应用/未应用，避免策略语义被静默改变
            if getattr(payload, "_no_regime", False):
                _p("⚙️ regime overlay 已禁用（使用固定权重）", flush=True)
            else:
                _p(
                    f"⚡ 已应用 {regime.label} regime overlay（--no-regime 可禁用）",
                    flush=True,
                )
        # macro
        macro_msg = payload.get("macro_msg")
        if macro_msg:
            _p(macro_msg, flush=True)
    elif event == "data_prefetch":
        # 后续: 数据预取阶段进度提示（quote/finance 是 full_market 慢/卡的主战场）
        stage = payload.get("stage")
        if stage == "quote":
            _p(
                f"📡 拉取行情 {payload.get('count', '?')} 只（全市场）...",
                flush=True,
            )
        elif stage == "prescreen":
            _p(
                f"🔍 行情预筛完成: {payload.get('count', '?')} 只，进入财务阶段",
                flush=True,
            )
        elif stage == "finance":
            _p(
                f"📊 拉取财务 Top {payload.get('count', '?')} 只" f"（可能 1-8min；数据源挂起时由 watchdog 兜底）...",
                flush=True,
            )
        elif stage == "parallel":
            _p(
                f"📡 并行拉取行情+财务（{payload.get('count', '?')} 只）...",
                flush=True,
            )
        elif stage == "done":
            _p(
                f"✅ 数据预取完成 {payload.get('elapsed', 0):.1f}s",
                flush=True,
            )
    elif event == "phase1":
        _p(
            f"⚡ Phase 1: {payload['count_in']} 只 → Top {payload['count_out']} 只 " f"({payload['elapsed']:.2f}s)",
            flush=True,
        )
    elif event == "phase2":
        _p(
            f"🎯 Phase 2: {payload['count']} 只精排 ({payload['elapsed']:.2f}s)",
            flush=True,
        )
        saved = payload.get("saved_kline", 0)
        if saved:
            _p(
                f"✅ 两阶段管线完成: {payload['total']:.2f}s " f"(节省 K 线 {saved} 只)",
                flush=True,
            )
    elif event == "snapshot":
        _p(f"📸 快照已保存: {payload['path']}", flush=True)


def _run_deep_analysis(rows: list, args) -> tuple[dict[str, int] | None, int]:
    """对筛选结果 Top N 逐一执行五层深度分析（调 scripts/stock.py）。

    JSON 模式的分析输出走 stderr（不污染 stdout 的 JSON）；每只失败不中断整体。

    v1.35.0: 子进程会通过 ``FALLBACK_WIRE_ENV`` 上报自身的降级统计，这里解析后
    汇总返回，由父进程统一打印——此前子进程的降级对父进程汇总完全不可见。

    Returns:
        (子进程降级统计合计, 实际跑完的子进程数)；没有可分析标的时返回 (None, 0)。
    """
    import subprocess

    from common.exceptions.silent_fallback import (
        FALLBACK_WIRE_ENV,
        merge_fallback_stats,
        parse_fallback_stats_wire,
    )

    top_n = getattr(args, "analyze_top", 3)
    accepted = [r for r in rows if isinstance(r, dict) and not r.get("rejected")]
    codes = [r.get("code", "") for r in accepted[:top_n] if r.get("code")]
    if not codes:
        return None, 0
    target = sys.stderr if args.json_output else sys.stdout
    print(f"\n🔍 一键深度分析 Top {len(codes)}（--analyze）", file=target, flush=True)
    repo_root = Path(__file__).resolve().parent.parent
    stock_script = repo_root / "scripts" / "stock.py"
    child_env = {**os.environ, FALLBACK_WIRE_ENV: "1"}
    child_stats: dict[str, int] | None = None
    child_processes = 0
    for i, code in enumerate(codes, 1):
        print(f"\n=== [{i}/{len(codes)}] {code} 五层分析 ===", file=target, flush=True)
        try:
            proc = subprocess.run(
                [sys.executable, str(stock_script), code],
                cwd=repo_root,
                capture_output=True,
                text=True,
                timeout=300,
                env=child_env,
            )
            child_processes += 1
            out = proc.stdout.strip()
            if out:
                print(out, file=target, flush=True)
            parsed, cleaned_stderr = parse_fallback_stats_wire(proc.stderr or "")
            if parsed:
                child_stats = merge_fallback_stats(child_stats, parsed)
            if cleaned_stderr.strip() and not args.json_output:
                print(cleaned_stderr.strip(), file=target, flush=True)
        except subprocess.TimeoutExpired:
            print(f"⏱ {code} 分析超时（300s），跳过", file=target, flush=True)
        except Exception as e:  # noqa: BLE001
            log_silent_fallback("screener._run_deep_analysis", e)
            print(f"⚠️ {code} 分析失败: {e}", file=target, flush=True)
    return child_stats, child_processes


def _run_main(args, parser=None):
    """main() 核心逻辑（瘦身后：callback + 调用 run_screening + 输出分发）。

    Args:
        args: argparse 解析结果
        parser: 可选，仅用于把参数组合错误渲染成 argparse 风格的 usage + exit 2；
            内嵌/单测直接调用时可省略（此时 stderr + exit 2）。
    """
    # A1 方案 C：JSON 契约（append=裸数组默认 / envelope=信封）的唯一判定入口。
    # 参数组合错误必须在触网/起 watchdog 之前收敛，避免"跑完才报参数错"。
    json_contract = _resolve_json_contract(args, parser)
    envelope = json_contract == "envelope"
    if getattr(args, "close_snapshot", None) and not getattr(args, "from_close_snapshot", False):
        _cli_usage_error(parser, "--close-snapshot 仅用于 --from-close-snapshot")
    if getattr(args, "from_close_snapshot", False) and getattr(args, "no_regime", False):
        _cli_usage_error(parser, "--from-close-snapshot 与 --no-regime 不能同时使用")
    # 进度输出策略：--quiet 全静默；JSON 模式进度走 stderr（不污染 stdout 的 JSON）；
    # 正常模式走 stdout（保持原 CLI 输出等价）
    quiet = getattr(args, "quiet", False)
    if quiet:

        def _noop(event, payload):
            return None

        callback = _noop
    elif args.json_output:
        from functools import partial

        callback = partial(_default_progress_callback, file=sys.stderr)
    else:
        callback = _default_progress_callback

    # v1.20.1: watchdog 整体任务超时（akshare 永久挂起兜底）
    from common.screener_watchdog import start_watchdog
    from common.exceptions import ScreenerTimeoutError

    deadline_sec = getattr(args, "deadline", None)
    wd = start_watchdog(deadline_sec)
    rows_partial: list = []
    halted = True  # 默认 halted=True, 成功路径覆盖为 False
    data_warnings: list = []  # §15.5-2：收盘后日 K 未刷新到收盘而被剔除的标的
    expected_codes: list | None = None
    domain_coverage: dict | None = None
    universe_coverage: dict | None = None
    factor_failures: dict | None = None
    regime_source: dict | None = None

    try:
        with wd:
            result = run_screening(args, progress_callback=callback)
        # 任务在 deadline 内完成 → 正常路径
        halted = bool(result.get("halted", False))
        rows_partial = result.get("rows") or []
        data_warnings = list(result.get("data_warnings") or [])
        expected_codes = result.get("expected_codes")
        domain_coverage = result.get("domain_coverage")
        universe_coverage = result.get("universe_coverage")
        factor_failures = result.get("factor_failures")
        regime_source = result.get("regime_source")
        halted_reason = result.get("halted_reason") or "macro_red"
    except CloseSnapshotUnavailableError as exc:
        emit_error(str(exc), getattr(args, "json_output", False), code="data_not_ready", exit_code=2)
        return
    except KeyboardInterrupt:
        # 用户真按了 Ctrl+C
        print("\n⏹ 已中断", file=sys.stderr)
        sys.exit(130)
        return
    except SystemExit as exc:
        # load_universe 等前置检查以 SystemExit 报错；JSON 模式必须转成合法错误 JSON。
        code_value = exc.code
        if code_value in (None, 0):
            raise
        message = str(code_value) if not isinstance(code_value, int) else "选股前置检查失败"
        emit_error(message, getattr(args, "json_output", False), code="invalid_input", exit_code=1)
        return
    except ScreenerTimeoutError:
        # 防御性兜底：watchdog 超时实际走 os._exit(2)（阻塞调用无法中断），
        # 此分支仅在业务代码主动抛 ScreenerTimeoutError 时可达（当前无调用方）
        print(
            f"\n⚠️ 任务超时（deadline={wd.deadline_sec:.0f}s, "
            f"elapsed={wd.elapsed_sec:.1f}s），"
            f"已返回 {len(rows_partial)} 条部分结果。",
            file=sys.stderr,
            flush=True,
        )
        # v1.34.0: 软超时路径同样结算降级汇总（硬超时走 watchdog 内的同款输出）
        _print_silent_fallback_summary(True)
        if args.json_output:
            _emit_json_with_validation(
                rows_partial,
                args.strategy,
                envelope=envelope,
                data_warnings=data_warnings,
                regime_source=regime_source,
            )
        sys.exit(2)
        return  # unreachable but for type-checker

    if halted:
        # 宏观 RED 主动暂停：文本模式保持原行为（静默返回，进度里已提示"暂停选股"）；
        # JSON 模式不能输出裸 `[]` + exit 0 —— 消费方（调度/LLM）无法区分
        # "宏观风控未执行" 与 "跑完但没选到"，是 P1-21 契约的漏网分支
        # （2026-12-02 第八轮：宏观 RED 时该子进程用例 rc0 + stdout=[] 暴露）。
        if not args.json_output:
            return
        if halted_reason == "empty_universe":
            emit_error(
                "股票池为空：请先运行 /screener init 或 /screener init default",
                True,
                code="no_data",
                exit_code=1,
            )
        emit_error(
            "宏观系统性风险（RED），本次选股未执行（可加 --no-macro 跳过宏观闸门或稍后重试）",
            True,
            code="halted_by_risk",
            exit_code=2,
        )

    rows = rows_partial
    # 数据未就绪告警：JSON 模式走 stderr（不污染纯 JSON），文本模式同样先提示
    _print_data_warnings(data_warnings)

    # P1-21（2026-11-30 审查）：无数据/全部失败不得 rc0 假绿。
    # 空结果此前在 -j 下输出裸 `[]` + exit 0，调度/LLM 无法区分
    # "跑完了没选到" 与 "根本没跑成"（无限代码/取数全失败）。
    # 宏观 RED 主动暂停（halted）属于合法业务结论，保留原行为。
    if not rows and not halted:
        emit_error(
            "选股结果为空：股票池无效、全部标的取数失败或已被过滤（可用 --codes 指定有效代码）",
            args.json_output,
            code="no_data",
        )

    if args.json_output:
        _emit_json_with_validation(
            rows,
            args.strategy,
            envelope=envelope,
            data_warnings=data_warnings,
            expected_codes=expected_codes,
            domain_coverage=domain_coverage,
            universe_coverage=universe_coverage,
            factor_failures=factor_failures,
            regime_source=regime_source,
        )
    else:
        from common import data_quality as dq

        # P0-4a：数据完整性首行固定在任何标题与结论之前（与 --json-envelope 同口径）
        print(
            dq.render_header(
                _json_payload_for_rows(
                    rows,
                    args.strategy,
                    data_warnings=data_warnings,
                    expected_codes=expected_codes,
                    domain_coverage=domain_coverage,
                    universe_coverage=universe_coverage,
                    factor_failures=factor_failures,
                    regime_source=regime_source,
                )["data_quality"]
            )
        )
        if regime_source:
            print(
                "📊 市场状态口径: close_snapshot"
                f" target_date={regime_source.get('target_date', '')}"
                f" captured_at={regime_source.get('captured_at', '')}"
                f" snapshot={regime_source.get('snapshot_regime', '')}"
                f" -> mapped={regime_source.get('mapped_regime', '')}"
                f" confidence={regime_source.get('snapshot_regime_confidence', '')}"
                f" degraded={regime_source.get('snapshot_degraded_fields') or []}"
            )
        title = None
        if args.full_market:
            title = f"全市场筛选（{args.sector}）" if args.sector else "全市场筛选"
        # v1.x: 在输出前计算主线偏离警告（覆盖今日涨幅前 3 板块不足时提示）
        _print_mainline_deviation_warning(rows, args)
        if args.full:
            show_chip = not getattr(args, "no_chip", False)
            show_sentiment = getattr(args, "show_sentiment", False)
            render(
                rows,
                args.strategy,
                args.top,
                title=title,
                show_chip=show_chip,
                show_sentiment=show_sentiment,
            )
        else:
            render_brief(rows, args.strategy, args.top, title=title)

    # v1.21.1: --analyze 一键深度分析——对 Top N 候选逐一执行五层分析
    child_stats: dict[str, int] | None = None
    child_processes = 0
    if getattr(args, "analyze", False) and rows:
        child_stats, child_processes = _run_deep_analysis(rows, args)

    # v1.35.0: 跑批降级汇总放在 --analyze 之后结算，合并子进程 wire 上报的统计
    _print_silent_fallback_summary(
        args.json_output,
        child_stats=child_stats,
        child_processes=child_processes,
    )


def main():
    """CLI 入口：解析参数 + 委托 _run_main。"""
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()
    parser = _build_parser()
    args = parser.parse_args()
    _run_main(args, parser)


if __name__ == "__main__":
    # 全市场模式下并发抓取大量财务数据，akshare/urllib 无超时会因代理
    # 连接挂起（CLOSE_WAIT）导致永久卡死。设全局 socket 超时作为安全网：
    # 单条请求 15s 仍无响应则抛 TimeoutError，由 prefetch 的异常处理置空跳过。
    import os as _os
    import socket as _socket

    # 禁用代理：urllib 会读取系统代理（如 localhost:7897 的 Clash），
    # 代理连接失效时 akshare 请求会挂起。设 NO_PROXY=* 让请求直连。
    _os.environ["NO_PROXY"] = "*"
    _os.environ["no_proxy"] = "*"
    _socket.setdefaulttimeout(15)
    with handle_errors():
        main()
