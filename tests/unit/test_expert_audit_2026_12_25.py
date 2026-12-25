"""2026-12-25 投资专家 + 技术专家全项目深度审查回归测试。

覆盖本次修复的核心 P0/P1 金融逻辑、数据管道、缓存并发与 Web 安全缺陷，
防止后续演进回归。
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest


# ── 1. Overlay IC Enum 键匹配 ─────────────────────────────────────────────


def test_overlay_ic_matches_enum_value_and_does_not_cross_apply(monkeypatch, tmp_path):
    """Python 3.11+ 下 str(RegimeState.BULL) == 'RegimeState.BULL'，必须按 .value 匹配且不跨 regime 错套。"""
    from strategies.factor import ic as ic_mod
    from strategies.regime.classifier import RegimeState
    from strategies.regime.overlay import compute_overlay_weights

    ic_file = tmp_path / "factor_ic.json"
    ic_file.write_text(
        json.dumps(
            {
                "updated": datetime.now().isoformat(),
                "ic": {
                    "bull": {"momentum": -0.5},
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(ic_mod, "IC_FILE", ic_file)

    weights = {"quality": 0.3, "valuation": 0.2, "momentum": 0.2, "liquidity": 0.15, "volatility": 0.15}
    base_bull = compute_overlay_weights(weights, RegimeState.BULL, use_persisted_ic=False)
    adj_bull = compute_overlay_weights(weights, RegimeState.BULL)
    assert adj_bull["momentum"] < base_bull["momentum"]

    # BEAR 在 IC 文件中无条目，不应错套 bull 的 IC
    base_bear = compute_overlay_weights(weights, RegimeState.BEAR, use_persisted_ic=False)
    adj_bear = compute_overlay_weights(weights, RegimeState.BEAR)
    assert adj_bear == base_bear


# ── 2. 技术评分负半区归一化 ────────────────────────────────────────────────


def test_technical_scoring_negative_span_restored():
    """封跌停 (limit=-3) 应归一化至 0.0 分，而非因 -_SCORE_NEGATIVE_MIN 失效被算成 40.0 分。"""
    from technical.scoring import composite_score

    base_features = {
        "ma": {},
        "macd": {},
        "kdj": {},
        "rsi": {},
        "boll": {},
        "volume": {},
        "patterns": [],
        "chan_theory": {},
        "local_patterns": {},
        "chip": {},
        "valuation_score": 50,
    }
    neutral = composite_score({**base_features, "limit_analysis": {}}, stock_type="题材")
    limit_down = composite_score(
        {**base_features, "limit_analysis": {"board_status": "封跌停"}},
        stock_type="题材",
    )
    # 修复前 neg_span=-3 导致 limit=-3 仅从 50 降到 40（总分仅降 ~0.7 分）；
    # 修复后 limit=-3 映射为 0.0（总分降幅扩大 5 倍，约 3.3 分）
    assert neutral["score"] - limit_down["score"] >= 2.5


# ── 3. 质量因子存贷双高与负现金流排雷 ──────────────────────────────────────


def test_quality_red_flag_cash_borrow_direction_and_negative_ocf():
    """现金充裕低短借的优质公司不应被判存贷双高；盈利但经营现金流为负必须扣分。"""
    from strategies.factors.quality import _a_stock_red_flag_score

    # 500 亿现金 + 1 亿短借 + 1000 亿总资产 → 优质现金牛，不扣分
    healthy = _a_stock_red_flag_score(
        {"cash_and_equivalents": 500.0, "short_term_borrowing": 1.0, "total_assets": 1000.0}
    )
    assert healthy == 0.0

    # 300 亿现金 + 250 亿短借 + 1000 亿总资产 → 典型存贷双高，重罚 -4.0
    double_high = _a_stock_red_flag_score(
        {"cash_and_equivalents": 300.0, "short_term_borrowing": 250.0, "total_assets": 1000.0}
    )
    assert double_high == pytest.approx(-4.0)

    # 账面盈利但经营现金流为负 → 必须扣分
    neg_ocf = _a_stock_red_flag_score({"eps": 2.0, "ocf_per_share": -0.5})
    assert neg_ocf == pytest.approx(-2.0)


# ── 4. DCF 现金流折现期数与 industry 透传 ──────────────────────────────────


def test_dcf_first_year_growth_and_industry_passthrough():
    """第 1 年应折现 FCF_1 = FCF_0*(1+g)，且 dcf_score 应透传 industry。"""
    from strategies.factors.dcf import dcf_score, dcf_valuation, ev_ebitda_valuation

    fin = {"ocf_per_share": 2.0, "net_profit_yoy": 15.0}
    res_default = dcf_valuation(20.0, fin, industry="默认")
    res_cons = dcf_valuation(20.0, fin, industry="消费")
    assert res_cons["intrinsic_value"] != res_default["intrinsic_value"]
    assert res_default["intrinsic_value"] > 0

    # dcf_score 透传 industry 后，不同行业在不同折现率/资本开支下应有区分（或至少调用带 industry）
    with patch("strategies.factors.dcf.dcf_valuation", wraps=dcf_valuation) as spy:
        dcf_score(20.0, fin, industry="消费")
        assert spy.call_args.kwargs.get("industry") == "消费"

    # EV/EBITDA 原始东财 YYLR（元）应自动换算为亿元，不至于出现 1e-8 级畸低倍数
    ev_res = ev_ebitda_valuation(20.0, {"YYLR": 10e8}, quote={"total_cap": 100.0})
    assert 5.0 < ev_res["ev_ebitda"] < 15.0


# ── 5. Brinson 归因恒等式与非原地修改 ──────────────────────────────────────


def test_brinson_identity_holds_with_missing_returns_and_no_mutation():
    """部分持仓缺失 period_returns 时仍满足配置+选择+交互 == 超额收益，且不修改调用方基准字典。"""
    from portfolio.brinson import brinson_from_holdings

    positions = [
        {"code": "sh600519", "cost": 100, "quantity": 100, "tags": ["消费"]},
        {"code": "sz000001", "cost": 10, "quantity": 1000, "tags": ["金融"]},
        {"code": "sh600989", "cost": 20, "quantity": 500, "tags": ["化工"]},  # 缺失收益
    ]
    quotes = {"sh600519": 100.0, "sz000001": 10.0, "sh600989": 20.0}
    bench_w = {"消费": 0.5, "金融": 0.5}
    bench_r = {"消费": 0.05, "金融": 0.02}
    orig_bw = dict(bench_w)
    orig_br = dict(bench_r)

    res = brinson_from_holdings(
        positions,
        quotes,
        benchmark_sector_weights=bench_w,
        benchmark_sector_returns=bench_r,
        period_returns={"sh600519": 0.10, "sz000001": 0.04},
    )
    assert bench_w == orig_bw
    assert bench_r == orig_br
    decomp = res.total_allocation + res.total_selection + res.total_interaction
    assert decomp == pytest.approx(res.total_excess_return, abs=1e-9)


# ── 6. 专家圆桌弹性风险系数不被 veto_results 一刀切压成 20 分 ──────────────


def test_vote_engine_elastic_veto_not_crushed_to_20():
    """同时传 risk_coefficients 与含弹性 risk_coeff 的 veto_results 时保留弹性折扣。"""
    from experts.vote_engine import _apply_vote_risks

    results = [{"name": "value_institution", "display_name": "价值机构", "score": 80.0, "direction": "看多"}]
    _apply_vote_risks(
        results,
        veto_results={"value_institution": {"单年FCF为负": {"triggered": True, "risk_coeff": 0.6}}},
        risk_coefficients={"value_institution": 0.6},
    )
    assert results[0]["score"] == pytest.approx(48.0)


# ── 7. 排雷、最大回撤 peak_idx、小样本 MAD=0 ────────────────────────────────


def test_mine_risk_negative_revenue_with_ar_surge(monkeypatch):
    """营收负增长但应收暴增 > 20% 必须触发排雷警示。"""
    from business import mine_risk

    monkeypatch.setattr(mine_risk, "fetch_goodwill", lambda code: None)
    monkeypatch.setattr(mine_risk, "fetch_pledge_ratio", lambda code: None)
    monkeypatch.setattr(mine_risk, "fetch_receivables", lambda code: {"receivables_yoy_pct": 35.0})

    out = mine_risk.get_mine_risk("sh600519", revenue_yoy=-10.0)
    assert any("营收下滑/停滞" in f for f in out["flags"])


def test_max_drawdown_peak_idx_not_after_trough():
    """回撤后创出新高时 peak_idx 必须仍指向最大回撤起点，不可大于 trough_idx。"""
    from business.risk_metrics import max_drawdown

    res = max_drawdown([100.0, 50.0, 120.0, 110.0])
    assert res["peak_idx"] == 0
    assert res["trough_idx"] == 1
    assert res["recovery_idx"] == 2
    assert res["max_dd_pct"] == pytest.approx(-0.5)


def test_small_sample_mad_zero_does_not_explode():
    """小样本截面半数同值（MAD=0）时不得硬设 MAD=1.0 极端放大分差。"""
    from business.screening_service import _normalize_global

    # 7 个样本：5 个 50，1 个 55，1 个 45 → MAD=0，MeanAD=10/7≈1.43
    parts = [{"quality": v} for v in [50.0, 50.0, 50.0, 50.0, 50.0, 55.0, 45.0]]
    normed = _normalize_global(parts, ["quality"])
    assert 50.0 < normed[5]["quality"] < 100.0
    assert 0.0 < normed[6]["quality"] < 50.0

    # 全截面相等 → 全部中性 50.0
    const_parts = [{"quality": 60.0} for _ in range(5)]
    const_normed = _normalize_global(const_parts, ["quality"])
    assert all(p["quality"] == 50.0 for p in const_normed)


# ── 8. StockFlowFetcher 字段索引与 HolderFetcher 上期户数 ──────────────────


def test_stock_flow_fetcher_column_mapping(monkeypatch):
    """东财 fflow/daykline/get f52..f61 为先 5 个净额再 5 个净占比%。"""
    from fetchers.flow import eastmoney_flow

    # date, main_net, small_net, mid_net, big_net, super_net, main_pct, small_pct, mid_pct, big_pct, super_pct
    line = "2026-12-24,1000,-300,-200,400,600,10.5,-3.1,-2.0,4.2,6.3"
    payload = json.dumps({"rc": 0, "data": {"klines": [line]}}).encode("utf-8")
    monkeypatch.setattr(eastmoney_flow, "http_get", lambda *a, **kw: payload)

    res = eastmoney_flow.StockFlowFetcher().fetch("sh600519", days=1)
    assert res is not None
    day = res["days"][0]
    assert day["main_net"] == 1000.0
    assert day["small_net"] == -300.0
    assert day["mid_net"] == -200.0
    assert day["big_net"] == 400.0
    assert day["super_net"] == 600.0
    assert day["main_pct"] == 10.5
    assert day["small_pct"] == -3.1
    assert day["mid_pct"] == -2.0
    assert day["big_pct"] == 4.2
    assert day["super_pct"] == 6.3


def test_holder_fetcher_prev_holder_num_direction(monkeypatch):
    """降序列表 [最新期, 上一期] 应把上一期户数赋给最新期的 prev_holder_num。"""
    from fetchers.chip import eastmoney_chip

    payload = json.dumps(
        {
            "gdrs": [
                {"END_DATE": "2026-09-30", "HOLDER_TOTAL_NUM": 10000, "AVG_FREE_SHARES": 500, "TOTAL_NUM_RATIO": -5.0},
                {"END_DATE": "2026-06-30", "HOLDER_TOTAL_NUM": 12000, "AVG_FREE_SHARES": 450, "TOTAL_NUM_RATIO": 2.0},
            ]
        }
    ).encode("utf-8")
    monkeypatch.setattr(eastmoney_chip, "http_get", lambda *a, **kw: payload)

    rows = eastmoney_chip.HolderFetcher().fetch("sh600519", periods=2)
    assert rows is not None and len(rows) == 2
    assert rows[0]["holder_num"] == 10000
    assert rows[0]["prev_holder_num"] == 12000
    assert rows[1]["holder_num"] == 12000
    assert rows[1]["prev_holder_num"] == 0


# ── 9. 缓存 cleanup_by_size 方向、akshare 负缓存、HTTP Retry-After ─────────


def test_cache_cleanup_by_size_keeps_newest(monkeypatch, tmp_path):
    """keep_newest=True 必须先删最旧文件、保留最新文件。"""
    from common import cache as cache_mod

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    old_f = tmp_path / "old.cache"
    new_f = tmp_path / "new.cache"
    old_f.write_bytes(b"a" * (600 * 1024))
    new_f.write_bytes(b"b" * (600 * 1024))
    now = time.time()
    os.utime(old_f, (now - 3600, now - 3600))
    os.utime(new_f, (now, now))

    cleaned = cache_mod.cleanup_by_size(max_size_mb=1, keep_newest=True)
    assert cleaned == 1
    assert not old_f.exists()
    assert new_f.exists()


def test_akshare_industry_error_does_not_poison_cache(monkeypatch, tmp_path):
    """瞬时网络异常或未安装 akshare 时不得写入 60 天空缓存。"""
    from common import cache as cache_mod
    from fetchers.industry import akshare_industry

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(akshare_industry, "_fetch_from_akshare", lambda code: (_ for _ in ()).throw(RuntimeError("net")))

    assert akshare_industry.fetch_industry("sh600519") == ""
    assert list(tmp_path.glob("*.cache")) == []


def test_http_parse_retry_after():
    """Retry-After 支持整数、浮点、HTTP-date 及非法值降级 None。"""
    from common.http import _parse_retry_after

    assert _parse_retry_after("120") == 120
    assert _parse_retry_after("3.5") == 3
    assert _parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0
    assert _parse_retry_after("invalid-header") is None
    assert _parse_retry_after(None) is None


# ── 10. Webhook 脱敏与 Scheme 校验、Web 非回环门禁与非 dict JSON ──────────


def test_webhook_rejects_non_http_and_redacts_secret(capsys, monkeypatch):
    """拒绝 file:// 等非 http(s) URL，并在异常日志中脱敏 key/access_token。"""
    from dev import webhook

    assert webhook.send_text_webhook("hi", "file:///etc/passwd") is False

    def _boom(*a, **kw):
        raise OSError("failed url https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=TOPSECRET123")

    monkeypatch.setattr(webhook.urllib.request, "urlopen", _boom)
    assert webhook.send_text_webhook("hi", "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=TOPSECRET123") is False
    out = capsys.readouterr().out
    assert "TOPSECRET123" not in out
    assert "key=***" in out


