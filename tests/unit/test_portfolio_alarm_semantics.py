"""持仓告警语义回归（2026-11-30 审查 §6.3 P1-10~P1-14 + role-holder F6/F9）。

覆盖 5 个 P1：
- P1-10：成本 -5% 与 technical.breakdown 拆分（breakdown_kind / 文案 / 渲染）；
- P1-11：缺 total_assets 时禁用回撤熔断，不得用累计利润曲线触发"暂停加仓"；
- P1-12：集中度阈值按持仓只数自适应（top3 N>=4 / top5 N>=6）+ F6 计数 + F9 排序；
- P1-13：自选股并入行情批量拉取；
- P1-14：无报价/停牌持仓的 is_suspended/quote_ok 状态与渲染。
"""

from __future__ import annotations

import json

import pytest

from portfolio.manager import PortfolioManager


def _pos(code: str, name: str, cost: float, qty: int, tags: list | None = None) -> dict:
    return {
        "code": code,
        "name": name,
        "cost": cost,
        "quantity": qty,
        "buy_date": "2026-07-01",
        "tags": tags or [],
    }


def _make_manager(tmp_path, positions, watchlist=None, total_assets=None) -> PortfolioManager:
    data = {"version": 2, "positions": positions, "watchlist": watchlist or []}
    if total_assets is not None:
        data["total_assets"] = total_assets
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return PortfolioManager(str(path))


