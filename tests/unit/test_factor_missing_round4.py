"""第四轮修复回归（2026-11-30 review §15.5 第 1 条 / audit-data P2-1 残余）。

覆盖两条"缺失被当 0/被当最好"的残余路径：

1. 动量因子接 ``amihud_missing``（strategies/factors/momentum.py）
   - 成交额缺失（pipeline 不写 ``amihud_illiq`` 且置 ``amihud_missing=True``，
     或指标未计算导致键缺席）→ 流动性分量**显式中性**：不加分、不惩罚，
     并在 ``features["momentum_missing"]`` 写回结构化缺失标记；
   - 真实低流动性（amihud_illiq > 1e-7，含 pipeline 从真实成交额算出的值）→
     仍按原行为 ×0.8 惩罚；
   - 真实正常值 / 真实 0 → 原行为不变（无惩罚、无标记）。
2. ``Quote.missing_fields``（scripts/data/types.py + data._dict_to_quote）
   - 新浪最小源 / THS 最小源（None 或 0 占位）的 PE/PB/总市值/流通市值/换手率
     → 进入 ``Quote.missing_fields``，但字段属性仍是 float 0.0（最小侵入兼容）；
   - ``to_dict()`` 把缺失字段序列化为 None（与 ``KlineBar.amount_missing`` 同口径）；
   - 非最小源的显式 0 保持"真实值 0"（第三轮 ``test_non_minimal_quote_zero_valuation_preserved``
     契约不回退）。
3. 消费端（business/stock_analysis.py 估值/PEG）
   - PE 缺失 → ``features["valuation"]`` 省略 pe/pe_percentile/peg 并标记
     ``missing/degraded``，``valuation_score`` 走中性 50，``/stock`` 输出
     data_warnings + data_degraded["行情"]（行情域判降级）；
   - 正常 PE 的估值/PEG 输出与修复前逐值一致。
4. 第三轮 amount/新浪最小源/信封判级不回退（最小回归）。
"""

from __future__ import annotations

import pytest

from common import data_quality as dq
from data import _dict_to_quote
from data.types import QUOTE_VALUATION_FIELDS, KlineBar, Quote
from strategies.factors.momentum import momentum_score
from technical.pipeline import compute_indicators

# ═══════════════════════════════════════════════════════════════
# 1. 动量因子：Amihud 缺失显式中性 / 真实值原行为
# ═══════════════════════════════════════════════════════════════

_BASE_FEATURES = {
    "trend": 1,
    "ret20": 10.0,
    "volume_ratio": 1.2,
    "macd_signal": 1,
    "rsi": 60,
    "vol_price_signal": 1,
}


def _momentum(extra: dict) -> tuple[float, dict]:
    features = {**_BASE_FEATURES, **extra}
    return momentum_score(features, {}), features


def test_amihud_missing_is_explicitly_neutral_and_marked():
    """键缺席 = 未计算（第三轮语义）→ 中性（无惩罚）+ 结构化缺失标记。"""
    neutral, missing_features = _momentum({})
    # 中性 baseline：与显式 amihud_missing=True 同值（不惩罚、不奖励）
    explicit_missing, explicit_features = _momentum({"amihud_missing": True})
    assert neutral == explicit_missing
    assert missing_features["momentum_missing"] == ["amihud"]
    assert explicit_features["momentum_missing"] == ["amihud"]
    # 不得为负或越界；中性分就是"不乘 0.8 折扣"的原分值
    assert 0 < neutral <= 100


def test_amihud_missing_ignores_stale_value():
    """amihud_missing=True 优先于残留的 amihud_illiq 值（不得按低流动性惩罚）。"""
    neutral, _ = _momentum({"amihud_missing": True})
    stale, features = _momentum({"amihud_missing": True, "amihud_illiq": 1e-6})
    assert stale == neutral
    assert features["momentum_missing"] == ["amihud"]


def test_real_low_liquidity_still_penalized():
    """真实低流动性（>1e-7）仍按原行为 ×0.8 扣分，且不写缺失标记。"""
    neutral, _ = _momentum({})
    low, features = _momentum({"amihud_illiq": 1e-6})
    assert low == pytest.approx(neutral * 0.8)
    assert low < neutral
    assert "momentum_missing" not in features