def test_portfolio_web_loopback_check_and_non_dict_json(tmp_path):
    """仅本机回环地址免 --allow-public-bind；POST 非对象 JSON 返回 400 不崩溃。"""
    from portfolio.web import app

    assert app._is_loopback_host("127.0.0.1") is True
    assert app._is_loopback_host("localhost") is True
    assert app._is_loopback_host("::1") is True
    assert app._is_loopback_host("0.0.0.0") is False
    assert app._is_loopback_host("::") is False
    assert app._is_loopback_host("192.168.1.10") is False

    handler = SimpleNamespace(
        server=SimpleNamespace(portfolio=Mock()),
        path="/api/positions",
        headers={"Content-Type": "application/json"},
        _check_origin=lambda: True,
        _check_auth=lambda: True,
        _check_rate_limit=lambda: True,
        _read_body=lambda: b"[1, 2, 3]",
        _write_json=Mock(),
    )
    app.Handler.do_POST(handler)
    status, body = handler._write_json.call_args.args
    assert int(status) == 400
    assert body["ok"] is False
    assert body["error"] == "invalid_json"


# ── 11. 第二轮深度演进回归测试（阶段 A~D） ────────────────────────────────


def test_regime_classifier_uses_relative_turnover_ratio():
    """沪深 300 成交额 3500 亿（相对 120 日均额比 1.0）不应被 8000 亿两市阈值误判为 PANIC。"""
    from strategies.regime.classifier import RegimeState, classify_regime

    # 正常熊市：单指数 3500 亿、相对均量比 1.0（未缩量）、低波动
    state = classify_regime(
        {
            "index_trend": -0.45,
            "volatility": 18.0,
            "breadth": 0.35,
            "turnover": 3500.0,
            "turnover_ratio": 1.0,
        }
    )
    assert state == RegimeState.BEAR

    # 真正极端缩量（相对均量比 0.55 < 0.70）+ 大跌 → PANIC
    panic = classify_regime(
        {
            "index_trend": -0.45,
            "volatility": 18.0,
            "breadth": 0.35,
            "turnover": 2000.0,
            "turnover_ratio": 0.55,
        }
    )
    assert panic == RegimeState.PANIC


