"""RSI 证据快照：加载 / 哈希 / 清单 / 打包 / 校验。

为什么单独做一个模块：
- 研究脚本（`rsi_event_study.py`、`rsi_score_backtest.py`、`rsi_p2_validation.py`、
  `rsi_gate_ablation.py`）此前各自拼默认路径，快照缺失时直接 traceback；
- 真实行情快照受数据源协议限制（腾讯明确禁止打包分发，东财/新浪无明确授权），
  不能随仓库/npm 包分发；仓库只提交**确定性合成 fixture** 作为 CI 证据，
  真实快照通过 `pack` 打成外部 evidence pack 交付；
- 任何结论都必须能追溯到「快照 sha256 + 参数 + 代码提交」，否则不叫可复现。

约定：
- 快照文件支持 `.json` / `.json.gz`；sha256 始终按**文件字节**计算（压缩文件按压缩后算）。
- 清单（manifest）只描述事实：来源、sha256、样本量、日期范围；不写结论。
- `pack` 产物是确定性 tar.gz（mtime/uid/gid 归零），便于归档和二次校验。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INDEX_CODE = "sh000001"
SCHEMA_VERSION = 1


class EvidenceError(RuntimeError):
    """证据快照缺失/损坏/哈希不匹配。"""


def resolve_path(path: str | Path) -> Path:
    """相对路径先按当前目录，再按仓库根解析（兼容从 scripts/ 或仓库根运行）。"""
    p = Path(path)
    if p.is_absolute() or p.exists():
        return p
    return PROJECT_ROOT / p


def sha256_file(path: str | Path) -> str:
    """计算文件 sha256（分块读取，避免大快照一次性进内存）。"""
    h = hashlib.sha256()
    with open(resolve_path(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_snapshot(path: str | Path) -> dict[str, Any]:
    """加载强制 JSON 对象快照；缺文件/空文件/非法 JSON 均抛 EvidenceError。"""
    p = resolve_path(path)
    if not p.is_file():
        raise EvidenceError(
            f"证据快照不存在：{p}\n"
            "  生成真实快照：PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py "
            "--datalen 800 --dump-bars <snapshot.json>\n"
            "  运行 CI 自检：python3 scripts/rsi_iteration.py --fixture"
        )
    try:
        raw = p.read_bytes()
        if p.suffix == ".gz":
            raw = gzip.decompress(raw)
        payload = json.loads(raw.decode("utf-8"))
    except (OSError, EOFError, UnicodeDecodeError, json.JSONDecodeError, gzip.BadGzipFile) as exc:
        raise EvidenceError(f"证据快照无法解析：{p}（{type(exc).__name__}: {exc}）") from exc
    if not isinstance(payload, dict) or not payload:
        raise EvidenceError(f"证据快照为空或不是 JSON 对象：{p}")
    return payload


def _rows_of(meta: Any) -> list[dict[str, Any]]:
    if not isinstance(meta, dict):
        return []
    rows = meta.get("rows")
    if not isinstance(rows, list):
        return []
    return [r for r in rows if isinstance(r, dict)]


def snapshot_summary(payload: dict[str, Any]) -> dict[str, Any]:
    """从快照 payload 提取样本事实（不依赖 rsi_event_study，避免循环导入）。"""
    dates: list[str] = []
    counts: list[int] = []
    stock_counts: list[int] = []
    for code, meta in payload.items():
        rows = _rows_of(meta)
        if not rows:
            continue
        counts.append(len(rows))
        if code != INDEX_CODE:
            stock_counts.append(len(rows))
        day = str(rows[0].get("day") or rows[0].get("date") or "")
        if day:
            dates.append(day[:10])
        last_day = str(rows[-1].get("day") or rows[-1].get("date") or "")
        if last_day:
            dates.append(last_day[:10])
    return {
        "n_symbols": len(counts),
        "n_stocks": len(stock_counts),
        # n_bars 只统计股票（不含指数），与事件研究/评分回测的"股票 × 根"口径一致
        "n_bars": sum(stock_counts),
        "n_bars_total": sum(counts),
        "min_bars": min(stock_counts) if stock_counts else 0,
        "max_bars": max(stock_counts) if stock_counts else 0,
        "date_range": [min(dates), max(dates)] if dates else [],
        "has_index": INDEX_CODE in payload,
    }


def build_manifest(
    payload: dict[str, Any],
    *,
    source: str,
    snapshot_path: str | Path | None = None,
    extra: dict[str, Any] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """生成可提交/可归档的证据清单；``generated_at`` 可固定以支持确定性 pack。"""
    summary = snapshot_summary(payload)
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": source,
        **summary,
    }
    if snapshot_path is not None:
        p = resolve_path(snapshot_path)
        manifest["snapshot"] = p.name
        manifest["sha256"] = sha256_file(p)
    if extra:
        manifest["extra"] = extra
    return manifest


def verify_manifest(manifest: dict[str, Any], snapshot_path: str | Path) -> list[str]:
    """校验清单与快照是否一致；返回错误列表（空表示通过）。"""
    errors: list[str] = []
    if not isinstance(manifest, dict):
        return ["manifest 不是 JSON 对象"]
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"manifest schema_version={manifest.get('schema_version')!r}，期望 {SCHEMA_VERSION}")
    p = resolve_path(snapshot_path)
    if not p.is_file():
        errors.append(f"快照不存在：{p}")
        return errors
    expected = manifest.get("sha256")
    if not expected:
        errors.append("manifest 缺少 sha256")
    else:
        actual = sha256_file(p)
        if actual != expected:
            errors.append(f"sha256 不匹配：manifest={expected} actual={actual}")
    try:
        payload = load_snapshot(p)
    except EvidenceError as exc:
        errors.append(str(exc))
        return errors
    summary = snapshot_summary(payload)
    for key in ("n_symbols", "n_stocks", "n_bars", "date_range"):
        if key in manifest and manifest[key] != summary[key]:
            errors.append(f"{key} 不一致：manifest={manifest[key]!r} actual={summary[key]!r}")
    return errors


def _tar_bytes(entries: Iterable[tuple[str, bytes]]) -> bytes:
    """确定性 tar.gz：mtime/uid/gid 归零，条目按调用方给定顺序写入。"""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode="w") as tar:
            for name, data in entries:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def pack_evidence(
    snapshot_path: str | Path,
    out_dir: str | Path,
    *,
    source: str = "external-snapshot",
    reports: Iterable[str | Path] = (),
) -> dict[str, Any]:
    """把快照 + 清单 + 可选报告打成一个可交付的 evidence pack。"""
    p = resolve_path(snapshot_path)
    payload = load_snapshot(p)
    # 清单时间：优先 SOURCE_DATE_EPOCH（可复现构建标准），否则回退快照 mtime。
    # 设了 SOURCE_DATE_EPOCH 时「同一快照字节 + 同一 epoch → 同一 pack 字节」；
    # 仅靠 mtime 无法跨复制保证确定性（copy 会改 mtime），故不要依赖默认值做归档比对。
    raw_epoch = os.environ.get("SOURCE_DATE_EPOCH")
    epoch = int(raw_epoch) if raw_epoch and raw_epoch.isdigit() else int(p.stat().st_mtime)
    stamp = datetime.fromtimestamp(epoch, timezone.utc).isoformat(timespec="seconds")
    manifest = build_manifest(payload, source=source, snapshot_path=p, generated_at=stamp)
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    entries: list[tuple[str, bytes]] = [
        ("manifest.json", manifest_bytes),
        (p.name, p.read_bytes()),
    ]
    for report in reports:
        rp = resolve_path(report)
        if rp.is_file():
            entries.append((f"reports/{rp.name}", rp.read_bytes()))
    out = resolve_path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    pack_path = out / f"rsi-evidence-{manifest['sha256'][:12]}.tar.gz"
    pack_path.write_bytes(_tar_bytes(entries))
    return {
        "pack": str(pack_path),
        "sha256": sha256_file(pack_path),
        "manifest": manifest,
    }


def _cmd_verify(args: argparse.Namespace) -> int:
    manifest: dict[str, Any] = {}
    if args.manifest:
        mp = resolve_path(args.manifest)
        if not mp.is_file():
            print(f"[error] 清单不存在：{mp}", file=sys.stderr)
            return 2
        manifest = json.loads(mp.read_text(encoding="utf-8"))
    elif args.sha256:
        manifest = {"schema_version": SCHEMA_VERSION, "sha256": args.sha256}
    else:
        print("[error] 需要 --manifest 或 --sha256", file=sys.stderr)
        return 2
    errors = verify_manifest(manifest, args.snapshot)
    if errors:
        for err in errors:
            print(f"[error] {err}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {"ok": True, "snapshot": str(resolve_path(args.snapshot)), "manifest": manifest},
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _cmd_manifest(args: argparse.Namespace) -> int:
    payload = load_snapshot(args.snapshot)
    manifest = build_manifest(payload, source=args.source, snapshot_path=args.snapshot)
    text = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
    if args.out:
        out = resolve_path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text + "\n", encoding="utf-8")
        print(f"清单：{out}")
    else:
        print(text)
    return 0


def _cmd_pack(args: argparse.Namespace) -> int:
    result = pack_evidence(args.snapshot, args.out_dir, source=args.source, reports=args.report or ())
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RSI 证据快照工具：verify / manifest / pack")
    sub = parser.add_subparsers(dest="command", required=True)

    verify = sub.add_parser("verify", help="校验快照 sha256 与样本统计")
    verify.add_argument("--snapshot", required=True)
    verify.add_argument("--manifest", default="")
    verify.add_argument("--sha256", default="")
    verify.set_defaults(func=_cmd_verify)

    manifest = sub.add_parser("manifest", help="生成/打印证据清单")
    manifest.add_argument("--snapshot", required=True)
    manifest.add_argument("--source", default="external-snapshot")
    manifest.add_argument("--out", default="")
    manifest.set_defaults(func=_cmd_manifest)

    pack = sub.add_parser("pack", help="打包快照+清单+报告为 tar.gz")
    pack.add_argument("--snapshot", required=True)
    pack.add_argument("--out-dir", default="evidence")
    pack.add_argument("--source", default="external-snapshot")
    pack.add_argument("--report", action="append", default=[])
    pack.set_defaults(func=_cmd_pack)

    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except EvidenceError as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
