#!/usr/bin/env python3
"""
板块查询——根据股票代码查找所属板块及板块内标的行情。

用法:
  sector.py sh600060                   # 查找股票所属板块 + 板块内标的行情
  sector.py 新能源                      # 按板块名称查询
  sector.py sh600060 -j                # JSON 输出
  sector.py --list                     # 列出所有板块
"""

import sys
import json
import argparse
from pathlib import Path

# 确保 scripts/ 在 import 路径
sys.path.insert(0, str(Path(__file__).resolve().parent))

from data import get_quote, get_finance
from common.cli_base import attach_disclaimer, create_parser, emit_error, handle_errors
from common import data_quality as dq, parallel_map, normalize_finance_code, normalize_quote_code
from typing import Any

DATA_DIR = Path(__file__).resolve().parent / "data"


def _load_sector_stocks() -> dict:
    """加载板块股票映射。"""
    path = DATA_DIR / "sector_stocks.json"
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def find_sector_by_code(code: str, data: dict) -> list:
    """根据股票代码查找所属板块名称列表。

    先查静态 sector_stocks.json 映射，未命中时尝试基于代码前缀的行业推断兜底。
    """
    code_lower = code.lower()
    sectors = []
    for name, stocks in data.items():
        if name == "_meta":
            continue
        if isinstance(stocks, list) and code_lower in [s.lower() for s in stocks]:
            sectors.append(name)

    # #3: 静态映射未命中时的行业推断兜底
    if not sectors and code_lower:
        sectors = _infer_sector_by_code(code_lower)

    return sectors


# A 股代码段 -> 板块行业推断映射（覆盖 sector_stocks.json 白名单外的标的）
_CODE_SECTOR_HINTS = {
    # 科技/半导体
    "688": "科技",
    "300": "科技",
    # 消费/白酒/医药
    "600519": "消费",
    "000858": "消费",
    # 金融
    "6013": "金融",
    "6016": "金融",
    "6019": "金融",
    "600036": "金融",
    # 周期/资源/新能源
    "6010": "周期",
    "6018": "周期",
    "600989": "周期",
    # 新能源/锂电
    "002466": "新能源",
    "002192": "新能源",
    "002497": "新能源",
    "300750": "新能源",
    # 储能/数据中心
    "002335": "新能源",
}


def _infer_sector_by_code(code: str) -> list:
    """基于股票代码前缀推断行业板块（兜底，覆盖白名单外的标的）。"""
    code = code.lstrip("shzbj")
    # 精确匹配：按前缀长度降序，避免 "300" 遮蔽 "300750" 等长前缀
    for prefix, sector in sorted(_CODE_SECTOR_HINTS.items(), key=lambda kv: len(kv[0]), reverse=True):
        if code.startswith(prefix):
            return [sector]
    # 通用前缀规则
    if code.startswith("688"):
        return ["科技"]
    elif code.startswith("300"):
        return ["科技"]
    elif code.startswith("601"):
        return ["金融"]
    elif code.startswith("43") or code.startswith("83") or code.startswith("87"):
        return ["北交所"]
    return []


def get_sector_stocks(sector_name: str, data: dict) -> list:
    """获取板块内标的代码列表。"""
    for name, stocks in data.items():
        if name == sector_name and isinstance(stocks, list):
            return stocks
    # 模糊匹配
    for name, stocks in data.items():
        if name == "_meta":
            continue
        if sector_name in name and isinstance(stocks, list):
            return stocks
    return []


def _quote_value(q, field_name: str):
    """读取 Quote 的估值/换手字段：缺失时返回 None（不得把 0 占位当有效值）。

    §16.5-1 第五轮：``Quote`` 为兼容全仓既有 ``> 0`` 比较仍保留 float 0.0 占位，
    缺失语义由 ``Quote.missing_fields``/``is_missing()`` 承载。展示与 JSON 输出
    必须走本函数，避免把"未知"误读成：
      - 缺失 PE/PB → "极便宜"；
      - 缺失换手率 → "零换手/无成交"；
      - 缺失市值 → "小市值"。
    表格层再把 None 渲染成 "-"（见 print_table）。
    """
    if q.is_missing(field_name):
        return None
    return getattr(q, field_name)


def fetch_sector_quotes(codes: list) -> list:
    """批量并行获取板块内标的行情摘要。"""
    raw = parallel_map(get_quote, codes, timeout=30)
    results = []
    for code, q in raw.items():
        if q and q.has_basic_data():
            results.append(
                {
                    "code": code,
                    "name": q.name,
                    "price": q.price,
                    "change_pct": q.change_pct,
                    # §16.5-1：缺失估值/换手字段输出 None（不再输出 0.0 占位）。
                    "pe": _quote_value(q, "pe"),
                    "pb": _quote_value(q, "pb"),
                    "turnover": _quote_value(q, "turnover"),
                    "total_cap": _quote_value(q, "total_cap"),
                    # 结构化披露缺失字段，供下游/LLM 区分"未知"与真实 0。
                    "missing_fields": list(q.missing_fields),
                    "source": q.source,
                    "is_minimal": q.is_minimal,
                    "is_realtime": q.is_realtime,
                }
            )
    return dq.neutralize_minimal_quotes(results)


def _fetch_one_finance(code: str) -> tuple:
    """获取单只股票最新财务数据，返回 (code, fin_dict) 或 (code, None)。"""
    fin_code = normalize_finance_code(code)
    # 解构 (records, meta) tuple
    records, _meta = get_finance(fin_code)
    if records:
        latest = records[0]
        return code, {
            "eps": latest.eps,
            "roe": latest.roe,
            "revenue_yoy": latest.revenue_yoy,
            "net_profit_yoy": latest.net_profit_yoy,
            "gross_margin": latest.gross_margin,
            "debt_ratio": latest.debt_ratio,
        }
    return code, None


