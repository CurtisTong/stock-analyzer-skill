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
from typing import Any, NoReturn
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
    """已明确退出码的业务失败直接透传，兜底异常遵循调用方指定的输出格式。"""
    flags = sys.argv[1:]
    if "--" in flags:
        flags = flags[: flags.index("--")]
    json_output = "--json" in flags or "-j" in flags
    try:
        yield
    except KeyboardInterrupt:
        emit_error("⏹ 已中断", json_output, code="interrupted", exit_code=130)
    except Exception as exc:
        from common.exceptions import RateLimitError, ScreenerTimeoutError

        # 异常文本可能包含请求参数，普通日志只记录异常类型。
        log_silent_fallback(f"cli_base.handle_errors.{type(exc).__name__}", fallback_reason="命令执行失败")
        debug = "--debug" in flags or os.environ.get("STOCK_DEBUG") == "1"
        if debug:
            import traceback

            traceback.print_exc()
        message = sandwich_error(exc)
        if isinstance(exc, ScreenerTimeoutError):
            emit_error(exc.message, json_output, code="timeout", exit_code=2)
        code = "compute_failed"
        if isinstance(exc, TimeoutError):
            code = "timeout"
        elif isinstance(exc, RateLimitError):
            code = "rate_limited"
        emit_error(message, json_output, code=code)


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


def emit_error(message: str, json_output: bool, *, code: str = "no_data", exit_code: int = EXIT_NO_DATA) -> NoReturn:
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


# ═══════════════════════════════════════════════════════════════
# 空结果语义（A2/方案 B）：区分「标的无效/取数失败」与「标的有效但确无数据」
# ═══════════════════════════════════════════════════════════════
#
# 背景：公告/研报、融资融券/股东户数/十大流通、筹码分布这些接口，对**无效代码**
# 和**有效但确实没有这类数据**的标的都返回空。若一律按失败处理（原实现
# `emit_error(code="no_data")` + exit 1），调度/CI/LLM 会把「这只票没有公告」
# 这种**合法业务结论**误报成取数故障，进而重试/告警/降级总结论。
#
# 口径（决策 A2=方案 B）：
# - 标的无效（行情接口查无此代码）/ 取数失败（异常、解析失败）→ 原 error + exit 1；
# - 标的有效但数据确实为空 → 空结构 + data_quality 降级标记 + exit 0。
# 有效性靠**一次**轻量行情探测判定；探测本身失败/超时一律按「未知」保守回退到
# 原 error 出口——绝不能把取数失败伪装成合法空。

# 行情降级链里表示「取数失败」的事件（见 DataFetcherManager._record_fallback）。
# 出现任一即视为探测不可用（未知）；只有纯 "empty" 事件才说明接口正常但查无标的。
_PROBE_FAILURE_EVENTS = frozenset(
    {
        "error",
        "429",
        "429_retry",
        "http_error",
        "timeout",
        "network",
        "risk_group_cooldown",
        "circuit_open",
        "rate_limiter_skip",
        "not_handled",
    }
)


def probe_code_exists(code: str) -> bool | None:
    """一次轻量行情探测：判断标的真实存在（A2/方案 B 的有效性判定）。

    判定规则：
    - 行情接口返回基础数据（price > 0）→ ``True``（标的有效）；
    - 行情为空、且本次探测的降级链**只有** empty 事件（各源接口正常响应但
      查无此代码）→ ``False``（标的无效）；
    - 异常/超时/降级链含失败事件/降级链为空（所有源被熔断或跳过）→ ``None``
      （无法判定）。调用方**必须**保守回退到原 ``emit_error`` 出口。

    单次探测，不额外重试（底层 manager 既有 429 重试策略不改）；只有空结果分支
    才会调用，成功路径不增加请求。

    Args:
        code: 股票代码（sh600989 / 600989 等均可，data 层内部归一化）

    Returns:
        True = 标的存在；False = 标的无效；None = 探测不可用（未知）
    """
    try:
        from data import get_last_fallback_chain, get_quote

        quote = get_quote(code, use_cache=True)
    except Exception as exc:  # noqa: BLE001 - 探测失败必须降级为「未知」，不能冒泡
        log_silent_fallback("cli_base.probe_code_exists", exc)
        return None

    if quote is not None:
        checker = getattr(quote, "has_basic_data", None)
        if callable(checker) and checker():
            return True
        if getattr(quote, "price", None):
            return True
        # 拿到对象却无有效价格（停牌无报价等）：不臆断存在与否
        return None

    try:
        chain = get_last_fallback_chain("quote", code) or []
    except Exception as exc:  # noqa: BLE001 - 血缘读取失败同样降级为「未知」
        log_silent_fallback("cli_base.probe_code_exists.chain", exc)
        return None

    events = {str(item.get("event") or "") for item in chain if isinstance(item, Mapping)}
    events.discard("")
    if events & _PROBE_FAILURE_EVENTS:
        return None  # 有取数失败事件 → 无法确认"接口正常但无此标的"
    if not events:
        return None  # 链为空 = 一个源都没真正响应（熔断/限流跳过），不能判无效
    return False


