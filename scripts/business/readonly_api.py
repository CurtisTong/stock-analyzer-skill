"""只读研究接口：工具服务层 + MCP(JSON-RPC 2.0) 消息处理。

供 ``scripts/mcp_server.py`` 的 stdio MCP 服务与 JSON 调用子命令复用。
严格只读：仅封装行情/K线/财务查询、确定性估值计算、运行记录读取；
不暴露任何持仓写入、校准落库、配置修改或交易执行函数。

传输无关的 ``handle_rpc_message`` 便于单测直接验证协议行为：
- initialize / notifications/initialized / ping
- tools/list
- tools/call（参数校验、结构化错误、isError 结果）
"""

from __future__ import annotations

import json
import math
from typing import Any

from business import research_run
from business.finance_quality import finance_report
from business.valuation_calc import build_valuation_report
from common import data_quality as dq
from common import normalize_finance_code, normalize_quote_code
from common.exceptions import BusinessError, StockAnalyzerError, ValidationError
from common.validators import resolve_code, validate_date
from common.version import __version__
from data import get_finance, get_kline, get_quotes
from data.config import get_quote_cache_ttl
from data.types import QuoteBatch

SERVER_NAME = "stock-analyzer-readonly"
SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2024-11-05"
_MAX_CODES = 20
_MAX_LINE_BYTES = 2 * 1024 * 1024

TOOL_DEFINITIONS: list[dict] = [
    {
        "name": "get_quote",
        "description": "只读查询 A 股/港股/美股实时行情（多源自动故障转移），返回 rows 与 data_quality。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "codes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": _MAX_CODES,
                    "description": "股票代码或已收录中文名，如 sh600989 / 600519 / hk:0700",
                },
                "use_cache": {"type": "boolean", "default": True},
                "max_age_sec": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": 86400,
                    "description": "最大允许缓存年龄（秒）；超龄自动穿透重拉",
                },
            },
            "required": ["codes"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_kline",
        "description": "只读查询 K 线数据（多源自动切换），返回 rows 与 data_quality。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "股票代码或中文名"},
                "scale": {
                    "type": "integer",
                    "enum": [5, 15, 30, 60, 240],
                    "default": 240,
                    "description": "周期（分钟；240=日线）",
                },
                "datalen": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 30},
                "use_cache": {"type": "boolean", "default": True},
                "require_date": {"type": "string", "description": "要求末根日期 YYYY-MM-DD（收盘后校验）"},
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_finance",
        "description": "只读查询财务数据（多源自动切换），返回 records/finance_meta/data_quality。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "股票代码或中文名"},
                "periods": {"type": "integer", "minimum": 1, "maximum": 12, "default": 4},
                "use_cache": {"type": "boolean", "default": True},
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "calculate_valuation",
        "description": (
            "确定性估值计算与校验（DCF/三情景/敏感性/杜邦）。传 code 走实时行情+财务；"
            "或传 price + finance 使用已有数据离线计算。不构成投资建议。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "股票代码或中文名（实时模式）"},
                "price": {
                    "type": "number",
                    "exclusiveMinimum": 0,
                    "description": "当前股价（覆盖实时价或离线输入必需）",
                },
                "finance": {"type": "object", "description": "财务记录 dict（离线模式必需，字段同 finance.py 记录）"},
                "industry": {"type": "string", "default": "默认"},
                "growth_rate_pct": {"type": "number"},
                "discount_rate_pct": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 100},
                "terminal_growth_pct": {"type": "number", "default": 3.0},
                "cycle_position": {"type": "string", "enum": ["high", "mid", "low", "unknown"], "default": "unknown"},
                "years_high": {"type": "integer", "minimum": 1, "default": 5},
                "years_transition": {"type": "integer", "minimum": 0, "default": 5},
                "periods": {"type": "integer", "minimum": 1, "maximum": 12, "default": 4},
            },
            "oneOf": [
                {"required": ["code"], "not": {"required": ["finance"]}},
                {"required": ["price", "finance"]},
            ],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_research_runs",
        "description": "只读列出本地多步研究运行记录（run_id/状态/步骤数），不修改记录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_research_run",
        "description": "只读查看单个研究运行记录；verify=true 时同时校验快照完整性与结构。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "verify": {"type": "boolean", "default": False},
            },
            "required": ["run_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_portfolio_health",
        "description": "只读获取实盘或模拟盘组合体检报告（集中度/回撤/风险提示），绝不修改持仓。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "virtual": {"type": "boolean", "default": False, "description": "是否读取模拟盘（默认实盘）"},
                "fetch_quotes": {"type": "boolean", "default": True, "description": "是否联网拉取持仓最新报价"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_market_anchor",
        "description": "只读获取大盘环境锚定（市场状态/宽度/板块强弱/可选历史日回放）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stock_code": {"type": "string", "description": "可选个股代码，输出个股-板块-大盘对比"},
                "index_code": {"type": "string", "default": "sh000300", "description": "基准指数代码"},
                "target_date": {"type": "string", "description": "可选历史交易日 YYYY-MM-DD"},
                "fetch_sector": {"type": "boolean", "default": True},
                "fetch_portfolio": {"type": "boolean", "default": False},
                "fetch_rotation": {"type": "boolean", "default": False},
                "fetch_northbound": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_sector_strength",
        "description": "只读获取板块多周期主题强度（1/5/10/20日涨幅、相对沪深300超额与启动/主升/退潮判定）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sectors": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 30,
                    "description": "板块列表（省略用内置核心行业）",
                },
                "days": {"type": "integer", "minimum": 30, "maximum": 180, "default": 45},
                "benchmark_code": {"type": "string", "default": "sh000300"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_plan_performance",
        "description": "只读离线计算交易计划绩效报告（已实现盈亏/胜率/盈亏比/最大回撤/剩余交易日进度）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "state": {
                    "type": "object",
                    "description": "账户状态对象（含 initial_capital/trades/nav_history/positions）",
                },
                "target_return": {"type": "number", "description": "目标收益率小数，如 0.15 表示 +15%"},
                "as_of": {"type": "string", "description": "可选评估基准日 YYYY-MM-DD"},
            },
            "required": ["state"],
            "additionalProperties": False,
        },
    },
]