def test_veto_evaluator_annual_records_and_financial_exemption():
    """金融股豁免高负债、缺失 ROE 不当 0、连续负 FCF 优先按年报统计。"""
    from experts.veto_evaluator import _check_continuous_loss, _check_roe_low, _consecutive_negative_fcf

    # 银行股 90% 负债率 + 12% ROE → 不触发低 ROE/高负债风控
    bank = _check_roe_low({"industry": "银行", "finance": {"roe": 12.0, "debt_ratio": 91.0}})
    assert not bank.triggered

    # 仅给 debt_ratio=30 缺失 roe → 不把 roe 当 0 误触发 <5%
    missing_roe = _check_roe_low({"industry": "消费", "finance": {"debt_ratio": 30.0}})
    assert not missing_roe.triggered

    # 连续 2 个季报负 FCF，但最近 2 份年报为正 → 不误判为连续 2 年负 FCF
    records = [
        {"period_type": "cumulative", "report_date": "2026-06-30", "ocf_per_share": -0.5, "eps": -0.1},
        {"period_type": "cumulative", "report_date": "2026-03-31", "ocf_per_share": -0.3, "eps": -0.2},
        {"period_type": "annual", "report_date": "2025-12-31", "ocf_per_share": 1.2, "eps": 1.0},
        {"period_type": "annual", "report_date": "2024-12-31", "ocf_per_share": 1.5, "eps": 1.2},
    ]
    assert _consecutive_negative_fcf({"finance_records": records}) == 1
    assert not _check_continuous_loss({"finance_records": records}).triggered


