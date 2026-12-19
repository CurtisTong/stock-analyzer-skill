#!/usr/bin/env python3
"""
校准数据回填与管理 CLI（v2.4.3 引入）。

提供预测状态查看、批量验证、历史预测导入功能。
不做合成回填--历史财务/市场特征无法还原，合成预测不可信，从今天起累积。

用法:
  # 查看预测状态（pending/verified/expert 准确率）
  python3 scripts/calibration_backfill.py status

  # 批量验证到期预测（使用真实价格回调）
  python3 scripts/calibration_backfill.py verify --days 30

  # 从 JSON 文件导入历史预测记录
  python3 scripts/calibration_backfill.py import --file predictions.json

  # 结构化输出（review-2026-11-27 §4.11：此前 -j 被继承却从不输出 JSON）
  python3 scripts/calibration_backfill.py status -j
  python3 scripts/calibration_backfill.py verify --days 30 -j

  # 导入文件格式（每条记录）:
  # [{"stock": "sh600989", "date": "2026-06-01", "direction": "看多",
  #   "composite_score": 65.0,
  #   "expert_scores": {"value_institution": 72, "lynch": 65, ...}}, ...]
"""

import argparse
from common.cli_base import create_parser, handle_errors
import json
import sys
from pathlib import Path
from common.exceptions.silent_fallback import log_silent_fallback

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from experts.calibration import (
    MIN_CALIBRATION_SAMPLES,
    verify_predictions,
    get_calibration,
    get_pending_predictions,
    get_kline_return,
    get_benchmark_return,
    benchmark_verification_enabled,
    record_prediction,
)


def cmd_status(args):
    """查看预测状态与专家准确率。"""
    pending = get_pending_predictions()
    cal = get_calibration()
    json_output = bool(getattr(args, "json_output", False))

    # 结构化结果（字段覆盖文本输出的全部关键信息：待验证条数/明细 + 各专家准确率）
    experts = {}
    for name, rec in sorted(cal.items()):
        events = rec.get("events", 0)
        correct = rec.get("correct", 0)
        experts[name] = {
            "events": events,
            "correct": correct,
            "accuracy_pct": round(correct / events * 100, 2) if events > 0 else None,
            "status": "ok" if events >= MIN_CALIBRATION_SAMPLES else "insufficient",
            "insufficient_sample": events < MIN_CALIBRATION_SAMPLES,
            "last_updated": rec.get("last_updated", "-") or "-",
        }
    result = {
        "command": "status",
        "pending_count": len(pending),
        "pending": pending,
        "experts": experts,
    }

    if json_output:
        return result

    print("=" * 60)
    print("校准数据状态")
    print("=" * 60)
    print(f"\n待验证预测: {len(pending)} 条")
    for p in pending[:10]:
        print(f"  {p['stock']} ({p['date']}) -> {p['direction']} " f"| 验证日期: {p['verify_after']}")
    if len(pending) > 10:
        print(f"  ... 共 {len(pending)} 条")

    print("\n专家准确率:")
    print(f"  {'专家':<25} {'事件数':>6} {'正确':>6} {'准确率':>8} {'更新日期':<12}")
    print(f"  {'-' * 25} {'-' * 6} {'-' * 6} {'-' * 8} {'-' * 12}")
    for name, rec in sorted(cal.items()):
        events = rec.get("events", 0)
        correct = rec.get("correct", 0)
        if events >= MIN_CALIBRATION_SAMPLES:
            rate = f"{correct / events * 100:.0f}%"
        elif events > 0:
            rate = f"样本不足(n={events})"
        else:
            rate = "N/A"
        updated = rec.get("last_updated", "-") or "-"
        print(f"  {name:<25} {events:>6} {correct:>6} {rate:>8} {updated:<12}")
    return result


def cmd_verify(args):
    """批量验证到期预测。"""
    json_output = bool(getattr(args, "json_output", False))
    price_fn = None if args.no_price else get_kline_return
    benchmark_fn = get_benchmark_return if (not args.no_price and benchmark_verification_enabled()) else None
    result = verify_predictions(
        days=args.days,
        get_price_fn=price_fn,
        mark_only=args.no_price,
        get_benchmark_fn=benchmark_fn,
    )

    payload = {
        "command": "verify",
        "verified": result["verified"],
        "updated_experts": result["updated_experts"],
        "skipped": result.get("skipped", 0),
        # 详情在 JSON 模式一律带上（机器读比 --verbose 更可靠）
        "details": result.get("details") or [],
    }
    if json_output:
        return payload

    print(f"验证完成: {result['verified']} 条记录")
    print(f"更新专家校准: {result['updated_experts']} 位")
    if result.get("skipped"):
        print(f"跳过（无价格数据）: {result['skipped']} 条")

    if result["details"] and args.verbose:
        print("\n详情:")
        for d in result["details"]:
            if d.get("skipped"):
                print(f"  ⏭ {d['stock']} ({d['direction']}) -> 跳过（无价格）")
                continue
            status = "✓" if d.get("correct") else ("✗" if d.get("correct") is False else "?")
            ret = f"{d['actual_return']:+.1f}%" if d["actual_return"] is not None else "N/A"
            print(f"  {status} {d['stock']} ({d['direction']}) -> {ret}")
    return payload