def _check_keys(args: dict, allowed: set[str]) -> None:
    if not isinstance(args, dict):
        raise BusinessError("arguments 必须是 JSON 对象")
    extra = sorted(set(args) - allowed)
    if extra:
        raise BusinessError(f"未知参数: {', '.join(extra)}")


def _bool_arg(args: dict, key: str, default: bool) -> bool:
    value = args.get(key, default)
    if not isinstance(value, bool):
        raise BusinessError(f"{key} 必须是布尔值")
    return value


def _int_arg(args: dict, key: str, default: int, low: int, high: int) -> int:
    value = args.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not (low <= value <= high):
        raise BusinessError(f"{key} 必须是 {low}-{high} 的整数")
    return value


def _code_arg(args: dict, key: str = "code") -> str:
    raw = args.get(key)
    if not isinstance(raw, str) or not raw.strip():
        raise BusinessError(f"{key} 必须是非空字符串")
    try:
        return resolve_code(raw.strip())
    except ValidationError as exc:
        raise BusinessError(exc.message) from exc


def ensure_json_finite(value: Any, path: str = "arguments") -> Any:
    """拒绝 JSON 中的非有限数值与不支持类型（供 MCP/JSON 入口共用）。"""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise BusinessError(f"{path} 包含非有限数值")
        return value
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise BusinessError(f"{path} 的键必须是字符串")
            ensure_json_finite(item, f"{path}.{key}")
        return value
    if isinstance(value, list):
        for index, item in enumerate(value):
            ensure_json_finite(item, f"{path}[{index}]")
        return value
    raise BusinessError(f"{path} 包含不支持的 JSON 类型: {type(value).__name__}")


