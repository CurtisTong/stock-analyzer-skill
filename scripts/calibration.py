#!/usr/bin/env python3
"""
专家校准数据管理 CLI。

用法:
  # 记录 debate 预测（使用 active 专家名，legacy 名会自动归一化）
  python3 scripts/calibration.py record --stock sh600989 --direction 看多 \
    --scores '{"value_institution":72,"lynch":65,"soros":55,"sector_specialist":68,
               "topic_leader":45,"risk_manager":50,"emotion_tech":40,"momentum_trader":55}'

  # 验证到期预测（默认30天窗口）
  python3 scripts/calibration.py verify            # 窗口由各专家 horizon 决定

  # 查看校准报告
  python3 scripts/calibration.py report

  # 查看待验证预测
  python3 scripts/calibration.py pending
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
    record_prediction,
    verify_predictions,
    get_calibration_report,
    get_pending_predictions,
    get_prediction_history,
    normalize_history_stock,
    compute_calibration_factor,
    compute_group_calibration,
    get_kline_return,
    get_lessons,
)


def cmd_decision(args):
    """仅在显式执行 decision 时追加研究依据，不触发预测或交易。"""
    from experts.decision_journal import record_decision

    row = record_decision(args.stock, args.reason, args.invalidation, args.review_date, args.pred_id)
    if args.json_output:
        print(json.dumps(row, ensure_ascii=False, indent=2))
        return
    print(f"已保存 {row['stock']} 的研究记录 {row['id']}，复核日 {row['review_date']}")


def _outcome(value):
    return {True: "命中", False: "未命中", None: "待核"}.get(value, "待核")


def _show_prediction(item):
    score = item["composite_score"]
    score_text = f"{score:g} 分" if score is not None else "评分未记录"
    pending = item["pending_experts"]
    status = "已结算" if item["verified"] else f"{len(pending)} 位待结算，其中 {len(item['due_experts'])} 位已到期"
    print(f"\n{item['date']}  {item['direction'] or '方向未记录'} · {score_text} · {status}")
    print(f"  预测 ID  {item['id'] or '未记录'}")
    for end, window in item["window_results"].items():
        print(
            f"  截至 {end}  {window['actual_return']:+.2f}% · {window['actual_direction']} · 总体{_outcome(window['correct'])}"
        )
        for name, vote in window["experts"].items():
            print(f"    {name}  {vote['score']:g} 分 · {vote['direction']} · {_outcome(vote['correct'])}")
    if not item["window_results"] and (item["verified"] or item["actual_return"] is not None):
        value = item["actual_return"]
        text = f"{value:+.2f}%" if value is not None else "未记录"
        print(f"  旧记录收益 {text}，分窗口结果未记录")
    for name in pending:
        end = item["expert_horizons"].get(name) or item["verify_after"] or "日期未记录"
        state = "到期待取价" if name in item["due_experts"] else "待验证"
        print(f"  {name}  {end} · {state}")


def cmd_history(args):
    """只读展示原始判断、失效条件和按到期日保存的验证结果。"""
    from experts.decision_journal import list_decisions

    stock = normalize_history_stock(args.stock)
    decisions = list_decisions(stock, due_only=args.due_only)[::-1]
    predictions = get_prediction_history(stock)
    if args.due_only:
        linked = {row["pred_id"] for row in decisions if row["pred_id"]}
        predictions = [p for p in predictions if p["id"] in linked or p["due_experts"]]
    if args.limit is not None:
        if args.limit < 1:
            raise ValueError("--limit 必须为正整数")
        predictions = predictions[: args.limit]
        decisions = decisions[: args.limit]
    if args.json_output:
        payload = {"stock": stock, "predictions": predictions, "decisions": decisions}
        print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
        return
    print(f"{stock} 研究复盘 · {len(decisions)} 条研究记录 · {len(predictions)} 条预测")
    if not decisions and not predictions:
        print("暂无到期复核项" if args.due_only else "暂无本地记录")
        return
    for row in decisions:
        state = "已到复核日" if row["due"] else "尚未到期"
        print(f"\n{row['created_at'][:10]}  复核日 {row['review_date']} · {state}")
        print(f"  判断依据  {row['reason']}\n  失效条件  {row['invalidation']}")
        if row["pred_id"]:
            print(f"  关联预测  {row['pred_id']}")
    for item in predictions:
        _show_prediction(item)
    print("\n仅展示本地历史记录，未重新取价。历史表现不构成投资建议。")


def cmd_record(args):
    """记录一次 debate 预测。"""
    try:
        scores = json.loads(args.scores)
    except json.JSONDecodeError:
        print(f"错误: --scores 不是有效的 JSON: {args.scores}", file=sys.stderr)
        sys.exit(1)

    pred_id = record_prediction(
        stock_code=args.stock,
        expert_scores=scores,
        direction=args.direction,
        composite_score=args.composite or 0.0,
        verify_days=args.verify_days,
    )
    print(f"已记录预测: {pred_id}")
    print(f"股票: {args.stock} | 方向: {args.direction}")
    # （v1.26.0）打印**实际写入的**验证日期：record_prediction 内部会把
    # 顶层 verify_after 取为 min(verify_days, 各专家 horizon 最短值)——
    # 短线专家 horizon=14 天，故实际是 14 天后而非 --verify-days 的 30 天后。
    actual_verify_after = ""
    try:
        for p in get_pending_predictions():
            if p.get("id") == pred_id:
                actual_verify_after = p.get("verify_after", "")
                break
    except Exception as exc:
        log_silent_fallback("calibration.cmd_record", exc)
        pass
    if actual_verify_after:
        print(f"验证日期: {actual_verify_after}（取各专家 horizon 最短窗口）")
    else:
        print(f"验证日期: {args.verify_days} 天后")


def cmd_verify(args):
    """验证到期的历史预测。"""
    # v2.4.3：默认使用真实价格回调获取实际收益率；
    # --no-price 仅标记到期（无网络环境），不更新专家校准数据
    price_fn = None if args.no_price else get_kline_return
    result = verify_predictions(days=args.days, get_price_fn=price_fn, mark_only=args.no_price)
    # --quiet 输出一行摘要，便于 crontab/定时任务直接调用
    if args.quiet:
        print(
            f"verify: verified={result['verified']} "
            f"updated_experts={result['updated_experts']} "
            f"skipped={result.get('skipped', 0)}"
        )
        return
    print(f"验证完成: {result['verified']} 条记录")
    print(f"更新专家校准: {result['updated_experts']} 位")
    if result.get("skipped"):
        print(f"跳过（无价格数据）: {result['skipped']} 条")

    if result["details"]:
        print("\n详情:")
        for d in result["details"]:
            if d.get("skipped"):
                print(f"  ⏭ {d['stock']} ({d['direction']}) -> 跳过（无价格）")
                continue
            status = "✓" if d.get("correct") else ("✗" if d.get("correct") is False else "?")
            ret = f"{d['actual_return']:+.1f}%" if d["actual_return"] is not None else "N/A"
            print(f"  {status} {d['stock']} ({d['direction']}) -> {ret}")


def cmd_factor(args):
    """查看当前校准因子（全局 + 分组）。"""
    global_factor = compute_calibration_factor()
    long_cal = compute_group_calibration("long_term")
    short_cal = compute_group_calibration("short_term")
    if args.json_output:
        import json as _json

        print(
            _json.dumps(
                {
                    "global": round(global_factor, 4),
                    "long_term": round(long_cal, 4),
                    "short_term": round(short_cal, 4),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    print(f"全局校准因子: {global_factor:+.4f} (范围 [-1, 1])")
    print(f"长线组校准因子: {long_cal:+.4f}")
    print(f"短线组校准因子: {short_cal:+.4f}")
    if short_cal < 0:
        print(f"  ⚠ 短线组校准为负，debate 信心将扣 {short_cal * 10:+.1f} 分")


def cmd_report(args):
    """查看校准报告。"""
    report = get_calibration_report()
    factor = compute_calibration_factor()
    if args.json_output:
        import json as _json

        print(
            _json.dumps(
                {
                    "report": report,
                    "calibration_factor": round(factor, 4),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    print(report)
    print(f"\n校准因子: {factor:+.4f}")


def cmd_pending(args):
    """查看待验证预测。"""
    pending = get_pending_predictions()
    if args.json_output:
        import json as _json

        print(
            _json.dumps(
                {
                    "count": len(pending),
                    "items": pending,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return
    if not pending:
        print("无待验证预测")
        return

    print(f"待验证预测: {len(pending)} 条")
    for p in pending:
        print(f"  {p['stock']} ({p['date']}) → {p['direction']} " f"| 验证日期: {p['verify_after']}")


def cmd_lessons(args):
    """查看各专家反思教训（debate 打分环节注入用）。

    v1.25 回流：SKILL.md Step 4 逐位专家打分前，把该专家的近几条教训
    注入其打分上下文（"你上轮在 X 上错了，因为...；本轮注意..."），
    而不是只在报告尾部渲染。
    """
    lessons = get_lessons(limit=args.limit)
    if args.json_output:
        import json as _json

        print(_json.dumps({"count": len(lessons), "experts": lessons}, ensure_ascii=False, indent=2))
        return
    if not lessons:
        print("无反思教训（校准数据中尚无错误结算）")
        return
    print(f"反思教训（{len(lessons)} 位专家）：")
    for name, items in lessons.items():
        print(f"\n◆ {name}")
        for item in items:
            print(f"  [{item.get('date', '')}] {item.get('stock', '')} {item.get('lesson', '')}")
            imp = item.get("improvement", "")
            if imp:
                print(f"    ↳ {imp}")


def main():
    parser = create_parser(description="专家校准数据管理")
    sub = parser.add_subparsers(dest="command", help="子命令")

    # record
    p_record = sub.add_parser("record", help="记录 debate 预测")
    p_record.add_argument("--stock", required=True, help="股票代码 (如 sh600989)")
    p_record.add_argument("--direction", required=True, help="预测方向 (强烈看多/看多/中性/看空/强烈看空)")
    p_record.add_argument("--scores", required=True, help="专家评分 JSON (如 '{\"buffett\":72,...}')")
    p_record.add_argument("--composite", type=float, default=0.0, help="调整后综合分")
    p_record.add_argument("--verify-days", type=int, default=30, help="验证窗口天数 (默认30)")

    # verify
    p_verify = sub.add_parser("verify", help="验证到期预测")
    p_verify.add_argument(
        "--days",
        type=int,
        default=30,
        help="[已废弃] 验证窗口改由各专家 horizon 决定（长线 180 日 / 短线 14 日），此参数不再生效",
    )
    p_verify.add_argument(
        "--no-price",
        action="store_true",
        help="仅标记到期不获取价格（无网络环境），不更新专家校准数据",
    )
    # --quiet 供 crontab/定时任务自动化调用
    p_verify.add_argument(
        "--quiet",
        action="store_true",
        help="仅输出一行摘要（适合定时任务自动化）",
    )

    # [review P1-20] 子命令的 -j 只做"兼容接收"，不再用默认 False 覆盖全局参数。
    # default=SUPPRESS：子命令未显式带 -j 时不写 namespace，全局 -j report 仍然生效；
    # 子命令带 -j 时（report -j）照常置 True，两种顺序均输出 JSON。
    # 注意：参数写成显式关键字（而非 **kwargs），且保持在各子命令原位置，
    # gen_script_catalog 的 AST 契约提取顺序才不会漂移。

    # report
    p_report = sub.add_parser("report", help="查看校准报告")
    p_report.add_argument(
        "-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS, help="输出 JSON"
    )

    # factor
    p_factor = sub.add_parser("factor", help="查看校准因子（全局 + 分组）")
    p_factor.add_argument(
        "-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS, help="输出 JSON"
    )

    # pending
    p_pending = sub.add_parser("pending", help="查看待验证预测")
    p_pending.add_argument(
        "-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS, help="输出 JSON"
    )

    # lessons（v1.25 反思记忆回流：打分环节注入）
    p_lessons = sub.add_parser("lessons", help="查看各专家反思教训（debate 打分注入用）")
    p_lessons.add_argument(
        "--limit",
        type=int,
        default=None,
        help="每位专家最多显示的教训条数（默认全部）",
    )
    p_lessons.add_argument(  # [review P1-20] 同上，不覆盖全局 -j
        "-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS, help="输出 JSON"
    )

    history = sub.add_parser("history", help="只读复盘单股研究记录及各期限预测结果")
    history.add_argument("--stock", required=True, help="股票代码，建议带交易所前缀")
    history.add_argument("--limit", type=int, help="研究记录和预测各自最多展示最近 N 条")
    history.add_argument("--due-only", action="store_true", help="只看已到复核日的记录、关联预测及到期未结算预测")
    history.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)

    decision = sub.add_parser("decision", help="追加研究记录，不改变持仓与预测")
    decision.add_argument("--stock", required=True, help="股票代码，建议带交易所前缀")
    decision.add_argument("--reason", required=True, help="判断依据")
    decision.add_argument("--invalidation", required=True, help="可核验的判断失效条件")
    decision.add_argument("--review-date", required=True, help="计划复核日期 YYYY-MM-DD")
    decision.add_argument("--pred-id", help="关联同一标的的本地正式预测 ID")
    decision.add_argument("-j", "--json", action="store_true", dest="json_output", default=argparse.SUPPRESS)

    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        sys.exit(1)

    cmds = {
        "record": cmd_record,
        "verify": cmd_verify,
        "report": cmd_report,
        "factor": cmd_factor,
        "pending": cmd_pending,
        "lessons": cmd_lessons,
        "history": cmd_history,
        "decision": cmd_decision,
    }
    try:
        cmds[args.command](args)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