def fetch_sector_finance(codes: list) -> dict:
    """并行获取板块内标的最新财务数据。

    parallel_map 在任务异常时返回 None（而非 (code, None)），
    需先过滤 None 再解包，否则会抛 TypeError: cannot unpack non-iterable NoneType。
    """
    raw = parallel_map(_fetch_one_finance, codes, timeout=30)
    return {code: fin for code, fin in (v for v in raw.values() if v is not None) if fin is not None}


def print_table(quotes: list, finance: dict):
    """表格输出板块标的行情+财务。"""
    print(
        f"{'代码':<10} {'名称':<10} {'现价':>8} {'涨跌%':>7} {'PE':>7} {'PB':>6} "
        f"{'ROE%':>7} {'净利增%':>8} {'换手%':>6}"
    )
    print("-" * 85)

    # None 表示"未披露/缺失"——格式化为 "-"（§16.5-1：缺失估值不得显示成 0.0）
    def _f(v, spec):
        return format(v, spec) if v is not None else "-"

    for q in quotes:
        fin = finance.get(q["code"], {})
        roe = fin.get("roe")
        np_yoy = fin.get("net_profit_yoy")
        print(
            f"{q['code']:<10} {q['name']:<10} {_f(q['price'], '>8.2f')} {_f(q['change_pct'], '>7.2f')} "
            f"{_f(q['pe'], '>7.1f')} {_f(q['pb'], '>6.2f')} {_f(roe, '>7.2f')} "
            f"{_f(np_yoy, '>8.2f')} {_f(q['turnover'], '>6.2f')}"
        )


def _quote_quality(codes: list, quotes: list) -> dict:
    """按查询范围中的去重成分计算，避免仅对成功返回的部分判级。"""
    return dq.envelope_rows(quotes, expected_codes=codes)["data_quality"]


def main():
    parser = create_parser(description="板块查询")
    parser.add_argument("query", nargs="?", help="股票代码或板块名称")
    parser.add_argument("--list", action="store_true", help="列出所有板块")
    args = parser.parse_args()

    data = _load_sector_stocks()
    if not data:
        # §13.5 第 1 条：-j 失败必须是合法 JSON + exit 1（文本模式仍走 stderr）。
        emit_error(
            "错误: sector_stocks.json 不存在，请先运行 python3 scripts/init_pool.py",
            args.json_output,
            code="no_data",
        )

    if args.list:
        sectors = [k for k in data if k != "_meta"]
        if args.json_output:
            print(json.dumps(sectors, ensure_ascii=False))
        else:
            print("可用板块:", ", ".join(sectors))
        return

    if not args.query:
        parser.print_help()
        return

    query = args.query

    # 判断是代码还是板块名
    is_code = query.lower().startswith(("sh", "sz", "bj")) or query.isdigit()

    if is_code:
        # 按代码查板块
        code = normalize_quote_code(query)
        sectors = find_sector_by_code(code, data)
        if not sectors:
            emit_error(
                f"未找到 {code} 所属板块（未在预设股票池中）",
                args.json_output,
                code="no_data",
            )

        # 收集所有板块标的去重，一次性拉取
        sector_codes = {name: get_sector_stocks(name, data) for name in sectors}
        all_codes = list(dict.fromkeys(c for codes in sector_codes.values() for c in codes))
        all_quotes = {q["code"]: q for q in fetch_sector_quotes(all_codes)}
        all_finance = fetch_sector_finance(all_codes)

        result: dict[str, Any] = {
            "code": code,
            "sectors": [],
            "data_quality": _quote_quality(all_codes, list(all_quotes.values())),
        }
        if not args.json_output:
            print(dq.render_header(result["data_quality"]))

        for sector_name in sectors:
            codes = sector_codes[sector_name]
            quotes = [all_quotes[c] for c in codes if c in all_quotes]
            finance = {c: all_finance[c] for c in codes if c in all_finance}

            sector_info = {
                "name": sector_name,
                "stocks": quotes,
                "finance": finance,
                "data_quality": _quote_quality(codes, quotes),
            }
            result["sectors"].append(sector_info)

            if not args.json_output:
                print(f"\n📊 板块: {sector_name}（{len(codes)} 只标的）")
                print_table(quotes, finance)

        if args.json_output:
            # §13.5 第 4 条：JSON 顶层统一带免责声明。
            print(json.dumps(attach_disclaimer(result), ensure_ascii=False, indent=2))

    else:
        # 按板块名查
        codes = get_sector_stocks(query, data)
        if not codes:
            emit_error(
                f"未找到板块: {query}（可用板块: {', '.join(k for k in data if k != '_meta')}）",
                args.json_output,
                code="no_data",
            )

        quotes = fetch_sector_quotes(codes)
        finance = fetch_sector_finance(codes)

        result = {
            "sector": query,
            "count": len(codes),
            "stocks": quotes,
            "finance": finance,
            "data_quality": _quote_quality(codes, quotes),
        }

        if args.json_output:
            print(json.dumps(attach_disclaimer(result), ensure_ascii=False, indent=2))
        else:
            print(dq.render_header(result["data_quality"]))
            print(f"\n📊 板块: {query}（{len(codes)} 只标的）")
            print_table(quotes, finance)


if __name__ == "__main__":
    main()