def test_real_normal_liquidity_keeps_original_behavior():
    """真实但正常（低于阈值）的 amihud → 与修复前一致：不扣分、无标记。"""
    neutral, _ = _momentum({})
    normal, features = _momentum({"amihud_illiq": 1e-9})
    assert normal == neutral
    assert "momentum_missing" not in features


def test_real_zero_amihud_is_real_value_not_missing():
    """真实 0（流动性最好）不进入缺失标记，也不触发惩罚（保持原行为）。"""
    neutral, features = _momentum({"amihud_illiq": 0.0})
    assert neutral == _momentum({})[0]
    assert "momentum_missing" not in features


def test_missing_marker_is_cleared_when_real_value_arrives():
    """同一 features dict 先缺失后补齐：标记被移除，避免陈旧缺失状态。"""
    features = dict(_BASE_FEATURES)
    momentum_score(features, {})
    assert features["momentum_missing"] == ["amihud"]
    features["amihud_illiq"] = 1e-6
    momentum_score(features, {})
    assert "momentum_missing" not in features


# ═══════════════════════════════════════════════════════════════
# 1b. pipeline → momentum 端到端：缺失不伪造"流动性最好"
# ═══════════════════════════════════════════════════════════════


def _pipeline_bars(n: int = 40, *, amount_missing: bool = False, amount: float = 1e8) -> list[KlineBar]:
    bars = []
    for i in range(n):
        bars.append(
            KlineBar(
                day=f"2026-10-{i % 28 + 1:02d}",
                open=100.0 + i * 0.1,
                high=100.5 + i * 0.1,
                low=99.5 + i * 0.1,
                close=100.0 + i * 0.1,
                volume=1_000_000,
                amount=0.0 if amount_missing else amount,
                amount_missing=amount_missing,
                source="sina" if amount_missing else "tencent",
            )
        )
    return bars


def _pipeline_momentum(bars: list[KlineBar]) -> tuple[float, dict]:
    features = compute_indicators(bars)
    return momentum_score(features, {}), features


def test_pipeline_amount_missing_momentum_neutral():
    """新浪/akshare 无成交额 → pipeline 无 amihud_illiq + amihud_missing=True
    → 动量因子中性并标记缺失（修复前 0 会被误读为"流动性最好"）。"""
    score_missing, features = _pipeline_momentum(_pipeline_bars(amount_missing=True))
    assert features.get("amihud_missing") is True
    assert "amihud_illiq" not in features
    assert features["momentum_missing"] == ["amihud"]
    # 与"真实正常流动性"同分（中性），且高于"真实低流动性"（被惩罚）
    score_normal, _ = _pipeline_momentum(_pipeline_bars(amount=1e8))
    score_low, low_features = _pipeline_momentum(_pipeline_bars(amount=1e3))
    assert low_features["amihud_illiq"] > 1e-7
    assert score_missing == pytest.approx(score_normal)
    assert score_low == pytest.approx(score_missing * 0.8)
    assert score_low < score_missing


# ═══════════════════════════════════════════════════════════════
# 2. Quote.missing_fields：对象内缺失语义统一
# ═══════════════════════════════════════════════════════════════


def test_quote_missing_fields_default_backward_compatible():
    """新增字段带默认值：旧构造方不受影响，to_dict 仍带原数值。"""
    q = Quote(pe=15.0, pb=2.0, total_cap=100.0)
    assert q.missing_fields == ()
    assert q.is_missing("pe") is False
    data = q.to_dict()
    assert data["missing_fields"] == []
    assert data["pe"] == 15.0
    assert data["pb"] == 2.0


def _sina_minimal_raw() -> dict:
    """新浪行情最小源 raw dict：估值字段显式 None（第三轮 parsers 行为）。"""
    return {
        "code": "sh600519",
        "name": "贵州茅台",
        "price": "1462.01",
        "prev_close": "1465.50",
        "open": "1462.00",
        "high": "1470.00",
        "low": "1455.00",
        "volume": "3413565",
        "amount": "5000000000",
        "change_pct": "-0.24",
        "change_amt": "-3.49",
        "turnover": None,
        "pe": None,
        "pb": None,
        "total_cap": None,
        "circulating_cap": None,
        "source": "sina",
        "is_minimal": True,
        "is_realtime": True,
        "industry": "白酒",
    }