def _fail(message: str, json_output: bool) -> None:
    """失败出口：JSON 模式在 stdout 输出合法 JSON，非 0 退出。

    review-2026-11-27 §4.11：本脚本继承了全局 `-j` 却从不输出 JSON，
    失败分支还只把中文打到 stderr 且 rc=1 —— 机器消费方既拿不到结构也拿不到
    错误码字段。这里统一成"JSON 模式 stdout 只有合法 JSON"的契约。
    """
    if json_output:
        print(json.dumps({"error": message}, ensure_ascii=False, indent=2))
    else:
        print(f"错误: {message}", file=sys.stderr)
    sys.exit(1)


def cmd_import(args):
    """从 JSON 文件导入历史预测记录。"""
    json_output = bool(getattr(args, "json_output", False))
    file_path = Path(args.file)
    if not file_path.exists():
        _fail(f"文件不存在: {file_path}", json_output)

    try:
        with open(file_path, encoding="utf-8") as f:
            records = json.load(f)
    except json.JSONDecodeError as e:
        _fail(f"JSON 解析失败: {e}", json_output)

    if not isinstance(records, list):
        _fail("文件内容应为 JSON 数组", json_output)

    imported = 0
    skipped = 0
    imported_records: list[dict] = []
    errors: list[dict] = []
    for rec in records:
        stock = rec.get("stock")
        direction = rec.get("direction", "中性")
        scores = rec.get("expert_scores", {})
        composite = rec.get("composite_score", 0.0)
        date = rec.get("date")

        if not stock or not scores:
            skipped += 1
            errors.append({"stock": stock, "error": "缺少 stock 或 expert_scores"})
            continue

        try:
            pred_id = record_prediction(
                stock_code=stock,
                expert_scores=scores,
                direction=direction,
                composite_score=float(composite),
                timestamp=date,
                market_state=rec.get("market_state"),
                horizon=rec.get("horizon"),
                confidence=rec.get("confidence"),
                probabilities=rec.get("probabilities"),
                abstained_experts=rec.get("abstained_experts"),
                rubric_version=rec.get("rubric_version"),
                model_version=rec.get("model_version"),
            )
            imported += 1
            imported_records.append({"id": pred_id, "stock": stock, "direction": direction})
            if not json_output:
                print(f"  ✓ {pred_id} ({stock} -> {direction})")
        except Exception as e:
            log_silent_fallback("calibration_backfill.cmd_import", e)
            print(f"  ✗ {stock}: {e}", file=sys.stderr)
            errors.append({"stock": stock, "error": str(e)})
            skipped += 1

    if not json_output:
        print(f"\n导入完成: {imported} 条记录, 跳过 {skipped} 条")

    return {
        "command": "import",
        "imported": imported,
        "skipped": skipped,
        "records": imported_records,
        "errors": errors,
    }


def _add_json_flag(sub_parser) -> None:
    """给子命令补 `-j/--json`（default=SUPPRESS 不覆盖全局值）。

    review-2026-11-27 §4.11：`-j` 只能在子命令**前面**写，写后面会
    "unrecognized arguments" rc=2。default=SUPPRESS 的写法（同 calibration.py）
    让两种顺序等价：子命令没显式带 -j 时不写 namespace，全局 -j 继续生效。
    """
    sub_parser.add_argument(
        "-j",
        "--json",
        action="store_true",
        dest="json_output",
        default=argparse.SUPPRESS,
        help="JSON 输出（等价全局 -j）",
    )


def build_parser() -> argparse.ArgumentParser:
    """构造 CLI 解析器（抽出为函数，测试可直接断言参数契约）。"""
    parser = create_parser(description="校准数据回填与管理")
    sub = parser.add_subparsers(dest="command", help="子命令")

    # status
    p_status = sub.add_parser("status", help="查看预测状态与专家准确率")
    _add_json_flag(p_status)

    # verify
    p_verify = sub.add_parser("verify", help="批量验证到期预测")
    p_verify.add_argument("--days", type=int, default=30, help="验证窗口天数 (默认30)")
    p_verify.add_argument("--no-price", action="store_true", help="仅标记到期不获取价格")
    p_verify.add_argument("-v", "--verbose", action="store_true", help="输出详情")
    _add_json_flag(p_verify)

    # import
    p_import = sub.add_parser("import", help="从 JSON 文件导入历史预测")
    p_import.add_argument("--file", required=True, help="JSON 文件路径")
    _add_json_flag(p_import)
    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(1)

    cmds = {
        "status": cmd_status,
        "verify": cmd_verify,
        "import": cmd_import,
    }
    result = cmds[args.command](args)
    # review §4.11：`-j` 此前被接受却忽略；现在统一在出口输出结构化结果
    if getattr(args, "json_output", False) and result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
