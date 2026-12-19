#!/usr/bin/env python3
"""时间样本外（walk-forward 训练选参 + 冻结测试）验证与证据落盘脚本。

与 ``scripts/dev/oos_refresh.py`` 的跨池刷新互补：跨池验证不能证明时间样本外
表现。本脚本对选定股票池逐个策略调用:

    python3 scripts/backtest.py --codes ... --strategy <name> \\
        --walk-forward --train-weights --train-days 120 --test-days 60 \\
        --n-windows 3 --top 5 -j

把结果转换为可复核的 ``time_oos`` 证据（逐窗测试日期、冻结权重、逐窗收益、
实际入池名单与指纹），经 ``strategies.oos_validation.save_time_oos_result``
写入 ``data/strategy_oos_validation.json``。最终状态一律由读取侧从证据复算：
只有满足门槛才升级 ``oos_verified`` / ``time_oos_verified=true``，否则保持
``in_sample`` 并记录未通过原因（不会因为“跑过”就自动授予认证）。

用法：
    python3 scripts/dev/oos_time_refresh.py --dry-run -j
    python3 scripts/dev/oos_time_refresh.py --strategies balanced,growth_momentum \\
        --pool-type large --train-days 120 --test-days 60 --n-windows 3 --top 5
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parent.parent.parent
SCRIPTS_DIR = PKG_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from business.screening_service import after_close_require_date  # noqa: E402
from data.config import is_trading_day  # noqa: E402
from dev.clock import market_now  # noqa: E402
from strategies.oos_validation import (  # noqa: E402
    build_time_oos_evidence,
    save_time_oos_result,
)

BACKTEST_SCRIPT = SCRIPTS_DIR / "backtest.py"
DEFAULT_STRATEGIES = (
    "balanced",
    "quality_value",
    "growth_momentum",
    "defensive",
    "turning_point",
    "ma_volume_momentum",
)
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_GATE = 2


def _parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="walk-forward 时间样本外验证与证据落盘")
    parser.add_argument("--strategies", default=",".join(DEFAULT_STRATEGIES), help="逗号分隔策略名")
    parser.add_argument("--pool-type", choices=["default", "large"], default="large")
    parser.add_argument("--codes", default=None, help="逗号分隔自定义代码（覆盖 pool-type）")
    parser.add_argument("--top", type=int, default=5)
    parser.add_argument("--train-days", type=int, default=120)
    parser.add_argument("--test-days", type=int, default=60)
    parser.add_argument("--n-windows", type=int, default=3)
    parser.add_argument("--eval-end-date", default=None, help="评估截止日 YYYY-MM-DD（历史回放）")
    parser.add_argument("--capital", type=float, default=100000)
    parser.add_argument("--commission", type=float, default=0.00025)
    parser.add_argument("--stamp-tax", type=float, default=0.001)
    parser.add_argument("--slippage", type=float, default=0.001)
    parser.add_argument("--min-commission", type=float, default=5.0)
    parser.add_argument("--timeout", type=float, default=1800.0, help="单策略超时秒数")
    parser.add_argument("--dry-run", action="store_true", help="只打印计划命令，不执行/不写文件")
    parser.add_argument("--force", action="store_true", help="跳过收盘后门禁")
    parser.add_argument("-j", "--json", action="store_true", help="输出 JSON")
    return parser.parse_args(argv)


def _strategies(args) -> list[str]:
    return [s.strip() for s in str(args.strategies).split(",") if s.strip()]


def _codes(args) -> list[str]:
    if args.codes:
        return [c.strip() for c in args.codes.split(",") if c.strip()]
    from multi_stock_backtest import load_codes

    return load_codes(None, args.pool_type)


def _gate(args) -> tuple[bool, str]:
    if args.force or args.dry_run or args.eval_end_date:
        return True, "跳过/历史截止（--force、--dry-run 或 --eval-end-date）"
    require_date = after_close_require_date(240)
    if require_date:
        return True, f"收盘后交易日，要求日 K 末根 {require_date}"
    now = market_now()
    if not is_trading_day(now.date()):
        return True, f"非交易日 {now.date().isoformat()}（使用最近收盘数据）"
    return False, f"交易日 {now.date().isoformat()} 盘中（<15:00）；收盘后再跑或加 --force"


def build_command(strategy: str, codes: list[str], args) -> list[str]:
    cmd = [
        sys.executable,
        str(BACKTEST_SCRIPT),
        "--strategy",
        strategy,
        "--codes",
        ",".join(codes),
        "--top",
        str(args.top),
        "--capital",
        str(args.capital),
        "--commission",
        str(args.commission),
        "--stamp-tax",
        str(args.stamp_tax),
        "--slippage",
        str(args.slippage),
        "--min-commission",
        str(args.min_commission),
        "--walk-forward",
        "--train-weights",
        "--train-days",
        str(args.train_days),
        "--test-days",
        str(args.test_days),
        "--n-windows",
        str(args.n_windows),
        "-j",
    ]
    if args.eval_end_date:
        cmd.extend(["--eval-end-date", args.eval_end_date])
    return cmd


def run_strategy(strategy: str, codes: list[str], args) -> dict:
    """执行单个策略 walk-forward 并把证据写入 OOS JSON（失败不落盘）。"""
    cmd = build_command(strategy, codes, args)
    try:
        proc = subprocess.run(
            cmd,
            cwd=PKG_ROOT,
            capture_output=True,
            text=True,
            timeout=args.timeout,
        )
    except subprocess.TimeoutExpired:
        return {"strategy": strategy, "error": f"超时 {args.timeout:.0f}s"}
    except Exception as exc:  # noqa: BLE001
        return {"strategy": strategy, "error": f"{type(exc).__name__}: {exc}"}

    if proc.returncode != 0:
        # 无有效窗口/取数失败：不写证据
        detail = (proc.stderr or proc.stdout or "").strip()[-300:]
        return {"strategy": strategy, "error": f"回测失败 rc={proc.returncode}: {detail}"}
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"strategy": strategy, "error": f"stdout 不是合法 JSON: {exc}"}
    if not isinstance(payload, dict) or payload.get("error"):
        return {"strategy": strategy, "error": payload.get("error") if isinstance(payload, dict) else "非 dict 输出"}

    validated_at = datetime.now().isoformat(timespec="seconds")
    evidence = build_time_oos_evidence(payload, pool_type=args.pool_type, validated_at=validated_at)
    record = save_time_oos_result(strategy, evidence)
    return {
        "strategy": strategy,
        "validation_status": record.get("validation_status"),
        "time_oos_verified": bool(record.get("time_oos_verified")),
        "n_valid_windows": evidence.get("n_valid_windows"),
        "oos_total_return_pct": evidence.get("oos_total_return_pct"),
        "oos_win_rate_pct": evidence.get("oos_win_rate_pct"),
        "oos_sharpe": evidence.get("oos_sharpe"),
        "effective_universe_size": evidence.get("effective_universe_size"),
        "validation_note": record.get("validation_note"),
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    strategies = _strategies(args)
    codes = _codes(args)
    gate_ok, gate_msg = _gate(args)
    if not gate_ok:
        payload = {"ok": False, "gate": gate_msg, "commands": []}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"❌ 门禁拒绝：{gate_msg}", file=sys.stderr)
        return EXIT_GATE

    commands = [build_command(name, codes, args) for name in strategies]
    if args.dry_run:
        payload = {
            "ok": True,
            "dry_run": True,
            "gate": gate_msg,
            "pool_type": args.pool_type,
            "code_count": len(codes),
            "commands": commands,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for cmd in commands:
                print(" ".join(cmd))
        return EXIT_OK

    results = [run_strategy(name, codes, args) for name in strategies]
    failed = [r for r in results if r.get("error")]
    summary = {
        "ok": not failed,
        "gate": gate_msg,
        "pool_type": args.pool_type,
        "code_count": len(codes),
        "results": results,
    }
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"股票池 {args.pool_type}：{len(codes)} 只 | 门禁：{gate_msg}")
        for row in results:
            if row.get("error"):
                print(f"❌ {row['strategy']}: {row['error']}")
            else:
                mark = "✅" if row.get("time_oos_verified") else "⚠️"
                print(
                    f"{mark} {row['strategy']}: {row['validation_status']} "
                    f"({row.get('n_valid_windows')} 窗, 收益 {row.get('oos_total_return_pct')}%, "
                    f"胜率 {row.get('oos_win_rate_pct')}%, 夏普 {row.get('oos_sharpe')}) — "
                    f"{row.get('validation_note')}"
                )
    return EXIT_OK if not failed else EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main())
