"""docs/code-review-2026-11-27.md §4.4 三项 OOS P1 的修复回归测试。

覆盖：
1. `registry.get_validation` 不再透传顶层 `validation_status`，改用 `pools`
   明细经 `evaluate_multi_pool` 重算（手写 JSON 无法伪造 oos_verified）。
2. `evaluate_multi_pool` 对"传了指纹但指纹为空"判 in_sample（双池独立性校验
   不再被空指纹整段跳过）。
3. 池结果写 `validated_at` + 默认 90 天 TTL（陈旧池不再永久参与联合判定）。

跨池通过仅设置 cross_pool_verified，不能给时间样本外验证背书。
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
    universe_fingerprint,
)
from strategies.registry import get_validation  # noqa: E402

PASSING = {"default": (60.0, 210, 5.0), "large": (55.0, 55, 3.0)}
POOL_CODES = {
    "default": [f"sh{600000 + i}" for i in range(210)],
    "large": [f"sz{i:06d}" for i in range(1, 56)],
}
FINGERPRINTS = {name: universe_fingerprint(codes) for name, codes in POOL_CODES.items()}


def _assert_validation(record: dict, *, cross_pool: bool) -> None:
    assert record["validation_status"] == "in_sample"
    assert record["cross_pool_verified"] is cross_pool
    assert record["time_oos_verified"] is False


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


def _pool(name: str, validated_at=None) -> dict:
    win_rate, n, ret = PASSING[name]
    pool = {
        "win_rate_pct": win_rate,
        "n_stocks": n,
        "total_return_pct": ret,
        "universe_fingerprint": FINGERPRINTS[name],
        "effective_universe_codes": POOL_CODES[name],
    }
    if validated_at is not None:
        pool["validated_at"] = validated_at
    return pool


def _payload(pools: dict, *, top_validated_at=None) -> dict:
    entry = {
        "validation_status": "in_sample",
        "cross_pool_verified": True,
        "time_oos_verified": False,
        "validation_note": "跨池通过",
        "pools": pools,
    }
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
                    "cross_pool_verified": True,
                    "time_oos_verified": True,
                    "pools": {"default": {"win_rate_pct": 10, "n_stocks": 5, "total_return_pct": -30}},
                }
            }
        )
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=False)
        assert "顶层状态与池结果不一致，已按池结果重算" in v["validation_note"]

    def test_consistent_pools_keep_cross_pool_verified(self):
        """双池达标、名单与指纹齐全且新鲜，保留跨池通过。"""
        now = _iso(0)
        _write_json(
            _payload(
                {
                    "default": _pool("default", now),
                    "large": _pool("large", now),
                }
            )
        )
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=True)
        # 额外字段仍透传（消费方要数字）
        assert "pools" in v
        assert v["validation_note"]

    def test_extra_fields_are_still_passed_through(self):
        """兼容性：win_rate_pct / n_stocks / validated_at 等字段必须继续透传。"""
        now = _iso(0)
        payload = _payload(
            {
                "default": _pool("default", now),
                "large": _pool("large", now),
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
        _assert_validation(v, cross_pool=False)
        assert "缺少 pools 明细，无法自证，按 in_sample 处理" in v["validation_note"]

    def test_single_pool_json_cannot_claim_verified(self):
        """单池伪造的顶层跨池标志也必须被重算拦下。"""
        now = _iso(0)
        _write_json(_payload({"default": _pool("default", now)}))
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=False)
        assert "单池" in v["validation_note"]

    def test_dirty_pool_values_do_not_raise(self):
        """运行时覆盖文件内容不可信：脏类型不得让 get_validation 抛异常。"""
        _write_json(
            {
                "balanced": {
                    "validation_status": "oos_verified",
                    "cross_pool_verified": True,
                    "time_oos_verified": True,
                    "pools": {
                        "default": {"win_rate_pct": "abc", "n_stocks": None, "total_return_pct": "x"},
                        "large": "not-a-dict",
                    },
                }
            }
        )
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=False)

    def test_registry_default_still_used_without_override(self):
        """无 OOS JSON → 仍是 registry 默认 in_sample（删除即回落，行为不变）。"""
        assert get_validation("balanced")["validation_status"] == "in_sample"


# ═══════════════════════════════════════════════════════════════
# 2. 空指纹不再使双池独立性校验失效
# ═══════════════════════════════════════════════════════════════


class TestEmptyFingerprintRejected:
    def test_empty_fingerprints_force_in_sample(self):
        """实测漏洞：{"default": "", "large": ""} 曾返回 oos_verified。"""
        status, note = evaluate_multi_pool(PASSING, {"default": "", "large": ""}, pool_codes=POOL_CODES)
        assert status == "in_sample"
        assert "指纹" in note
        assert "需重跑补指纹" in note

    def test_partially_empty_fingerprints_force_in_sample(self):
        status, note = evaluate_multi_pool(PASSING, {**FINGERPRINTS, "large": "   "}, pool_codes=POOL_CODES)
        assert status == "in_sample"
        assert "large" in note and "需重跑补指纹" in note

    def test_missing_pool_fingerprint_key_force_in_sample(self):
        status, note = evaluate_multi_pool(PASSING, {"default": FINGERPRINTS["default"]}, pool_codes=POOL_CODES)
        assert status == "in_sample"
        assert "large" in note

    @pytest.mark.parametrize("fingerprints", [None, FINGERPRINTS])
    def test_missing_members_cannot_prove_independence(self, fingerprints):
        status, note = evaluate_multi_pool(PASSING, fingerprints)
        assert status == "in_sample"
        assert "实际入池名单" in note

    def test_members_without_fingerprint_mapping_verify_independence(self):
        status, note = evaluate_multi_pool(PASSING, pool_codes=POOL_CODES)
        assert status == "cross_pool_verified"
        assert "未经时间样本外验证" in note

    def test_distinct_fingerprints_still_upgrade(self):
        status, note = evaluate_multi_pool(PASSING, FINGERPRINTS, pool_codes=POOL_CODES)
        assert status == "cross_pool_verified"
        assert "未提供池指纹" not in note


# ═══════════════════════════════════════════════════════════════
# 3. 池级 validated_at + TTL
# ═══════════════════════════════════════════════════════════════


class TestPoolValidatedAtAndTTL:
    def _save_two_pools(self, *, default_at=None, large_at=None):
        for pool_type, stamp in (("default", default_at), ("large", large_at)):
            save_oos_result(
                "balanced",
                validation_status="oos_verified",
                validation_note="ok",
                win_rate_pct=60.0,
                n_stocks=len(POOL_CODES[pool_type]),
                total_return_pct=5.0,
                pool_type=pool_type,
                universe_fingerprint=FINGERPRINTS[pool_type],
                effective_universe_codes=POOL_CODES[pool_type],
            )
            if stamp is not None:
                # 直接改写成"N 天前"，模拟陈旧池记录
                data = load_oos_overrides()
                data["balanced"]["pools"][pool_type]["validated_at"] = stamp
                oos_validation.OOS_FILE.write_text(json.dumps(data), encoding="utf-8")

    def test_saved_verification_expires_when_one_pool_ages(self):
        self._save_two_pools(large_at=_iso(OOS_POOL_MAX_AGE_DAYS + 1))
        stored = json.loads(oos_validation.OOS_FILE.read_text(encoding="utf-8"))["balanced"]
        _assert_validation(stored, cross_pool=True)
        checked = load_oos_overrides()["balanced"]
        _assert_validation(checked, cross_pool=False)
        assert "large" in checked["validation_note"] and "结果已过期" in checked["validation_note"]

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
            universe_fingerprint=universe_fingerprint(POOL_CODES["default"][:50]),
            effective_universe_codes=POOL_CODES["default"][:50],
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
                    "default": _pool("default", _iso(200)),
                    "large": _pool("large", _iso(0)),
                }
            )
        )
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=False)
        assert "结果已过期" in v["validation_note"]
        assert "需重跑" in v["validation_note"]

    def test_get_validation_accepts_fresh_pools(self):
        now = _iso(0)
        _write_json(
            _payload(
                {
                    "default": _pool("default", now),
                    "large": _pool("large", now),
                }
            )
        )
        _assert_validation(get_validation("balanced"), cross_pool=True)

    def test_get_validation_uses_top_level_timestamp_for_legacy_pools(self):
        """旧记录只有顶层 validated_at：用它兜底做 TTL，过期同样降级。"""
        _write_json(
            _payload(
                {
                    "default": _pool("default"),
                    "large": _pool("large"),
                },
                top_validated_at=_iso(200),
            )
        )
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=False)
        assert "结果已过期" in v["validation_note"]

    def test_get_validation_missing_timestamp_is_treated_stale(self):
        """连顶层时间戳都没有 → 无法证明新鲜度，按过期处理（保守）。"""
        _write_json(
            _payload(
                {
                    "default": _pool("default"),
                    "large": _pool("large"),
                }
            )
        )
        v = get_validation("balanced")
        _assert_validation(v, cross_pool=False)
        assert "validated_at" in v["validation_note"]

    def test_evaluate_multi_pool_default_ttl_rejects_old_pool(self):
        now = datetime.now().isoformat(timespec="seconds")
        old = _iso(OOS_POOL_MAX_AGE_DAYS + 10)
        status, note = evaluate_multi_pool(
            PASSING,
            FINGERPRINTS,
            {"default": old, "large": now},
            pool_codes=POOL_CODES,
        )
        assert status == "in_sample"
        assert "default" in note and "结果已过期" in note

    def test_evaluate_multi_pool_fresh_pools_verified(self):
        now = datetime.now().isoformat(timespec="seconds")
        status, note = evaluate_multi_pool(
            PASSING,
            FINGERPRINTS,
            {"default": now, "large": now},
            pool_codes=POOL_CODES,
        )
        assert status == "cross_pool_verified"
        assert "过期" not in note

    def test_evaluate_multi_pool_max_age_days_none_disables_ttl(self):
        old = _iso(OOS_POOL_MAX_AGE_DAYS + 10)
        status, note = evaluate_multi_pool(
            PASSING,
            FINGERPRINTS,
            {"default": old, "large": old},
            pool_codes=POOL_CODES,
            max_age_days=None,
        )
        assert status == "cross_pool_verified"
        assert "未启用池结果 TTL 校验" in note

    def test_evaluate_multi_pool_without_timestamps_warns(self):
        """不传时间戳 → 兼容旧调用，但 note 要注明新鲜度未校验。"""
        status, note = evaluate_multi_pool(PASSING, FINGERPRINTS, pool_codes=POOL_CODES)
        assert status == "cross_pool_verified"
        assert "新鲜度未校验" in note

    def test_evaluate_multi_pool_unparseable_timestamp_is_stale(self):
        status, note = evaluate_multi_pool(
            PASSING,
            FINGERPRINTS,
            {"default": "not-a-date", "large": datetime.now().isoformat(timespec="seconds")},
            pool_codes=POOL_CODES,
        )
        assert status == "in_sample"
        assert "default" in note
