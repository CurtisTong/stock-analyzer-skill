"""2026-11-30 审查第六轮修复回归：docs/code-review-2026-11-30.md §17.5 第 4 条。

覆盖：

1. ``ScreeningService.screen()`` 可选信封（**非破坏性**）：
   - ``envelope=False``（默认）仍返回裸 list，形状/内容与旧契约一致；
   - ``envelope=True`` 返回 ``{rows, data_quality, data_warnings}``，判级复用
     ``common.data_quality``（ok / degraded / failed）；
   - 空结果/全失败按 screener CLI 的 ``no_data`` 语义判 ``failed``（不得 ok 假绿）；
   - ``last_data_warnings`` 随信封透出，且每次调用重置（不泄漏上一次告警）。
2. ``WalkForwardConfig.eval_end_date`` 配置入口：
   - 日期轴截断到截止日（主末根 == 截止日）；
   - 最后一个 OOS 窗口末端 == 截止日，所有窗口 OOS 段不越过截止日；
   - 历史截止场景轴与引擎都不传 ``require_date``、
     ``date_axis.after_close_require_date.enabled=false``；
   - 默认 None 行为与第五轮一致（收盘后轴仍要求当日收盘 bar）。
3. ``backtest/cli.py``：``--eval-end-date`` 解析、校验与透传到 config；默认 None。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from data.types import FinanceRecord, KlineBar, Quote  # noqa: E402
from dev import clock  # noqa: E402

TRADING_DAY = "2026-12-01"  # 周二（交易日，用例冻结的"今天"）
PREV_TRADING_DAY = "2026-11-27"  # 上一交易日（周五，评估截止日）


@pytest.fixture(autouse=True)
def _unfreeze_clock():
    """每个用例结束后还原市场时钟，避免污染其它测试。"""
    yield
    clock.unfreeze()


# ═══════════════════════════════════════════════════════════════
# 1. ScreeningService.screen() 可选信封
# ═══════════════════════════════════════════════════════════════


def _quote(code: str, *, price: float = 10.0, name: str = "测试股") -> Quote:
    return Quote(
        code=code[2:],  # Quote.code 是纯数字，screen() 内部用 normalize_quote_code 反向映射
        name=name,
        price=price,
        amount=1e8,
        total_cap=200.0,
        change_pct=0.0,
    )


def _install_screen_stubs(monkeypatch, quotes: list[Quote], *, warnings: list[str] | None = None):
    """替换 screen() 的全部外部依赖（行情/财务/K线/单票分析），避免真实网络。"""
    import business.screening_service as screening_service

    monkeypatch.setattr(screening_service, "get_quotes", lambda codes: list(quotes))
    monkeypatch.setattr(
        screening_service.ScreeningService,
        "_prefetch_finance",
        lambda self, codes: {code: [{"eps": 1.0, "roe": 10.0}] for code in codes},
    )

    def _prefetch_kline(self, codes, scale=240, datalen=240):
        # 走真实 screening_service._prefetch_kline 的告警落库语义
        self.last_data_warnings = list(warnings or [])
        return {code: [object()] for code in codes}

    monkeypatch.setattr(screening_service.ScreeningService, "_prefetch_kline", _prefetch_kline)

    def _analyze_stock(self, ctx):
        quote_dict = ctx.quote.to_dict()
        return {
            "code": ctx.code,
            "name": quote_dict.get("name", ""),
            "score": 50.0,
            "price": quote_dict.get("price"),
        }

    monkeypatch.setattr(screening_service.ScreeningService, "_analyze_stock", _analyze_stock)


class TestScreenEnvelope:
    def test_default_returns_bare_list(self, monkeypatch):
        """默认（envelope=False）返回裸 list：类型/元素形状与旧契约完全一致。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [_quote("sh600519"), _quote("sz000001")])
        rows = ScreeningService().screen(["sh600519", "sz000001"])

        assert isinstance(rows, list)
        assert len(rows) == 2
        assert all(isinstance(row, dict) and row.get("code") for row in rows)

    def test_default_and_envelope_rows_are_same(self, monkeypatch):
        """envelope=True 只是"加壳"：rows 内容与默认裸 list 一致（非破坏性）。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [_quote("sh600519"), _quote("sz000001")])
        service = ScreeningService()
        bare = service.screen(["sh600519", "sz000001"])
        envelope = service.screen(["sh600519", "sz000001"], envelope=True)

        assert isinstance(envelope, dict)
        assert envelope["rows"] == bare

    def test_envelope_shape_and_ok_status(self, monkeypatch):
        """envelope=True 形状固定 {rows, data_quality, data_warnings}；正常判 ok。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [_quote("sh600519")])
        payload = ScreeningService().screen(["sh600519"], envelope=True)

        assert set(payload) == {"rows", "data_quality", "data_warnings"}
        assert isinstance(payload["rows"], list) and payload["rows"]
        assert payload["data_warnings"] == []
        dq = payload["data_quality"]
        assert dq["status"] == "ok"
        assert dq["conclusions_allowed"] is True
        assert dq["required"] == ["quote", "kline", "finance"]
        assert dq["missing_domains"] == []
        assert dq["degraded_domains"] == []
        assert "checked_at" in dq

    def test_envelope_degraded_when_partial_codes_missing(self, monkeypatch):
        """请求 2 只、仅 1 只返回 → degraded（行级缺失），结论强度收紧。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [_quote("sh600519")])
        payload = ScreeningService().screen(["sh600519", "sz000001"], envelope=True)

        assert [row["code"] for row in payload["rows"]] == ["sh600519"]
        dq = payload["data_quality"]
        assert dq["status"] == "degraded"
        assert dq["conclusions_allowed"] is False
        assert dq["degraded_domains"] == ["quote"]
        assert dq["missing_codes"] == ["sz000001"]
        assert dq["row_counts"]["quote"] == {"missing_rows": 1, "total_rows": 2}

    def test_envelope_degraded_when_row_price_missing(self, monkeypatch):
        """行存在但 price 缺失 → quote 域 degraded（不是 failed，也不判 ok）。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [_quote("sh600519", price=0.0), _quote("sz000001")])
        payload = ScreeningService().screen(["sh600519", "sz000001"], envelope=True)

        dq = payload["data_quality"]
        # price=0 是占位不是行情：1/2 缺价 → degraded（P1-7 同一口径）
        assert dq["status"] == "degraded"
        assert dq["conclusions_allowed"] is False
        assert dq["row_counts"]["quote"]["missing_rows"] == 1

    def test_envelope_failed_when_all_codes_missing(self, monkeypatch):
        """请求标的全部未返回（取数全失败）→ rows 空 + failed，与 CLI no_data 一致。"""
        from business.screening_service import ScreeningService

        service = ScreeningService()
        codes = ["sh600519", "sz000001"]
        monkeypatch.setattr("business.screening_service.get_quotes", lambda codes: [])
        monkeypatch.setattr(service, "_prefetch_finance", lambda codes: pytest.fail("无行情时不应预取财务"))
        monkeypatch.setattr(service, "_prefetch_kline", lambda codes: pytest.fail("无行情时不应预取 K 线"))

        assert service.screen(codes) == []
        service.last_data_warnings = ["旧告警"]
        payload = service.screen(codes, envelope=True)
        assert payload["data_warnings"] == []
        assert payload["rows"] == []
        dq = payload["data_quality"]
        assert dq["status"] == "failed"
        assert dq["conclusions_allowed"] is False
        assert dq["missing_codes"] == ["sh600519", "sz000001"]

    def test_envelope_empty_codes_marks_failed_not_ok(self, monkeypatch):
        """空结果（股票池无效/无代码）不得 ok 假绿：CLI 走 emit_error(no_data)。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [])
        service = ScreeningService()

        # 默认契约：裸 list 不变
        assert service.screen([]) == []
        payload = service.screen([], envelope=True)
        assert payload["rows"] == []
        assert payload["data_quality"]["status"] == "failed"
        assert payload["data_quality"]["conclusions_allowed"] is False

    def test_envelope_carries_last_data_warnings(self, monkeypatch):
        """收盘后日 K 未就绪告警（last_data_warnings）随信封透出。"""
        from business.screening_service import ScreeningService

        warning = f"K线未刷新到收盘数据（要求末根 {TRADING_DAY}）: 1/2 只被剔除（已重试 2 次）"
        _install_screen_stubs(monkeypatch, [_quote("sh600519")], warnings=[warning])
        service = ScreeningService()

        payload = service.screen(["sh600519"], envelope=True)
        assert payload["data_warnings"] == [warning]
        # 默认裸 list 契约不变，但属性仍可供旧调用方读取（第五轮行为保留）
        assert service.screen(["sh600519"]) == payload["rows"]
        assert service.last_data_warnings == [warning]

    def test_envelope_warnings_reset_between_calls(self, monkeypatch):
        """每次 screen() 重置告警：上一次的未就绪告警不得泄漏到下一次信封。"""
        from business.screening_service import ScreeningService

        _install_screen_stubs(monkeypatch, [_quote("sh600519")], warnings=["旧告警"])
        service = ScreeningService()
        first = service.screen(["sh600519"], envelope=True)
        assert first["data_warnings"] == ["旧告警"]

        # 第二次调用（无告警）：不得残留上一次的告警
        import business.screening_service as screening_service

        monkeypatch.setattr(
            screening_service.ScreeningService,
            "_prefetch_kline",
            lambda self, codes, scale=240, datalen=240: {},
        )
        second = service.screen(["sh600519"], envelope=True)
        assert second["data_warnings"] == []
        assert service.last_data_warnings == []


# ═══════════════════════════════════════════════════════════════
# 2. WalkForwardConfig.eval_end_date 配置入口
# ═══════════════════════════════════════════════════════════════


class _FrozenDatetime(datetime):
    """冻结引擎内部 ``datetime.now()``（stale_cutoff 口径），与真实日期解耦。"""

    @classmethod
    def now(cls, tz=None):  # noqa: D102 - 简化实现
        return datetime(2026, 12, 1, 15, 30)


def _series(n: int, end: datetime = datetime(2026, 12, 1)) -> list[KlineBar]:
    """构造 n 根日期连续的 K 线（末日 = end）。"""
    out = []
    for i in range(n):
        day = end - timedelta(days=n - 1 - i)
        price = 10.0 + i * 0.01
        out.append(
            KlineBar(
                day=day.strftime("%Y-%m-%d"),
                open=price,
                high=price,
                low=price,
                close=price,
                volume=1000,
                amount=price * 1000,
            )
        )
    return out


def _patch_backtest(monkeypatch, kline_map: dict, seen: list) -> None:
    """替换回测引擎全部网络依赖；K 线取数记录 require_date 实参。"""
    import backtest

    def _get_kline(code, scale=240, datalen=140, require_date=None):
        seen.append({"code": code, "require_date": require_date})
        bars = kline_map.get(code, [])
        return bars[-datalen:] if bars else []

    monkeypatch.setattr(backtest.engine, "get_kline", _get_kline)
    monkeypatch.setattr(backtest.engine, "datetime", _FrozenDatetime)
    monkeypatch.setattr(
        backtest.engine,
        "get_finance",
        lambda code: ([FinanceRecord(eps=2.0, period_type="annual", roe=15.0, net_profit_yoy=10.0)], None),
    )
    monkeypatch.setattr(backtest.engine, "_detect_st_codes", lambda codes: set())
    monkeypatch.setattr(backtest.engine, "_chip_score", lambda code, trade_day=None: 50.0)
    monkeypatch.setattr(backtest.engine, "_sentiment_score_at", lambda code, day: None)


def _wf_config(codes: list[str], *, eval_end_date: str | None = None, n_windows: int = 2):
    from backtest.walk_forward import WalkForwardConfig

    return WalkForwardConfig(
        strategy_name="balanced",
        codes=codes,
        top_n=2,
        holding_days=5,
        train_days=120,
        test_days=20,
        step_days=20,
        n_windows=n_windows,
        eval_end_date=eval_end_date,
    )


def _kline_map() -> dict:
    # 末根 = 今天（2026-12-01），截止日 2026-11-27 时需截断 4 个日历日
    return {code: _series(230) for code in ("sh600519", "sz000001")}


class TestEvalEndDateAxis:
    def test_axis_truncated_to_eval_end_and_no_require_date(self, monkeypatch):
        """日期轴主末根截断到截止日；历史截止场景不传 require_date。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))  # 收盘后：默认路径本会要求当日 bar
        seen: list = []
        _patch_backtest(monkeypatch, _kline_map(), seen)
        errors: list = []

        axis, disclosure = backtest.walk_forward._build_pool_date_axis(
            ["sh600519", "sz000001"],
            datalen=250,
            eval_end_date=PREV_TRADING_DAY,
            errors=errors,
        )

        assert axis and axis[-1] == PREV_TRADING_DAY
        assert "2026-11-28" not in axis and "2026-12-01" not in axis
        assert disclosure["main_end"] == PREV_TRADING_DAY
        assert disclosure["length"] == len(axis)
        assert disclosure["eval_end_date"] == PREV_TRADING_DAY
        assert disclosure["mode"] == "date"
        assert disclosure["after_close_require_date"]["enabled"] is False
        assert disclosure["after_close_require_date"]["require_date"] is None
        assert errors == []
        assert seen and all(item["require_date"] is None for item in seen), seen

    def test_invalid_eval_end_date_rejected(self):
        """非法日期不静默忽略（截断依赖 ISO 字符串比较）。"""
        from backtest.walk_forward import run_walk_forward

        with pytest.raises(ValueError):
            run_walk_forward(_wf_config(["sh600519"], eval_end_date="2026/11/27"))


