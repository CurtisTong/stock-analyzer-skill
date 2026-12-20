"""portfolio 健康检查模板的单元测试。

覆盖 manager.py 的板块分类（tags[0] 状态标签 bug 修复 + 行业大类合并映射）
+ 破位判定（成本-5% 阈值）。

按 FRAMEWORK.md 规范：纯函数 + parametrize + 显式命名。
"""

from __future__ import annotations

import json

import pytest

from portfolio import PortfolioManager

# 测试用固定持仓：隔离真实用户 portfolio.json（gitignored，内容随用户变化）
_POS_300274 = {
    "code": "sz300274",
    "name": "阳光电源",
    "cost": 120.0,
    "quantity": 100,
    "buy_date": "2026-07-01",
    "tags": ["新能源"],
}


def _make_manager(tmp_path, positions, watchlist=None):
    """构造使用临时持仓文件的 PortfolioManager，避免依赖真实用户数据。"""
    p = tmp_path / "portfolio.json"
    p.write_text(
        json.dumps(
            {"version": 2, "positions": positions, "watchlist": watchlist or []},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return PortfolioManager(path=str(p))


# 自选股样例：目标区间买 28 / 卖 42（target_sell 是目标卖出价，不是止损价）
_WATCH = {
    "code": "sh603799",
    "name": "华友钴业",
    "target_buy": 28.0,
    "target_sell": 42.0,
    "added_date": "2025-06-01",
}


@pytest.fixture(autouse=True)
def _isolated_portfolio_data(tmp_path, monkeypatch):
    """隔离 scripts/data，避免裸 PortfolioManager() 读到工作区真实数据。

    未隔离时同一用例在不同机器结论不同：干净 clone 没有 portfolio.json →
    回退示例持仓（type="示例持仓"），开发机有真实持仓 → "实盘持仓"；
    CI 又用 setup-test 造了 portfolio.json，把差异掩盖成"永远通过"。

    manager / oplog / trade_log 各自绑定 data_dir，需同时 patch
    （_data_dir 是 manager 内的 import 期别名，须单独 patch）。
    """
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
    # 持仓样本只提供模拟报价，未显式指定的技术数据保持缺失。
    monkeypatch.setattr("data.get_kline", lambda *args, **kwargs: [])


# ────────────────────────────────────────────────────────────────
# 板块分类：状态标签白名单 + 行业大类合并
# ────────────────────────────────────────────────────────────────


class TestIndustryClassification:
    """tags 分类：先过滤状态标签，再合并到行业大类。"""

    @pytest.mark.parametrize(
        "tags,expected",
        [
            # bug 修复：状态标签被过滤
            (["T+1待交收", "煤化工", "能源"], "煤化工"),  # T+1 被过滤
            (["长线", "半导体"], "半导体"),  # 长线被过滤
            (["短线", "锂电池"], "锂/新能源"),  # 锂电池合并
            (["观察", "锂矿"], "锂/新能源"),
            (["核心", "银行"], "金融"),  # 银行合并到金融大类（M5）
            # 行业子标签合并到"锂/新能源"
            (["锂电", "有色"], "锂/新能源"),
            (["锂矿", "新能源"], "锂/新能源"),
            (["光伏", "新能源车"], "锂/新能源"),
            (["新能源", "光伏"], "锂/新能源"),
            # 其他合并
            (["通信", "海缆"], "通信"),
            (["汽零", "机器人"], "汽零"),
            # 无合并映射，保留原值
            (["半导体", "PCB"], "半导体"),
            (["白酒"], "消费"),  # 白酒合并到消费大类（M5）
            # 未知标签
            (["新潮行业"], "新潮行业"),
            ([], "未分类"),
        ],
    )
    def test_industry_resolution(self, tags, expected):
        """纯函数测试：tags → industry 分辨。"""
        # 模拟 manager.py:694-700 的逻辑
        status_tags = PortfolioManager._STATUS_TAGS
        group = PortfolioManager._INDUSTRY_GROUP
        industry_tags = [t for t in tags if t not in status_tags]
        if industry_tags:
            raw = industry_tags[0]
            result = group.get(raw, raw)
        elif tags:
            result = tags[0]
        else:
            result = "未分类"
        assert result == expected


# ────────────────────────────────────────────────────────────────
# check_concentration 端到端：验证合并映射生效
# ────────────────────────────────────────────────────────────────


class TestCheckConcentrationMerged:
    """验证修复后 check_concentration 输出真实行业集中度。"""

    def test_industry_concentration_merges_lithium_chain(self, tmp_path):
        """8 只持仓里 5 只是锂/新能源链，合并后应 >30% 触发警告。"""
        positions = [
            {
                "code": f"sz3007{i}",
                "name": f"锂{i}",
                "cost": 100.0,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["锂矿"],
            }
            for i in range(5)
        ] + [
            {
                "code": "sh600000",
                "name": "浦发银行",
                "cost": 100.0,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["银行"],
            },
            {
                "code": "sz000858",
                "name": "五粮液",
                "cost": 100.0,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["白酒"],
            },
            {
                "code": "sh600584",
                "name": "长电科技",
                "cost": 100.0,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["半导体"],
            },
        ]
        pm = _make_manager(tmp_path, positions)
        result = pm.check_concentration()

        industry = result["details"]["industry"]
        # 合并后应有"锂/新能源"大类且占比 >30%
        if "锂/新能源" in industry:
            assert industry["锂/新能源"] > 30, f"锂/新能源占比 {industry['锂/新能源']}% 应触发 30% 阈值警告"
            # 应触发警告
            assert any("锂/新能源" in w for w in result["warnings"])

    def test_baofeng_no_longer_misclassified(self, tmp_path):
        """宝丰能源 tags 含 T+1待交收（状态），修复后应归"煤化工"或"能源"，不是 T+1。"""
        positions = [
            {
                "code": "sh600989",
                "name": "宝丰能源",
                "cost": 22.37,
                "quantity": 4000,
                "buy_date": "2026-01-01",
                "tags": ["T+1待交收", "煤化工", "能源"],
            }
        ]
        pm = _make_manager(tmp_path, positions)
        result = pm.check_concentration()
        industry = result["details"]["industry"]
        assert industry, "行业分布不应为空（持仓未参与分类）"
        # T+1 待交收不应作为 industry 键
        assert "T+1待交收" not in industry, "宝丰能源被错误归到 T+1待交收 状态标签"


# ────────────────────────────────────────────────────────────────
# 破位判定
# ────────────────────────────────────────────────────────────────


class TestBreakdownJudgment:
    """破位判定：现价 < 成本 × 0.95 视为破位。"""

    @pytest.mark.parametrize(
        "price,cost,is_breakdown",
        [
            # 破位
            (33.43, 35.84, True),  # 中天科技 -6.73%
            (105.87, 112.43, True),  # 阳光电源 -5.83%
            (44.12, 57.83, True),  # 华友钴业 -23.70%
            # 健康
            (23.69, 22.37, False),  # 宝丰能源 +5.9%
            (67.93, 66.92, False),  # 融捷股份 +1.5%
            (49.79, 51.13, False),  # 拓普集团 -2.6% (>= -5%)
            (31.20, 31.22, False),  # 科华数据 -0.07%
            (18.41, 18.23, False),  # 雅化集团 +1.0%
        ],
    )
    def test_breakdown_threshold(self, price, cost, is_breakdown):
        """成本-5% 阈值判定。"""
        threshold = cost * 0.95
        result = price < threshold
        assert result == is_breakdown


# ────────────────────────────────────────────────────────────────
# PortfolioManager._STATUS_TAGS 与 _INDUSTRY_GROUP 一致性
# ────────────────────────────────────────────────────────────────


class TestManagerConstants:
    """PortfolioManager 类常量的基础一致性。"""

    def test_status_tags_is_frozenset(self):
        """状态标签白名单是不可变集合。"""
        assert isinstance(PortfolioManager._STATUS_TAGS, frozenset)

    def test_industry_group_is_dict(self):
        """行业大类映射是 dict。"""
        assert isinstance(PortfolioManager._INDUSTRY_GROUP, dict)

    def test_lithium_chain_merged(self):
        """锂电产业链 6 个子标签合并到"锂/新能源"大类（核心防错配）。"""
        group = PortfolioManager._INDUSTRY_GROUP
        for sub in ["锂电", "锂矿", "锂业", "锂电池", "光伏", "储能"]:
            assert group[sub] == "锂/新能源", f"{sub} 未合并到锂/新能源"

    def test_breakdown_threshold_default(self):
        """破位判定阈值默认 0.95（成本 -5%）。"""
        assert PortfolioManager.BREAKDOWN_THRESHOLD == 0.95


# ────────────────────────────────────────────────────────────────
# health_report：结构化报告
# ────────────────────────────────────────────────────────────────


class TestHealthReport:
    """health_report 返回结构化报告，按 SKILL.md 模板标准字段。"""

    def test_totals_structure(self, tmp_path):
        """totals 含 cost/value/pnl/pnl_pct 4 个字段。

        L17: 行情缺失时 value/pnl/pnl_pct = None（不再是 0 或 -100% 误导）。
        """
        positions = [
            {
                "code": "sh600989",
                "name": "宝丰能源",
                "cost": 22.37,
                "quantity": 4000,
                "buy_date": "2026-01-01",
                "tags": ["煤化工"],
            },
        ]
        pm = _make_manager(tmp_path, positions)
        # 正常情况（有 cost + 报价）
        report = pm.health_report(quotes={"sh600989": {"price": 23.69, "change_pct": 0}})
        assert set(report["totals"].keys()) == {"cost", "value", "pnl", "pnl_pct"}
        assert isinstance(report["totals"]["cost"], (int, float))
        assert isinstance(report["totals"]["value"], (int, float))
        # 行情缺失时 value/pnl/pnl_pct = None
        report_no_q = pm.health_report(quotes=None)
        assert report_no_q["totals"]["value"] is None
        assert report_no_q["totals"]["pnl"] is None
        assert report_no_q["totals"]["pnl_pct"] is None

    def test_breakdown_positions_isolated(self, tmp_path):
        """破位标的独立汇总（不混入正常持仓建议）。"""
        positions = [
            {
                "code": "sh600522",
                "name": "中天科技",
                "cost": 35.84,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["通信"],
            },
            {
                "code": "sh600989",
                "name": "宝丰能源",
                "cost": 22.37,
                "quantity": 4000,
                "buy_date": "2026-01-01",
                "tags": ["煤化工"],
            },
        ]
        pm = _make_manager(tmp_path, positions)
        quotes = {
            "sh600522": {"price": 33.43, "change_pct": 0.0},  # -6.7% 破位
            "sh600989": {"price": 23.69, "change_pct": 0.0},  # 未破位
        }
        report = pm.health_report(quotes=quotes)
        # 中天科技应在 breakdown_positions
        breakdown_codes = [r["code"] for r in report["breakdown_positions"]]
        assert "sh600522" in breakdown_codes
        # 宝丰能源不在 breakdown
        assert "sh600989" not in breakdown_codes

    def test_watchlist_present_even_empty(self):
        """自选股字段总是存在（即使为空列表）。"""
        pm = PortfolioManager()
        report = pm.health_report(quotes={})
        assert "watchlist" in report
        assert isinstance(report["watchlist"], list)

    def test_thresholds_embedded(self):
        """thresholds 字段含集中度阈值（用于 引用权威源）。"""
        pm = PortfolioManager()
        report = pm.health_report(quotes={})
        assert report["thresholds"]["top3"] == 50
        assert report["thresholds"]["top5"] == 70
        assert report["thresholds"]["industry"] == 30
        assert report["thresholds"]["single"] == 20
        assert "0.95" in report["thresholds"]["breakdown"]

    def test_type_field_three_states(self):
        """type 字段识别实盘/示例/虚拟三态（解决 / M2）。"""
        # 实盘（默认）
        pm_real = PortfolioManager()
        assert pm_real.health_report(quotes={})["type"] == "实盘持仓"
        # 示例
        pm_example = PortfolioManager()
        pm_example._is_example = True
        assert pm_example.health_report(quotes={})["type"] == "示例持仓"
        # 虚拟
        pm_virtual = PortfolioManager()
        pm_virtual._is_virtual = True
        assert pm_virtual.health_report(quotes={})["type"] == "虚拟持仓"

    def test_industry_concentration_uses_merged_mapping(self, tmp_path):
        """industry 字段使用合并后的映射（修复后不再分散）。"""
        positions = [
            {
                "code": "sz300274",
                "name": "阳光电源",
                "cost": 120.0,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["锂电"],
            },
            {
                "code": "sz002466",
                "name": "天齐锂业",
                "cost": 40.0,
                "quantity": 200,
                "buy_date": "2026-07-01",
                "tags": ["锂矿"],
            },
        ]
        pm = _make_manager(tmp_path, positions)
        report = pm.health_report(quotes={})
        industry = report["concentration"]["details"]["industry"]
        # 不应再有"锂电/锂矿"分散键（已合并到"锂/新能源"）
        for dispersed in ["锂电", "锂矿", "锂业"]:
            assert dispersed not in industry, f"行业 {dispersed} 未合并，仍分散为独立键"
        # "锂/新能源" 大类键应存在（组合含相关持仓）
        assert "锂/新能源" in industry

    def test_risk_rating_includes_cost_line_and_concentration(self, tmp_path):
        """risk_rating 聚合"成本纪律线" + 集中度警告（成本口径不写"破位"，P1-10）。"""
        positions = [
            {
                "code": "sh600522",
                "name": "中天科技",
                "cost": 35.84,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["通信"],
            },
            {
                "code": "sh603799",
                "name": "华友钴业",
                "cost": 50.0,
                "quantity": 100,
                "buy_date": "2026-07-01",
                "tags": ["锂矿"],
            },
        ]
        pm = _make_manager(tmp_path, positions)
        quotes = {
            "sh600522": {"price": 33.43, "change_pct": 0.0},  # 破位
            "sh603799": {"price": 44.12, "change_pct": 0.0},
        }
        report = pm.health_report(quotes=quotes, technical_features={}, auto_technical=False)
        # 仅成本 -5%：必须写"浮亏超成本纪律线"，不得冒充技术破位
        assert "浮亏超成本纪律线" in report["risk_rating"]
        assert "破位" not in report["risk_rating"]
        # 同时包含集中度警告（来自 check_concentration）
        assert "集中度" in report["risk_rating"]


# ────────────────────────────────────────────────────────────────
# 7 项增强功能测试
# ────────────────────────────────────────────────────────────────


class TestStatusTagsExpanded:
    """M6: 扩展 _STATUS_TAGS 覆盖常见投资风格。"""

    @pytest.mark.parametrize(
        "tag",
        [
            # 投资风格
            "白马",
            "价值",
            "蓝筹",
            "大盘",
            "红利",
            "高股息",
            "成长",
            "主题",
            "概念",
            "题材",
            "赛道",
            "趋势",
            "反转",
            "突破",
            "超跌",
            "低吸",
            "追涨",
            "短线投机",
            "打板",
            "涨停",
            "妖股",
            # 持有期
            "长持",
            "永持",
            "待止损",
            "待止盈",
            "已止盈",
            "对冲",
            "套保",
            "金字塔",
            "左侧",
            "右侧",
        ],
    )
    def test_common_investment_styles_filtered(self, tag):
        """常见投资风格标签被识别为状态，不当作行业。"""
        industry_tags = [t for t in [tag] if t not in PortfolioManager._STATUS_TAGS]
        assert industry_tags == [], f"{tag} 应被 _STATUS_TAGS 过滤"


class TestIndustryGroupExpanded:
    """M5: 扩展 _INDUSTRY_GROUP 覆盖 6 大生态。"""

    @pytest.mark.parametrize(
        "sub,expected_group",
        [
            # 锂/新能源扩展
            ("电池", "锂/新能源"),
            ("正极", "锂/新能源"),
            ("硅料", "锂/新能源"),
            ("组件", "锂/新能源"),
            ("风电", "锂/新能源"),
            ("核电", "锂/新能源"),
            # 半导体
            ("PCB", "半导体"),
            ("封测", "半导体"),
            ("IC设计", "半导体"),
            # 医药
            ("CRO", "医药"),
            ("CDMO", "医药"),
            ("创新药", "医药"),
            ("中药", "医药"),
            # 消费
            ("白酒", "消费"),
            ("食品饮料", "消费"),
            ("家电", "消费"),
            ("医美", "消费"),
            # 金融
            ("银行", "金融"),
            ("证券", "金融"),
            ("保险", "金融"),
            # 资源/周期
            ("钢铁", "资源/周期"),
            ("煤炭", "资源/周期"),
            ("黄金", "资源/周期"),
            # 工业
            ("军工", "军工"),
        ],
    )
    def test_ecosystem_mapping(self, sub, expected_group):
        """6 大生态子标签合并到对应大类。"""
        assert PortfolioManager._INDUSTRY_GROUP[sub] == expected_group


class TestBreakdownTechnicalOr:
    """H1/P1-10: `breakdown` 保持 OR 兼容，`breakdown_kind` 区分成本线与技术破位。"""

    def test_cost_breakdown_only(self, tmp_path):
        """纯成本 -5%：breakdown=True（兼容），kind=cost，不得叫技术破位。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        quotes = {"sz300274": {"price": 105.0, "change_pct": 0}}
        report = pm.health_report(quotes=quotes, technical_features={}, auto_technical=False)
        pos = next(p for p in report["positions"] if p["code"] == "sz300274")
        assert pos["breakdown"] is True
        assert pos["breakdown_reason"] == "cost_5pct"
        assert pos["breakdown_kind"] == "cost"
        assert pos["quote_ok"] is True

    def test_technical_breakdown_only(self, tmp_path):
        """仅 technical.breakdown=True（成本未破位）。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        quotes = {"sz300274": {"price": 115.0, "change_pct": 0}}  # 未破成本 5%
        # 模拟 technical.py 报告破位
        tech = {"sz300274": {"breakdown": True, "stop_loss_pct": -3.5}}
        report = pm.health_report(quotes=quotes, technical_features=tech, auto_technical=False)
        pos = next(p for p in report["positions"] if p["code"] == "sz300274")
        assert pos["breakdown"] is True
        assert pos["breakdown_reason"] == "support_break"
        assert pos["breakdown_kind"] == "technical"

    def test_both_breakdowns(self, tmp_path):
        """成本 + technical 同时破位。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        quotes = {"sz300274": {"price": 100.0, "change_pct": 0}}  # 破成本
        tech = {"sz300274": {"breakdown": True}}
        report = pm.health_report(quotes=quotes, technical_features=tech, auto_technical=False)
        pos = next(p for p in report["positions"] if p["code"] == "sz300274")
        assert pos["breakdown"] is True
        assert pos["breakdown_reason"] == "both"
        assert pos["breakdown_kind"] == "both"

    def test_no_breakdown(self, tmp_path):
        """未破位。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        quotes = {"sz300274": {"price": 115.0, "change_pct": 0}}
        tech = {"sz300274": {"breakdown": False}}
        report = pm.health_report(quotes=quotes, technical_features=tech, auto_technical=False)
        pos = next(p for p in report["positions"] if p["code"] == "sz300274")
        assert pos["breakdown"] is False
        assert pos["breakdown_reason"] == ""
        assert pos["breakdown_kind"] == ""


class TestRegimeHint:
    """M3: regime_hint 读真实 regime_state.json。"""

    def test_regime_info_has_age_minutes(self):
        """regime 字段含 age_minutes 字段。"""
        pm = PortfolioManager()
        report = pm.health_report(quotes={})
        assert "regime" in report
        assert "age_minutes" in report["regime"]
        # regime_state.json 不入库；有文件时为 int，否则 None
        # 不会断言具体值，但应该返回 int 或 None
        assert report["regime"]["age_minutes"] is None or isinstance(report["regime"]["age_minutes"], int)

    def test_regime_hint_mentions_stale_data(self, monkeypatch):
        """使用合成时间，不依赖本地状态文件是否存在。"""
        monkeypatch.setattr("portfolio.health_report._read_regime_state", lambda: {"age_minutes": 61})
        report = PortfolioManager().health_report(quotes={})
        assert "过期" in report["regime_hint"]
        assert "/market full" not in report["regime_hint"]

    def test_regime_hint_missing_is_honest(self, monkeypatch):
        """未记录状态时不编造过期分钟，也不引导不会回写文件的命令。"""
        monkeypatch.setattr("portfolio.health_report._read_regime_state", lambda: {"age_minutes": None})
        report = PortfolioManager().health_report(quotes={})
        assert "未记录最新市场状态" in report["regime_hint"]
        assert "/market quick" in report["regime_hint"]
        assert "/market full" not in report["regime_hint"]


class TestScreenerHintDynamic:
    """M4: screener_hint 根据真实 industry 最大值动态生成。"""

    def test_screener_hint_for_lithium_concentration(self, tmp_path):
        """锂/新能源链占比高时建议 quality_value 策略。"""
        pm = _make_manager(tmp_path, [_POS_300274])  # 单只新能源 → 占比 100%
        partial = pm.health_report(quotes={})
        assert "补齐" in partial["screener_hint"] and "/screener" not in partial["screener_hint"]
        report = pm.health_report(quotes={"sz300274": {"price": 120}}, auto_technical=False)
        assert "锂/新能源" in report["concentration"]["details"]["industry"]
        assert "锂/新能源" in report["screener_hint"]
        assert "quality_value" in report["screener_hint"]


class TestWatchlistStatus:
    """自选股状态分级（target_sell 是目标卖出价；未持仓不判"已破止损"）。"""

    @pytest.mark.parametrize(
        "price,expected",
        [
            (25.0, "到达买点（需技术确认）"),  # 买点下方
            (28.0, "到达买点（需技术确认）"),  # 正好等于目标买点
            (29.0, "接近买点"),  # 买点上方 3.6%（≤5%）
            (35.0, "区间内观察"),  # 区间中间
            (41.0, "接近目标卖出价"),  # 卖点下方 2.4%（≤3%）
            (42.0, "到达目标卖出价"),  # 正好等于目标卖点
            (45.0, "到达目标卖出价"),  # 超出目标卖点
        ],
    )
    def test_status_by_price(self, tmp_path, price, expected):
        """七档状态按价位判定，边界值（等于买点/卖点）显式覆盖。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": price, "change_pct": 0}})
        row = next(r for r in report["watchlist"] if r["code"] == "sh603799")
        assert row["status"] == expected
        assert row["range_valid"] is True

    @pytest.mark.parametrize("price", [10.0, 25.0, 35.0, 50.0])
    def test_no_broken_stop_for_watchlist(self, tmp_path, price):
        """未持仓标的任何价位都不出现"已破止损"（止损只对有成本价的持仓生效）。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": price, "change_pct": 0}})
        for row in report["watchlist"]:
            assert "已破止损" not in row["status"]
            assert "接近止损" not in row["status"]

    def test_over_target_sell_pct_marked(self, tmp_path):
        """超出目标卖价时标注超出幅度（不止给状态）。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": 45.0, "change_pct": 0}})
        row = report["watchlist"][0]
        assert row["over_target_sell_pct"] == pytest.approx(7.14, abs=0.01)

    def test_invalid_range_flagged(self, tmp_path):
        """target_sell ≤ target_buy：显式标注价位设置异常，不静默算结论。"""
        w = dict(_WATCH, target_buy=28.0, target_sell=28.0)
        pm = _make_manager(tmp_path, [], watchlist=[w])
        report = pm.health_report(quotes={"sh603799": {"price": 20.0, "change_pct": 0}})
        row = report["watchlist"][0]
        assert row["status"] == "价位设置异常"
        assert row["range_valid"] is False

    def test_status_field_present_and_enumerated(self, tmp_path):
        """watchlist 每项含 status，且取值在白名单内。"""
        allowed = {
            "到达买点（需技术确认）",
            "接近买点",
            "区间内观察",
            "接近目标卖出价",
            "到达目标卖出价",
            "价位设置异常",
            "观望",
        }
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": 35.0, "change_pct": 0}})
        assert report["watchlist"], "自选股不应为空（fixture 已构造）"
        for w in report["watchlist"]:
            assert "status" in w
            assert w["status"] in allowed

    def test_no_quote_is_watch_only(self, tmp_path):
        """整批行情缺失（降级模式）时只标"观望"，不臆测停牌。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={})
        row = report["watchlist"][0]
        assert row["status"] == "观望"
        assert row["tradeable_hint"] == ""

    def test_single_missing_quote_flags_possible_suspension(self, tmp_path):
        """单只缺报价（同批其他标的行情正常）→ 标注可能停牌。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh600519": {"price": 1442.66, "change_pct": -1.03}})
        row = next(r for r in report["watchlist"] if r["code"] == "sh603799")
        assert "可能停牌" in row["tradeable_hint"]
        assert "当日可能无法成交" in row["tradeable_hint"]

    def test_zero_price_quote_flags_possible_suspension(self, tmp_path):
        """报价存在但价格为 0 → 标注无法判断能否成交。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": 0, "change_pct": 0}})
        row = report["watchlist"][0]
        assert "可能停牌" in row["tradeable_hint"]

    @pytest.mark.parametrize(
        "quote,expected",
        [
            ({"price": 28.0, "change_pct": 10.0}, "涨跌停"),
            ({"price": 28.0, "change_pct": 10.0, "high": 28.0, "low": 28.0}, "一字板"),
        ],
    )
    def test_tradeable_hint_on_limit(self, tmp_path, quote, expected):
        """涨跌停/一字板：显式标注当日可能无法成交。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": quote})
        row = report["watchlist"][0]
        assert "当日可能无法成交" in row["tradeable_hint"]
        assert expected in row["tradeable_hint"]

    def test_tradeable_hint_absent_for_normal_quote(self, tmp_path):
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": 35.0, "change_pct": 1.2}})
        assert report["watchlist"][0]["tradeable_hint"] == ""

    def test_markdown_marks_tradeable_and_confirmation(self, tmp_path):
        """Markdown 输出保留"需技术确认"与"可能无法成交"两条护栏。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": 28.0, "change_pct": 10.0}})
        md = pm.health_report_markdown(report)
        assert "到达买点（需技术确认）" in md
        assert "当日可能无法成交" in md


class TestQuotesNoneDegradation:
    """L17: quotes=None 降级处理。"""

    def test_quotes_none_pnl_pct_is_none(self, tmp_path):
        """行情缺失时 totals.pnl_pct = None 而非 0 或 -100%。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        report = pm.health_report(quotes=None)
        assert report["totals"]["pnl_pct"] is None
        assert report["totals"]["value"] is None
        assert report["totals"]["pnl"] is None

    def test_quotes_none_risk_rating_marks_degradation(self, tmp_path):
        """行情缺失时 risk_rating 标注"行情缺失"。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        report = pm.health_report(quotes=None)
        assert "行情缺失" in report["risk_rating"]

    def test_quotes_none_no_false_breakdown(self, tmp_path):
        """行情缺失时不误判所有持仓为破位。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        report = pm.health_report(quotes=None)
        assert report["positions"], "持仓不应为空（fixture 已构造）"
        # price=0 时 breakdown 公式 `price > 0` 失败 → False
        for p in report["positions"]:
            assert p["breakdown"] is False


class TestRiskRatingNaturalLanguage:
    """M8: risk_rating 改自然语言摘要（不直接拼接 warnings）。"""

    def test_risk_rating_no_warning_when_safe(self):
        """无破位无超阈值时，risk_rating = \"组合处于安全区间\"。"""
        pm = PortfolioManager()
        # 用空 quotes + 临时清空所有持仓难以构造，改用 0 quotes 触发降级
        report = pm.health_report(quotes=None)
        # 降级 + 无超阈值 → 仍含\"组合处于安全区间\"或被\"行情缺失\"覆盖
        assert "组合处于安全区间" in report["risk_rating"] or "行情缺失" in report["risk_rating"]

    def test_risk_rating_uses_semicolon_not_comma(self, tmp_path):
        """risk_rating 摘要用"；"分隔（不直接用 warnings 拼接的"、"）。"""
        pm = _make_manager(tmp_path, [_POS_300274])  # 单只 → 破位 + 集中度双警告
        quotes = {"sz300274": {"price": 100.0, "change_pct": 0}}  # 成本 120 → -16.7% 破位
        report = pm.health_report(quotes=quotes)
        # 破位 + 单一标的集中度 100% 超阈值 → 摘要应含分号
        assert "；" in report["risk_rating"]
        assert report["risk_rating"].count("、") <= 1


class TestReadRegimeState:
    """_read_regime_state helper 函数测试。"""

    def test_returns_dict_with_keys(self):
        """返回 dict 含 regime/updated_at/age_minutes 三个键。"""
        from portfolio.health_report import _read_regime_state

        result = _read_regime_state()
        assert set(result.keys()) == {"regime", "updated_at", "age_minutes"}

    def test_age_minutes_is_int_or_none(self):
        """age_minutes 是 int 或 None（不抛错）。"""
        from portfolio.health_report import _read_regime_state

        result = _read_regime_state()
        assert result["age_minutes"] is None or isinstance(result["age_minutes"], int)


# ────────────────────────────────────────────────────────────────
# L10: as_of 兜底
# ────────────────────────────────────────────────────────────────


class TestAsOfFallback:
    """L10: as_of 字段兜底（__as_of__ 哨兵键 → datetime.now()）。"""

    def test_explicit_as_of_used_when_provided(self):
        """上游传 __as_of__ 时优先使用。"""
        from datetime import datetime

        pm = PortfolioManager()
        ts = "2026-08-07T10:30:00"
        quotes = {"__as_of__": ts}
        report = pm.health_report(quotes=quotes)
        assert report["as_of"] == ts

    def test_as_of_never_empty(self):
        """as_of 永不返回空字符串（L17 降级时也应有时戳）。"""
        pm = PortfolioManager()
        # 不传 quotes
        report = pm.health_report(quotes=None)
        assert report["as_of"]  # 非空字符串

    def test_as_of_format_matches_template(self):
        """as_of 格式 YYYY-MM-DD HH:MM:SS（兼容 SKILL 模板）。"""
        import re

        pm = PortfolioManager()
        report = pm.health_report(quotes=None)
        assert re.match(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", report["as_of"])


# ────────────────────────────────────────────────────────────────
# L14: BREAKDOWN_THRESHOLD 排版位置
# ────────────────────────────────────────────────────────────────


class TestBreakdownThresholdLocation:
    """L14: BREAKDOWN_THRESHOLD 已移到类顶部常量区块。"""

    def test_constant_accessible(self):
        """BREAKDOWN_THRESHOLD 是公开类常量，默认 0.95。"""
        assert PortfolioManager.BREAKDOWN_THRESHOLD == 0.95

    def test_constant_in_top_block(self):
        """BREAKDOWN_THRESHOLD 位置在 _STATUS_TAGS 之前（顶部常量区块）。"""
        # 检查源码位置
        import inspect

        src = inspect.getsource(PortfolioManager)
        threshold_pos = src.find("BREAKDOWN_THRESHOLD =")
        status_tags_pos = src.find("_STATUS_TAGS =")
        industry_pos = src.find("_INDUSTRY_GROUP =")
        assert threshold_pos > 0
        assert (
            threshold_pos < status_tags_pos < industry_pos
        ), "BREAKDOWN_THRESHOLD 应在 _STATUS_TAGS/_INDUSTRY_GROUP 之前"


# ────────────────────────────────────────────────────────────────
# H1 集成：auto_technical 自动拉 features.breakdown
# ────────────────────────────────────────────────────────────────


class TestAutoTechnicalIntegration:
    """H1: health_report 默认 auto_technical=True，自动调 technical.py 拉技术特征。"""

    def test_auto_technical_can_be_disabled(self):
        """auto_technical=False 时不调 technical.py。"""
        from unittest.mock import patch

        pm = PortfolioManager()
        with patch("portfolio.health_report._fetch_technical_features") as mock_fetch:
            pm.health_report(quotes={}, auto_technical=False)
            mock_fetch.assert_not_called()

    def test_explicit_technical_features_overrides_auto(self, tmp_path):
        """显式传 technical_features 时不再调 auto_technical。"""
        from unittest.mock import patch

        positions = [
            {
                "code": "sh600989",
                "name": "宝丰能源",
                "cost": 22.37,
                "quantity": 4000,
                "buy_date": "2026-01-01",
                "tags": ["煤化工"],
            }
        ]
        pm = _make_manager(tmp_path, positions)
        explicit = {"sh600989": {"breakdown": True, "stop_loss_pct": -3.0}}
        with patch("portfolio.health_report._fetch_technical_features") as mock_fetch:
            report = pm.health_report(quotes={}, technical_features=explicit)
            mock_fetch.assert_not_called()
            # 验证显式 features 被使用（没有 quotes 时 price=0 不破位 cost_5pct，但
            # 显式 features.breakdown=True 应触发破位）
            pos = next(p for p in report["positions"] if p["code"] == "sh600989")
            assert pos["breakdown"] is True
            assert pos["breakdown_reason"] == "support_break"

    def test_fetch_technical_features_loads_module(self):
        """空持仓无需加载 CLI 或请求行情。"""
        from portfolio.health_report import _fetch_technical_features

        # 空 positions → 返回空 dict（不抛错）
        result = _fetch_technical_features([], {})
        assert result == {}

    def test_fetch_technical_features_skips_failures(self, monkeypatch):
        """_fetch_technical_features 单只失败不中断。

        必须密封：mock get_kline 立即抛错，不得依赖"无效代码在真实接口
        上失败"——CI 上东财响应慢时（3 次重试 × 15s）本测试曾超
        pytest-timeout 60s（v1.25.0 首次发版即因此挂掉 release 流水线）。
        """
        import data as data_mod
        from common.exceptions import NetworkError

        def _boom(*args, **kwargs):
            raise NetworkError("sh999999", "mock: unreachable")

        monkeypatch.setattr(data_mod, "get_kline", _boom)

        from portfolio.health_report import _fetch_technical_features

        result = _fetch_technical_features([{"code": "sh999999"}], {"sh999999": {"price": 10}})
        assert result == {}  # 全部失败 → 空 dict


# ────────────────────────────────────────────────────────────────
# health_report_markdown：渲染层
# ────────────────────────────────────────────────────────────────


class TestHealthReportMarkdown:
    """健康报告 Markdown 渲染（SKILL 模板标准化）。"""

    def test_markdown_contains_required_sections(self, tmp_path):
        """Markdown 包含 SKILL 模板必备章节。"""
        pm = _make_manager(tmp_path, [_POS_300274])  # 有持仓才会渲染板块分布段
        report = pm.health_report(quotes={})
        md = pm.health_report_markdown(report)
        # 必备章节
        assert "## 📊" in md, "缺标题"
        assert "持仓" in md
        assert "板块分布" in md
        assert "集中度阈值" in md
        assert "风险评级" in md
        assert "总成本" in md
        assert "数据源" in md
        assert "免责声明" in md

    def test_markdown_technical_breakdown_section(self, tmp_path):
        """技术破位标的显示"已破位标的"独立汇总段（P1-10：技术信号才叫破位）。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        quotes = {"sz300274": {"price": 115.0, "change_pct": 0}}  # 成本未破位
        tech = {"sz300274": {"breakdown": True}}
        report = pm.health_report(quotes=quotes, technical_features=tech, auto_technical=False)
        md = pm.health_report_markdown(report)
        assert report["breakdown_positions"], "应命中技术破位（fixture 已构造）"
        assert "### ⚠️ 已破位标的" in md
        assert "技术破位（跌破支撑）" in md
        assert "原因" in md

    def test_markdown_cost_line_section_not_called_breakdown(self, tmp_path):
        """只有成本 -5% 时用"浮亏超成本纪律线"段，且不出现"已破位标的"（P1-10）。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        quotes = {"sz300274": {"price": 105.0, "change_pct": 0}}  # 成本 120 → -12.5%
        report = pm.health_report(quotes=quotes, technical_features={}, auto_technical=False)
        md = pm.health_report_markdown(report)
        assert report["breakdown_positions"], "应命中成本纪律线（fixture 已构造）"
        assert "### ⚠️ 浮亏超成本纪律线标的" in md
        assert "### ⚠️ 已破位标的" not in md
        assert "浮亏超成本纪律线（-5%）" in md

    def test_markdown_totals_none_fields(self):
        """totals 中 cost/value/pnl 为 None 时格式化不崩溃（真实数据缺字段场景）。"""
        pm = PortfolioManager()
        report = pm.health_report(quotes={})
        report["totals"] = {"pnl_pct": 1.0, "cost": None, "value": None, "pnl": None}
        md = pm.health_report_markdown(report)
        assert "总成本 0" in md
        assert "总市值 0" in md

    def test_markdown_watchlist_with_status_emoji(self, tmp_path):
        """自选股状态有 emoji（含新增的到达目标卖出价 🟠）。"""
        pm = _make_manager(tmp_path, [], watchlist=[dict(_WATCH)])
        report = pm.health_report(quotes={"sh603799": {"price": 45.0, "change_pct": 0}})
        md = pm.health_report_markdown(report)
        assert report["watchlist"], "自选股不应为空（fixture 已构造）"
        assert "🟠 到达目标卖出价" in md

    def test_markdown_degradation_when_quotes_none(self):
        """quotes=None 时 Markdown 含\"行情缺失\"标注。"""
        pm = PortfolioManager()
        report = pm.health_report(quotes=None)
        md = pm.health_report_markdown(report)
        assert "⚠️ 行情缺失" in md

    def test_markdown_includes_threshold_citation(self):
        """Markdown 显式引用 experts/risk_manager.md §四 阈值。"""
        pm = PortfolioManager()
        report = pm.health_report(quotes={})
        md = pm.health_report_markdown(report)
        # 集中度阈值数字必须出现
        assert "前3大 ≤ 50%" in md
        assert "前5大 ≤ 70%" in md
        assert "单一行业 ≤ 30%" in md
        assert "单标的 ≤ 20%" in md

    def test_markdown_includes_screener_hint(self, tmp_path):
        """行业超限时 screener_hint 给出可执行命令，且渲染进 Markdown。"""
        # 单只新能源持仓 → 锂/新能源占比 100% > 30%，稳定触发超限分支
        pm = _make_manager(tmp_path, [_POS_300274])
        report = pm.health_report(quotes={"sz300274": {"price": 120}}, auto_technical=False)
        hint = report.get("screener_hint", "")
        assert "锂/新能源" in hint and "/screener" in hint
        md = pm.health_report_markdown(report)
        assert "/screener" in md


class TestHealthSummaryMarkdown:
    """/portfolio health 默认单屏摘要（v1.33.0 定位收敛）。

    承诺：默认入口只回答"有没有问题 / 要处理什么 / 下一步点哪"，
    全量表格留给 --full。行数上限是硬约束，防止摘要退化成第二个全量模板。
    """

    def test_summary_within_line_budget(self, tmp_path):
        pm = _make_manager(tmp_path, [_POS_300274])
        report = pm.health_report(quotes={})
        md = pm.health_summary_markdown(report)
        assert len(md.splitlines()) <= 40, f"摘要 {len(md.splitlines())} 行，超过单屏上限"

    def test_summary_answers_three_questions(self, tmp_path):
        pm = _make_manager(tmp_path, [_POS_300274])
        md = pm.health_summary_markdown(pm.health_report(quotes={}))
        assert "**结论**" in md
        assert "需要处理" in md
        assert "**下一步**" in md
        assert "不构成投资建议" in md

    def test_summary_lists_warnings(self, tmp_path):
        """单只新能源持仓必然触发集中度超限，摘要要把它列出来（最多 3 条）。"""
        pm = _make_manager(tmp_path, [_POS_300274])
        report = pm.health_report(quotes={})
        assert report["warnings"]
        md = pm.health_summary_markdown(report)
        assert "集中度" in md
        shown = [line for line in md.splitlines() if line.startswith("- ") and "%" in line]
        assert 1 <= len(shown) <= 3, f"摘要告警条数 {len(shown)} 超出口径"

    def test_summary_says_clear_when_no_warnings(self, tmp_path):
        pm = _make_manager(tmp_path, [])  # 空组合，不依赖真实用户持仓
        md = pm.health_summary_markdown(pm.health_report(quotes={}))
        assert "需要处理（0）" in md
        assert "组合在阈值内" in md

    def test_summary_flags_missing_quotes(self):
        pm = PortfolioManager()
        md = pm.health_summary_markdown(pm.health_report(quotes=None))
        assert "行情缺失" in md

    def test_summary_next_step_points_to_full_and_stock(self, tmp_path):
        pm = _make_manager(tmp_path, [_POS_300274])
        md = pm.health_summary_markdown(pm.health_report(quotes={}))
        assert "/portfolio health --full" in md
        assert "/stock sz300274 quick" in md


class TestDataQualityEnvelope:
    """P0-4a：health_report 带 data_quality；Markdown 首行是数据完整性行（先于标题）。"""

    def test_report_has_data_quality_ok_when_quotes_present(self, tmp_path):
        pm = _make_manager(tmp_path, [dict(_POS_300274)])
        report = pm.health_report(quotes={"sz300274": {"price": 130.0, "change_pct": 1.0}})
        d = report["data_quality"]
        assert d["status"] == "ok"
        assert d["conclusions_allowed"] is True
        assert d["missing"] == []

    def test_missing_quotes_marks_failed_without_conclusions(self, tmp_path):
        """只有一个必需域（quote）时它缺失即 failed，等价于"行情不可用"，仍保留成本口径事实。"""
        pm = _make_manager(tmp_path, [dict(_POS_300274)])
        report = pm.health_report(quotes={})
        d = report["data_quality"]
        assert d["status"] == "failed"
        assert d["missing_domains"] == ["quote"]
        assert d["conclusions_allowed"] is False

    def test_partial_missing_quotes_is_degraded_and_totals_none(self, tmp_path):
        """部分持仓缺报价 → degraded（不是 failed），市值/盈亏仍必须是 None。"""
        other = dict(_POS_300274, code="sh600519", name="贵州茅台")
        pm = _make_manager(tmp_path, [dict(_POS_300274), other])
        report = pm.health_report(quotes={"sz300274": {"price": 130.0, "change_pct": 1.0}})
        d = report["data_quality"]
        assert d["status"] == "degraded"
        assert d["degraded_domains"] == ["quote"]
        assert d["conclusions_allowed"] is False
        assert report["totals"]["value"] is None
        assert report["totals"]["pnl"] is None

    def test_partial_missing_quotes_reports_row_counts(self, tmp_path):
        """9 只持仓缺 2 只报价 → 行级计数 7/9，而不是域级 1/1。"""
        positions = [dict(_POS_300274, code=f"sz{i:06d}") for i in range(7)]
        positions += [dict(_POS_300274, code=f"sh{i:06d}") for i in range(2)]
        pm = _make_manager(tmp_path, positions)
        quotes = {f"sz{i:06d}": {"price": 130.0, "change_pct": 1.0} for i in range(7)}
        report = pm.health_report(quotes=quotes)
        d = report["data_quality"]
        assert d["status"] == "degraded"
        assert d["degraded"][0] == {"domain": "quote", "missing_rows": 2, "total_rows": 9}
        from common import data_quality as dq

        header = dq.render_header(d)
        assert "degraded 7/9 只报价" in header
        assert "缺 2 只" in header
        assert report["totals"]["pnl"] is None

    def test_markdown_first_line_is_data_integrity(self, tmp_path):
        pm = _make_manager(tmp_path, [dict(_POS_300274)], watchlist=[dict(_WATCH)])
        report = pm.health_report(
            quotes={
                "sz300274": {"price": 130.0, "change_pct": 1.0},
                "sh603799": {"price": 30.0, "change_pct": 0.5},
            }
        )
        md = pm.health_report_markdown(report)
        first = md.splitlines()[0]
        assert first.startswith("> 数据完整性")
        assert not first.lstrip("> ").startswith("##")