def _validate_finance_values(value: Any, path: str = "finance") -> None:
    """财务输入递归校验：数值/数值字符串必须有限，避免 NaN/inf 污染报告。"""
    ensure_json_finite(value, path)
    if isinstance(value, str):
        try:
            number = float(value.strip().replace(",", ""))
        except ValueError:
            return
        if not math.isfinite(number):
            raise BusinessError(f"{path} 包含非有限数值")
    elif isinstance(value, dict):
        for key, item in value.items():
            _validate_finance_values(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _validate_finance_values(item, f"{path}[{index}]")


def _number_arg(args: dict, key: str, *, required: bool = False) -> float | None:
    value = args.get(key)
    if value is None:
        if required:
            raise BusinessError(f"{key} 必须为数值")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BusinessError(f"{key} 必须为数值")
    number = float(value)
    if not math.isfinite(number):
        raise BusinessError(f"{key} 必须为有限数值")
    return number


def _tool_get_quote(args: dict) -> dict:
    _check_keys(args, {"codes", "use_cache", "max_age_sec"})
    raw_codes = args.get("codes")
    if not isinstance(raw_codes, list) or not (1 <= len(raw_codes) <= _MAX_CODES):
        raise BusinessError(f"codes 必须是 1-{_MAX_CODES} 个代码的数组")
    codes: list[str] = []
    for raw in raw_codes:
        if not isinstance(raw, str) or not raw.strip():
            raise BusinessError("codes 每项必须是非空字符串")
        try:
            code = normalize_quote_code(resolve_code(raw.strip()))
        except ValidationError as exc:
            raise BusinessError(exc.message) from exc
        if code not in codes:
            codes.append(code)
    use_cache = _bool_arg(args, "use_cache", True)
    max_age_sec = args.get("max_age_sec")
    if max_age_sec is not None:
        max_age_sec = _int_arg(args, "max_age_sec", 0, 0, 86400)
        quotes = get_quotes(codes, use_cache=use_cache, max_age_sec=max_age_sec)
        staleness_ttl = min(get_quote_cache_ttl(), max_age_sec) if max_age_sec > 0 else 1
    else:
        quotes = get_quotes(codes, use_cache=use_cache)
        staleness_ttl = get_quote_cache_ttl()
    rows = [quote.to_dict() for quote in quotes]
    batch = QuoteBatch(rows, quotes.failures) if isinstance(quotes, QuoteBatch) else rows
    return dq.envelope_rows(
        batch,
        codes=codes,
        requested_count=len(codes),
        staleness_ttl=staleness_ttl,
    )


def _tool_get_kline(args: dict) -> dict:
    _check_keys(args, {"code", "scale", "datalen", "use_cache", "require_date"})
    code = normalize_quote_code(_code_arg(args))
    scale = args.get("scale", 240)
    if isinstance(scale, bool) or not isinstance(scale, int) or scale not in (5, 15, 30, 60, 240):
        raise BusinessError("scale 必须是 5/15/30/60/240 之一")
    datalen = _int_arg(args, "datalen", 30, 1, 1000)
    use_cache = _bool_arg(args, "use_cache", True)
    require_date = args.get("require_date")
    if require_date is not None:
        if not isinstance(require_date, str) or not validate_date(require_date):
            raise BusinessError("require_date 必须是 YYYY-MM-DD 格式有效日期")
    bars = get_kline(
        code,
        scale=scale,
        datalen=datalen,
        use_cache=use_cache,
        require_date=require_date,
    )
    records = [bar.to_dict() for bar in bars]
    bad = sum(not dq.usable_price(row.get("close")) for row in records)
    return dq.envelope(
        {"code": code, "scale": scale, "rows": records},
        code=code,
        required=("kline",),
        failed=("kline",) if bad == len(records) else (),
        degraded=("kline",) if bad else (),
        row_stats={"kline": (bad, len(records))},
    )


def _tool_get_finance(args: dict) -> dict:
    _check_keys(args, {"code", "periods", "use_cache"})
    code = normalize_finance_code(_code_arg(args))
    periods = _int_arg(args, "periods", 4, 1, 12)
    use_cache = _bool_arg(args, "use_cache", True)
    records, meta = get_finance(code, use_cache=use_cache, periods=periods)
    rows = [record.to_dict() for record in records]
    return finance_report([code], {code: (rows, meta)}, periods)


def _tool_calculate_valuation(args: dict) -> dict:
    _check_keys(
        args,
        {
            "code",
            "price",
            "finance",
            "industry",
            "growth_rate_pct",
            "discount_rate_pct",
            "terminal_growth_pct",
            "cycle_position",
            "years_high",
            "years_transition",
            "periods",
        },
    )
    # 所有参数先校验，再决定是否触发行情/财务请求
    price_arg = _number_arg(args, "price")
    if price_arg is not None and price_arg <= 0:
        raise BusinessError("price 必须大于 0")
    finance_arg = args.get("finance")
    if finance_arg is not None:
        if not isinstance(finance_arg, dict):
            raise BusinessError("finance 必须是 JSON 对象")
        _validate_finance_values(finance_arg)
        if price_arg is None:
            raise BusinessError("离线模式提供 finance 时必须同时提供 price")
    industry = args.get("industry", "默认")
    if not isinstance(industry, str):
        raise BusinessError("industry 必须是字符串")
    cycle_position = args.get("cycle_position", "unknown")
    if cycle_position not in ("high", "mid", "low", "unknown"):
        raise BusinessError("cycle_position 必须是 high/mid/low/unknown")
    years_high = _int_arg(args, "years_high", 5, 1, 20)
    years_transition = _int_arg(args, "years_transition", 5, 0, 20)
    _int_arg(args, "periods", 4, 1, 12)
    growth_rate_pct = _number_arg(args, "growth_rate_pct")
    discount_rate_pct = _number_arg(args, "discount_rate_pct")
    if discount_rate_pct is not None and not (0 < discount_rate_pct < 100):
        raise BusinessError("discount_rate_pct 必须在 (0, 100) 区间")
    terminal_growth_pct = _number_arg(args, "terminal_growth_pct")
    if terminal_growth_pct is None:
        terminal_growth_pct = 3.0

    code_arg = args.get("code")
    code: str | None = None
    if code_arg is not None:
        code = normalize_quote_code(_code_arg(args))
    if finance_arg is None and code is None:
        raise BusinessError("需要提供 code，或同时提供 price 与 finance")

    source_data: dict = {}
    if finance_arg is not None:
        fin = finance_arg
        price = price_arg
        if code:
            source_data["code"] = code
        source_data["finance_source"] = "input"
    else:
        assert code is not None
        quotes = get_quotes([code], use_cache=True)
        quote = quotes[0] if quotes else None
        if quote is None:
            raise BusinessError(f"无法获取 {code} 的有效行情")
        periods = _int_arg(args, "periods", 4, 1, 12)
        quote_price = float(getattr(quote, "price", 0.0) or 0.0)
        price = price_arg if price_arg is not None else quote_price
        if not math.isfinite(price) or price <= 0:
            raise BusinessError(f"无法获取 {code} 的有效股价")
        records, meta = get_finance(normalize_finance_code(code), periods=periods)
        if not records:
            raise BusinessError(f"无法获取 {code} 的财务数据")
        fin = records[0].to_dict()
        source_data = {
            "code": code,
            "quote_source": getattr(quote, "source", ""),
            "quote_fetch_time": getattr(quote, "fetch_time", ""),
            "finance_source": getattr(meta, "source", ""),
            "finance_fetch_time": getattr(meta, "fetch_time", ""),
            "finance_degraded": bool(getattr(meta, "is_degraded", False)),
            "finance_degraded_fields": list(getattr(meta, "degraded_fields", []) or []),
        }

    report = build_valuation_report(
        fin,
        price,
        industry=industry,
        growth_rate_pct=growth_rate_pct,
        discount_rate_pct=discount_rate_pct,
        terminal_growth_pct=terminal_growth_pct,
        cycle_position=cycle_position,
        years_high=years_high,
        years_transition=years_transition,
    )
    if code:
        report["inputs"]["code"] = code
    report["source_data"] = source_data
    return report


def _tool_list_research_runs(args: dict) -> dict:
    _check_keys(args, {"limit"})
    limit = _int_arg(args, "limit", 20, 1, 100)
    return {"runs": research_run.list_runs(limit=limit)}


def _tool_get_research_run(args: dict) -> dict:
    _check_keys(args, {"run_id", "verify"})
    run_id = args.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        raise BusinessError("run_id 必须是非空字符串")
    verify = _bool_arg(args, "verify", False)
    manifest = research_run.load_manifest(run_id)
    result: dict[str, Any] = {"manifest": manifest}
    if verify:
        result["verification"] = research_run.verify_run(run_id)
    return result


def _tool_get_portfolio_health(args: dict) -> dict:
    _check_keys(args, {"virtual", "fetch_quotes"})
    virtual = _bool_arg(args, "virtual", False)
    fetch_quotes = _bool_arg(args, "fetch_quotes", True)
    from portfolio.manager import PortfolioManager

    mgr = PortfolioManager(virtual=virtual)
    return mgr.health_report() if fetch_quotes else mgr.health_report(quotes=None)


def _tool_get_market_anchor(args: dict) -> dict:
    _check_keys(
        args,
        {
            "stock_code",
            "index_code",
            "target_date",
            "fetch_sector",
            "fetch_portfolio",
            "fetch_rotation",
            "fetch_northbound",
        },
    )
    stock_code = None
    if args.get("stock_code") is not None:
        stock_code = normalize_quote_code(_code_arg(args, "stock_code"))
    index_code = str(args.get("index_code") or "sh000300").strip()
    if not index_code:
        raise BusinessError("index_code 不能为空")
    target_date = args.get("target_date")
    if target_date is not None:
        if not isinstance(target_date, str) or not validate_date(target_date):
            raise BusinessError("target_date 必须是 YYYY-MM-DD 格式有效日期")
    import market_anchor

    return market_anchor.analyze(
        stock_code=stock_code,
        index_code=index_code,
        fetch_sector=_bool_arg(args, "fetch_sector", True),
        fetch_portfolio=_bool_arg(args, "fetch_portfolio", False),
        fetch_rotation=_bool_arg(args, "fetch_rotation", False),
        fetch_northbound=_bool_arg(args, "fetch_northbound", False),
        target_date=target_date,
    )


def _tool_get_sector_strength(args: dict) -> dict:
    _check_keys(args, {"sectors", "days", "benchmark_code"})
    raw_sectors = args.get("sectors")
    sectors: list[str] | None = None
    if raw_sectors is not None:
        if not isinstance(raw_sectors, list) or not (1 <= len(raw_sectors) <= 30):
            raise BusinessError("sectors 必须是 1-30 个板块名的数组")
        sectors = []
        for s in raw_sectors:
            if not isinstance(s, str) or not s.strip():
                raise BusinessError("sectors 每项必须是非空字符串")
            sectors.append(s.strip())
    days = _int_arg(args, "days", 45, 30, 180)
    benchmark_code = str(args.get("benchmark_code") or "sh000300").strip()
    if not benchmark_code:
        raise BusinessError("benchmark_code 不能为空")
    from business.theme_strength import analyze_theme_strength

    return analyze_theme_strength(sectors, days=days, benchmark_code=benchmark_code)


def _tool_get_plan_performance(args: dict) -> dict:
    _check_keys(args, {"state", "target_return", "as_of"})
    state = args.get("state")
    if not isinstance(state, dict):
        raise BusinessError("state 必须是 JSON 对象")
    ensure_json_finite(state, "state")
    target_return = _number_arg(args, "target_return")
    as_of_raw = args.get("as_of")
    as_of_date = None
    if as_of_raw is not None:
        if not isinstance(as_of_raw, str) or not validate_date(as_of_raw):
            raise BusinessError("as_of 必须是 YYYY-MM-DD 格式有效日期")
        from datetime import date

        as_of_date = date.fromisoformat(as_of_raw)
    from portfolio.plan_tools import build_plan_performance_report

    return build_plan_performance_report(state, target_return=target_return, as_of=as_of_date)


TOOL_HANDLERS = {
    "get_quote": _tool_get_quote,
    "get_kline": _tool_get_kline,
    "get_finance": _tool_get_finance,
    "calculate_valuation": _tool_calculate_valuation,
    "list_research_runs": _tool_list_research_runs,
    "get_research_run": _tool_get_research_run,
    "get_portfolio_health": _tool_get_portfolio_health,
    "get_market_anchor": _tool_get_market_anchor,
    "get_sector_strength": _tool_get_sector_strength,
    "get_plan_performance": _tool_get_plan_performance,
}


def invoke_tool(name: str, arguments: dict | None = None) -> dict:
    """执行只读工具；未知工具/参数非法抛 BusinessError，数据错误按原异常抛出。"""
    if not isinstance(name, str) or name not in TOOL_HANDLERS:
        raise BusinessError(f"未知工具: {name}")
    args = {} if arguments is None else arguments
    if not isinstance(args, dict):
        raise BusinessError("arguments 必须是 JSON 对象")
    return TOOL_HANDLERS[name](args)


def _reject_json_constant(value: str):
    raise ValueError(f"不支持的 JSON 常量: {value}")


def _error_message(exc: BaseException) -> str:
    return str(getattr(exc, "message", "") or str(exc))


def _tool_result(payload: Any, *, is_error: bool = False) -> dict:
    text = json.dumps(payload, ensure_ascii=False, allow_nan=False)
    return {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}


def rpc_error(msg_id: Any, code: int, message: str, data: Any = None) -> dict:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": msg_id, "error": error}


def handle_rpc_message(message: Any) -> dict | None:
    """处理单条 JSON-RPC/MCP 消息；无 id 的通知返回 None。"""
    if not isinstance(message, dict):
        return rpc_error(None, -32600, "Invalid Request")
    has_id = "id" in message
    msg_id = message.get("id")
    error_id = msg_id if has_id else None
    if message.get("jsonrpc") != "2.0":
        return rpc_error(error_id, -32600, "Invalid Request: jsonrpc 必须为 2.0")
    method = message.get("method")
    if not isinstance(method, str) or not method:
        return rpc_error(error_id, -32600, "Invalid Request: 缺少 method")
    # JSON-RPC 通知（没有 id 成员）不得返回任何响应，先于 params 校验
    if not has_id:
        return None
    if method.startswith("notifications/"):
        return rpc_error(msg_id, -32601, f"Method not found: {method}")
    params = message.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return rpc_error(msg_id, -32602, "Invalid params: params 必须是对象")

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
            "instructions": (
                "只读 A 股研究接口：行情/K线/财务/确定性估值/研究运行记录。"
                "不会修改持仓、校准库、配置或执行交易；输出不构成投资建议。"
            ),
        }
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOL_DEFINITIONS}
    elif method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments", {})
        if not isinstance(name, str) or name not in TOOL_HANDLERS:
            return rpc_error(msg_id, -32602, f"Invalid params: 未知工具 {name!r}")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return rpc_error(msg_id, -32602, "Invalid params: arguments 必须是对象")
        try:
            ensure_json_finite(arguments)
            data = invoke_tool(name, arguments)
            result = _tool_result(data)
        except StockAnalyzerError as exc:
            result = _tool_result({"error": _error_message(exc), "error_code": "tool_error"}, is_error=True)
        except Exception as exc:  # noqa: BLE001 - 工具异常必须转为 isError，服务进程不崩溃
            from common.exceptions.silent_fallback import log_silent_fallback

            log_silent_fallback("readonly_api.handle_rpc_message", exc)
            result = _tool_result(
                {"error": _error_message(exc), "error_code": "internal_error"},
                is_error=True,
            )
    else:
        return rpc_error(msg_id, -32601, f"Method not found: {method}")

    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def serve_stdio(input_stream=None, output_stream=None) -> int:
    """stdio MCP 主循环：按行读取 JSON-RPC，写出响应；日志禁止写 stdout。

    支持 bytes 流（CLI 使用 sys.stdin.buffer/sys.stdout.buffer）与文本流（测试）：
    非法 UTF-8 字节行返回 -32700 Parse error，进程不崩溃；BrokenPipe 优雅退出。
    """
    import sys

    src = input_stream if input_stream is not None else getattr(sys.stdin, "buffer", sys.stdin)
    dst = output_stream if output_stream is not None else getattr(sys.stdout, "buffer", sys.stdout)
    response: dict | None = None

    def emit(response: dict) -> None:
        line = json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n"
        try:
            dst.write(line)
        except TypeError:
            dst.write(line.encode("utf-8"))  # type: ignore[arg-type]
        dst.flush()

    for raw_line in src:
        if isinstance(raw_line, bytes):
            raw_bytes = raw_line
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError:
                response = rpc_error(None, -32700, "Parse error: 非法 UTF-8")
                try:
                    emit(response)
                except BrokenPipeError:
                    return 0
                continue
        else:
            line = raw_line
            raw_bytes = line.encode("utf-8", errors="replace")
        if len(raw_bytes) > _MAX_LINE_BYTES:
            response = rpc_error(None, -32700, "Parse error: 请求行过长")
        else:
            raw = line.strip()
            if not raw:
                continue
            try:
                message = json.loads(raw, parse_constant=_reject_json_constant)
                ensure_json_finite(message)
            except (json.JSONDecodeError, ValueError, RecursionError, BusinessError):
                response = rpc_error(None, -32700, "Parse error")
            else:
                try:
                    response = handle_rpc_message(message)
                except Exception as exc:  # noqa: BLE001 - 循环不能退出
                    from common.exceptions.silent_fallback import log_silent_fallback

                    log_silent_fallback("readonly_api.serve_stdio", exc)
                    response = rpc_error(None, -32603, f"Internal error: {type(exc).__name__}")
        if response is not None:
            try:
                emit(response)
            except BrokenPipeError:
                return 0
    return 0
