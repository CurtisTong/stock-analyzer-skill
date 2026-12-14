#!/usr/bin/env python3
"""缠中说禅理论（缠论）实现（兼容层入口）。

包含：K线包含处理 → 分型 → 笔 → 线段 → 中枢 → 买卖点 → 背驰检测。
用于 A 股技术分析，纯算法实现，不依赖外部数据。

此文件为兼容层，实际实现已拆分到 chan/ 模块。

注意：模块 docstring 必须是文件的**第一个语句**——此前它排在 import 之后，
gen_script_catalog 因此把本脚本描述生成为「（无描述）」，CI 的
`gen_script_catalog --check` 恒红（P0-1，2026-11-27 审查）。
"""

from common.exceptions.silent_fallback import log_silent_fallback  # noqa: E402

# mypy: disable-error-code="attr-defined"

from chan import (
    chan_merge_inclusions,
    chan_fenxing,
    chan_bi,
    chan_xianduan,
    chan_zhongshu,
    _macd_area,
    chan_beichi,
    chan_maidian,
    chan_full_analysis,
)

__all__ = [
    "chan_merge_inclusions",
    "chan_fenxing",
    "chan_bi",
    "chan_xianduan",
    "chan_zhongshu",
    "_macd_area",
    "chan_beichi",
    "chan_maidian",
    "chan_full_analysis",
]


# ── 命令行快速测试 ──
if __name__ == "__main__":
    from common.cache import cleanup_tmp_files

    cleanup_tmp_files()

    import sys
    import json
    from common import normalize_quote_code
    from common.cli_base import attach_disclaimer, emit_error
    from kline import fetch as fetch_kline

    if len(sys.argv) < 2:
        print("用法: python3 chan.py <code>")
        sys.exit(1)

    _json_mode = "-j" in sys.argv or "--json" in sys.argv
    code = normalize_quote_code(sys.argv[1])
    try:
        records = fetch_kline(code, 240, 250)
        result = chan_full_analysis(records)
    except Exception as e:
        log_silent_fallback("chan.module", e)
        if _json_mode:
            # -j 失败契约：合法 JSON + 非 0 退出（修复前只有 stderr 文本）。
            emit_error(f"缠论分析失败 ({code}): {e}", True, code="compute_failed")
        print(f"❌ 缠论分析失败 ({code}): {e}", file=sys.stderr)
        sys.exit(1)

    # §13.5 第 4 条：缠论 JSON 顶层统一带免责声明（chan.py 只有 JSON 输出）。
    print(json.dumps(attach_disclaimer(result), ensure_ascii=False, indent=2, default=str))
    # §13.5 第 2 条：valid=false（K 线不足/笔序列不可靠）此前 exit 0，
    # 调度/LLM 把"分析失败"当"分析成功"。失败必须显性化为非 0 退出码。
    if result.get("error") or result.get("valid") is not True:
        # 失败契约：非 0 退出之外还要给人看的提示（stderr），不能只写进 JSON 字段
        # （tests/unit/test_cli_contract_remainder.py 的 chan-insufficient-kline 用例锁定）。
        print(f"❌ {result.get('error') or '缠论分析结果不可靠（valid != true）'}", file=sys.stderr)
        sys.exit(1)
