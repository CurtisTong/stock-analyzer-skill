"""RSI 证据快照/清单/打包的回归测试（2026-12-02 自我迭代闭环）。

锁定：
- .json / .json.gz 都能读；缺文件/坏 JSON 必须是 EvidenceError，不能是 traceback；
- manifest 的 sha256/样本统计可校验，篡改必失败；
- pack 是确定性 tar.gz，manifest 与 snapshot 同包，便于外部交付。
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tarfile
from pathlib import Path

import pytest

from rsi_evidence import (
    EvidenceError,
    build_manifest,
    load_snapshot,
    pack_evidence,
    sha256_file,
    snapshot_summary,
    verify_manifest,
)


def _bars(n=4):
    return {
        "sh000001": {"name": "指数", "rows": [{"day": f"2025-01-0{i + 1}", "close": 100 + i} for i in range(n)]},
        "sh600000": {"name": "测试", "rows": [{"day": f"2025-01-0{i + 1}", "close": 10 + i} for i in range(n)]},
    }


def _write(path: Path, payload: dict, *, gz: bool = False) -> Path:
    raw = json.dumps(payload, ensure_ascii=False).encode()
    if gz:
        path.write_bytes(gzip.compress(raw, mtime=0))
    else:
        path.write_bytes(raw)
    return path


class TestLoadSnapshot:
    def test_plain_and_gzip(self, tmp_path):
        p1 = _write(tmp_path / "a.json", _bars())
        p2 = _write(tmp_path / "b.json.gz", _bars(), gz=True)
        assert load_snapshot(p1)["sh600000"]["name"] == "测试"
        assert load_snapshot(p2)["sh600000"]["name"] == "测试"

    def test_missing_is_evidence_error(self, tmp_path):
        with pytest.raises(EvidenceError, match="不存在"):
            load_snapshot(tmp_path / "nope.json")

    def test_bad_json_is_evidence_error(self, tmp_path):
        p = tmp_path / "bad.json"
        p.write_text("{not json", encoding="utf-8")
        with pytest.raises(EvidenceError, match="无法解析"):
            load_snapshot(p)


class TestManifest:
    def test_summary_and_verify(self, tmp_path):
        p = _write(tmp_path / "bars.json", _bars())
        payload = load_snapshot(p)
        summary = snapshot_summary(payload)
        assert summary["n_symbols"] == 2
        assert summary["n_stocks"] == 1
        assert summary["n_bars"] == 4
        assert summary["n_bars_total"] == 8
        assert summary["has_index"] is True
        manifest = build_manifest(payload, source="test", snapshot_path=p)
        assert manifest["sha256"] == sha256_file(p)
        assert verify_manifest(manifest, p) == []

    def test_tamper_detected(self, tmp_path):
        p = _write(tmp_path / "bars.json", _bars())
        manifest = build_manifest(load_snapshot(p), source="test", snapshot_path=p)
        p.write_bytes(p.read_bytes() + b"\n")
        errors = verify_manifest(manifest, p)
        assert any("sha256" in e for e in errors)

    def test_missing_sha_rejected(self, tmp_path):
        p = _write(tmp_path / "bars.json", _bars())
        assert any("sha256" in e for e in verify_manifest({}, p))


class TestPack:
    def test_pack_is_deterministic_and_contains_manifest(self, tmp_path):
        p = _write(tmp_path / "bars.json.gz", _bars(), gz=True)
        r1 = pack_evidence(p, tmp_path / "out1", source="test")
        r2 = pack_evidence(p, tmp_path / "out2", source="test")
        assert Path(r1["pack"]).read_bytes() == Path(r2["pack"]).read_bytes()
        with tarfile.open(r1["pack"], "r:gz") as tar:
            names = set(tar.getnames())
            packed = json.loads(tar.extractfile("manifest.json").read())
        assert names == {"manifest.json", "bars.json.gz"}
        assert packed["sha256"] == hashlib.sha256(p.read_bytes()).hexdigest()


class TestPackDeterminismAcrossMtime:
    def test_source_date_epoch_makes_pack_reproducible(self, tmp_path, monkeypatch):
        """同内容不同 mtime：设 SOURCE_DATE_EPOCH 后 pack 字节必须一致。"""
        left = tmp_path / "left"
        right = tmp_path / "right"
        left.mkdir()
        right.mkdir()
        p1 = _write(left / "bars.json.gz", _bars(), gz=True)
        p2 = right / "bars.json.gz"
        p2.write_bytes(p1.read_bytes())
        os.utime(p1, (1_000_000, 1_000_000))
        os.utime(p2, (2_000_000, 2_000_000))
        monkeypatch.setenv("SOURCE_DATE_EPOCH", "0")
        r1 = pack_evidence(p1, tmp_path / "out1", source="test")
        r2 = pack_evidence(p2, tmp_path / "out2", source="test")
        assert r1["sha256"] == r2["sha256"]
        assert r1["manifest"]["generated_at"] == "1970-01-01T00:00:00+00:00"
