"""缠论笔（chan_bi）链式构建与不变量专项测试（P0-3 回归）。

背景：2026-11-30 深度审查 §5 P0-3 指出旧 `chan_bi` 用"相邻分型滑窗 + 跳过"，
间隔 < 2 时从该对第二个分型继续配对，产出**同向连续、首尾不相接**的非法
笔序列，却以 `valid:true` 进入中枢/背驰/买卖点与评分。本文件锁定修复后的
标准链式语义与输出不变量：

1. 链式语义（monkeypatch 分型序列）：同型更极端延伸 anchor、异型且
   idx 差 >= 2 才收盘、间隔不足继续扫描；
2. 合成 merged_bars（趋势 + 震荡，>= 60 根）：三类硬不变量
   —— 方向严格交替 / 相邻笔 end_idx == next.start_idx / 每笔 idx 差 >= 2，
   外加笔方向与端点分型类型一致、high/low 取两端 bar 极值；
3. 真实数据集成（可选，`--run-network` 才运行）：sh600519 250 根日 K 的
   笔序列满足同一组不变量，且笔数落在合理区间。

关于 ③ 用子进程取数的说明：`tests/unit/conftest.py` 的 autouse fixture 在
**本进程内**禁止外网（monkeypatch socket.connect），因此真实数据用例走
子进程（父进程的 monkeypatch 不影响子进程），并带超时；取数失败/超时
一律 `pytest.skip` 并说明原因，不让本机网络环境造成假红。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from chan.bi import chan_bi
from chan.merge import chan_merge_inclusions

ROOT = Path(__file__).resolve().parents[2]

_BI_KEYS = {"start", "end", "direction", "high", "low", "start_idx", "end_idx"}


def _fx(fx_type, high, low, idx):
    """构造 chan_bi 输入的分型 dict（chan_fenxing 输出形状）。"""
    bar = {
        "high": high,
        "low": low,
        "open": 0,
        "close": 0,
        "date": f"d{idx:03d}",
        "idx": idx,
    }
    return {"type": fx_type, "bar": bar, "idx": idx}


def _bar(high, low, idx):
    """构造已合并 bar（chan_fenxing 只读取 high/low）。"""
    return {
        "high": high,
        "low": low,
        "open": 0,
        "close": 0,
        "date": f"d{idx:03d}",
        "idx": idx,
    }


def _use_fenxing(monkeypatch, fx_list):
    """把 chan.bi 内部调用的 chan_fenxing 替换为固定分型序列。"""
    monkeypatch.setattr("chan.bi.chan_fenxing", lambda _merged_bars: fx_list)


def _assert_bi_invariants(bis, merged):
    """校验笔序列全部硬不变量（P0-3 验收口径）。"""
    assert isinstance(bis, list)
    last_pos = len(merged) - 1
    for i, bi in enumerate(bis):
        assert set(bi.keys()) == _BI_KEYS
        assert bi["direction"] in ("up", "down")

        start, end = bi["start"], bi["end"]
        # 笔方向与端点分型类型一致：底→顶=up，顶→底=down
        if bi["direction"] == "up":
            assert start["type"] == "底" and end["type"] == "顶"
        else:
            assert start["type"] == "顶" and end["type"] == "底"

        # start_idx/end_idx 与端点分型 idx 一致，且端点位于 merged 范围内
        assert bi["start_idx"] == start["idx"]
        assert bi["end_idx"] == end["idx"]
        assert 0 <= bi["start_idx"] <= last_pos
        assert 0 <= bi["end_idx"] <= last_pos
        assert bi["start_idx"] < bi["end_idx"]

        # 每笔至少间隔 1 根独立 K 线
        assert bi["end_idx"] - bi["start_idx"] >= 2

        # high/low 取两端 bar 的 high/low 极值
        assert bi["high"] == round(max(start["bar"]["high"], end["bar"]["high"]), 3)
        assert bi["low"] == round(min(start["bar"]["low"], end["bar"]["low"]), 3)
        assert bi["low"] <= bi["high"]

        if i > 0:
            prev = bis[i - 1]
            # 方向严格交替
            assert bi["direction"] != prev["direction"]
            # 相邻笔首尾相接（上一笔终点就是下一笔起点；用 == 而非 is 以兼容
            # 真实数据用例的 JSON 反序列化，算法内部本身是同一分型对象）
            assert bi["start_idx"] == prev["end_idx"]
            assert bi["start"] == prev["end"]

    # 方向序列必须是 up/down 严格交替的，不允许出现 AABA 之类
    dirs = [b["direction"] for b in bis]
    assert all(dirs[i] != dirs[i + 1] for i in range(len(dirs) - 1))
    # 首尾相接的另一种等价检查：端点索引连续传递
    assert all(bis[i]["end_idx"] == bis[i + 1]["start_idx"] for i in range(len(bis) - 1))


class TestChanBiChainSemantics:
    """① 链式构建语义：monkeypatch 分型序列逐条锁定。"""

    def test_alternating_fenxing_closes_chain(self, monkeypatch):
        fx = [
            _fx("顶", 11, 9.5, 1),
            _fx("底", 9.5, 8.5, 3),
            _fx("顶", 12, 10.5, 6),
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(10)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [
            ("down", 1, 3),
            ("up", 3, 6),
        ]
        _assert_bi_invariants(bis, [{"idx": i} for i in range(10)])

    def test_same_type_more_extreme_extends_anchor(self, monkeypatch):
        """同型分型更极端 → 延伸 anchor（不新增笔、不产生同向笔）。"""
        fx = [
            _fx("顶", 10, 9, 1),
            _fx("顶", 12, 9.5, 4),  # 更高的顶 → anchor 延伸
            _fx("底", 9.5, 8, 7),
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(10)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [("down", 4, 7)]
        assert bis[0]["high"] == 12
        _assert_bi_invariants(bis, [{"idx": i} for i in range(10)])

    def test_same_type_extends_last_bi_endpoint(self, monkeypatch):
        """anchor 已是上一笔终点时延伸它 → 上一笔端点同步更新（首尾相接）。"""
        fx = [
            _fx("底", 9.5, 8, 0),
            _fx("顶", 11, 9.5, 3),  # 收盘 up 笔 0→3
            _fx("顶", 13, 10.5, 6),  # 更高的顶 → 延伸 anchor，up 笔终点变为 6
            _fx("底", 10, 9, 9),
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(12)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [
            ("up", 0, 6),
            ("down", 6, 9),
        ]
        assert bis[0]["end"]["idx"] == 6
        assert bis[0]["high"] == 13  # 延伸后 high 覆盖新端点
        assert bis[1]["start_idx"] == bis[0]["end_idx"] == 6
        _assert_bi_invariants(bis, [{"idx": i} for i in range(12)])

    def test_same_type_less_extreme_ignored(self, monkeypatch):
        """同型但不够极端 → 忽略该分型，anchor 不动。"""
        fx = [
            _fx("底", 9.5, 8, 0),
            _fx("顶", 12, 10, 3),
            _fx("顶", 11, 9.8, 6),  # 更低的顶，忽略
            _fx("底", 9.5, 9, 9),
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(12)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [
            ("up", 0, 3),
            ("down", 3, 9),
        ]
        _assert_bi_invariants(bis, [{"idx": i} for i in range(12)])

    def test_too_close_opposite_fenxing_skipped_without_anchor_move(self, monkeypatch):
        """异型但间隔 < 2 → 继续扫描；anchor 不动，绝不错位配对。"""
        fx = [
            _fx("顶", 12, 10, 1),
            _fx("底", 10, 8, 2),  # 间隔 1，跳过（不移动 anchor）
            _fx("顶", 11, 9, 3),  # 同型且不更极端 → 忽略
            _fx("底", 10.5, 8.2, 5),  # 间隔 4 → 收盘 down 笔
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(8)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [("down", 1, 5)]
        _assert_bi_invariants(bis, [{"idx": i} for i in range(8)])

    def test_too_close_then_more_extreme_same_type_moves_anchor(self, monkeypatch):
        """间隔不足的异型被跳过后，同型更极端分型仍可推进 anchor。"""
        fx = [
            _fx("顶", 12, 10, 1),
            _fx("底", 10, 8, 2),  # 间隔 1，跳过
            _fx("顶", 13, 9, 3),  # 更高的顶 → anchor 移到 3
            _fx("底", 10.5, 8.2, 5),  # 间隔 2 → 收盘 down 笔 3→5
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(8)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [("down", 3, 5)]
        _assert_bi_invariants(bis, [{"idx": i} for i in range(8)])

    def test_only_too_close_pair_yields_no_bi(self, monkeypatch):
        """只有一对间隔 < 2 的分型 → 不产生笔（旧实现会错位配对）。"""
        _use_fenxing(monkeypatch, [_fx("顶", 12, 10, 1), _fx("底", 10, 8, 2)])
        assert chan_bi([_bar(0, 0, i) for i in range(5)]) == []

    def test_empty_and_single_fenxing(self, monkeypatch):
        _use_fenxing(monkeypatch, [])
        assert chan_bi([_bar(0, 0, i) for i in range(5)]) == []
        _use_fenxing(monkeypatch, [_fx("顶", 12, 10, 1)])
        assert chan_bi([_bar(0, 0, i) for i in range(5)]) == []

    def test_multi_bi_sequence_strictly_alternating(self, monkeypatch):
        """多笔链：方向严格交替 + 首尾相接 + 间隔 >= 2。"""
        fx = [
            _fx("底", 10, 8, 0),
            _fx("顶", 12, 10, 3),
            _fx("底", 10.5, 9, 6),
            _fx("顶", 13, 10.5, 9),
            _fx("底", 10, 8.5, 13),
            _fx("顶", 12.5, 10, 16),
        ]
        _use_fenxing(monkeypatch, fx)
        bis = chan_bi([_bar(0, 0, i) for i in range(20)])
        assert [(b["direction"], b["start_idx"], b["end_idx"]) for b in bis] == [
            ("up", 0, 3),
            ("down", 3, 6),
            ("up", 6, 9),
            ("down", 9, 13),
            ("up", 13, 16),
        ]
        _assert_bi_invariants(bis, [{"idx": i} for i in range(20)])


def _zigzag_records():
    """合成 K 线：上涨趋势 + 回调 → 震荡 → 下跌趋势 + 反弹（>= 60 根）。

    沿用 test_chan_theory.py 的锯齿 OHLC 生成器口径：单调段相邻 K 线高低点
    互不包含，转折 delta 反号处产生包含关系，可走真实的 merge → fenxing 链路。
    path: [(per_bar_delta, n_bars)]
    """
    path = [
        (0.9, 14),  # 上涨段
        (-0.6, 5),  # 回调
        (0.8, 13),  # 再上涨
        (-0.7, 6),  # 深回调
        (0.5, 4),  # 反弹
        (-0.9, 14),  # 下跌段
        (0.6, 5),  # 反弹
        (-0.8, 12),  # 再下跌
        (0.7, 6),  # 末端反弹
    ]
    records, close = [], 100.0
    for delta, n in path:
        for _ in range(n):
            o, c = close, round(close + delta, 3)
            records.append(
                {
                    "day": f"d{len(records) + 1:03d}",
                    "open": o,
                    "close": c,
                    "high": max(o, c) + 0.05,
                    "low": min(o, c) - 0.05,
                    "volume": 10000,
                }
            )
            close = c
    return records


class TestChanBiInvariantsOnSyntheticBars:
    """② 合成 merged_bars（趋势 + 震荡）→ 真实 merge/fenxing/笔全链路不变量。"""

    def test_synthetic_trend_plus_range_bi_invariants(self):
        records = _zigzag_records()
        assert len(records) >= 60
        merged = chan_merge_inclusions(records)
        assert len(merged) >= 30
        bis = chan_bi(merged)

        # 有趋势有震荡的 60+ 根数据必须构出多笔（否则不变量检查没有意义）
        assert len(bis) >= 4
        # 笔数不可能超过分型数的一半（每笔消耗一对异型分型）
        from chan.fenxing import chan_fenxing

        assert len(bis) <= len(chan_fenxing(merged))
        _assert_bi_invariants(bis, merged)
        # 趋势 + 震荡下多空笔都应存在
        assert {b["direction"] for b in bis} == {"up", "down"}

    def test_textbook_path_bi_invariants(self):
        """教材走势（test_chan_theory.TEXTBOOK_PATH 同口径）同样满足不变量。"""
        path = [
            (1.0, 8),
            (-0.5, 4),
            (1.0, 8),
            (-0.5, 4),
            (1.0, 8),
            (-1.8, 6),
            (-1.0, 8),
            (0.5, 4),
            (-1.0, 8),
            (0.5, 4),
            (-1.0, 8),
            (1.8, 6),
            (1.0, 8),
            (-0.5, 4),
            (1.0, 8),
            (-0.5, 4),
            (1.0, 8),
        ]
        records, close = [], 100.0
        for delta, n in path:
            for _ in range(n):
                o, c = close, round(close + delta, 3)
                records.append(
                    {
                        "day": f"d{len(records) + 1:03d}",
                        "open": o,
                        "close": c,
                        "high": max(o, c) + 0.05,
                        "low": min(o, c) - 0.05,
                        "volume": 10000,
                    }
                )
                close = c
        merged = chan_merge_inclusions(records)
        bis = chan_bi(merged)
        assert len(bis) >= 3
        _assert_bi_invariants(bis, merged)


_NETWORK_FETCH_CODE = """
import json
import sys