def test_rebalance_respects_cash_and_bounds():
    """轻仓（40% 股票 + 60% 现金）在 target_ratio=0.5 时不应被建议继续减仓。"""
    from portfolio.rebalance import advisory_rebalance

    pm = SimpleNamespace(get_positions=lambda: [{"code": "sh600519", "name": "茅台", "cost": 100.0, "quantity": 400}])
    # 股票 40,000 + 现金 60,000 → 当前仓位 40% <= 50% → 不减仓
    assert advisory_rebalance(pm, target_ratio=0.5, quotes={"sh600519": 100.0}, cash=60000.0) == []
    # 股票 80,000 + 现金 20,000 → 当前仓位 80% > 50% → 减仓至 50,000（减 30,000）
    pm_heavy = SimpleNamespace(
        get_positions=lambda: [{"code": "sh600519", "name": "茅台", "cost": 100.0, "quantity": 800}]
    )
    sug = advisory_rebalance(pm_heavy, target_ratio=0.5, quotes={"sh600519": 100.0}, cash=20000.0)
    assert len(sug) == 1
    assert sug[0]["reduce_value"] == pytest.approx(30000.0)

    with pytest.raises(ValueError):
        advisory_rebalance(pm, target_ratio=-0.1)


def test_backtest_ttm_eps_and_stamp_tax_and_ic_forward_return():
    """累计期合成 TTM EPS、默认印花税 0.05%、IC 优先消费纯前瞻收益。"""
    from backtest.engine import SimContext, _compute_ttm_eps
    from strategies.factor.ic import compute_factor_ic

    assert SimContext("balanced", ["sh600519"]).stamp_tax == pytest.approx(0.0005)

    fin_q3 = {"report_date": "2026-09-30", "period_type": "cumulative", "eps": 3.0}
    records = [
        fin_q3,
        {"report_date": "2025-12-31", "period_type": "annual", "eps": 4.0},
        {"report_date": "2025-09-30", "period_type": "cumulative", "eps": 2.5},
    ]
    # TTM = 3.0 + 4.0 - 2.5 = 4.5
    assert _compute_ttm_eps(fin_q3, records, "2026-11-15") == pytest.approx(4.5)

    # IC 优先使用 forward_return_pct 而非被止损截断的 return_pct
    sels = [
        {"date": "2026-11-01", "parts": {"momentum": float(i)}, "return_pct": 1.0, "forward_return_pct": float(i)}
        for i in range(1, 7)
    ]
    assert compute_factor_ic(sels, "momentum") == pytest.approx(1.0)


