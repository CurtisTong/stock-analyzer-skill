"""docs/code-review-2026-11-27.md §4.4 三项 OOS P1 的修复回归测试。

覆盖：
1. `registry.get_validation` 不再透传顶层 `validation_status`，改用 `pools`
   明细经 `evaluate_multi_pool` 重算（手写 JSON 无法伪造 oos_verified）。
2. `evaluate_multi_pool` 对"传了指纹但指纹为空"判 in_sample（双池独立性校验
   不再被空指纹整段跳过）。
3. 池结果写 `validated_at` + 默认 90 天 TTL（陈旧池不再永久参与联合判定）。

所有断言都针对旧实现的"失败面"：旧代码上这些用例会返回 oos_verified 或
直接抛 TypeError（`evaluate_multi_pool` 没有 pool_timestamps 形参）。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from strategies import oos_validation  # noqa: E402
from strategies.oos_validation import (  # noqa: E402
    OOS_POOL_MAX_AGE_DAYS,
    evaluate_multi_pool,
    load_oos_overrides,
    save_oos_result,
)
from strategies.registry import get_validation  # noqa: E402

PASSING = {"default": (60.0, 210, 5.0), "large": (55.0, 55, 3.0)}


@pytest.fixture(autouse=True)
def _isolate_oos_file(tmp_path: Path):
    """隔离 OOS JSON，避免污染 data/strategy_oos_validation.json。"""
    backup = oos_validation.OOS_FILE
    oos_validation.OOS_FILE = tmp_path / "strategy_oos_validation.json"
    yield oos_validation.OOS_FILE
    oos_validation.OOS_FILE = backup


def _write_json(payload: dict) -> None:
    oos_validation.OOS_FILE.write_text(json.dumps(payload), encoding="utf-8")


def _iso(days_ago: float) -> str:
    return (datetime.now() - timedelta(days=days_ago)).isoformat(timespec="seconds")


def _pool(win_rate=60.0, n=50, ret=5.0, fp="aaaa1111", validated_at=None) -> dict:
    pool = {
        "win_rate_pct": win_rate,
        "n_stocks": n,
        "total_return_pct": ret,
        "universe_fingerprint": fp,
    }
    if validated_at is not None:
        pool["validated_at"] = validated_at
    return pool


def _payload(pools: dict, *, status="oos_verified", note="✓ OOS", top_validated_at=None) -> dict:
    entry = {"validation_status": status, "validation_note": note, "pools": pools}
    if top_validated_at is not None:
        entry["validated_at"] = top_validated_at
    return {"balanced": entry}


# ═══════════════════════════════════════════════════════════════
# 1. get_validation 用 pools 重算，顶层 status 不再透传
# ═══════════════════════════════════════════════════════════════


class TestGetValidationRecomputesFromPools:
    def test_self_claimed_oos_verified_with_failing_pool_is_downgraded(self):
        """review 原文复现：手写 JSON 声明 oos_verified，池成绩却是 10%/5 只/-30%。"""
        _write_json(
            {
                "balanced": {
                    "validation_status": "oos_verified",
                    "pools": {"default": {"win_rate_pct": 10, "n_stocks": 5, "total_return_pct": -30}},
                }
            }
        )
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert "顶层状态与池结果不一致，已按池结果重算" in v["validation_note"]

    def test_consistent_pools_keep_oos_verified(self):
        """顶层与池重算一致（双池达标 + 指纹齐全 + 新鲜）→ 仍 oos_verified（不过度收紧）。"""
        now = _iso(0)
        _write_json(
            _payload(
                {
                    "default": _pool(60.0, 210, 5.0, "aaaa1111", now),
                    "large": _pool(55.0, 55, 3.0, "bbbb2222", now),
                }
            )
        )
        v = get_validation("balanced")
        assert v["validation_status"] == "oos_verified"
        # 额外字段仍透传（消费方要数字）
        assert "pools" in v
        assert v["validation_note"]

    def test_extra_fields_are_still_passed_through(self):
        """兼容性：win_rate_pct / n_stocks / validated_at 等字段必须继续透传。"""
        now = _iso(0)
        payload = _payload(
            {
                "default": _pool(60.0, 210, 5.0, "aaaa1111", now),
                "large": _pool(55.0, 55, 3.0, "bbbb2222", now),
            }
        )
        payload["balanced"].update({"win_rate_pct": 58.5, "n_stocks": 50, "validated_at": now})
        _write_json(payload)
        v = get_validation("balanced")
        assert v["win_rate_pct"] == 58.5
        assert v["n_stocks"] == 50
        assert v["validated_at"] == now

    def test_legacy_json_without_pools_is_in_sample(self):
        """旧格式（无 pools 明细）无法自证 → 一律 in_sample 并在 note 里说明。"""
        _write_json({"balanced": {"validation_status": "oos_verified", "validation_note": "历史记录"}})
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert "缺少 pools 明细，无法自证，按 in_sample 处理" in v["validation_note"]

    def test_single_pool_json_cannot_claim_verified(self):
        """生产路径残留（单池就写了顶层 oos_verified）也必须被重算拦下。"""
        now = _iso(0)
        _write_json(_payload({"default": _pool(70.0, 50, 9.0, "aaaa1111", now)}))
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert "单池" in v["validation_note"]

    def test_dirty_pool_values_do_not_raise(self):
        """运行时覆盖文件内容不可信：脏类型不得让 get_validation 抛异常。"""
        _write_json(
            {
                "balanced": {
                    "validation_status": "oos_verified",
                    "pools": {
                        "default": {"win_rate_pct": "abc", "n_stocks": None, "total_return_pct": "x"},
                        "large": "not-a-dict",
                    },
                }
            }
        )
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"

    def test_registry_default_still_used_without_override(self):
        """无 OOS JSON → 仍是 registry 默认 in_sample（删除即回落，行为不变）。"""
        assert get_validation("balanced")["validation_status"] == "in_sample"


# ═══════════════════════════════════════════════════════════════
# 2. 空指纹不再使双池独立性校验失效
# ═══════════════════════════════════════════════════════════════


class TestEmptyFingerprintRejected:
    def test_empty_fingerprints_force_in_sample(self):
        """实测漏洞：{"default": "", "large": ""} 曾返回 oos_verified。"""
        status, note = evaluate_multi_pool(PASSING, {"default": "", "large": ""})
        assert status == "in_sample"
        assert "指纹" in note
        assert "需重跑补指纹" in note

    def test_partially_empty_fingerprints_force_in_sample(self):
        status, note = evaluate_multi_pool(PASSING, {"default": "aaaa1111", "large": "   "})
        assert status == "in_sample"
        assert "large" in note and "需重跑补指纹" in note

    def test_missing_pool_fingerprint_key_force_in_sample(self):
        status, note = evaluate_multi_pool(PASSING, {"default": "aaaa1111"})
        assert status == "in_sample"
        assert "large" in note

    def test_none_fingerprints_keep_legacy_but_note_warns(self):
        """完全不传指纹：保持旧调用兼容（不阻断），但 note 必须注明未校验独立性。"""
        status, note = evaluate_multi_pool(PASSING)
        assert status == "oos_verified"
        assert "未提供池指纹，独立性未校验" in note

    def test_distinct_fingerprints_still_upgrade(self):
        status, note = evaluate_multi_pool(PASSING, {"default": "aaaa1111", "large": "bbbb2222"})
        assert status == "oos_verified"
        assert "未提供池指纹" not in note


# ═══════════════════════════════════════════════════════════════
# 3. 池级 validated_at + TTL
# ═══════════════════════════════════════════════════════════════


class TestPoolValidatedAtAndTTL:
    def _save_two_pools(self, *, default_at=None, large_at=None):
        for pool_type, fp, stamp in (
            ("default", "aaaa1111", default_at),
            ("large", "bbbb2222", large_at),
        ):
            save_oos_result(
                "balanced",
                validation_status="oos_verified",
                validation_note="ok",
                win_rate_pct=60.0,
                n_stocks=50,
                total_return_pct=5.0,
                pool_type=pool_type,
                universe_fingerprint=fp,
            )
            if stamp is not None:
                # 直接改写成"N 天前"，模拟陈旧池记录
                data = load_oos_overrides()
                data["balanced"]["pools"][pool_type]["validated_at"] = stamp
                oos_validation.OOS_FILE.write_text(json.dumps(data), encoding="utf-8")

    def test_save_oos_result_writes_per_pool_timestamp(self):
        """每个池写入必须自带 validated_at（顶层时间戳会被后写的池覆盖）。"""
        save_oos_result(
            "balanced",
            validation_status="in_sample",
            validation_note="t",
            win_rate_pct=55.0,
            n_stocks=50,
            total_return_pct=1.0,
            pool_type="default",
            universe_fingerprint="aaaa1111",
        )
        pool = load_oos_overrides()["balanced"]["pools"]["default"]
        assert isinstance(pool.get("validated_at"), str)
        # ISO 秒级、可解析
        assert datetime.fromisoformat(pool["validated_at"]) is not None

    def test_get_validation_rejects_stale_pool(self):
        """实况数据形态：ma_volume_momentum 的池记录是数月前 → 必须 in_sample。"""
        _write_json(
            _payload(
                {
                    "default": _pool(60.0, 210, 5.0, "aaaa1111", _iso(200)),
                    "large": _pool(55.0, 55, 3.0, "bbbb2222", _iso(0)),
                }
            )
        )
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert "结果已过期" in v["validation_note"]
        assert "需重跑" in v["validation_note"]

    def test_get_validation_accepts_fresh_pools(self):
        now = _iso(0)
        _write_json(
            _payload(
                {
                    "default": _pool(60.0, 210, 5.0, "aaaa1111", now),
                    "large": _pool(55.0, 55, 3.0, "bbbb2222", now),
                }
            )
        )
        assert get_validation("balanced")["validation_status"] == "oos_verified"

    def test_get_validation_uses_top_level_timestamp_for_legacy_pools(self):
        """旧记录只有顶层 validated_at：用它兜底做 TTL，过期同样降级。"""
        _write_json(
            _payload(
                {
                    "default": _pool(60.0, 210, 5.0, "aaaa1111"),
                    "large": _pool(55.0, 55, 3.0, "bbbb2222"),
                },
                top_validated_at=_iso(200),
            )
        )
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert "结果已过期" in v["validation_note"]

    def test_get_validation_missing_timestamp_is_treated_stale(self):
        """连顶层时间戳都没有 → 无法证明新鲜度，按过期处理（保守）。"""
        _write_json(
            _payload(
                {
                    "default": _pool(60.0, 210, 5.0, "aaaa1111"),
                    "large": _pool(55.0, 55, 3.0, "bbbb2222"),
                }
            )
        )
        v = get_validation("balanced")
        assert v["validation_status"] == "in_sample"
        assert "validated_at" in v["validation_note"]

    def test_evaluate_multi_pool_default_ttl_rejects_old_pool(self):
        now = datetime.now().isoformat(timespec="seconds")
        old = _iso(OOS_POOL_MAX_AGE_DAYS + 10)
        status, note = evaluate_multi_pool(
            PASSING,
            {"default": "aaaa1111", "large": "bbbb2222"},
            {"default": old, "large": now},
        )
        assert status == "in_sample"
        assert "default" in note and "结果已过期" in note

    def test_evaluate_multi_pool_fresh_pools_verified(self):
        now = datetime.now().isoformat(timespec="seconds")
        status, note = evaluate_multi_pool(
            PASSING,
            {"default": "aaaa1111", "large": "bbbb2222"},
            {"default": now, "large": now},
        )
        assert status == "oos_verified"
        assert "过期" not in note

    def test_evaluate_multi_pool_max_age_days_none_disables_ttl(self):
        old = _iso(OOS_POOL_MAX_AGE_DAYS + 10)
        status, note = evaluate_multi_pool(
            PASSING,
            {"default": "aaaa1111", "large": "bbbb2222"},
            {"default": old, "large": old},
            max_age_days=None,
        )
        assert status == "oos_verified"
        assert "未启用池结果 TTL 校验" in note

    def test_evaluate_multi_pool_without_timestamps_warns(self):
        """不传时间戳 → 兼容旧调用，但 note 要注明新鲜度未校验。"""
        status, note = evaluate_multi_pool(PASSING, {"default": "aaaa1111", "large": "bbbb2222"})
        assert status == "oos_verified"
        assert "新鲜度未校验" in note

    def test_evaluate_multi_pool_unparseable_timestamp_is_stale(self):
        status, note = evaluate_multi_pool(
            PASSING,
            {"default": "aaaa1111", "large": "bbbb2222"},
            {"default": "not-a-date", "large": datetime.now().isoformat(timespec="seconds")},
        )
        assert status == "in_sample"
        assert "default" in note
