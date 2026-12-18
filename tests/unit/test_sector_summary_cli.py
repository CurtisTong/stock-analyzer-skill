"""sector_summary.py --sector 过滤顺序的回归测试（该脚本此前零单测）。

不变量：--sector 在截断前生效——目标板块不在 Top N 内时仍可命中
（放大拉取窗口至全榜），且 JSON 输出携带 filter 元信息、空结果可解释。

回归背景（2026-11-02 skill 审查 P1）：先 fetch_sector_summary(top=30)
截断再 filter_by_name，目标板块跌出涨幅榜前 30 时静默返回空列表。
"""

from __future__ import annotations

import json

import sector_summary


def _fake_items():
    return [
        {
            "rank": 1,
            "code": "",
            "name": "半导体",
            "change_pct": 3.0,
            "lead_stock": "A",
            "lead_change_pct": 5.0,
            "turnover_yi": 100.0,
            "net_inflow_yi": 1.0,
            "up_count": 10,
            "down_count": 2,
        },
        {
            "rank": 2,
            "code": "",
            "name": "游戏",
            "change_pct": 2.0,
            "lead_stock": "B",
            "lead_change_pct": 4.0,
            "turnover_yi": 90.0,
            "net_inflow_yi": 2.0,
            "up_count": 8,
            "down_count": 3,
        },
        {
            "rank": 3,
            "code": "",
            "name": "医疗服务",
            "change_pct": 1.0,
            "lead_stock": "C",
            "lead_change_pct": 3.0,
            "turnover_yi": 80.0,
            "net_inflow_yi": 3.0,
            "up_count": 6,
            "down_count": 4,
        },
    ]


def _patch_fetch(monkeypatch, captured):
    def fake_fetch(source="auto", top=30):
        captured["source"] = source
        captured["top"] = top
        return {
            "as_of": "2026-11-03T01:00:00",
            "source": "ths",
            # 模拟真实 fetch 的截断语义（ths head(top) / 东财 pz=top）
            "items": _fake_items()[:top],
            "data_quality": {"degraded_fields": [], "source": "ths"},
        }

    monkeypatch.setattr(sector_summary, "fetch_sector_summary", fake_fetch)


class TestSectorFilter:
    def test_filter_applies_before_truncation(self, monkeypatch, capsys):
        """目标板块在 Top N 之外（--top 2 但目标 rank 3）仍能命中。"""
        captured: dict = {}
        _patch_fetch(monkeypatch, captured)
        monkeypatch.setattr("sys.argv", ["sector_summary.py", "-j", "--top", "2", "--sector", "医疗"])
        sector_summary.main()

        out = json.loads(capsys.readouterr().out)
        assert captured["top"] == 500, "--sector 时必须放大拉取窗口至全榜"
        assert [it["name"] for it in out["items"]] == ["医疗服务"]
        assert out["items"][0]["rank"] == 1
        assert out["filter"] == {"sector": "医疗", "matched": 1, "board_size": 3}

    def test_no_sector_keeps_top_semantics(self, monkeypatch, capsys):
        """不带 --sector 时行为不变：--top 2 截断 2 条，无 filter 键。"""
        captured: dict = {}
        _patch_fetch(monkeypatch, captured)
        monkeypatch.setattr("sys.argv", ["sector_summary.py", "-j", "--top", "2"])
        sector_summary.main()

        out = json.loads(capsys.readouterr().out)
        assert captured["top"] == 2
        assert len(out["items"]) == 2
        assert "filter" not in out

    def test_no_match_is_explained(self, monkeypatch, capsys):
        """模糊匹配无命中：items 为空但携带可解释的 filter 元信息。"""
        captured: dict = {}
        _patch_fetch(monkeypatch, captured)
        monkeypatch.setattr("sys.argv", ["sector_summary.py", "-j", "--sector", "不存在板块"])
        sector_summary.main()

        out = json.loads(capsys.readouterr().out)
        assert out["items"] == []
        assert out["filter"] == {"sector": "不存在板块", "matched": 0, "board_size": 3}


class TestFilterByName:
    def test_substring_match(self):
        items = _fake_items()
        assert [it["name"] for it in sector_summary.filter_by_name(items, "半导体")] == ["半导体"]

    def test_empty_query_returns_all(self):
        items = _fake_items()
        assert len(sector_summary.filter_by_name(items, "")) == 3


class TestEastmoneyCaliber:
    """东财分支 fltt=2 口径（v1.31 对齐 concept.py/pool.py）。

    回归背景：sector_summary 曾无 fltt 且按 ×100 整数 /100 还原，是仓库
    唯一偏离 clist 约定的调用；改 fltt=2 后 f3/f105 为原值百分比。
    """

    def test_normalize_uses_raw_percent(self):
        """fltt=2 下 f3=6.95 直接为 6.95%（不再 /100）。"""
        row = sector_summary._normalize_eastmoney_row(
            1, {"f12": "BK0001", "f14": "测试板块", "f3": 6.95, "f104": "捷成股份", "f105": 20.0, "f6": 1.4e9}
        )
        assert row["change_pct"] == 6.95
        assert row["lead_change_pct"] == 20.0

    def test_url_contains_fltt2(self):
        """请求参数带 fltt=2&invt=2（与 concept.py/pool.py 一致）。"""
        import re

        src = open("scripts/sector_summary.py", encoding="utf-8").read()
        assert "fltt=2" in src, "东财请求必须带 fltt=2"
        assert "invt=2" in src


class TestEastmoneyDiffNormalization:
    """东财 push2 clist 的 data.diff 兼容 list 与按序号键的 dict。"""

    def test_dict_diff_is_sorted_to_list(self):
        diff = {"2": {"f14": "C"}, "0": {"f14": "A"}, "1": {"f14": "B"}}
        rows = sector_summary._clist_rows(diff)
        assert [r["f14"] for r in rows] == ["A", "B", "C"]

    def test_list_diff_passthrough(self):
        diff = [{"f14": "A"}, {"f14": "B"}]
        assert sector_summary._clist_rows(diff) == diff

    def test_unknown_diff_returns_empty_list(self):
        assert sector_summary._clist_rows(None) == []
        assert sector_summary._clist_rows("bad") == []