def test_sina_minimal_quote_marks_missing_fields_but_keeps_float_attrs():
    q = _dict_to_quote(_sina_minimal_raw(), "sh600519")
    assert q.is_minimal is True
    assert q.missing_fields == QUOTE_VALUATION_FIELDS
    # 属性仍为 float 0.0（最小侵入；不改 Optional），但已可判缺失
    assert q.pe == 0.0 and q.pb == 0.0 and q.total_cap == 0.0
    for name in QUOTE_VALUATION_FIELDS:
        assert q.is_missing(name) is True
    # to_dict：缺失字段 → None（报告/LLM 不再看到伪 0）；实时价/量/额保留
    data = q.to_dict()
    assert data["missing_fields"] == list(QUOTE_VALUATION_FIELDS)
    for name in QUOTE_VALUATION_FIELDS:
        assert data[name] is None, f"{name} 缺失必须序列化为 null"
    assert data["price"] == pytest.approx(1462.01)
    assert data["amount"] == pytest.approx(5_000_000_000.0)


def test_ths_minimal_zero_placeholders_are_missing():
    """THS 最小源用 0 占位（is_minimal=True）：0 不是真实估值 → 标缺失。"""
    raw = {
        "code": "sh600989",
        "price": "10.5",
        "source": "ths",
        "is_minimal": True,
        "is_realtime": False,
        "pe": 0,
        "pb": 0,
        "total_cap": 0,
        "circulating_cap": 0,
        "turnover": 0,
    }
    q = _dict_to_quote(raw)
    assert q.missing_fields == QUOTE_VALUATION_FIELDS
    assert q.to_dict()["pe"] is None


def test_non_minimal_explicit_zero_is_real_value_not_missing():
    """非最小源的显式 0 是真实值（第三轮契约）：不得改写成缺失。"""
    raw = {
        "code": "sh600519",
        "price": "10.5",
        "pe": 0,
        "pb": 0,
        "total_cap": 0,
        "circulating_cap": 0,
        "turnover": 0,
        "source": "tencent",
    }
    q = _dict_to_quote(raw)
    assert q.missing_fields == ()
    data = q.to_dict()
    assert data["pe"] == 0.0
    assert data["missing_fields"] == []


@pytest.mark.parametrize("raw_value", [None, "", "-", "  "])
def test_blank_or_absent_valuation_value_is_missing(raw_value):
    q = _dict_to_quote({"code": "sh600519", "price": "10.5", "pe": raw_value, "source": "tencent"})
    assert "pe" in q.missing_fields
    assert q.to_dict()["pe"] is None


def test_absent_valuation_key_is_missing():
    """dict 完全不带 pe 键（pytdx/tushare 等）→ 缺失，而非"值 0"。"""
    q = _dict_to_quote({"code": "sh600519", "price": "10.5", "source": "pytdx"})
    assert "pe" in q.missing_fields
    assert q.to_dict()["pe"] is None


# ═══════════════════════════════════════════════════════════════
# 3. 消费端：business/stock_analysis.py 估值/PEG
# ═══════════════════════════════════════════════════════════════


def _valuation_fin() -> dict:
    return {"eps": 2.0, "net_profit_yoy": 20.0}


def _composite_result() -> dict:
    return {
        "technical": {},
        "profile": {"type": "普通股", "industry": "白酒"},
        "finance": _valuation_fin(),
        "data_warnings": [],
        "data_degraded": [],
    }


def test_stock_analysis_missing_pe_degrades_valuation_to_neutral():
    from business.stock_analysis import _build_valuation_features
    from strategies.factors.valuation import VALUATION_NEUTRAL_SCORE, valuation_score

    quote_dict = _dict_to_quote(_sina_minimal_raw(), "sh600519").to_dict()
    valuation, missing = _build_valuation_features(quote_dict, _valuation_fin(), "白酒")
    # 估值主指标缺失：不输出伪 pe=0 / peg=0 / pe_percentile=0（会被读成"极便宜"）
    assert "pe" in missing
    assert "pe" not in valuation
    assert "peg" not in valuation
    assert "pe_percentile" not in valuation
    # 降级标记（结构化输出）
    assert valuation["degraded"] is True
    assert set(valuation["missing"]) >= {"pe", "pb", "total_cap", "circulating_cap", "turnover"}
    # 估值评分走中性 50（P1-5 的 None 语义，不是 5 分亏损股也不是 100 分便宜股）
    assert valuation_score(quote_dict, _valuation_fin(), "白酒") == VALUATION_NEUTRAL_SCORE