class TestRunWalkForwardEvalEndDate:
    def test_windows_end_at_eval_end_without_require_date(self, monkeypatch):
        """历史截止：最后一个 OOS 窗口末端 = 截止日；轴与引擎都不传 require_date。"""
        import backtest

        monkeypatch.setenv("STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY", "0")
        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = _kline_map()
        seen: list = []
        _patch_backtest(monkeypatch, kline_map, seen)

        result = backtest.run_walk_forward(_wf_config(list(kline_map), eval_end_date=PREV_TRADING_DAY))

        assert result.n_valid_windows == 2, result.errors
        ok_windows = [w for w in result.windows if w.get("status") == "ok"]
        assert len(ok_windows) == 2
        assert ok_windows[-1]["oos_end_date"] == PREV_TRADING_DAY
        assert all(w["oos_end_date"] <= PREV_TRADING_DAY for w in ok_windows)
        for w in ok_windows:
            # 实际评估日期严格早于（半开区间）截止日：截止日之后的数据不参与评估
            if w.get("oos_date_range"):
                assert w["oos_date_range"]["end"] < PREV_TRADING_DAY
        # 轴主末根 / 披露 / 实参断言
        assert result.date_axis["main_end"] == PREV_TRADING_DAY
        assert result.date_axis["after_close_require_date"]["enabled"] is False
        assert seen and all(item["require_date"] is None for item in seen), seen
        # to_dict 透出评估截止日
        payload = result.to_dict()
        assert payload["config"]["eval_end_date"] == PREV_TRADING_DAY
        assert payload["date_axis"]["eval_end_date"] == PREV_TRADING_DAY

    def test_default_none_keeps_fifth_round_behavior(self, monkeypatch):
        """默认 None：轴仍要求当日收盘 bar、窗口锚定历史起点（第五轮行为不变）。"""
        import backtest

        clock.freeze(datetime(2026, 12, 1, 15, 5))
        kline_map = _kline_map()
        seen: list = []
        _patch_backtest(monkeypatch, kline_map, seen)

        result = backtest.run_walk_forward(_wf_config(list(kline_map)))

        assert result.n_valid_windows == 2, result.errors
        assert result.date_axis["eval_end_date"] is None
        assert result.date_axis["after_close_require_date"]["enabled"] is True
        assert result.date_axis["after_close_require_date"]["require_date"] == TRADING_DAY
        # 轴取数传当日 require_date；各窗口（历史评估段）不传
        axis_calls = [item for item in seen if item["require_date"] is not None]
        assert axis_calls and all(item["require_date"] == TRADING_DAY for item in axis_calls)
        engine_calls = [item for item in seen if item["require_date"] is None]
        assert engine_calls
        # 默认 offset=0：最后一个窗口末端落在轴中段（不是轴末根），与第五轮一致
        ok_windows = [w for w in result.windows if w.get("status") == "ok"]
        assert ok_windows[-1]["oos_end_date"] < TRADING_DAY
        assert result.to_dict()["config"]["eval_end_date"] is None


