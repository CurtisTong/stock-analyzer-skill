"""CLI 脚本公共参数和错误处理基座。

提供统一的 argparse 配置，确保所有 CLI 脚本有一致的参数风格：
  -j / --json    JSON 输出
  --sources      显示可用数据源
  --no-cache     禁用缓存

用法:
    from common.cli_base import create_parser, handle_errors

    parser = create_parser(description="实时行情查询")
    parser.add_argument("codes", nargs="+")  # 脚本自有参数
    args = parser.parse_args()

    with handle_errors():
        main(args)
"""

import argparse
import json
import os
import sys
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any
from common.exceptions.silent_fallback import log_silent_fallback


def create_parser(description: str, **kwargs) -> argparse.ArgumentParser:
    """创建带公共参数的 argparse.ArgumentParser。

    Args:
        description: 脚本描述
        **kwargs: 传递给 ArgumentParser 的额外参数

    Returns:
        配置好公共参数的 parser
    """
    parser = argparse.ArgumentParser(description=description, **kwargs)
    parser.add_argument("-j", "--json", action="store_true", dest="json_output", help="JSON 格式输出")
    parser.add_argument("--sources", action="store_true", help="显示可用数据源")
    parser.add_argument("--no-cache", action="store_true", help="禁用缓存，强制实时获取")
    parser.add_argument(
        "--debug",
        action="store_true",
        help="调试模式：异常时打印完整 traceback（设 STOCK_DEBUG=1 等效）",
    )
    return parser


@contextmanager
def handle_errors():
    """统一错误处理上下文管理器。

    捕获异常并输出中文友好消息，替代各脚本的 try/except 模式。
    当 STOCK_DEBUG 环境变量为 1 时（或 --debug 在 parse 前设置该变量），
    打印完整 traceback 以便定位根因，而非仅输出通用提示。
    """
    debug = os.environ.get("STOCK_DEBUG", "") == "1"
    try:
        yield
    except KeyboardInterrupt:
        print("\n⏹ 已中断", file=sys.stderr)
        sys.exit(130)
    except Exception as e:
        log_silent_fallback("cli_base.handle_errors", e)
        # v1.20.1: ScreenerTimeoutError 已在 _run_main 内处理(打印 + sys.exit(2)),
        # 此处仅兜底未被业务捕获的 TimeoutError（一般是 inner socket 15s）。
        from common.exceptions import ScreenerTimeoutError

        if isinstance(e, ScreenerTimeoutError):
            print(f"\n⚠️ {e.message}", file=sys.stderr)
            sys.exit(2)
        if debug:
            import traceback

            traceback.print_exc()
        else:
            print(sandwich_error(e), file=sys.stderr)
        sys.exit(1)


# 错误"三明治"结构（user_expert §3.3）：[症状 | 根因 | 下一步]。
# 每个异常类型给"下一步该做什么"，而不是只扔一行消息。
_SANDWICH_HINTS = {
    "NetworkError": (
        "数据源请求失败（交易所限频或本地网络断开）",
        [
            "① 等 60 秒再试（限频多数会自动恢复）",
            "② 用 /screener init default 走离线预置数据",
            "③ 仍失败 → 提交 issue 并附 --debug 输出",
        ],
    ),
    "RateLimitError": (
        "请求频率超过数据源限制",
        ["① 等 60 秒再试", "② 减少 --codes 数量或分批跑", "③ 数据为缓存时可加 --no-cache 跳过"],
    ),
    "ValidationError": (
        "输入未通过校验（代码格式/日期格式）",
        [
            "① 股票代码支持 sh600989 / 600989 / 600989.SH 三种写法（名称写法暂不支持）",
            "② 日期用 2024-01-01 格式",
            "③ 不确定代码时用 /screener 或 /market 找标的",
        ],
    ),
    "InsufficientDataError": (
        "数据不足，无法生成完整分析（K 线/财务缺失）",
        ["① 换全市场大票试（小票数据源覆盖少）", "② 数据源恢复后重试", "③ /stock-help 查看可用命令"],
    ),
    "ScreenerTimeoutError": (
        "选股超时——标的多或数据源慢",
        [
            "① 减少候选池（--codes 或 --top）",
            "② 用 --no-regime / --no-macro 跳过重计算",
            "③ 重跑一次（首轮缓存暖身后通常更快）",
        ],
    ),
}


