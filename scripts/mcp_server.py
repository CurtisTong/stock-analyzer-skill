#!/usr/bin/env python3
"""
只读 MCP 服务与 JSON 接口（行情 / K线 / 财务 / 估值 / 研究运行记录）。

用法:
  python3 scripts/mcp_server.py                    # 启动 stdio MCP 服务（JSON-RPC 2.0 按行）
  python3 scripts/mcp_server.py serve              # 同上
  python3 scripts/mcp_server.py tools              # 列出工具定义（JSON）
  python3 scripts/mcp_server.py call get_quote --args '{"codes":["sh600989"]}'
  python3 scripts/mcp_server.py call calculate_valuation --args-file payload.json
  cat args.json | python3 scripts/mcp_server.py call list_research_runs --args-file -

只读边界：仅封装行情/K 线/财务查询、确定性估值与本地运行记录读取，
不提供持仓写入、校准落库、配置修改或交易执行；不构成投资建议。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _read_args(args) -> dict:
    from business.readonly_api import ensure_json_finite

    if args.args is not None and args.args_file is not None:
        raise ValueError("--args 与 --args-file 只能二选一")
    raw = args.args
    if args.args_file is not None:
        if args.args_file == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(args.args_file).read_text(encoding="utf-8")
    if raw is None:
        raw = "{}"
    parsed = json.loads(raw, parse_constant=lambda value: (_ for _ in ()).throw(ValueError(f"非法 JSON 常量: {value}")))
    if not isinstance(parsed, dict):
        raise ValueError("工具参数必须是 JSON 对象")
    ensure_json_finite(parsed)
    return parsed


def _cmd_tools() -> int:
    from business.readonly_api import TOOL_DEFINITIONS

    print(json.dumps({"tools": TOOL_DEFINITIONS}, ensure_ascii=False, indent=2))
    return 0


def _cmd_call(args) -> int:
    from business.readonly_api import invoke_tool
    from common.exceptions import StockAnalyzerError

    try:
        tool_args = _read_args(args)
    except (StockAnalyzerError, OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        payload = {"error": f"参数解析失败: {exc}", "error_code": "invalid_arguments"}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(f"[error] {payload['error']}", file=sys.stderr)
        return 2
    try:
        result = invoke_tool(args.tool, tool_args)
    except StockAnalyzerError as exc:
        message = str(getattr(exc, "message", "") or exc)
        payload = {"error": message, "error_code": "tool_error"}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(f"[error] {message}", file=sys.stderr)
        return 1
    except (ValueError, OSError, TypeError) as exc:
        payload = {"error": str(exc), "error_code": "invalid_input"}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(f"[error] {payload['error']}", file=sys.stderr)
        return 1
    try:
        text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    except (ValueError, TypeError):
        payload = {"error": "结果包含非有限数值或无法序列化", "error_code": "serialization_error"}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(f"[error] {payload['error']}", file=sys.stderr)
        return 1
    print(text)
    return 0


def _cmd_serve() -> int:
    from business.readonly_api import serve_stdio

    try:
        return serve_stdio(
            getattr(sys.stdin, "buffer", sys.stdin),
            getattr(sys.stdout, "buffer", sys.stdout),
        )
    except KeyboardInterrupt:
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp_server.py",
        description="只读 MCP 服务与 JSON 接口（行情 / K线 / 财务 / 估值 / 运行记录）",
    )
    from common.version import __version__

    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("serve", help="启动 stdio MCP 服务（默认）")
    sub.add_parser("tools", help="列出工具定义")

    call = sub.add_parser("call", help="以 JSON 方式调用单个只读工具")
    call.add_argument("tool", help="工具名（见 tools 子命令）")
    call.add_argument("--args", default=None, help="工具参数 JSON 字符串")
    call.add_argument("--args-file", default=None, help="工具参数 JSON 文件路径，- 表示 stdin")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    command = getattr(args, "command", None)
    if command in (None, "serve"):
        return _cmd_serve()
    if command == "tools":
        return _cmd_tools()
    if command == "call":
        return _cmd_call(args)
    parser.error(f"未知子命令: {command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
