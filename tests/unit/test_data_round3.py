"""第三轮修复回归（2026-11-30 review §14.5 第 1 条 / audit-data P2-1、P2-3、P2-7）。

覆盖四组"缺失被当 0"与"收盘后旧盘中数据"的假信号：

1. K 线 amount 缺失语义（P2-1）
   - 无 amount 源（新浪/akshare/efinance）显式写 None，data 层落
     ``KlineBar.amount_missing=True``；``to_dict`` 输出 amount=null（不再伪 0）。
   - 旧缓存（无 amount 键）同样按缺失处理；显式 0（停牌）不算缺失。
2. Amihud（P2-1）：样本不足/全部缺失返回 None，pipeline 不再产出 0
   （0 = "流动性最好"是假信号）。
3. regime / hot_rank 消费端（P2-1）：amount 缺失时显式降级（不写 0）：
   - regime 不输出 turnover 键（缺席=不可用），classify_regime 不误判缩量 panic；
   - hot_rank 多日榜用 volume×均价估算并披露 estimated；连 volume 都没有时
     hot_score=None 排末尾，不再 recent_amount=0 让排序失效。
4. 新浪行情估值字段缺失（P2-1 行情侧）：PE/PB/总市值/流通市值/换手率 → None，
   标 ``is_minimal``（+is_realtime）→ data_quality 判 degraded、估值 0 占位置 None。
5. 收盘后旧盘中日 K 缓存穿透（P2-3/P2-7）：>=15:00 且缓存 fetch_time 为当日
   <15:00 → 穿透重拉一次；盘中/非交易日/已收线缓存不触发；失败回退缓存并防抖。
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from common import data_quality as dq
from common.parsers import parse_sina_quote_line
from data import _dict_to_kline_bar, _dict_to_quote
from data.types import KlineBar, Quote
from technical.pipeline import _calc_amihud, compute_indicators

# ═══════════════════════════════════════════════════════════════
# 1. KlineBar.amount 缺失语义（P2-1）
# ═══════════════════════════════════════════════════════════════


def test_kline_bar_amount_missing_defaults_backward_compatible():
    """新增字段必须带默认值：旧构造方不受影响，to_dict 仍含 amount 数值。"""
    bar = KlineBar(day="2026-11-21", close=10.0)
    assert bar.amount == 0.0
    assert bar.amount_missing is False
    data = bar.to_dict()
    assert data["amount"] == 0.0
    assert data["amount_missing"] is False


def test_dict_to_kline_bar_without_amount_is_missing():
    """新浪/akshare 等源不返回 amount → 缺失标记，序列化 amount=null 而非 0。"""
    bar = _dict_to_kline_bar(
        {
            "day": "2026-11-21",
            "open": "10.0",
            "high": "11.0",
            "low": "9.5",
            "close": "10.5",
            "volume": "1000",
            "source": "sina",
            "adjust": "none",
        },
        "sh600519",
    )
    assert bar.amount == 0.0  # 内部占位，保持 float（最小侵入）
    assert bar.amount_missing is True
    data = bar.to_dict()
    assert data["amount"] is None, "缺失必须序列化成 null，不能让报告读到伪 0"
    assert data["amount_missing"] is True


def test_dict_to_kline_bar_explicit_none_amount_is_missing():
    bar = _dict_to_kline_bar({"day": "2026-11-21", "close": "10.5", "volume": "1000", "amount": None})
    assert bar.amount_missing is True
    assert bar.amount == 0.0


@pytest.mark.parametrize("raw", ["", "-", "  "])
def test_dict_to_kline_bar_blank_amount_is_missing(raw):
    bar = _dict_to_kline_bar({"day": "2026-11-21", "close": "10.5", "volume": "1000", "amount": raw})
    assert bar.amount_missing is True


def test_dict_to_kline_bar_present_amount_is_not_missing():
    bar = _dict_to_kline_bar(
        {
            "day": "2026-11-21",
            "close": "10.5",
            "volume": "1000",
            "amount": "1000000",
            "source": "eastmoney",
        }
    )
    assert bar.amount_missing is False
    assert bar.amount == 1_000_000.0
    assert bar.to_dict()["amount"] == 1_000_000.0


def test_dict_to_kline_bar_explicit_zero_amount_is_real_value():
    """显式 0 是真实值（停牌日），不能改写成"缺失"。"""
    bar = _dict_to_kline_bar({"day": "2026-11-21", "close": "10.5", "volume": "0", "amount": "0"})
    assert bar.amount_missing is False
    assert bar.amount == 0.0
    assert bar.to_dict()["amount"] == 0.0


def test_sina_fetcher_writes_amount_none(monkeypatch):
    """新浪 K 线记录必须显式带 amount=None（data 层缺失语义的唯一入口）。"""
    from fetchers.kline import sina_kline as mod

    payload = [
        {
            "day": "2026-11-21",
            "open": "10.0",
            "high": "11.0",
            "low": "9.5",
            "close": "10.5",
            "volume": "1000",
        }
    ]
    monkeypatch.setattr(mod, "http_get", lambda *a, **k: json.dumps(payload))
    records = mod.SinaKlineFetcher().fetch("sh600519")
    assert records
    for record in records:
        assert "amount" in record and record["amount"] is None
        assert record["adjust"] == "none"


class _FakeRow(dict):
    def get(self, key, default=None):  # noqa: D401 - 模拟 pandas.Series.get
        return dict.get(self, key, default)


class _FakeDataFrame:
    """极简 DataFrame 替身：只实现 akshare/efinance fetcher 用到的接口。"""

    def __init__(self, rows: list[dict]):
        self._rows = rows
        self.columns = list(rows[0].keys()) if rows else []
        self.empty = not rows

    def tail(self, n: int):
        return _FakeDataFrame(self._rows[-n:])

    def iterrows(self):
        return iter([(i, _FakeRow(row)) for i, row in enumerate(self._rows)])


def test_akshare_fetcher_writes_amount_none(monkeypatch):
    from fetchers.kline import akshare_kline as mod

    df = _FakeDataFrame(
        [
            {
                "日期": "2026-11-21",
                "开盘": 10.0,
                "收盘": 10.5,
                "最高": 11.0,
                "最低": 9.5,
                "成交量": 1000,
            }
        ]
    )
    monkeypatch.setattr(mod, "HAS_AKSHARE", True)
    monkeypatch.setattr(mod, "get_stock_zh_a_hist", lambda ak: (lambda **kwargs: df))
    records = mod.AkshareKlineFetcher().fetch("sh600519")
    assert records
    assert all(record["amount"] is None for record in records)


def test_efinance_fetcher_writes_amount_none(monkeypatch):
    from fetchers.kline import efinance_kline as mod

    df = _FakeDataFrame(
        [
            {
                "日期": "2026-11-21",
                "开盘": 10.0,
                "收盘": 10.5,
                "最高": 11.0,
                "最低": 9.5,
                "成交量": 1000,
            }
        ]
    )
    fake_ef = SimpleNamespace(stock=SimpleNamespace(get_quote_history=lambda *a, **k: df))
    monkeypatch.setattr(mod, "HAS_EFINANCE", True)
    monkeypatch.setattr(mod, "ef", fake_ef, raising=False)
    records = mod.EfinanceKlineFetcher().fetch("sh600519")
    assert records
    assert all(record["amount"] is None for record in records)


# ═══════════════════════════════════════════════════════════════
# 2. Amihud：缺失/样本不足 → None（P2-1）
# ═══════════════════════════════════════════════════════════════


def test_amihud_all_missing_returns_none():
    assert _calc_amihud([10.0, 11.0, 12.0], [None, None, None]) is None


def test_amihud_insufficient_samples_returns_none():
    assert _calc_amihud([10.0], [1_000_000.0]) is None


def test_amihud_with_valid_amount_is_positive():
    closes = [10.0 + 0.1 * i for i in range(25)]
    amounts = [1e6 + i for i in range(25)]
    result = _calc_amihud(closes, amounts)
    assert result is not None and result > 0


def _bars(n: int = 40, *, amount_missing: bool = False, amount: float = 1e6) -> list[KlineBar]:
    bars = []
    for i in range(n):
        bars.append(
            KlineBar(
                day=f"2026-10-{i % 28 + 1:02d}",
                open=100.0 + i,
                high=101.0 + i,
                low=99.0 + i,
                close=100.0 + i,
                volume=1_000_000,
                amount=0.0 if amount_missing else amount,
                amount_missing=amount_missing,
                source="sina" if amount_missing else "tencent",
            )
        )
    return bars


def test_pipeline_amihud_missing_does_not_fake_zero():
    """pipeline 不写 amihud_illiq（缺席=未计算），不下发 0（0=流动性最好假信号）。"""
    out = compute_indicators(_bars(amount_missing=True), indicators=["amihud"])
    assert "amihud_illiq" not in out
    assert out.get("amihud_missing") is True


def test_pipeline_amihud_present_is_positive():
    out = compute_indicators(_bars(amount_missing=False), indicators=["amihud"])
    assert out.get("amihud_missing") is None
    assert out["amihud_illiq"] > 0


# ═══════════════════════════════════════════════════════════════
# 3. regime / hot_rank 消费端显式降级（P2-1）
# ═══════════════════════════════════════════════════════════════


@pytest.fixture
def regime_detector(monkeypatch):
    from strategies.regime import detector

    # 避免单测触网：成分股宽度 / 国家队 ETF 信号都固定为"无"
    monkeypatch.setattr(detector, "_compute_constituent_breadth", lambda bars: None)
    monkeypatch.setattr(detector, "_detect_national_team_signal", lambda bars: False)
    return detector


def test_regime_amount_missing_omits_turnover_not_zero(regime_detector):
    from strategies.regime import classify_regime

    bars = _bars(60, amount_missing=True)
    signals = regime_detector.compute_signals_from_bars(bars)
    assert "turnover" not in signals, "amount 全缺失时不得输出 turnover=0 伪装极端缩量"
    regime = classify_regime(signals)
    assert regime.value != "panic", "不得因缺失 amount 误判缩量 panic"
    # 涨势 + 宽度 1.0 → 仍能给出多头判断（其余信号不受影响）
    assert regime.value == "bull"


def test_regime_amount_present_keeps_turnover(regime_detector):
    bars = _bars(60, amount_missing=False)
    signals = regime_detector.compute_signals_from_bars(bars)
    assert signals["turnover"] > 0


@pytest.fixture
def hot_rank_env(monkeypatch):
    import hot_rank

    rough = [
        Quote(code="sh600519", name="甲", price=10.0, amount=1e8, turnover=5.0),
        Quote(code="sz000001", name="乙", price=10.0, amount=1e8, turnover=5.0),
    ]
    estimated_bars = [
        KlineBar(day="2026-11-20", open=10, high=11, low=9, close=10, volume=1_000_000, amount_missing=True),
        KlineBar(day="2026-11-21", open=10, high=11, low=9, close=10, volume=1_000_000, amount_missing=True),
    ]
    empty_bars = [
        KlineBar(day="2026-11-20", open=0, high=0, low=0, close=0, volume=0, amount_missing=True),
        KlineBar(day="2026-11-21", open=0, high=0, low=0, close=0, volume=0, amount_missing=True),
    ]
    monkeypatch.setattr(hot_rank, "rank_today", lambda codes, top=100: rough)
    monkeypatch.setattr(
        hot_rank,
        "parallel_map",
        lambda fn, items, timeout=60: {code: (estimated_bars if code == "sh600519" else empty_bars) for code in items},
    )
    return hot_rank


def test_hot_rank_recent_days_estimates_missing_amount(hot_rank_env):
    """新浪源 amount 缺失：用 volume×均价估算并标记 estimated，不再 recent_amount=0。"""
    rows = hot_rank_env.rank_recent_days(["sh600519", "sz000001"], days=2, top=10)
    by_code = {row["code"]: row for row in rows}
    row = by_code["sh600519"]
    assert row["amount_recent"] == pytest.approx(2 * 1_000_000 * 10.0)
    assert row["amount_recent_estimated"] is True
    assert row["hot_score"] is not None and row["hot_score"] > 0


def test_hot_rank_recent_days_no_amount_no_volume_marks_none(hot_rank_env):
    """连 volume 都没有：hot_score=None（不得当 0），且排在有效行之后。"""
    rows = hot_rank_env.rank_recent_days(["sh600519", "sz000001"], days=2, top=10)
    assert rows[0]["code"] == "sh600519", "有效估算行必须排在不可用行之前"
    last = rows[-1]
    assert last["code"] == "sz000001"
    assert last["amount_recent"] is None
    assert last["hot_score"] is None


# ═══════════════════════════════════════════════════════════════
# 4. 新浪行情估值字段缺失（P2-1 行情侧）
# ═══════════════════════════════════════════════════════════════


def _sina_quote_line() -> str:
    fields = [
        "贵州茅台",
        "1462.00",
        "1465.50",
        "1462.01",
        "1470.00",
        "1455.00",
        "1462.00",
        "1462.01",
        "3413565",
        "5000000000",
    ] + ["0"] * 22
    fields += ["2026-11-30", "15:00:00"]
    return 'var hq_str_sh600519="%s";' % ",".join(fields)


@pytest.fixture
def no_industry_network(monkeypatch):
    import data as data_mod

    monkeypatch.setattr(data_mod, "_resolve_industry", lambda d, c: "")


def test_sina_quote_line_valuation_fields_are_none():
    rec = parse_sina_quote_line(_sina_quote_line())
    assert rec["price"] == "1462.01"
    for key in ("pe", "pb", "total_cap", "circulating_cap", "turnover"):
        assert rec[key] is None, f"{key} 缺失必须是 None，不得用空串伪装"
    assert rec["is_minimal"] is True
    assert rec["is_realtime"] is True


def test_sina_quote_is_marked_minimal_and_envelope_degraded(no_industry_network):
    rec = parse_sina_quote_line(_sina_quote_line())
    rec["source"] = "sina"
    quote = _dict_to_quote(rec, "sh600519")
    assert quote.is_minimal is True
    assert quote.is_realtime is True

    out = dq.envelope_rows([quote.to_dict()])
    quality = out["data_quality"]
    assert quality["status"] == "degraded"
    assert quality["degraded_domains"] == ["quote"]
    assert quality["conclusions_allowed"] is False
    row = out["rows"][0]
    for key in ("pe", "pb", "total_cap", "circulating_cap", "turnover"):
        assert row[key] is None, f"{key} 的 0 占位不得当真实估值"
    assert row["price"] == pytest.approx(1462.01)


def test_non_minimal_quote_zero_valuation_preserved(no_industry_network):
    rec = {"code": "sh600519", "name": "贵州茅台", "price": "10.5", "pe": 0, "source": "tencent"}
    out = dq.envelope_rows([_dict_to_quote(rec, "sh600519").to_dict()])
    assert out["data_quality"]["status"] == "ok"
    assert out["rows"][0]["pe"] == 0


# ═══════════════════════════════════════════════════════════════
# 5. 收盘后旧盘中日 K 缓存穿透（P2-3/P2-7）
# ═══════════════════════════════════════════════════════════════


def _kline_record(day: str, source: str = "sina", fetch_time: str = "") -> dict:
    record = {
        "day": day,
        "open": "10.0",
        "high": "11.0",
        "low": "9.5",
        "close": "10.5",
        "volume": "1000",
        "source": source,
        "adjust": "none",
    }
    if fetch_time:
        record["fetch_time"] = fetch_time
    return record


@pytest.fixture
def kline_env(monkeypatch, tmp_path):
    """重定向缓存目录、接管 manager.fetch、冻结/还原市场时钟。"""
    import common.cache as cache_mod
    import data as data_mod
    from dev import clock

    monkeypatch.setattr(cache_mod, "CACHE_DIR", tmp_path)
    cache_mod.clear()
    monkeypatch.setattr(data_mod, "_after_close_refetch_guard", {})
    data_mod._load_fetchers()
    manager = data_mod._kline_manager
    assert manager is not None

    calls: list[str] = []
    state = {"records": [_kline_record("2026-12-01")]}

    def fake_fetch(code, scale=240, datalen=30, **kwargs):
        calls.append(code)
        return state["records"]

    monkeypatch.setattr(manager, "fetch", fake_fetch)
    try:
        yield data_mod, calls, state, clock
    finally:
        clock.unfreeze()
        cache_mod.clear()


def test_after_close_intraday_cache_forces_refetch_once(kline_env):
    """14:30 缓存的半根日 K，15:05 读取必须穿透重拉（不是仅标 stale）。"""
    data_mod, calls, state, clock = kline_env

    clock.freeze(datetime(2026, 12, 1, 14, 30))  # 周二交易日盘中
    bars = data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 1
    assert bars[-1].fetch_time == "2026-12-01T14:30:00"

    # 盘中二次读取：命中缓存，不穿透
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 1

    # 收盘后：缓存仍是当日盘中数据 → 穿透重拉一次
    clock.freeze(datetime(2026, 12, 1, 15, 5))
    refreshed = data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 2, "收盘后必须穿透重拉未收线缓存"
    assert refreshed[-1].fetch_time == "2026-12-01T15:05:00"

    # 重拉后的缓存已是收盘后取数 → 再次读取不再重拉
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 2


def test_intraday_cache_hit_does_not_refetch(kline_env):
    """盘中（<15:00）缓存命中不触发穿透，缺失 amount 语义随缓存保留。"""
    data_mod, calls, _state, clock = kline_env

    clock.freeze(datetime(2026, 12, 1, 10, 30))
    bars = data_mod.get_kline("sh600519", scale=240, datalen=30)
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 1
    assert bars[0].amount_missing is True, "缓存命中后 amount 缺失语义不能丢（无 amount 源）"


def test_after_close_fetched_cache_does_not_refetch(kline_env):
    """收盘后（>=15:00）才取回的缓存已是完整日 K，不重复穿透。"""
    data_mod, calls, _state, clock = kline_env

    clock.freeze(datetime(2026, 12, 1, 15, 30))
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 1


def test_non_trading_day_does_not_refetch(kline_env):
    """非交易日（周六）即使 >=15:00 也不穿透。"""
    data_mod, calls, state, clock = kline_env

    state["records"] = [_kline_record("2026-12-05")]
    clock.freeze(datetime(2026, 12, 5, 14, 30))  # 周六
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    clock.freeze(datetime(2026, 12, 5, 15, 5))
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 1, "非交易日不得触发收盘穿透"


def test_refetch_failure_falls_back_to_cache_and_debounces(kline_env):
    """穿透重拉失败：回退缓存 bar（不伪装无数据）+ 同进程防抖不再反复重拉。"""
    data_mod, calls, state, clock = kline_env

    clock.freeze(datetime(2026, 12, 1, 14, 30))
    data_mod.get_kline("sh600519", scale=240, datalen=30)

    clock.freeze(datetime(2026, 12, 1, 15, 5))
    state["records"] = []  # 全源失败
    fallback = data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 2
    assert fallback, "穿透失败必须回退缓存数据，不能返回空列表伪装无数据"
    assert fallback[-1].fetch_time == "2026-12-01T14:30:00"

    # 防抖窗口内（同进程）不再重拉
    data_mod.get_kline("sh600519", scale=240, datalen=30)
    assert len(calls) == 2


def test_refetch_helper_ignores_non_daily_scale(kline_env):
    """分钟级 K 线不在本单穿透范围（独立 TTL）。"""
    data_mod, _calls, _state, clock = kline_env

    clock.freeze(datetime(2026, 12, 1, 15, 5))
    assert data_mod._should_refetch_intraday_kline([{"fetch_time": "2026-12-01T14:00:00"}], 60) is False
    assert data_mod._should_refetch_intraday_kline([{"fetch_time": "2026-12-01T14:00:00"}], 240) is True
