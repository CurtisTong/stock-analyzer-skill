#!/usr/bin/env python3
"""08:45 盘前策略卡（runner 内容 owner）。

数据：market_anchor.analyze(fetch_portfolio=False, fetch_rotation=False,
fetch_northbound=False) + 可选隔夜美股/VIX 报价。落盘 JSON+Markdown 到
scripts/data/premarket_card.{json,md}，按需推送内容 webhook。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
_REPO_ROOT = _SCRIPTS_DIR.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from webhook import push_content  # noqa: E402

DEFAULT_JSON = _SCRIPTS_DIR / "data" / "premarket_card.json"
DEFAULT_MD = _SCRIPTS_DIR / "data" / "premarket_card.md"
OVERNIGHT_CODES = ("us:^gspc", "us:^ixic", "us:^dji", "us:^vix", "us:spy")
logger = logging.getLogger(__name__)


def _default_quotes(codes: tuple[str, ...]) -> list[dict[str, Any]]:
    from data import get_quotes

    rows = get_quotes(list(codes), use_cache=False)
    return [q.to_dict() for q in rows]


def _normalize_quotes(raw: object) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw, (list, tuple)):
        return out
    for item in raw:
        if isinstance(item, dict):
            out.append(item)
        elif hasattr(item, "to_dict"):
            out.append(item.to_dict())
    return out


def render_card(record: dict[str, Any]) -> str:
    payload = record.get("payload") or {}
    dq = payload.get("data_quality") or {}
    overnight = record.get("overnight") or []
    lines = [
        f"# 08:45 盘前策略卡（{record.get('generated_at', '')}）",
        f"> 生成时间：{record.get('generated_at')} | 数据口径：盘前可得的最新快照，非实时开盘价",
        "",
        "## 市场状态（沿用最近收盘口径）",
        f"- 市场状态：{payload.get('regime_label_zh', '未知')} ({payload.get('regime', 'unknown')})，"
        f"置信度 {payload.get('regime_confidence', 'unknown')}",
        f"- 指数：{payload.get('index_code', '-')} {payload.get('index_change_pct', '-')}%",
        f"- 数据降级字段：{dq.get('degraded_fields') or []}",
        "",
        "## 隔夜外盘参考",
    ]
    if overnight:
        for row in overnight:
            code = row.get("code", "-")
            name = row.get("name") or code
            change = row.get("change_pct")
            price = row.get("price")
            lines.append(
                f"- {name} ({code})：{price if price is not None else '-'} / {change if change is not None else '-'}%"
            )
    else:
        lines.append("- 隔夜外盘数据不可用（数据源缺失或限流），请勿据此补猜数值。")
    lines.extend(
        [
            "",
            "## 盘前观察",
            "- 仅作数据汇总与风险观察参考，不构成交易指令；开盘后需以实时数据复核。",
            "> AI 辅助生成，仅供参考，不构成投资建议。",
        ]
    )
    return "\n".join(lines)


def capture_card(
    output_json: Path = DEFAULT_JSON,
    output_md: Path = DEFAULT_MD,
    *,
    analyze_fn: Callable[..., dict[str, Any]] | None = None,
    quotes_fn: Callable[[tuple[str, ...]], object] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    generated = now or datetime.now()
    target_date = os.environ.get("TARGET_DATE", "")
    if target_date and target_date != generated.date().isoformat():
        raise ValueError(
            f"premarket_card 不支持历史日回补：TARGET_DATE={target_date} 与当前日 {generated.date().isoformat()} 不一致"
        )
    if analyze_fn is None:
        from market_anchor import analyze

        fn = analyze
    else:
        fn = analyze_fn
    payload = fn(fetch_portfolio=False, fetch_rotation=False, fetch_northbound=False)
    overnight: list[dict[str, Any]] = []
    overnight_error = ""
    try:
        overnight = _normalize_quotes((quotes_fn or _default_quotes)(OVERNIGHT_CODES))
    except Exception as exc:  # noqa: BLE001 - 隔夜参考失败不得阻断盘前卡
        logger.warning("premarket_card 隔夜外盘获取失败: %s", exc)
        overnight_error = str(exc)
    record: dict[str, Any] = {
        "slot": "premarket",
        "slot_at": "08:45",
        "target_date": target_date,
        "generated_at": generated.isoformat(timespec="seconds"),
        "source": "market_anchor.analyze(fetch_portfolio=False, fetch_rotation=False, fetch_northbound=False) + overnight quotes",
        "overnight": overnight,
        "overnight_error": overnight_error,
        "data_quality": payload.get("data_quality"),
        "payload": payload,
    }
    markdown = render_card(record)
    record["markdown"] = markdown
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_md.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_json.with_suffix(output_json.suffix + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(output_json)
    tmp_md = output_md.with_suffix(output_md.suffix + ".tmp")
    tmp_md.write_text(markdown + "\n", encoding="utf-8")
    tmp_md.replace(output_md)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="08:45 盘前策略卡")
    parser.add_argument("--output-json", default=str(DEFAULT_JSON))
    parser.add_argument("--output-md", default=str(DEFAULT_MD))
    args = parser.parse_args(argv)
    try:
        record = capture_card(Path(args.output_json), Path(args.output_md))
    except Exception as exc:  # noqa: BLE001 - CLI 顶层必须给非零退出与原因
        logger.exception("premarket_card 失败: %s", exc)
        print(f"premarket_card 失败: {exc}", file=sys.stderr)
        return 3
    payload = record.get("payload") or {}
    print(
        f"premarket_card ok date={record.get('target_date') or record.get('generated_at', '')[:10]} "
        f"regime={payload.get('regime')} overnight={len(record.get('overnight') or [])}",
        flush=True,
    )
    push_content(record["markdown"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