@pytest.fixture(autouse=True)
def _isolated_portfolio_data(tmp_path, monkeypatch):
    """隔离 portfolio / trade_log / guardrails_state，避免读写工作区真实数据。"""
    data = tmp_path / "data"
    data.mkdir()
    (data / "portfolio.json").write_text(
        json.dumps({"version": 2, "positions": [], "watchlist": []}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr("portfolio.manager.data_dir", lambda: data)
    monkeypatch.setattr("portfolio.manager._data_dir", lambda: data)
    monkeypatch.setattr("portfolio.oplog.data_dir", lambda: data)
    monkeypatch.setattr("portfolio.trade_log.data_dir", lambda: data)

    from portfolio import guardrails

    state = tmp_path / "guardrails_state.json"
    monkeypatch.setattr(guardrails, "_state_path", lambda: state)
    guardrails.clear_breakers()


# ═══════════════════════════════════════════════════════════════
# P1-10 破位语义拆分
# ═══════════════════════════════════════════════════════════════


class TestBreakdownSemanticsSplit:
    """成本 -5% ≠ 技术破位：字段兼容 + 文案/渲染彻底拆分。"""

    def test_cost_only_never_called_breakdown(self, tmp_path):
        pm = _make_manager(tmp_path, [_pos("sz300274", "阳光电源", 120.0, 100, ["新能源"])])
        report = pm.health_report(
            quotes={"sz300274": {"price": 105.0, "change_pct": 0}},
            technical_features={},
            auto_technical=False,
        )
        row = report["positions"][0]
        # 兼容字段保持 OR 语义（旧消费方不断）
        assert row["breakdown"] is True
        # 新字段区分口径
        assert row["breakdown_kind"] == "cost"
        # 告警/结论/摘要：只能出现"成本纪律线"，不得出现"破位"
        cost_warnings = [w for w in report["warnings"] if "成本纪律线" in w]
        assert cost_warnings, report["warnings"]
        assert cost_warnings[0].startswith("⚠️ 浮亏超成本纪律线（-5%）")
        assert "破位" not in report["risk_rating"]
        md = pm.health_report_markdown(report)
        assert "### ⚠️ 浮亏超成本纪律线标的" in md
        assert "### ⚠️ 已破位标的" not in md
        assert "浮亏超成本纪律线（-5%）" in md

    def test_technical_only_marked_technical_breakdown(self, tmp_path):
        pm = _make_manager(tmp_path, [_pos("sz300274", "阳光电源", 120.0, 100, ["新能源"])])
        report = pm.health_report(
            quotes={"sz300274": {"price": 115.0, "change_pct": 0}},
            technical_features={"sz300274": {"breakdown": True}},
            auto_technical=False,
        )
        row = report["positions"][0]
        assert row["breakdown"] is True
        assert row["breakdown_kind"] == "technical"
        assert any("技术破位" in w for w in report["warnings"])
        assert "技术破位" in report["risk_rating"]
        md = pm.health_report_markdown(report)
        assert "### ⚠️ 已破位标的" in md
        assert "技术破位（跌破支撑）" in md

    def test_both_marks_both_reasons(self, tmp_path):
        pm = _make_manager(tmp_path, [_pos("sz300274", "阳光电源", 120.0, 100, ["新能源"])])
        report = pm.health_report(
            quotes={"sz300274": {"price": 100.0, "change_pct": 0}},
            technical_features={"sz300274": {"breakdown": True}},
            auto_technical=False,
        )
        row = report["positions"][0]
        assert row["breakdown"] is True
        assert row["breakdown_kind"] == "both"
        assert any("破位（成本线+技术支撑）" in w for w in report["warnings"])
        md = pm.health_report_markdown(report)
        assert "破位（成本线+技术支撑）" in md


# ═══════════════════════════════════════════════════════════════
# P1-11 缺 total_assets 时禁用回撤熔断
# ═══════════════════════════════════════════════════════════════


def _record_profit_close(profit_code: str = "sh600001") -> None:
    """落一笔盈利清仓（+1960 元）：利润曲线口径下会制造假回撤。"""
    from portfolio.trade_log import TradeLog

    TradeLog().record(code=profit_code, name="盈利清仓", cost=100.0, quantity=100, sell_price=119.6)


class TestDrawdownWithoutTotalAssets:
    """一笔盈利清仓 + 当前浮亏、无 total_assets → 不得触发假回撤/暂停加仓。"""

    def test_no_fake_drawdown_without_total_assets(self, tmp_path):
        _record_profit_close()
        pm = _make_manager(tmp_path, [_pos("sh600002", "浮亏持仓", 100.0, 100, ["能源"])])
        report = pm.health_report(
            quotes={"sh600002": {"price": 50.0, "change_pct": 0}},  # 浮亏 -5000
            technical_features={},
            auto_technical=False,
        )
        protections = report["protections"]
        assert protections["capital_basis"] == "missing"
        # 回撤必须置 None（不是 255% / 260% 假回撤）
        assert protections["drawdown"] is None
        # 明确告警，且不得出现"暂停加仓"/"回撤 ≥ 阈值"
        joined = "\n".join(report["warnings"]) + "\n" + report["risk_rating"]
        assert "缺少 total_assets" in joined
        assert "无法计算权益回撤" in joined
        assert "建议暂停加仓" not in joined
        assert "回撤 ≥ 阈值" not in joined
        assert "260" not in joined and "255" not in joined
        md = pm.health_summary_markdown(report)
        assert "建议暂停加仓" not in md
        assert "无法计算权益回撤" in md
        # losses / cooldowns 不受影响（仍在输出）
        assert "losses" in protections
        assert isinstance(protections.get("cooldowns"), dict)

    def test_drawdown_still_works_with_total_assets(self, tmp_path):
        _record_profit_close()
        pm = _make_manager(
            tmp_path,
            [_pos("sh600002", "浮亏持仓", 100.0, 100, ["能源"])],
            total_assets=1_000_000,
        )
        report = pm.health_report(
            quotes={"sh600002": {"price": 50.0, "change_pct": 0}},
            technical_features={},
            auto_technical=False,
        )
        protections = report["protections"]
        assert protections["capital_basis"] == "total_assets"
        assert protections["drawdown"] is not None
        assert protections["drawdown"]["drawdown_pct"] < 15.0
        assert not any("无法计算权益回撤" in w for w in report["warnings"])

    def test_sync_breakers_skips_drawdown_without_equity_basis(self):
        """写侧同口径：无 initial_capital 不得落盘回撤熔断（连亏熔断照常）。"""
        from portfolio.guardrails import clear_breakers, load_state, sync_breakers

        clear_breakers()
        trades = [
            {"code": "A", "profit": 1960.0, "sell_date": "2026-11-01", "reason": "manual"},
            {"code": "B", "profit": -100.0, "sell_date": "2026-11-02", "reason": "manual"},
            {"code": "C", "profit": -200.0, "sell_date": "2026-11-03", "reason": "manual"},
            {"code": "D", "profit": -300.0, "sell_date": "2026-11-04", "reason": "manual"},
        ]
        active = sync_breakers(trades, initial_capital=None)
        kinds = {b["kind"] for b in active}
        assert "losses" in kinds
        assert "drawdown" not in kinds
        assert all(b["kind"] != "drawdown" for b in load_state()["breakers"])


# ═══════════════════════════════════════════════════════════════
# P1-12 集中度按持仓只数自适应 + F6 计数 + F9 排序
# ═══════════════════════════════════════════════════════════════


def _equal_weight_positions(n: int) -> list[dict]:
    """n 只等权、行业各不相同的持仓（排除行业告警干扰）。"""
    industries = ["能源", "通信", "科技", "消费", "医药", "金融"]
    return [_pos(f"sz{300000 + i}", f"标的{i}", 100.0, 100, [industries[i % len(industries)]]) for i in range(n)]


class TestConcentrationAdaptive:
    def _concentration(self, tmp_path, n: int) -> dict:
        pm = _make_manager(tmp_path, _equal_weight_positions(n))
        quotes = {p["code"]: {"price": 100.0} for p in pm.get_positions()}
        return pm.check_concentration(quotes={k: v["price"] for k, v in quotes.items()})

    @pytest.mark.parametrize("n", [1, 2, 3])
    def test_small_portfolio_has_no_topn_noise(self, tmp_path, n):
        result = self._concentration(tmp_path, n)
        assert result["details"]["n_holdings"] == n
        assert result["details"]["top3"]["checked"] is False
        assert result["details"]["top5"]["checked"] is False
        assert not any("前3大" in w or "前5大" in w for w in result["warnings"])

    @pytest.mark.parametrize("n,top3_checked,top5_checked", [(4, True, False), (5, True, False), (6, True, True)])
    def test_topn_windows_follow_holding_count(self, tmp_path, n, top3_checked, top5_checked):
        result = self._concentration(tmp_path, n)
        assert result["details"]["top3"]["checked"] is top3_checked
        assert result["details"]["top5"]["checked"] is top5_checked
        # N=5 等权：top5 恒 100% 是结构性噪音，必须不再报
        if n == 5:
            assert not any("前5大" in w for w in result["warnings"])
        if n == 6:
            assert result["details"]["top5"]["pct"] > 70
            assert any("前5大" in w for w in result["warnings"])

    def test_single_stock_limit_kept(self, tmp_path):
        """单标的阈值不随只数自适应（N=1 时 100% 仍应提示）。"""
        result = self._concentration(tmp_path, 1)
        assert result["details"]["single"]["pct"] == 100.0
        assert any("单一标的集中度" in w for w in result["warnings"])
        # 单只持仓行业占比也必然 100%：single + industry，仍无 topN
        assert [item["kind"] for item in result["warning_items"]] == ["single", "industry"]
        assert not any("前3大" in w or "前5大" in w for w in result["warnings"])

    def test_warning_items_are_typed(self, tmp_path):
        """集中度告警带类型，供报告侧分类型计数（F6）。"""
        result = self._concentration(tmp_path, 5)
        kinds = {item["kind"] for item in result["warning_items"]}
        assert kinds <= {"single", "industry", "top_n"}
        assert result["warnings"] == [item["message"] for item in result["warning_items"]]


class TestRiskRatingCountingAndOrdering:
    def test_protection_not_counted_as_concentration(self, tmp_path):
        """F6：保护告警不得被计入"等 N 项集中度超阈值"。"""
        from portfolio.guardrails import record_breaker

        # 保护机制只在有交易日志时计算，先落一笔清仓记录
        _record_profit_close()
        record_breaker("drawdown", "回撤熔断已触发（测试）")
        # 5 只相同行业、首只权重更大：single + industry + top3 = 3 条集中度告警 + 1 条保护
        positions = [_pos(f"sz{300010 + i}", f"锂{i}", 100.0, 200 if i == 0 else 100, ["锂矿"]) for i in range(5)]
        pm = _make_manager(tmp_path, positions)
        report = pm.health_report(quotes=None, technical_features={}, auto_technical=False)
        assert any("保护触发" in w for w in report["warnings"])
        assert "等 3 项集中度超阈值" in report["risk_rating"]
        # 保护熔断排在"需要处理"首位（F9）
        assert "保护触发" in report["warnings"][0]
        summary = pm.health_summary_markdown(report)
        lines = [line for line in summary.splitlines() if line.startswith("- ")]
        assert lines and "保护触发" in lines[0]


# ═══════════════════════════════════════════════════════════════
# P1-13 自选股并入批量行情
# ═══════════════════════════════════════════════════════════════


class _FakeQuote:
    def __init__(self, code: str, price: float):
        self.code = code
        self._price = price

    def to_dict(self) -> dict:
        return {"code": self.code, "price": self._price, "change_pct": 1.0}


class TestWatchlistQuotes:
    def test_fetch_live_quotes_includes_watchlist(self, tmp_path, monkeypatch):
        watch = {"code": "sz000807", "name": "云铝股份", "target_buy": 12.0, "target_sell": 16.0}
        pm = _make_manager(tmp_path, [_pos("sh600989", "宝丰能源", 20.0, 100, ["能源"])], watchlist=[watch])
        captured: dict = {}

        def fake_get_quotes(codes, use_cache=True):
            captured["codes"] = list(codes)
            return [_FakeQuote(code, 20.0) for code in codes]

        import data

        monkeypatch.setattr(data, "get_quotes", fake_get_quotes)
        quotes = pm._fetch_live_quotes_or_none()
        assert quotes is not None
        assert "sz000807" in captured["codes"]
        assert "sh600989" in captured["codes"]
        assert quotes["sz000807"]["price"] == 20.0

    def test_health_auto_fetch_shows_real_watchlist_price(self, tmp_path, monkeypatch):
        """health 自动拉行情时自选股不再恒 0.0 / 距买点 -100%（P1-13）。"""
        watch = {"code": "sz000807", "name": "云铝股份", "target_buy": 12.0, "target_sell": 16.0}
        pm = _make_manager(tmp_path, [], watchlist=[watch])

        def fake_get_quotes(codes, use_cache=True):
            return [_FakeQuote(code, 13.2) for code in codes]

        import data

        monkeypatch.setattr(data, "get_quotes", fake_get_quotes)
        report = pm.health_report(technical_features={}, auto_technical=False)
        row = report["watchlist"][0]
        assert row["price"] == 13.2
        assert row["gap_to_buy_pct"] == pytest.approx(10.0)
        assert row["tradeable_hint"] == ""
        md = pm.health_report_markdown(report)
        assert "13.2" in md
        assert "-100.0%" not in md


# ═══════════════════════════════════════════════════════════════
# P1-14 停牌/无报价状态
# ═══════════════════════════════════════════════════════════════


class TestSuspendedPositionState:
    def test_zero_price_row_not_healthy(self, tmp_path):
        pm = _make_manager(
            tmp_path,
            [
                _pos("sz000001", "平安银行", 10.0, 100, ["银行"]),
                _pos("sh600989", "宝丰能源", 20.0, 100, ["能源"]),
            ],
        )
        report = pm.health_report(
            quotes={
                "sz000001": {"price": 0, "change_pct": 0},  # 停牌/无报价
                "sh600989": {"price": 23.0, "change_pct": 1.0},
            },
            technical_features={},
            auto_technical=False,
        )
        suspended = next(r for r in report["positions"] if r["code"] == "sz000001")
        assert suspended["quote_ok"] is False
        assert suspended["is_suspended"] is True
        assert suspended["pnl"] is None
        assert suspended["pnl_pct"] is None
        assert suspended["breakdown"] is False
        md = pm.health_report_markdown(report)
        suspended_line = next(line for line in md.splitlines() if line.startswith("| 平安银行"))
        assert "⏸ 停牌/无报价" in suspended_line
        assert "🟢 健康" not in suspended_line
        # 有报价的健康持仓仍可显示健康
        healthy_line = next(line for line in md.splitlines() if line.startswith("| 宝丰能源"))
        assert "🟢 健康" in healthy_line
        # partial 缺失时显式提示停牌
        assert any("停牌/无报价" in w for w in report["warnings"])

    def test_missing_code_row_also_not_healthy(self, tmp_path):
        pm = _make_manager(
            tmp_path,
            [
                _pos("sz000001", "平安银行", 10.0, 100, ["银行"]),
                _pos("sh600989", "宝丰能源", 20.0, 100, ["能源"]),
            ],
        )
        report = pm.health_report(
            quotes={"sh600989": {"price": 23.0, "change_pct": 1.0}},
            technical_features={},
            auto_technical=False,
        )
        row = next(r for r in report["positions"] if r["code"] == "sz000001")
        assert row["quote_ok"] is False
        assert row["is_suspended"] is True
        md = pm.health_report_markdown(report)
        line = next(line for line in md.splitlines() if line.startswith("| 平安银行"))
        assert "⏸ 停牌/无报价" in line

    def test_whole_batch_missing_does_not_claim_suspension(self, tmp_path):
        """整批行情失败属降级，不臆测每只都停牌（is_suspended=False，但状态仍非健康）。"""
        pm = _make_manager(tmp_path, [_pos("sz000001", "平安银行", 10.0, 100, ["银行"])])
        report = pm.health_report(quotes=None, technical_features={}, auto_technical=False)
        row = report["positions"][0]
        assert row["quote_ok"] is False
        assert row["is_suspended"] is False
        assert row["pnl"] is None
        md = pm.health_report_markdown(report)
        line = next(line for line in md.splitlines() if line.startswith("| 平安银行"))
        assert "⏸ 停牌/无报价" in line
        assert "🟢 健康" not in line
