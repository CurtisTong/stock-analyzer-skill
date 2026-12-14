#!/usr/bin/env python3
"""覆盖率趋势基线门禁（review 2026-11-30 第七轮 P1：覆盖率缺趋势基线）。

背景：ci.yml 已有两档覆盖率**绝对阈值**门禁（``.coveragerc`` fail_under=48 /
``.coveragerc-core`` fail_under=57），但它们只能拦住"跌破下限"，拦不住
"缓慢下滑但仍高于下限"的趋势退化（例：59.5% → 58.0% 全仓仍 ≥48，门禁照绿）。
本脚本把 CI 实测的两档 line-rate 记入 tracked 基线
（``data/coverage_baseline.json``），后续运行与基线逐档对比：实际值比基线低出
容差（默认 1.0pp）即红，把"趋势下降"变成可复现门禁。

两档来源与 ci.yml 的两个覆盖率 step 一一对应（同一 checks job 内先生成 XML）：

  - ``full``：``coverage-full.xml``（``pytest --cov=scripts --cov-report=xml:coverage-full.xml``）
  - ``core``：``coverage-core.xml``（``COVERAGE_RCFILE=.coveragerc-core`` 的核心 10 目录）

初始基线取 **CI 既有实测值**（review 2026-11-30 §P0-1：checks job 首次 16/16 真绿
时全仓 59.46% / 核心 71.29%），不是本机解释器数字——本地（如 Python 3.15）与 CI
（3.11/3.12/3.13）的 line-rate 有几 pp 的解释器/依赖差异，用 CI 数字做 tracked
基线才能保证"CI 首次运行与基线一致；只有真实下降才红"。

判定语义：

  - ``--check``：``actual < baseline - tolerance`` → exit 1，并列出每档差值；
    缺 XML → 跳过 + 告警（exit 0，本地未跑覆盖率不应误红；CI 中两档 XML 由前序
    step 生成，缺失说明前序 step 已红）；XML 损坏 / 基线缺该档位 → exit 1。
  - ``--update``：把解析到的 actual 写回基线（``recorded_at`` 刷新为北京时间日期，
    ``source`` 按 ``GITHUB_ACTIONS`` 标记 ci/local），保留该档位其它字段；缺 XML
    的档位保持原基线不动。
  - 默认（无 ``--check``/``--update``）：只打印对比报告，exit 0。

用法::

    python3 scripts/dev/coverage_check.py                 # 报告（exit 0）
    python3 scripts/dev/coverage_check.py --check         # CI 门禁（回归超容差 exit 1）
    python3 scripts/dev/coverage_check.py --update        # 更新 tracked 基线
    python3 scripts/dev/coverage_check.py -j              # JSON 输出（供 LLM/脚本消费）
    python3 scripts/dev/coverage_check.py --file full=/tmp/full.xml --file core=/tmp/core.xml
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASELINE = REPO_ROOT / "data" / "coverage_baseline.json"
# 默认两档 XML 锚定仓库根（CI 与"从仓库根跑 pytest"的本地场景一致），
# --file 覆盖值按当前工作目录解析（贴近常见 CLI 语义）。
DEFAULT_TIERS: tuple[tuple[str, Path], ...] = (
    ("full", REPO_ROOT / "coverage-full.xml"),
    ("core", REPO_ROOT / "coverage-core.xml"),
)
DEFAULT_TOLERANCE = 1.0
# 北京时间固定 UTC+8（中国无夏令时），recorded_at 用日期，便于人读与 diff。
BEIJING_TZ = timezone(timedelta(hours=8))

STATUS_OK = "ok"
STATUS_REGRESSED = "regressed"
STATUS_MISSING_XML = "missing_xml"
STATUS_INVALID_XML = "invalid_xml"
STATUS_MISSING_BASELINE = "missing_baseline"

STATUS_ICONS = {
    STATUS_OK: "✅",
    STATUS_REGRESSED: "❌",
    STATUS_MISSING_XML: "⚠️",
    STATUS_INVALID_XML: "❌",
    STATUS_MISSING_BASELINE: "❌",
}


class CoverageXmlError(Exception):
    """coverage.py XML 缺少可解析的覆盖率字段。"""


@dataclass(frozen=True)
class TierResult:
    """单档（full / core）的基线对比结果。"""

    name: str
    path: Path
    actual: float | None = None
    baseline: float | None = None
    delta_pp: float | None = None
    status: str = STATUS_OK
    detail: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "path": str(self.path),
            "actual": self.actual,
            "baseline": self.baseline,
            "delta_pp": self.delta_pp,
            "status": self.status,
            "detail": self.detail,
        }


def parse_line_rate(path: Path) -> float:
    """解析 coverage.py XML 的 line-rate，返回百分比（两位小数）。

    coverage.py 的 ``line-rate`` 是 0~1 的小数（如 ``0.5946`` → 59.46%）。
    老版本/裁剪版 XML 可能只有 ``lines-valid``/``lines-covered``，用它们兜底计算。
    """
    root = ET.parse(path).getroot()
    raw = root.get("line-rate")
    if raw is not None:
        return round(float(raw) * 100, 2)
    valid_raw = root.get("lines-valid")
    covered_raw = root.get("lines-covered")
    if valid_raw is not None and covered_raw is not None:
        valid = float(valid_raw)
        if valid > 0:
            return round(float(covered_raw) / valid * 100, 2)
    raise CoverageXmlError(f"缺少 line-rate / lines-valid+lines-covered 属性: {path}")


def load_baseline(path: Path) -> dict[str, object]:
    """读取 tracked 基线；文件不存在返回空 dict（由调用方决定 skip/失败）。"""
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"基线文件顶层必须是对象: {path}")
    return {str(key): value for key, value in data.items()}


def _baseline_rate(baseline: dict[str, object], name: str) -> float | None:
    """取某档基线 line_rate；缺失/类型不对返回 None。"""
    entry = baseline.get(name)
    if not isinstance(entry, dict):
        return None
    rate = entry.get("line_rate")
    if isinstance(rate, bool) or not isinstance(rate, (int, float)):
        return None
    return round(float(rate), 2)


def evaluate_tier(name: str, path: Path, baseline: dict[str, object], tolerance: float) -> TierResult:
    """单档对比：actual 与 baseline 都可用时算 delta/status，否则给 skip/失败状态。"""
    if not path.is_file():
        return TierResult(name, path, status=STATUS_MISSING_XML, detail="XML 不存在")
    try:
        actual = parse_line_rate(path)
    except (CoverageXmlError, ET.ParseError, OSError, ValueError) as exc:
        return TierResult(name, path, status=STATUS_INVALID_XML, detail=str(exc))

    baseline_rate = _baseline_rate(baseline, name)
    if baseline_rate is None:
        return TierResult(
            name,
            path,
            actual=actual,
            status=STATUS_MISSING_BASELINE,
            detail="基线缺少该档位（先运行 --update 写入初始值）",
        )

    delta = round(actual - baseline_rate, 2)
    # 严格小于才算回归：delta == -tolerance 仍在容差边界内，视为通过。
    status = STATUS_REGRESSED if delta < -tolerance else STATUS_OK
    detail = "" if status == STATUS_OK else f"低于基线超过容差 {tolerance:.2f}pp"
    return TierResult(name, path, actual=actual, baseline=baseline_rate, delta_pp=delta, status=status, detail=detail)


def parse_file_overrides(values: list[str] | None) -> dict[str, Path]:
    """解析 ``--file NAME=PATH``，返回 name → 解析后的绝对路径。"""
    overrides: dict[str, Path] = {}
    for raw in values or []:
        name, sep, path_text = raw.partition("=")
        name = name.strip()
        path_text = path_text.strip()
        if not sep or not name or not path_text:
            raise ValueError(f"--file 需为 NAME=PATH 形式，实际 {raw!r}")
        overrides[name] = Path(path_text).expanduser().resolve()
    return overrides


def resolve_tiers(overrides: dict[str, Path]) -> list[tuple[str, Path]]:
    """默认 full/core 顺序在前（可被覆盖），未知档位按命令行顺序追加。"""
    tiers: list[tuple[str, Path]] = [(name, overrides.get(name, path)) for name, path in DEFAULT_TIERS]
    seen = {name for name, _ in DEFAULT_TIERS}
    for name, path in overrides.items():
        if name not in seen:
            tiers.append((name, path))
    return tiers


def _baseline_source() -> str:
    """基线来源标记：CI 上为 ci，本地更新为 local。"""
    return "ci" if os.environ.get("GITHUB_ACTIONS", "").strip().lower() == "true" else "local"


def _today_beijing() -> str:
    return datetime.now(BEIJING_TZ).date().isoformat()


def update_baseline(
    results: list[TierResult],
    baseline: dict[str, object],
    baseline_path: Path,
) -> list[str]:
    """把可用档位的 actual 写回基线，返回实际更新的档位名列表。

    保留每档既有字段（含 recorded_at/source 之外的自定义字段），只覆盖
    line_rate / recorded_at / source；缺 XML 的档位保持原值不动。
    """
    updated: list[str] = []
    for result in results:
        if result.actual is None:
            continue
        entry = baseline.get(result.name)
        merged = dict(entry) if isinstance(entry, dict) else {}
        merged["line_rate"] = result.actual
        merged["recorded_at"] = _today_beijing()
        merged["source"] = _baseline_source()
        baseline[result.name] = merged
        updated.append(result.name)
    if updated:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(
            json.dumps(baseline, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return updated


def _format_pct(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}%"


def _format_delta(value: float | None) -> str:
    return "-" if value is None else f"{value:+.2f}pp"


def _print_report(results: list[TierResult], baseline_path: Path, tolerance: float) -> None:
    print(f"覆盖率趋势基线对比（tolerance={tolerance:.2f}pp；基线：{baseline_path}）")
    for result in results:
        icon = STATUS_ICONS.get(result.status, "?")
        if result.status == STATUS_MISSING_XML:
            print(f"  {icon} {result.name:<5} 跳过：XML 不存在（{result.path}）")
        elif result.status == STATUS_INVALID_XML:
            print(f"  {icon} {result.name:<5} 解析失败：{result.detail}")
        elif result.status == STATUS_MISSING_BASELINE:
            print(f"  {icon} {result.name:<5} {_format_pct(result.actual)}  {result.detail}")
        else:
            print(
                f"  {icon} {result.name:<5} {_format_pct(result.actual)}  "
                f"基线 {_format_pct(result.baseline)}  Δ {_format_delta(result.delta_pp)}"
            )


def _build_payload(
    results: list[TierResult],
    baseline_path: Path,
    tolerance: float,
    mode: str,
    updated: list[str] | None = None,
) -> dict[str, object]:
    failed = [result.name for result in results if result.status in (STATUS_REGRESSED, STATUS_INVALID_XML)]
    blocked = [result.name for result in results if result.status == STATUS_MISSING_BASELINE]
    skipped = [result.name for result in results if result.status == STATUS_MISSING_XML]
    compared = [result.name for result in results if result.status == STATUS_OK]
    payload: dict[str, object] = {
        "mode": mode,
        "tolerance_pp": tolerance,
        "baseline_path": str(baseline_path),
        "baseline_exists": baseline_path.is_file(),
        "tiers": [result.to_dict() for result in results],
        "compared": compared,
        "skipped": skipped,
        "failed": bool(failed or (mode == "check" and blocked)),
        "regressed": failed,
        "missing_baseline": blocked,
    }
    if updated is not None:
        payload["updated"] = updated
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="覆盖率趋势基线门禁：对比 coverage XML 与 data/coverage_baseline.json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python3 scripts/dev/coverage_check.py --check\n"
            "  python3 scripts/dev/coverage_check.py --file full=/tmp/full.xml --file core=/tmp/core.xml -j"
        ),
    )
    parser.add_argument(
        "--file",
        action="append",
        default=None,
        metavar="NAME=PATH",
        help="覆盖某档位 XML 路径（可重复；默认读仓库根的两份 coverage XML）",
    )
    parser.add_argument(
        "--baseline",
        default=str(DEFAULT_BASELINE),
        metavar="PATH",
        help=f"基线 JSON 路径（默认 {DEFAULT_BASELINE.relative_to(REPO_ROOT)}）",
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=DEFAULT_TOLERANCE,
        metavar="PP",
        help=f"允许的最大下降百分点（默认 {DEFAULT_TOLERANCE:.1f}；actual < baseline - tolerance 才失败）",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="门禁模式：下降超过容差 exit 1")
    mode.add_argument("--update", action="store_true", help="把 actual 写回 tracked 基线")
    parser.add_argument("-j", "--json", action="store_true", help="JSON 输出")
    args = parser.parse_args(argv)

    if args.tolerance < 0:
        parser.error("--tolerance 不能为负数")
    try:
        overrides = parse_file_overrides(args.file)
    except ValueError as exc:
        parser.error(str(exc))

    tiers = resolve_tiers(overrides)
    baseline_path = Path(args.baseline).expanduser().resolve()
    try:
        baseline = load_baseline(baseline_path)
    except (OSError, ValueError) as exc:
        print(f"❌ 基线文件读取失败: {exc}", file=sys.stderr)
        return 1

    results = [evaluate_tier(name, path, baseline, args.tolerance) for name, path in tiers]
    mode_name = "update" if args.update else ("check" if args.check else "report")

    if args.update:
        try:
            updated = update_baseline(results, baseline, baseline_path)
        except OSError as exc:
            print(f"❌ 基线写入失败: {exc}", file=sys.stderr)
            return 1
        if args.json:
            print(
                json.dumps(
                    _build_payload(results, baseline_path, args.tolerance, mode_name, updated),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        print(f"覆盖率基线更新（tolerance={args.tolerance:.2f}pp；基线：{baseline_path}）")
        for result in results:
            if result.actual is None:
                print(f"  ⚠️ {result.name:<5} 跳过：无可用 XML（{result.detail or result.path}）")
            else:
                print(f"  ✅ {result.name:<5} {_format_pct(result.actual)} 记录为基线（source={_baseline_source()}）")
        if not updated:
            print("⚠️ 没有任何档位被更新（所有档位 XML 均缺失）")
        else:
            print(f"✅ 已回写 {len(updated)} 档基线 -> {baseline_path}")
        return 0

    payload = _build_payload(results, baseline_path, args.tolerance, mode_name)
    failed = bool(payload["failed"])

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if failed else 0

    _print_report(results, baseline_path, args.tolerance)
    compared = [result.name for result in results if result.status == STATUS_OK]
    skipped = [result.name for result in results if result.status == STATUS_MISSING_XML]
    if args.check:
        if failed:
            regressed = [result.name for result in results if result.status == STATUS_REGRESSED]
            invalid = [result.name for result in results if result.status == STATUS_INVALID_XML]
            missing = [result.name for result in results if result.status == STATUS_MISSING_BASELINE]
            reasons = []
            if regressed:
                reasons.append("下降超过容差: " + ", ".join(regressed))
            if invalid:
                reasons.append("XML 解析失败: " + ", ".join(invalid))
            if missing:
                reasons.append("基线缺档位: " + ", ".join(missing))
            print(f"\n❌ 覆盖率趋势门禁失败（{'；'.join(reasons)}）")
            print("   若确认下降是预期内的（如重构删除死代码），运行 --update 刷新基线并在评审中说明原因。")
            return 1
        print(f"\n结果：✅ 通过（{len(compared)} 档对比，{len(skipped)} 档跳过）")
        return 0

    print("\n结果：📊 仅报告（未启用 --check 门禁）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