# ═══════════════════════════════════════════════════════════════
# 3. backtest CLI：--eval-end-date 解析 / 校验 / 透传
# ═══════════════════════════════════════════════════════════════


class TestCliEvalEndDate:
    def _run_cli(self, monkeypatch, capsys, argv: list[str]):
        """跑 CLI 的 walk-forward JSON 分支，捕获传给 run_walk_forward 的 config。"""
        import backtest.cli as cli
        import backtest.walk_forward as wf

        captured: dict = {}

        def _fake_run(config):
            captured["config"] = config
            return wf.WalkForwardResult(
                config=config,
                oos_returns=[1.0],
                oos_total_return=1.0,
                oos_avg_return=1.0,
                oos_win_rate=100.0,
                n_valid_windows=1,
            )

        monkeypatch.setattr(wf, "run_walk_forward", _fake_run)
        monkeypatch.setattr(sys, "argv", ["backtest", *argv])
        cli.main()
        return captured, json.loads(capsys.readouterr().out)

    def test_cli_passes_eval_end_date_to_config(self, monkeypatch, capsys):
        """`--walk-forward --eval-end-date` 透传到 WalkForwardConfig 并随 JSON 输出。"""
        captured, payload = self._run_cli(
            monkeypatch,
            capsys,
            ["--codes", "sh600519", "--walk-forward", "-j", "--n-windows", "2", "--eval-end-date", PREV_TRADING_DAY],
        )

        assert captured["config"].eval_end_date == PREV_TRADING_DAY
        assert payload["config"]["eval_end_date"] == PREV_TRADING_DAY

    def test_cli_default_eval_end_date_is_none(self, monkeypatch, capsys):
        """不传参数 → config.eval_end_date=None（默认行为不变）。"""
        captured, payload = self._run_cli(
            monkeypatch,
            capsys,
            ["--codes", "sh600519", "--walk-forward", "-j", "--n-windows", "2"],
        )

        assert captured["config"].eval_end_date is None
        assert payload["config"]["eval_end_date"] is None

    def test_cli_rejects_malformed_date(self, monkeypatch, capsys):
        """非法日期在 argparse 阶段拒绝（exit code 2），不进入回测。"""
        import backtest.cli as cli

        monkeypatch.setattr(
            sys,
            "argv",
            ["backtest", "--codes", "sh600519", "--walk-forward", "--eval-end-date", "2026/11/27"],
        )
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2

    def test_cli_rejects_without_walk_forward(self, monkeypatch, capsys):
        """`--eval-end-date` 只对 walk-forward 生效：其它分支必须显式拒绝而非静默忽略。"""
        import backtest.cli as cli

        monkeypatch.setattr(
            sys,
            "argv",
            ["backtest", "--codes", "sh600519", "-j", "--eval-end-date", PREV_TRADING_DAY],
        )
        with pytest.raises(SystemExit) as exc:
            cli.main()
        assert exc.value.code == 2
