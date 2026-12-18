#!/usr/bin/env python3
"""
确定性估值计算与校验（DCF / 三情景 / 敏感性 / 杜邦）。

用法:
  python3 scripts/valuation.py sh600989 -j
  python3 scripts/valuation.py sh600989 --discount-rate-pct 9 --terminal-growth-pct 2.5 -j
  python3 scripts/valuation.py --input valuation.json -j
  python3 scripts/valuation.py --input finance.json --price 20 --code sh600989 -j
  cat data.json | python3 scripts/valuation.py --input - -j --strict

两种输入模式:
  1) 直接传股票代码：取实时行情（最新价）+ 财务记录，离线可复现部分由算子完成；
  2) --input JSON：{"price": 20.0, "industry": "消费", "growth_rate_pct": 12, "finance": {...}}
     或 finance.py --json-envelope 输出（records 按代码索引，可配 --code），
     或财务记录数组（配 --price，默认取 --period-index 0）。
所有数值由策略/估值算子计算并校验，不手算。
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common.cli_base import create_parser, handle_errors
from common.exceptions import BusinessError
from common.utils import normalize_finance_code, normalize_quote_code


def _read_payload(path: str):
    try:
        if path == "-":
            text = sys.stdin.read()
        else:
            text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise BusinessError(f"无法读取输入文件 {path}: {exc}") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise BusinessError(f"输入 JSON 解析失败: {exc}") from exc


def _normalized_lookup(mapping: dict, target: str | None):
    """按归一化代码查找 records / finance_meta 键（东财大写 SH600989 与 sh600989 等价）。"""
    if target is None or not isinstance(mapping, dict):
        return None
    try:
        wanted = normalize_finance_code(target)
    except Exception:
        wanted = target.upper()
    for key in mapping:
        try:
            if normalize_finance_code(key) == wanted:
                return key
        except Exception:
            continue
    return None


_META_KEYS = (
    "price",
    "industry",
    "growth_rate_pct",
    "discount_rate_pct",
    "terminal_growth_pct",
    "cycle_position",
)


def _pick_finance(payload, code: str | None, period_index: int) -> tuple[dict, dict, str | None]:
    """从输入中提取财务记录与附带元数据；返回 (finance_record, payload_meta, target_code)。"""
    if isinstance(payload, list):
        if not payload:
            raise BusinessError("财务记录列表为空")
        if period_index < 0 or period_index >= len(payload):
            raise BusinessError(f"--period-index 超出范围（共 {len(payload)} 条）")
        record = payload[period_index]
        if not isinstance(record, dict):
            raise BusinessError("财务记录必须是 JSON 对象")
        return record, {}, code
    if not isinstance(payload, dict):
        raise BusinessError("输入 JSON 必须是对象或财务记录数组")

    if "finance" in payload:
        fin = payload["finance"]
        if isinstance(fin, list):
            if not fin:
                raise BusinessError("finance 列表为空")
            if period_index < 0 or period_index >= len(fin):
                raise BusinessError(f"--period-index 超出范围（共 {len(fin)} 条）")
            fin = fin[period_index]
        if not isinstance(fin, dict):
            raise BusinessError("finance 必须是 JSON 对象或对象数组")
        meta = {k: payload.get(k) for k in _META_KEYS}
        meta.update(
            data_quality=payload.get("data_quality"),
            finance_meta=payload.get("finance_meta"),
            finance_source=payload.get("finance_source"),
            finance_fetch_time=payload.get("finance_fetch_time"),
            finance_degraded=payload.get("finance_degraded"),
            quote=payload.get("quote"),
            code=payload.get("code") or code,
        )
        return fin, meta, meta.get("code")

    if "records" in payload and isinstance(payload["records"], dict):
        records = payload["records"]
        if not records:
            raise BusinessError("records 为空")
        target = code
        if target is None:
            if len(records) == 1:
                target = next(iter(records))
            else:
                raise BusinessError("输入包含多个代码，请用 --code 指定目标")
        key = _normalized_lookup(records, target)
        if key is None:
            raise BusinessError(f"输入中未找到代码 {target}")
        rows = records[key]
        if not isinstance(rows, list) or not rows:
            raise BusinessError(f"代码 {target} 无财务记录")
        if period_index < 0 or period_index >= len(rows):
            raise BusinessError(f"--period-index 超出范围（共 {len(rows)} 条）")
        record = rows[period_index]
        if not isinstance(record, dict):
            raise BusinessError("财务记录必须是 JSON 对象")
        meta = {k: payload.get(k) for k in _META_KEYS}
        meta.update(
            data_quality=payload.get("data_quality"),
            finance_meta=payload.get("finance_meta"),
            finance_source=payload.get("finance_source"),
            finance_fetch_time=payload.get("finance_fetch_time"),
            finance_degraded=payload.get("finance_degraded"),
            quote=payload.get("quote"),
            code=key,
        )
        return record, meta, key

    meta = {k: payload.get(k) for k in _META_KEYS if k in payload}
    meta.update(
        data_quality=payload.get("data_quality"),
        finance_meta=payload.get("finance_meta"),
        finance_source=payload.get("finance_source"),
        finance_fetch_time=payload.get("finance_fetch_time"),
        finance_degraded=payload.get("finance_degraded"),
        quote=payload.get("quote"),
        code=payload.get("code") or code,
    )
    return payload, meta, meta.get("code")


def _input_source_data(payload, meta: dict, target_code: str | None) -> dict:
    """构建输入模式 source_data，保留数据来源、时点、降级信息与 data_quality。"""
    source: dict = {}
    if isinstance(payload, dict) and isinstance(payload.get("source_data"), dict):
        source.update(payload["source_data"])
    if target_code:
        source.setdefault("code", normalize_quote_code(str(target_code)))
    quote = meta.get("quote")
    if isinstance(quote, list) and quote:
        quote = quote[0]
    if isinstance(quote, dict):
        source.setdefault("quote_source", quote.get("source"))
        source.setdefault("quote_fetch_time", quote.get("fetch_time"))
    for key in ("quote_source", "quote_fetch_time"):
        if isinstance(payload, dict) and payload.get(key) is not None:
            source.setdefault(key, payload.get(key))

    fin_meta = meta.get("finance_meta")
    entry = None
    if isinstance(fin_meta, dict) and target_code:
        meta_key = _normalized_lookup(fin_meta, target_code)
        if meta_key is not None and isinstance(fin_meta.get(meta_key), dict):
            entry = fin_meta[meta_key]
    if entry:
        source.setdefault("finance_source", entry.get("source"))
        source.setdefault("finance_fetch_time", entry.get("fetch_time"))
        source.setdefault("finance_degraded", entry.get("is_degraded"))
        source.setdefault("finance_degraded_fields", entry.get("degraded_fields"))
        source.setdefault("finance_last_error", entry.get("last_error"))
    for key in (
        "finance_source",
        "finance_fetch_time",
        "finance_degraded",
        "finance_degraded_fields",
        "finance_last_error",
    ):
        value = meta.get(key)
        if value is not None:
            source.setdefault(key, value)
    if isinstance(payload, dict) and isinstance(payload.get("data_quality"), dict):
        source.setdefault("data_quality_included", True)
    return source


def _resolve_price(cli_price, meta, payload) -> float | None:
    if cli_price is not None:
        return cli_price
    if isinstance(payload, dict):
        for container in (payload, payload.get("quote") if isinstance(payload.get("quote"), dict) else None):
            if isinstance(container, dict) and container.get("price") is not None:
                return container.get("price")
        if isinstance(payload.get("quote"), list) and payload["quote"]:
            first = payload["quote"][0]
            if isinstance(first, dict) and first.get("price") is not None:
                return first.get("price")
    if meta.get("price") is not None:
        return meta["price"]
    return None


def _num(raw):
    if raw is None:
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise BusinessError(f"数值参数无效: {raw}") from exc
    if value != value or value in (float("inf"), float("-inf")):
        raise BusinessError(f"数值参数必须是有限数: {raw}")
    return value


def render_text(report: dict) -> str:
    lines: list[str] = []
    base = report.get("base") or {}
    inputs = report.get("inputs") or {}
    lines.append("确定性估值报告（DCF / 敏感性 / 杜邦）")
    if base.get("error"):
        lines.append(f"基础 DCF: 不可用（{base['error']}）")
    else:
        lines.append(
            f"基础 DCF: 内在价值 {base.get('intrinsic_value')} 元 | "
            f"现价 {base.get('price')} | 安全边际 {base.get('margin_of_safety')}%"
        )
        lines.append(
            f"  参数: 增速 {base.get('growth_rate')}% | 折现率 {base.get('discount_rate')}% "
            f"({base.get('wacc_source')}) | 永续增长 {base.get('terminal_growth')}%"
        )

    scenarios = report.get("scenarios") or {}
    if scenarios.get("scenarios"):
        lines.append("")
        lines.append(f"三情景（周期位置: {scenarios.get('cycle_position')}）")
        for name in ("bear", "base", "bull"):
            item = scenarios["scenarios"].get(name, {})
            weight = (scenarios.get("scenario_weights") or {}).get(name, 0)
            if item.get("intrinsic_value") is None:
                lines.append(f"  {name}: 不可用（{item.get('error', '无数据')}）")
            else:
                lines.append(
                    f"  {name}: 增速 {item.get('growth_rate')}% | 内在价值 {item.get('intrinsic_value')} | "
                    f"安全边际 {item.get('margin_of_safety')}% | 权重 {weight:.0%}"
                )
        lines.append(
            f"  加权内在价值: {scenarios.get('intrinsic_value')} | 加权安全边际 {scenarios.get('margin_of_safety')}%"
        )

    sensitivity = report.get("sensitivity") or {}
    matrix = sensitivity.get("matrix") or []
    if matrix:
        lines.append("")
        headers = sensitivity.get("terminal_growth_offsets_pct") or []
        lines.append(
            "敏感性矩阵（行=折现率, 列=永续增长率偏移，单位 %）: "
            + " ".join(f"{offset:+.2f}%" for offset in headers)
        )
        for row_index, row in enumerate(matrix):
            offsets = sensitivity.get("discount_rate_offsets_pct") or []
            offset = offsets[row_index] if row_index < len(offsets) else None
            label = "?" if offset is None else f"{offset:+.2f}%"
            cells = []
            for value in row:
                cells.append("不可用" if value is None else f"{value:.2f}")
            lines.append(f"  WACC {label}: " + " | ".join(cells))

    dupont = report.get("dupont")
    if dupont:
        lines.append("")
        lines.append("杜邦分解")
        lines.append(
            f"  净利率 {dupont.get('net_margin')}% × 资产周转 {dupont.get('asset_turnover')} × "
            f"权益乘数 {dupont.get('equity_multiplier')} = ROE {dupont.get('roe_reconstructed')}% "
            f"(原始 {dupont.get('roe_original')}%, 偏差 {dupont.get('reconciliation_error')}pp)"
        )
        if dupont.get("warning"):
            lines.append(f"  ⚠ {dupont.get('warning')}")

    source_data = report.get("source_data") or {}
    source_parts = [
        f"{key}={value}"
        for key, value in source_data.items()
        if value not in (None, "", [], {})
    ]
    if source_parts:
        lines.append("")
        lines.append("数据来源: " + "; ".join(source_parts))

    validation = report.get("validation") or {}
    lines.append("")
    lines.append("校验: " + ("✅ 全部通过" if validation.get("ok") else "❌ 未通过"))
    for check in validation.get("checks") or []:
        if check.get("applicable") is False:
            mark = "➖"
        else:
            mark = "✅" if check.get("ok") else "❌"
        lines.append(f"  {mark} {check.get('name')}: {check.get('detail')}")
    if validation.get("issues"):
        lines.append("  问题: " + "; ".join(validation["issues"]))
    lines.append("")
    lines.append("提示: 估值结果依赖假设，不构成投资建议。")
    return "\n".join(lines)


def main():
    parser = create_parser(description="确定性估值计算与校验（DCF / 三情景 / 敏感性 / 杜邦）")
    parser.add_argument("code_pos", nargs="?", help="股票代码（直接取实时行情+财务；用 --input 时不需要）")
    parser.add_argument("--input", help="输入 JSON 路径，- 表示 stdin（与位置代码二选一）")
    parser.add_argument("--code", help="输入含多个代码时指定目标代码")
    parser.add_argument("--periods", type=int, default=4, help="实时模式请求财务期数（默认 4）")
    parser.add_argument("--period-index", type=int, default=0, help="财务记录数组中的记录下标（默认 0=最新）")
    parser.add_argument("--price", type=float, help="当前股价（覆盖输入中的 price）")
    parser.add_argument("--industry", help="行业类型（默认 默认）")
    parser.add_argument("--cycle-position", choices=["high", "mid", "low", "unknown"], help="周期位置（默认 unknown）")
    parser.add_argument("--growth-rate-pct", type=float, help="高增长期增速（%%）")
    parser.add_argument("--discount-rate-pct", type=float, help="折现率（%%）")
    parser.add_argument("--terminal-growth-pct", type=float, help="永续增长率（%%，默认 3）")
    parser.add_argument("--years-high", type=int, default=5, help="高增长期年数（默认 5）")
    parser.add_argument("--years-transition", type=int, default=5, help="过渡期年数（默认 5）")
    parser.add_argument("--strict", action="store_true", help="校验未通过时以退出码 1 结束")
    args = parser.parse_args()

    from business.valuation_calc import build_valuation_report

    if args.input and args.code_pos:
        raise BusinessError("股票代码与 --input 只能二选一")
    if not args.input and not args.code_pos:
        raise BusinessError("请提供股票代码或 --input 输入文件")
    if args.periods < 1:
        raise BusinessError("--periods 至少为 1")

    live_meta: dict = {}
    payload = None
    target_code: str | None = None
    if args.input:
        payload = _read_payload(args.input)
        fin, meta, target_code = _pick_finance(payload, args.code, args.period_index)
        price = _resolve_price(args.price, meta, payload)
    else:
        from data import get_finance, get_quote

        quote = get_quote(args.code_pos)
        if quote is None or quote.price <= 0:
            raise BusinessError(f"无法获取 {args.code_pos} 的有效行情，请稍后重试")
        records, finance_meta = get_finance(args.code_pos, periods=args.periods)
        if not records:
            raise BusinessError(f"无法获取 {args.code_pos} 的财务数据，请稍后重试")
        fin = records[0].to_dict()
        meta = {}
        target_code = args.code_pos
        price = args.price if args.price is not None else quote.price
        live_meta = {
            "code": args.code_pos,
            "quote_source": quote.source,
            "quote_fetch_time": quote.fetch_time,
            "quote_evidence": {
                "cache_hit": bool(quote.evidence.cache_hit) if quote.evidence else None,
                "fallback_chain": quote.evidence.fallback_chain if quote.evidence else None,
            },
            "finance_source": finance_meta.source,
            "finance_fetch_time": finance_meta.fetch_time,
            "finance_degraded": finance_meta.is_degraded,
            "finance_degraded_fields": finance_meta.degraded_fields,
            "finance_last_error": finance_meta.last_error,
        }

    price_value = _num(price)
    if price_value is None:
        raise BusinessError("缺少股价：请在输入中提供 price 或使用 --price")

    def pick(cli_value, key, default=None):
        if cli_value is not None:
            return cli_value
        value = meta.get(key)
        return default if value is None else value

    industry = pick(args.industry, "industry", "默认")
    growth_rate_pct = _num(pick(args.growth_rate_pct, "growth_rate_pct"))
    discount_rate_pct = _num(pick(args.discount_rate_pct, "discount_rate_pct"))
    terminal_growth_pct = _num(pick(args.terminal_growth_pct, "terminal_growth_pct", 3.0))
    cycle_position = pick(args.cycle_position, "cycle_position", "unknown")

    report = build_valuation_report(
        fin,
        price_value,
        industry=str(industry),
        growth_rate_pct=growth_rate_pct,
        discount_rate_pct=discount_rate_pct,
        terminal_growth_pct=terminal_growth_pct,
        cycle_position=str(cycle_position),
        years_high=args.years_high,
        years_transition=args.years_transition,
    )
    if args.input:
        if target_code:
            report["inputs"]["code"] = target_code
        report["source_data"] = _input_source_data(payload, meta, target_code)
        if meta.get("data_quality") is not None:
            report["data_quality"] = meta["data_quality"]
        # data_quality 可能影响校验结论，传入后再校验一次
        from business.valuation_calc import verify_valuation

        report["validation"] = verify_valuation(report)
    elif live_meta:
        report["inputs"]["code"] = live_meta["code"]
        report["source_data"] = live_meta

    if args.json_output:
        print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    else:
        print(render_text(report))
    if args.strict and not (report.get("validation") or {}).get("ok"):
        sys.exit(1)


if __name__ == "__main__":
    with handle_errors():
        main()
