"""账户历史净值的离线验算，输入全部派生自合成夹具。"""

import json
import socket
from datetime import date, datetime
from pathlib import Path

import pytest

from common.cli_base import create_parser
from portfolio import PortfolioManager, TradeLog, nav

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "portfolio_nav.json"
AS_OF = date(2025, 12, 4)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("净值回放不可访问账户、旧流水或网络")

    monkeypatch.setattr(PortfolioManager, "__init__", forbidden)
    monkeypatch.setattr(TradeLog, "read_raw", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(nav, "market_now", lambda: datetime(2025, 12, 4, 15))


@pytest.fixture
def data():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


@pytest.fixture
def replay(tmp_path):
    def run(data, *, virtual=True, as_of=AS_OF):
        path = tmp_path / "history.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        before = path.read_bytes()
        try:
            return nav.nav_review(path, virtual=virtual, as_of=as_of)
        finally:
            assert path.read_bytes() == before
            assert list(tmp_path.iterdir()) == [path]

    return run


def test_twr_and_daily_reconciliation(data, replay):
    report = replay(data)
    assert report["account"] == "模拟盘"
    assert report["data_quality"]["status"] == "ok"
    assert report["data_quality"]["conclusions_allowed"] is report["conclusions_allowed"] is False
    assert "仅供核账" in report["disclaimer"]
    assert report["data_quality"]["data_time"] == "2025-12-04"
    assert report["opening"]["equity"] == 2000
    first, second, third = report["daily"]
    assert first["positions"]["sz000001"] == {"quantity": 100, "close": 5.51, "market_value": 551}
    assert second["positions"]["sh600000"]["quantity"] == 50
    assert [d["cash"] for d in report["daily"]] == [1499, 1856, 1856]
    assert [d["market_value"] for d in report["daily"]] == [1651, 944, 1056]
    assert [d["equity"] for d in report["daily"]] == [3150, 2800, 2912]
    assert [d["pnl"] for d in report["daily"]] == [150, -200, 112]
    assert [d["nav"] for d in report["daily"]] == [1.05, 0.98, 1.0192]
    assert [d["return_pct"] for d in report["daily"]] == pytest.approx([5, -100 / 15, 4])
    assert third["drawdown_pct"] == pytest.approx(100 * (1 - 1.0192 / 1.05))
    assert report["summary"] == pytest.approx(
        dict(
            net_flow=850,
            pnl=62,
            fees=2,
            taxes=2,
            dividends=10,
            final_equity=2912,
            final_nav=1.0192,
            return_pct=1.92,
            max_drawdown_pct=100 / 15,
        )
    )
    balance = report["opening"]["cash"]
    for row in report["daily"]:
        balance += row["net_flow"] + row["sells"] - row["buys"] + row["dividends"] - row["fees"] - row["taxes"]
        assert balance == row["cash"]
        assert balance + row["market_value"] == row["equity"]


def test_pure_external_flows_and_first_funding(data, replay):
    data["account"] = "real"
    data["opening"].update(cash=0, positions={})
    for row in data["days"]:
        row.update(events=row["events"][:1], closes={})
    result = replay(data, virtual=False)
    assert result["account"] == "实盘"
    assert [d["cash"] for d in result["daily"]] == [1000, 850, 850]
    assert all(d["nav"] == 1 and d["drawdown_pct"] == d["pnl"] == 0 for d in result["daily"])


def test_cash_after_exit_and_fees_on_first_day(data, replay):
    day = data["days"][0]
    sale = data["days"][1]["events"][1]
    sale.update(quantity=100, code="600000")
    day.update(events=[sale, {"id": "F", "type": "expense", "fee": 0.1, "tax": 0.2}], closes={})
    data["days"] = [day]
    point = replay(data)["daily"][0]
    assert point["positions"] == {}
    assert point["cash"] == point["equity"] == 1997.7
    assert point["drawdown_pct"] == pytest.approx(0.115)
    assert point["pnl"] == -2.3


def test_weekends_and_declared_holiday(data, replay):
    data["opening"]["date"] = "2025-11-28"
    with pytest.raises(ValueError, match="缺少 2025-12-01"):
        replay(data)
    data["non_trading_days"] = ["2025-12-01"]
    assert replay(data)["summary"]["final_nav"] == 1.0192


@pytest.mark.parametrize(
    "path,value,error",
    [
        ("account", "real", "账户"),
        ("account", True, "账户"),
        ("price_basis", "qfq", "未复权"),
        ("opening.cash", -1, "现金"),
        ("opening.positions", None, "对象"),
        ("opening.positions.sh600000.close", 0, "收盘价"),
        ("opening.positions.sh600000.quantity", 1.2, "正整数"),
        ("days", [], "估值日"),
        ("days.0.date", "2025-12-01", "重复"),
        ("days.1.date", "2025-12-01", "倒序"),
        ("days.1.date", "20251203", "格式"),
        ("days.2.date", "2025-12-05", "未来"),
        ("days.1.date", "2025-11-30", "周末"),
        ("days.2.closes", {"sh600000": 9}, "sz000001"),
        ("days.2.closes.sh600000", None, "收盘价"),
        ("days.1.closes.sz000001", 0, "收盘价"),
        ("days.1.closes.sz000001", -1, "收盘价"),
        ("days.1.closes.sz000001", float("nan"), "收盘价"),
        ("days.1.events", None, "数组"),
        ("days.1.events.1.id", "D1", "重复"),
        ("days.0.events.0.id", " ", "编号"),
        ("days.1.events.1.quantity", 101, "卖超"),
        ("days.1.events.1.code", "sz000002", "卖超"),
        ("days.1.events.2.code", "sz000002", "对应持仓"),
        ("days.0.events.0.amount", 0, "正数"),
        ("days.0.events.1.price", -1, "正数"),
        ("days.0.events.1.price", 0.00001, "精度"),
        ("days.0.events.1.price", 10**100, "范围"),
        ("days.0.events.1.quantity", False, "正整数"),
        ("days.0.events.1.quantity", 400, "现金不足"),
        ("days.0.events.1.type", "split", "事件类型"),
        ("days.0.events.1.code", "sh002001", "市场不符"),
        ("days.0.events.1.code", "sh6000", "代码"),
        ("days.1.events.0.amount", 1500, "现金不足"),
        ("days.0.events.1.fee", -1, "非负数"),
        ("days.0.events.1.tax", True, "数字"),
        ("days.0.events.1.fee", float("inf"), "数字"),
        ("days.0.events.1.tax", "0", "数字"),
        ("non_trading_days", ["2025-12-02"], "冲突"),
        ("non_trading_days", ["2025-11-28"], "区间外"),
        ("non_trading_days", ["2025-11-28"] * 2, "重复"),
        ("days.0.events.1.account", "real", "不支持的字段"),
        ("days.1.closes.000001", 4.94, "证券代码重复"),
    ],
)
def test_reject_invalid_input(data, replay, path, value, error):
    *parents, key = path.split(".")
    item = data
    for part in parents:
        item = item[int(part) if isinstance(item, list) else part]
    item[key] = value
    with pytest.raises(ValueError, match=error):
        replay(data)


@pytest.mark.parametrize("key", ["id", "fee", "tax", "price", "quantity", "code"])
def test_never_fill_missing_trade_fields(data, replay, key):
    del data["days"][0]["events"][1][key]
    with pytest.raises(ValueError, match=key):
        replay(data)


def test_no_implicit_evidence(data, replay):
    with pytest.raises(ValueError, match="缺少字段"):
        replay({"records": [data["days"][1]["events"][1]]})
    with pytest.raises(ValueError, match="缺少字段"):
        replay(dict(data, opening={"date": "2025-12-01", "cash": 1000}))
    del data["days"][2]["events"]
    with pytest.raises(ValueError, match="events"):
        replay(data)


def test_flow_order_and_zero_base(data, replay):
    data["days"][0]["events"].reverse()
    with pytest.raises(ValueError, match="日初"):
        replay(data)
    data["opening"]["positions"] = {}
    withdrawal = data["days"][1]["events"][0]
    withdrawal["amount"] = 1000
    data["days"][0].update(events=[withdrawal], closes={})
    with pytest.raises(ValueError, match="基数"):
        replay(data)


def test_before_market_close_rejects_today(monkeypatch):
    monkeypatch.setattr(nav, "market_now", lambda: datetime(2025, 12, 4, 14, 59))
    with pytest.raises(ValueError, match="未来"):
        nav.nav_review(FIXTURE, virtual=True)


def _parse(*argv):
    parser = create_parser(description="离线测试")
    nav.register_nav(parser.add_subparsers(dest="command"))
    args = parser.parse_args(argv)
    assert args.func is nav.run_nav
    return args


@pytest.mark.parametrize("argv", [("-j", "nav", "--virtual"), ("nav", "-j", "--virtual"), ("nav", "--virtual", "-j")])
def test_cli_json_flag_placement(argv, capsys):
    args = _parse(*argv, "--input", str(FIXTURE))
    args.func(args)
    assert json.loads(capsys.readouterr().out)["summary"]["final_nav"] == 1.0192


@pytest.mark.parametrize("virtual", [False, True])
def test_cli_rejects_other_account(data, tmp_path, capsys, virtual):
    data["account"] = "real" if virtual else "virtual"
    path = tmp_path / "history.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    flags = ["--virtual"] if virtual else []
    with pytest.raises(SystemExit) as failure:
        nav.run_nav(_parse("nav", "--input", str(path), "-j", *flags))
    assert failure.value.code == 2
    result = json.loads(capsys.readouterr().out)
    assert "账户类型与命令不符" in result["error"]
    assert "daily" not in result


def test_cli_text(capsys):
    nav.run_nav(_parse("nav", "--input", str(FIXTURE), "--virtual"))
    output = capsys.readouterr().out
    assert output.startswith("> 数据完整性")
    for label in ("日初", "2025-12-04", "分红", "税费", "1.01920000", "最大回撤 6.6667%", "不构成投资建议"):
        assert label in output


def test_cli_rejects_entire_curve(data, tmp_path, capsys):
    path = tmp_path / "history.json"
    data["days"][-1]["closes"] = {}
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(SystemExit) as failure:
        nav.run_nav(_parse("nav", "--input", str(path), "--virtual", "-j"))
    assert failure.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert "daily" not in out and "缺少持仓" in out["error"]
    with pytest.raises(SystemExit):
        _parse("nav")


def test_duplicate_json_keys_and_unreadable_input(tmp_path):
    path = tmp_path / "history.json"
    with pytest.raises(ValueError, match="本地 JSON"):
        nav.nav_review(path)
    path.write_text('{"cash": 1, "cash": 2}', encoding="utf-8")
    with pytest.raises(ValueError, match="重复"):
        nav.nav_review(path)
    path.write_text("{", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        nav.nav_review(path)