def sandwich_error(error: Exception) -> str:
    """把异常格式化为 [❌ 消息 / 症状 / 根因 / 下一步] 三明治结构。"""
    from common.exceptions import format_error

    lines = [f"❌ {format_error(error)}"]
    hint = None
    for cls in type(error).__mro__:
        if cls.__name__ in _SANDWICH_HINTS:
            hint = _SANDWICH_HINTS[cls.__name__]
            break
    if hint:
        reason, actions = hint
        lines.append(f"【根因】{reason}")
        lines.append("【下一步】" + " ".join(actions))
    else:
        lines.append("【下一步】加 --debug 或设 STOCK_DEBUG=1 可查看完整 traceback 并上报")
    return "\n".join(lines)


def print_sources_table(domains: dict) -> None:
    """打印数据源可用性表格。

    Args:
        domains: {domain_name: [fetcher, ...]} 结构
    """
    for domain, fetchers in domains.items():
        print(f"=== {domain} 数据源 ===")
        print(f"{'名称':<25} {'优先级':>6} {'状态':<8}")
        print("-" * 45)
        for f in fetchers:
            status = "✅" if f.is_available() else "❌"
            print(f"  {f.name:<23} {f.priority:>6} {status:<8}")
        print()


# 退出码约定（P0-5，2026-11-27 审查）：
#   0 = 成功且有数据；1 = 业务失败/无数据；2 = 参数错误（argparse 默认）；
#   130 = 用户中断。此前多个脚本用「打印中文提示 + return」表达失败，退出码恒 0，
#   调度/CI/LLM 无法区分「没数据」与「跑完了」。
EXIT_OK = 0
EXIT_NO_DATA = 1
EXIT_USAGE = 2


def emit_error(message: str, json_output: bool, *, code: str = "no_data", exit_code: int = EXIT_NO_DATA):
    """统一的失败出口：JSON 模式输出合法 JSON，文本模式写 stderr，并以非 0 退出。

    为什么必须统一：`--json` 的消费方（SKILL / LLM / 脚本）会直接
    `json.loads(stdout)`；任何把中文提示打到 stdout 的失败路径都会让它抛异常，
    而 exit 0 又会让"失败了"看起来像"成功了"。两者叠加等于契约失效。

    Args:
        message: 面向人的中文提示（写 stderr；JSON 模式同时进 error 字段）
        json_output: 是否为 JSON 模式
        code: 机器可读的错误码（no_data / unsupported / compute_failed 等）
        exit_code: 退出码，默认 1
    """
    if json_output:
        print(
            json.dumps({"error": message, "error_code": code}, ensure_ascii=False, indent=2),
            file=sys.stdout,
        )
    print(message, file=sys.stderr)
    sys.exit(exit_code)


# 合规口径（2026-11-30 审查 §13.5 第 4 条）：任何含研判结论的 JSON 输出都必须在
# 顶层自带免责声明，不能指望消费方（SKILL / LLM / 脚本）自己补。
DISCLAIMER_TEXT = "本工具输出为数据汇总与个人研判参考，不构成投资建议。"


def attach_disclaimer(payload: Any) -> Any:
    """在 JSON 顶层追加免责声明，返回**新** dict（不修改入参）。

    为什么放在输出层而不是各脚本手写：JSON 消费方（LLM / 调度）会直接
    ``json.loads(stdout)``，顶层缺 disclaimer 时它们无法区分"这是研判结论"
    与"这是纯数据"，合规提示只存在于文本模式等于对机器口径失效。

    Args:
        payload: 待输出的 JSON 顶层对象。仅接受 Mapping（dict 等）；
            非 Mapping（如裸 list）原样返回——给数组强塞字段会破坏既有
            契约（例如 ``sector.py --list -j`` 的 list 输出），由调用方决定。

    Returns:
        新 dict：payload 的浅拷贝 + 覆盖写入 ``disclaimer``（已有则覆盖，
        防止子模块自定义措辞与统一口径漂移）。
    """
    if not isinstance(payload, Mapping):
        return payload
    enriched = dict(payload)
    enriched["disclaimer"] = DISCLAIMER_TEXT
    return enriched