def empty_result_envelope(
    reason: str,
    *,
    topic: str,
    code: str | None = None,
    data: Mapping[str, Any] | None = None,
) -> dict:
    """构造「标的有效但确无数据」的降级信封（exit 0 用）。

    复用 :mod:`common.data_quality` 的 ``envelope()``，保证与其它入口同源：
    ``status=degraded``、``conclusions_allowed=False``，文本模式可直接用
    ``render_header()`` 渲染同一份 ``data_quality``。

    Args:
        reason: 空结果原因码（no_events / no_reports / no_chip_data ...），
            同时写入顶层 ``empty_reason`` 与 ``data_quality.degraded_reasons``。
        topic: 数据域/主题名（announcement / chip / chip_distribution ...），
            写入 ``data_quality.required``，保持与既有入口的信封结构一致。
        code: 标的代码（仅用于取降级链；本函数不发起任何网络请求）。
        data: 空结构 body（默认 ``{"rows": []}``）；调用方按自身 JSON 顶层形状传入，
            以便保留旧键（如 chip.py 的 margin/holders/top_holders）。

    Returns:
        新 dict：空结构 + ``empty_reason`` + ``data_quality``。
    """
    from common import data_quality as dq

    body: dict[str, Any] = dict(data) if data is not None else {"rows": []}
    body["empty_reason"] = reason
    result = dq.envelope(
        body,
        required=(topic,),
        field_map={topic: ()},
        degraded=(topic,),
        code=code,
    )
    result["data_quality"]["degraded_reasons"] = [reason]
    return result


def emit_empty_result(
    label: str,
    json_output: bool,
    *,
    reason: str,
    topic: str,
    code: str | None = None,
    data: Mapping[str, Any] | None = None,
    json_payload: Any | None = None,
    heading: str | None = None,
) -> NoReturn:
    """「标的有效但确无数据」的统一出口：空结构 + 降级标记 + exit 0。

    与 :func:`emit_error` 的区别：本函数表达的是**合法业务结论**（标的有效、
    接口正常、确实没有该类数据），不是失败；必须 rc0，否则调度/CI 会误报。

    - JSON 模式：stdout 只输出纯 JSON（空结构 + data_quality 降级标记），
      "标的有效"提示写 stderr（与 emit_error 的提示位置一致，不污染 stdout）；
    - 文本模式：stdout 打印「标的有效，暂无 XX 数据」+ 数据完整性首行，不报错。

    Args:
        label: 面向人的数据名（公告 / 研报 / 资金面 / 筹码分布）
        json_output: 是否 JSON 模式
        reason: 空结果原因码（同时写 empty_reason 与 degraded_reasons）
        topic: 数据域/主题名
        code: 标的代码
        data: 信封 body（默认 {"rows": []}）
        json_payload: 覆盖 JSON 模式的完整输出（如向后兼容的裸数组 ``[]``）；
            默认输出 :func:`empty_result_envelope` 的信封
        heading: 文本模式标题（可选，打印在数据完整性首行之前）

    注意：函数不返回（``sys.exit(EXIT_OK)``）。
    """
    envelope = empty_result_envelope(reason, topic=topic, code=code, data=data)
    if json_output:
        payload = envelope if json_payload is None else json_payload
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print(
            f"标的有效，暂无{label}数据（{code or '?'}，empty_reason={reason}，exit 0）",
            file=sys.stderr,
        )
    else:
        from common import data_quality as dq

        if heading:
            print(heading)
        print(dq.render_header(envelope["data_quality"]))
        print(f"标的有效，暂无{label}数据（empty_reason={reason}）")
    sys.exit(EXIT_OK)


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