def test_decorrelate_factors_preserves_high_weight_factor():
    """高权重核心因子必须保留原值，低权重共线因子被残差化（不再按字母序反转）。"""
    from strategies.factors.registry import decorrelate_factors

    parts = [
        {"chip": 10.0, "quality": 10.0},
        {"chip": 20.0, "quality": 20.0},
        {"chip": 30.0, "quality": 30.0},
        {"chip": 40.0, "quality": 40.0},
    ]
    out = decorrelate_factors(parts, threshold=0.7, weights={"quality": 0.35, "chip": 0.05})
    assert [p["quality"] for p in out] == [10.0, 20.0, 30.0, 40.0]
    assert [p["chip"] for p in out] != [10.0, 20.0, 30.0, 40.0]


def test_chan_maidian_ignores_stale_zhongshu_beichi_and_scoring_penalizes_sell():
    """老中枢的盘整背驰不触发最新中枢一买；技术评分对缠论卖点给负分。"""
    from chan.maidian import chan_maidian
    from technical.scoring import _score_chan

    zs = [
        {"zg": 110, "zd": 100, "bi_start": 0, "bi_end": 2},
        {"zg": 90, "zd": 80, "bi_start": 4, "bi_end": 6},
    ]
    bis = [{"direction": "down", "end_idx": 28, "low": 75, "high": 85}]
    merged = [{"idx": i} for i in range(30)]
    closes = [100.0] * 29 + [75.0]
    # 仅老中枢 zs_idx=0 有看涨盘整背驰，最新中枢 zs_idx=1 无背驰 → 不应触发一买
    beichi = {"trend_beichi": None, "range_beichi": [{"zs_idx": 0, "type": "盘整背驰(看涨)"}]}
    res = chan_maidian(merged, bis, zs, closes, beichi=beichi)
    assert not any(bp["type"] == "一买" for bp in res["buy_points"])

    chan_sell = {"valid": True, "maidian": {"buy_points": [], "sell_points": [{"type": "一卖"}]}, "beichi": {}}
    assert _score_chan(chan_sell, {"chan": 1.0}, {}) < 0