def test_stock_analysis_missing_pe_marks_output_and_degrades_quote_domain():
    from business.stock_analysis import _calculate_composite_score

    quote_dict = _dict_to_quote(_sina_minimal_raw(), "sh600519").to_dict()
    result = _composite_result()
    score = _calculate_composite_score(result, quote_dict)
    # 用户可见告警 + 结构化降级域（stock.py 的 data_quality 信封据此判 quote degraded）
    assert any("行情估值字段缺失" in w for w in result["data_warnings"])
    assert "行情" in result["data_degraded"]
    assert isinstance(score["score"], float)


def test_stock_analysis_missing_pe_is_neutral_not_cheap():
    """缺失 PE 的估值评分必须等于中性 50，且低于真实便宜股（90）。

    修复前 pe 缺失时 to_float→0，features["valuation"]["pe"]=0、peg=0，
    输出像"极度便宜"；本用例锁定"未知 ≠ 便宜"。
    """
    from business.stock_analysis import _build_valuation_features
    from strategies.factors.valuation import valuation_score

    missing_dict = _dict_to_quote(_sina_minimal_raw(), "sh600519").to_dict()
    missing_valuation, _ = _build_valuation_features(missing_dict, _valuation_fin(), "白酒")
    missing_score = valuation_score(missing_dict, _valuation_fin(), "白酒")

    cheap_dict = {
        "code": "sh600519",
        "price": 10.5,
        "pe": 10.0,
        "pb": 1.5,
        "total_cap": 100.0,
        "circulating_cap": 90.0,
        "turnover": 3.0,
        "missing_fields": [],
    }
    cheap_valuation, cheap_missing = _build_valuation_features(cheap_dict, _valuation_fin(), "白酒")
    cheap_score = valuation_score(cheap_dict, _valuation_fin(), "白酒")

    assert cheap_missing == []
    assert cheap_valuation["pe"] == 10.0
    assert cheap_score > missing_score
    assert "pe" not in missing_valuation


def test_stock_analysis_normal_valuation_unchanged():
    """正常行情（PE/PB 齐全）：估值/PEG 输出与修复前逐值一致，且不新增降级标记。"""
    from business.stock_analysis import _build_valuation_features

    quote_dict = {
        "code": "sh600519",
        "price": 10.5,
        "pe": 15.0,
        "pb": 2.0,
        "total_cap": 100.0,
        "circulating_cap": 90.0,
        "turnover": 3.0,
        "missing_fields": [],
    }
    valuation, missing = _build_valuation_features(quote_dict, _valuation_fin(), "白酒")
    assert missing == []
    assert valuation["pe"] == 15.0
    assert valuation["pb"] == 2.0
    assert valuation["peg"] == pytest.approx(0.75)  # 15 / 20
    assert "degraded" not in valuation
    assert "missing" not in valuation


# ═══════════════════════════════════════════════════════════════
# 4. 第三轮行为不回退：新浪最小源信封判级 + pipeline amount 缺失
# ═══════════════════════════════════════════════════════════════


def test_round3_envelope_still_degrades_minimal_quote():
    """第三轮：is_minimal 行情即使有价也判 degraded，0 占位置 None ——不回退。"""
    quote = _dict_to_quote(_sina_minimal_raw(), "sh600519")
    out = dq.envelope_rows([quote.to_dict()])
    quality = out["data_quality"]
    assert quality["status"] == "degraded"
    assert quality["degraded_domains"] == ["quote"]
    assert quality["conclusions_allowed"] is False
    row = out["rows"][0]
    for name in QUOTE_VALUATION_FIELDS:
        assert row[name] is None
    assert row["price"] == pytest.approx(1462.01)


def test_round3_pipeline_amount_missing_not_regressed():
    """第三轮：amount 缺失的 bar 不产出 amihud_illiq（0 伪造"流动性最好"）——不回退。"""
    features = compute_indicators(_pipeline_bars(amount_missing=True), indicators=["amihud"])
    assert "amihud_illiq" not in features
    assert features.get("amihud_missing") is True