sys.path.insert(0, "scripts")

from chan.bi import chan_bi
from chan.merge import chan_merge_inclusions
from kline import fetch

records = fetch("sh600519", 240, 250)
merged = chan_merge_inclusions(records)
bis = chan_bi(merged)
print(json.dumps({"records": len(records), "merged": len(merged), "bis": bis}, ensure_ascii=False, default=str))
"""


@pytest.mark.network
class TestChanBiRealData:
    """③ 真实数据集成（默认 skip；`pytest --run-network` 才运行）。

    子进程取数原因见模块 docstring：unit 层进程内禁网，子进程不受影响。
    """

    def test_sh600519_bi_invariants(self):
        try:
            proc = subprocess.run(
                [sys.executable, "-c", _NETWORK_FETCH_CODE],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=120,
            )
        except subprocess.TimeoutExpired:
            pytest.skip("网络拉取 sh600519 超时（120s），跳过真实数据集成")

        if proc.returncode != 0:
            pytest.skip(f"网络拉取 sh600519 失败（rc={proc.returncode}），跳过：{proc.stderr.strip()[:300]}")

        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            pytest.skip(f"真实数据输出非 JSON，跳过：{proc.stdout[:300]}")

        records = payload["records"]
        merged = payload["merged"]
        bis = payload["bis"]
        assert 200 <= records <= 260  # 请求 250 根，数据源可能多返回 1 根
        assert merged >= 30  # 250 根日 K 包含处理后仍应有足够 K 线

        # 250 根日 K 的笔数量应落在合理区间（明显多于 3 笔、远少于 K 线根数）
        assert 8 <= len(bis) <= 120
        assert {b["direction"] for b in bis} == {"up", "down"}

        # 不变量：方向交替 / 首尾相接 / 间隔 >= 2 / 方向与端点一致 / high-low 极值。
        # 真实数据 merged bar 携带的 idx 是原始 records 索引，而分型 idx 是
        # merged 列表位置，helper 只用列表长度做范围校验，不假设两者相等。
        _assert_bi_invariants(bis, [{"idx": i} for i in range(merged)])