# ── 12. 审查后修复回归 ─────────────────────────────────────────────────────


def test_review_fixes_ttm_q1_and_profit_loss_none_and_vote_stricter():
    """Q1 单季口径可合成 TTM；全胜盈亏比 None 不崩可视化；双风险通道取更严厉系数。"""
    from backtest.engine import _compute_ttm_eps
    from backtest.visualize import render_backtest_summary
    from experts.vote_engine import _apply_vote_risks

    fin_q1 = {"report_date": "2026-03-31", "period_type": "quarterly", "eps": 1.0}
    records = [
        fin_q1,
        {"report_date": "2025-12-31", "period_type": "annual", "eps": 3.0},
        {"report_date": "2025-03-31", "period_type": "quarterly", "eps": 0.8},
    ]
    assert _compute_ttm_eps(fin_q1, records, "2026-05-01") == pytest.approx(3.2)
    # period_type 缺失时按 report_date 兜底推断
    assert _compute_ttm_eps({**fin_q1, "period_type": ""}, records, "2026-05-01") == pytest.approx(3.2)

    text = render_backtest_summary(
        {
            "strategy": "balanced",
            "total_return_pct": 1.0,
            "win_rate_pct": 100.0,
            "sharpe_ratio": 1.0,
            "max_drawdown_pct": 0.0,
            "calmar_ratio": 0.0,
            "profit_loss_ratio": None,
            "total_trades": 1,
            "round_details": [{"returns": [1.0]}],
        }
    )
    assert "盈亏比: N/A" in text

    results = [{"name": "a", "display_name": "A", "score": 80.0, "direction": "看多"}]
    _apply_vote_risks(
        results,
        risk_coefficients={"a": 0.6},
        veto_results={"a": {"单年FCF为负": {"triggered": True, "risk_coeff": 0.5}}},
    )
    assert results[0]["score"] == pytest.approx(40.0)


