"""RSI 自我迭代决策记录的契约测试（2026-12-02；2026-12-03 增强对账）。

CI 不重新下载真实行情（协议与稳定性），但必须保证：
1. `docs/design/rsi-decision.json` 的 applied 配置与 `rsi.yaml` 一致；
   evidence 的 sha256 是可追溯的（不要求快照随仓库分发，但格式必须合法）；
2. 合成 fixture 的预期决策与 fixture sha256 对得上，防止 fixture 被替换后测试假绿；
3. 闭环说明文档存在，且 `rsi_iteration --check` 的 record-only 路径能通过；
4. 记录 schema v2 的完整字段（config/params/universe_fingerprint/pending_actions/
   history）存在，缺任一即不可复现。
"""

from __future__ import annotations

import gzip
import json
import re
from pathlib import Path

import rsi_iteration as it
from config.rsi import get_rsi_config

ROOT = Path(__file__).resolve().parents[2]
RECORD_PATH = ROOT / "docs" / "design" / "rsi-decision.json"
FIXTURE_DECISION = ROOT / "tests" / "fixtures" / "rsi" / "synthetic_decision.json"
LOOP_DOC = ROOT / "docs" / "design" / "rsi-evidence-loop.md"
BAOSTOCK_CORE = ROOT / "tests" / "fixtures" / "rsi" / "baostock_core.json.gz"
BAOSTOCK_EXT = ROOT / "tests" / "fixtures" / "rsi" / "baostock_extended.json.gz"


def _load(path: Path) -> dict:
    assert path.is_file(), f"缺少文件：{path}"
    return json.loads(path.read_text(encoding="utf-8"))


def test_production_record_matches_applied_config():
    record = _load(RECORD_PATH)
    assert record["schema_version"] == it.RECORD_SCHEMA_VERSION
    cfg = get_rsi_config()
    applied = record["applied"]
    assert applied["scoring_enabled"] == bool(cfg["scoring"]["enabled"])
    assert applied["adaptive_enabled"] == bool(cfg["adaptive"]["enabled"])
    assert record["config"] == it._config_fingerprint()
    assert record["evidence"]["artifact_status"] in {"bundled", "external-not-bundled"}
    assert re.fullmatch(r"[0-9a-f]{64}", record["evidence"]["sha256"])
    assert record["evidence"]["n_pools"] == 2
    assert record["evidence"]["universe_fingerprint"]
    assert record["evidence"]["codes"]
    assert set(it._PARAM_KEYS) <= set(record["evidence"]["params"])
    assert record["hypotheses"], "记录必须包含验收假设"
    assert record["scoring_gate"]["status"] in {"pass", "fail", "insufficient", "skipped"}
    assert isinstance(record["pending_action"], bool)
    assert isinstance(record["pending_actions"], dict)
    assert isinstance(record["history"], list) and record["history"], "迭代轨迹不得为空"
    assert record["history"][-1]["evidence"]["sha256"] == record["evidence"]["sha256"]
    # 时间分段验证（H2）与 dirty 追溯指纹
    assert record["scoring_gate"]["time_split"]["split_day"]
    assert record["scoring_gate"]["time_split"]["h2_status"] in {"pass", "fail", "insufficient"}
    assert "patch_sha256" in record["git"]


def test_fixture_decision_hash_matches_fixture():
    decision = _load(FIXTURE_DECISION)
    fixture = FIXTURE_DECISION.parent / "synthetic_bars.json.gz"
    assert fixture.is_file()
    assert decision["fixture_sha256"] == it.sha256_file(fixture)
    assert decision["purpose"].startswith("合成 fixture")


def test_loop_document_exists_and_mentions_entrypoint():
    text = LOOP_DOC.read_text(encoding="utf-8")
    assert "rsi_iteration.py" in text
    assert "rsi_evidence.py" in text
    assert "sha256" in text.lower()
    assert "--strict" in text


def test_record_only_check_passes():
    record = _load(RECORD_PATH)
    errors, _warnings = it.check_record(record)
    assert errors == []


def test_canonical_oos_snapshots_match_record():
    record = _load(RECORD_PATH)
    assert record["evidence"]["n_pools"] == 2
    pools = record["evidence"]["pools"]
    assert [p["snapshot"] for p in pools] == ["baostock_core.json.gz", "baostock_extended.json.gz"]
    assert [p["sha256"] for p in pools] == [it.sha256_file(BAOSTOCK_CORE), it.sha256_file(BAOSTOCK_EXT)]
    assert pools[0]["universe_fingerprint"] != pools[1]["universe_fingerprint"]
    for pool, path in zip(pools, (BAOSTOCK_CORE, BAOSTOCK_EXT)):
        assert pool["n_stocks"] >= 30
        assert pool["bundled"] is True
        assert path.is_file()
        payload = json.loads(gzip.decompress(path.read_bytes()))
        for meta in payload.values():
            assert meta.get("adjust") == "qfq"
            assert meta.get("source") == "baostock"


def test_canonical_oos_strict_check_passes():
    record = _load(RECORD_PATH)
    errors, warnings = it.check_record(record, snapshot_path=[BAOSTOCK_CORE, BAOSTOCK_EXT], strict=True)
    assert errors == []
    # 允许「记录生成于 dirty 工作区」的提示（CI 干净树时为空）
    assert all("dirty" in w for w in warnings)