def test_review_fixes_manager_cash_passthrough_and_ipv6_origin_and_no_drawdown_peak():
    """manager 透传 cash；IPv6 回环地址进入 Origin 白名单；无回撤 peak_idx 指向末高点。"""
    from portfolio.manager import PortfolioManager
    from portfolio.web import app
    from business.risk_metrics import max_drawdown

    pm = SimpleNamespace(get_positions=lambda: [{"code": "sh600519", "name": "茅台", "cost": 100.0, "quantity": 400}])
    assert (
        PortfolioManager.advisory_rebalance(
            pm, target_ratio=0.5, quotes={"sh600519": 100.0}, cash=60000.0
        )
        == []
    )

    old = app._ALLOWED_ORIGINS
    try:
        app._rebuild_allowed_origins("::1", 8765)
        assert "http://[::1]:8765" in app._ALLOWED_ORIGINS
    finally:
        app._ALLOWED_ORIGINS = old

    assert max_drawdown([100.0, 110.0, 120.0])["peak_idx"] == 2


def test_review_fixes_experts_cli_carries_finance_records(monkeypatch):
    """experts_cli 必须把多期财报传给 veto_evaluator，否则连续亏损/连续负 FCF 永不生效。"""
    import importlib

    cli = importlib.import_module("scripts.dev.experts_cli")
    records = [
        {"period_type": "annual", "report_date": "2025-12-31", "eps": -1.0, "ocf_per_share": -0.5},
        {"period_type": "annual", "report_date": "2024-12-31", "eps": -0.8, "ocf_per_share": -0.3},
    ]

    def fake_fetch(cmd, timeout=60):
        name = cmd[1].split("/")[-1]
        if name == "quote.py":
            return [{"pe": 20.0, "pb": 3.0, "price": 10.0, "name": "测试"}]
        if name == "finance.py":
            return {"SH600519": records}
        if name == "technical.py":
            return {"features": {}}
        if name == "market_anchor.py":
            return {"breadth": {}}
        return {}

    monkeypatch.setattr(cli, "fetch_json", fake_fetch)
    stock_data, _ = cli.build_stock_data("sh600519")
    assert stock_data["finance_records"] == records
    assert stock_data["finance"]["eps"] == -1.0


def test_review_fixes_decorrelate_uses_strategy_weights(monkeypatch):
    """compute_weighted_score_with_norm(decorrelate=True) 必须把策略权重传给去相关。"""
    from business import screening_service
    from strategies.factors import registry

    captured = {}

    def fake_decorrelate(parts_list, threshold=0.7, weights=None):
        captured["weights"] = weights
        return parts_list

    monkeypatch.setattr(registry, "decorrelate_factors", fake_decorrelate)
    parts = [{"momentum": 10.0, "quality": 20.0}, {"momentum": 30.0, "quality": 40.0}]
    screening_service.compute_weighted_score_with_norm(parts, "growth_momentum", decorrelate=True)
    assert captured["weights"]["momentum"] > 0


def test_review_fixes_yfinance_period_and_adjust(monkeypatch):
    """yfinance 分钟线不得使用非法 period='60d'，且显式声明前复权口径。"""
    from fetchers.kline import yfinance_kline as yf_mod

    captured = {}

    class _FakeDF:
        empty = False

        def iterrows(self):
            return iter([("2026-12-25 10:00:00", {"Open": 1, "Close": 2, "High": 3, "Low": 0.5, "Volume": 100})])

    class _FakeTicker:
        def __init__(self, symbol):
            pass

        def history(self, **kwargs):
            captured.update(kwargs)
            return _FakeDF()

    monkeypatch.setattr(yf_mod, "yf", SimpleNamespace(Ticker=_FakeTicker))
    rows = yf_mod.YfinanceKlineFetcher().fetch("sh600519", scale=60, datalen=5)
    assert rows and rows[0]["adjust"] == "qfq"
    assert captured["period"] != "60d"
    assert captured["auto_adjust"] is True


def test_review_fixes_scheduled_job_rejects_traversal_date(tmp_path, monkeypatch):
    """TARGET_DATE 非法时不得把历史快照写到 history 目录之外。"""
    from types import SimpleNamespace

    from dev import scheduled_job as sj

    monkeypatch.setenv("TARGET_DATE", "../../evil")
    monkeypatch.setattr(
        sj.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(stdout='{"ok": true}', stderr="", returncode=0),
    )
    rc = sj.run_job("factor_ic", "scripts/dev/close_snapshot.py", ["-j"], output_dir=tmp_path)
    assert rc == 0
    assert not (tmp_path.parent.parent / "evil.json").exists()
    assert list((tmp_path / "history" / "factor_ic").glob("*.json"))
