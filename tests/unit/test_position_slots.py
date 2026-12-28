"""09:30 gap_check / 14:30 tail_decision / 15:10 stop_review 离线单测。

全部注入假持仓、假行情、临时条件单与假宽度，不读真实 portfolio.json、不触网。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from dev import gap_check, stop_review, tail_decision
from dev.position_slot import (
    COST_DISCIPLINE_PCT,
    DataNotReady,
    STOP_LOSS_REF_PCT,
    collect_snapshot,
    gap_alerts,
    load_conditional_orders,
    stop_rows,
    tail_alerts,
)
from portfolio.quotes import QuoteSnapshot


class FakeManager:
    def __init__(self, positions, watchlist=(), *, is_example=False, is_virtual=False):
        self._positions = list(positions)
        self._watchlist = list(watchlist)
        self.is_example = is_example
        self.is_virtual = is_virtual

    def get_positions(self):
        return self._positions

    def get_watchlist(self):
        return self._watchlist


def _position(**overrides):
    row = {
        "code": "sh600989",
        "name": "宝丰能源",
        "cost": 20.0,
        "quantity": 2500,
        "buy_date": "2026-12-20",
        "tags": [],
    }
    row.update(overrides)
    return row


def _quote(
    code="sh600989",
    name="宝丰能源",
    *,
    price=18.2,
    prev_close=20.0,
    open_price=19.0,
    change_pct=-9.0,
    fetch_time="2026-12-20T09:30:00",
):
    return {
        "code": code,
        "name": name,
        "price": price,
        "prev_close": prev_close,
        "open": open_price,
        "change_pct": change_pct,
        "source": "test",
        "fetch_time": fetch_time,
    }


def _quotes_fn(rows):
    def fn(codes):
        return QuoteSnapshot([row for row in rows if row["code"] in codes], list(codes))

    return fn


@pytest.fixture
def fake_breadth():
    return lambda: {
        "up_count": 1800,
        "down_count": 3200,
        "limit_up_count": 45,
        "limit_down_count": 12,
    }


def test_load_conditional_orders_missing_and_valid_and_invalid(tmp_path: Path):
    assert load_conditional_orders(tmp_path / "absent.json") == ([], "")
    valid = tmp_path / "orders.json"
    valid.write_text(
        json.dumps(
            {
                "version": 1,
                "orders": [
                    {"id": "o1", "code": "sh600989", "side": "sell", "trigger": "lte", "price": 18.5, "qty": 500}
                ],
            }
        ),
        encoding="utf-8",
    )
    orders, error = load_conditional_orders(valid)
    assert error == "" and orders[0]["id"] == "o1" and orders[0]["trigger"] == "lte"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"orders": [{"code": "sh600989", "trigger": "eq", "price": 18.5}]}), encoding="utf-8")
    orders, error = load_conditional_orders(bad)
    assert orders == [] and "trigger 非法" in error


def test_collect_snapshot_refuses_example_portfolio():
    manager = FakeManager([_position()], is_example=True)
    with pytest.raises(DataNotReady, match="示例持仓"):
        collect_snapshot(manager_factory=lambda: manager, quotes_fn=_quotes_fn([_quote()]))


def test_gap_check_capture_writes_alerts_orders_and_breadth(tmp_path: Path, freeze_time, fake_breadth):
    freeze_time("2026-12-20 09:30:00")
    orders = tmp_path / "orders.json"
    orders.write_text(
        json.dumps(
            {"orders": [{"id": "o1", "code": "sh600989", "side": "sell", "trigger": "lte", "price": 18.5, "qty": 500}]}
        ),
        encoding="utf-8",
    )
    manager = FakeManager(
        [_position()],
        [{"code": "sz000001", "name": "平安银行", "target_buy": 10.0, "target_sell": 15.0}],
    )
    quotes = _quotes_fn(
        [
            _quote(),
            _quote("sz000001", "平安银行", price=9.8, prev_close=10.0, open_price=10.0, change_pct=-2.0),
        ]
    )
    out_json = tmp_path / "gap.json"
    out_md = tmp_path / "gap.md"
    record = gap_check.capture(
        out_json,
        out_md,
        manager_factory=lambda: manager,
        quotes_fn=quotes,
        orders_path=orders,
        breadth_fn=fake_breadth,
        now=datetime(2026, 12, 20, 9, 30),
    )
    assert record["slot"] == "gap_check" and record["slot_at"] == "09:30"
    assert record["positions"][0]["gap_pct"] == -5.0
    assert record["positions"][0]["pnl_pct"] == -9.0
    kinds = {item["kind"] for item in record["alerts"]}
    assert {"gap", "stop_loss", "watch_buy", "order"} <= kinds
    assert record["conditional_orders_status"] == "ok"
    assert record["breadth"]["up_count"] == 1800
    assert json.loads(out_json.read_text(encoding="utf-8"))["markdown"] == record["markdown"]
    markdown = out_md.read_text(encoding="utf-8")
    assert markdown.startswith("> 数据完整性：ok")
    assert "09:30 跳空检查" in markdown and "不构成投资建议" in markdown
    assert "不自动下单" in markdown
    assert "\n|---|\n" not in markdown


def test_gap_check_orders_error_is_disclosed(tmp_path: Path, freeze_time, fake_breadth):
    freeze_time("2026-12-20 09:30:00")
    bad_orders = tmp_path / "bad.json"
    bad_orders.write_text("{not-json", encoding="utf-8")
    manager = FakeManager([_position()])
    record = gap_check.capture(
        tmp_path / "g.json",
        tmp_path / "g.md",
        manager_factory=lambda: manager,
        quotes_fn=_quotes_fn([_quote()]),
        orders_path=bad_orders,
        breadth_fn=fake_breadth,
        now=datetime(2026, 12, 20, 9, 30),
    )
    assert record["conditional_orders_status"] == "error"
    assert "解析失败" in record["conditional_orders_error"]
    assert "配置错误" in record["markdown"]


def test_gap_check_main_data_not_ready_returns_2(monkeypatch, capsys):
    monkeypatch.setattr(gap_check, "capture", lambda *a, **k: (_ for _ in ()).throw(DataNotReady("无行情")))
    assert gap_check.main(["--output-json", "/tmp/x.json", "--output-md", "/tmp/x.md"]) == 2
    assert "DATA-NOT-READY gap_check: 无行情" in capsys.readouterr().out


def test_position_slots_never_push_content(monkeypatch, tmp_path, capsys):
    """持仓类槽位约定「不发群」：即使配置内容 webhook 也不得外发。"""
    from dev import webhook

    sent = []
    monkeypatch.setenv(webhook.CONTENT_WEBHOOK_ENV, "https://example.invalid/content")
    monkeypatch.setattr(webhook, "push_content", lambda *a, **k: sent.append((a, k)) or True)
    monkeypatch.setattr(webhook, "send_text_webhook", lambda *a, **k: sent.append((a, k)) or True)

    base = {
        "target_date": "2026-12-20",
        "positions": [],
        "alerts": [],
        "conditional_orders_status": "not_configured",
        "markdown": "正文",
        "summary": {"positions": 0, "stop_loss": 0, "cost_discipline": 0},
    }
    monkeypatch.setattr(gap_check, "capture", lambda *a, **k: dict(base))
    monkeypatch.setattr(tail_decision, "capture", lambda *a, **k: dict(base))
    monkeypatch.setattr(stop_review, "capture", lambda *a, **k: dict(base))

    for module in (gap_check, tail_decision, stop_review):
        assert module.main(["--output-json", str(tmp_path / "o.json"), "--output-md", str(tmp_path / "o.md")]) == 0
    assert sent == []
    assert capsys.readouterr().out.count("ok date=2026-12-20") == 3


def test_tail_decision_and_stop_review_use_same_cost_lines(tmp_path: Path, freeze_time, fake_breadth):
    freeze_time("2026-12-20 14:30:00")
    manager = FakeManager([_position()])
    quotes = _quotes_fn(
        [_quote(price=18.0, prev_close=19.0, open_price=19.0, change_pct=-5.26, fetch_time="2026-12-20T14:30:00")]
    )
    tail = tail_decision.capture(
        tmp_path / "tail.json",
        tmp_path / "tail.md",
        manager_factory=lambda: manager,
        quotes_fn=quotes,
        orders_path=tmp_path / "absent.json",
        breadth_fn=fake_breadth,
        now=datetime(2026, 12, 20, 14, 30),
    )
    assert tail["slot"] == "tail_decision" and tail["slot_at"] == "14:30"
    tail_kinds = {item["kind"] for item in tail["alerts"]}
    assert {"intraday_move", "stop_loss", "near_stop"} <= tail_kinds
    assert "条件单：未配置" in tail["markdown"]

    freeze_time("2026-12-20 15:10:00")
    quotes_after_close = _quotes_fn(
        [_quote(price=18.0, prev_close=19.0, open_price=19.0, change_pct=-5.26, fetch_time="2026-12-20T15:10:00")]
    )
    review = stop_review.capture(
        tmp_path / "stop.json",
        tmp_path / "stop.md",
        manager_factory=lambda: manager,
        quotes_fn=quotes_after_close,
        orders_path=tmp_path / "absent.json",
        now=datetime(2026, 12, 20, 15, 10),
    )
    assert review["slot"] == "stop_review" and review["slot_at"] == "15:10"
    assert review["summary"]["positions"] == 1 and review["summary"]["stop_loss"] == 1
    assert review["positions"][0]["status"] == "stop_loss"
    assert "15:10 止损复核" in review["markdown"]


def test_stop_review_cost_discipline_and_missing_quote(tmp_path: Path, freeze_time):
    freeze_time("2026-12-20 15:10:00")
    positions = [_position(), _position(code="sz000001", name="平安银行", cost=10.0, quantity=1000)]
    quotes = _quotes_fn(
        [_quote(price=19.0, prev_close=20.0, open_price=20.0, change_pct=-5.0, fetch_time="2026-12-20T15:10:00")]
    )
    manager = FakeManager(positions)
    review = stop_review.capture(
        tmp_path / "stop.json",
        tmp_path / "stop.md",
        manager_factory=lambda: manager,
        quotes_fn=quotes,
        orders_path=tmp_path / "absent.json",
        now=datetime(2026, 12, 20, 15, 10),
    )
    statuses = {row["code"]: row["status"] for row in review["positions"]}
    assert statuses["sh600989"] == "cost_discipline"
    assert statuses["sz000001"] == "quote_missing"
    assert review["summary"]["quote_missing"] == 1
    assert review["data_quality"]["conclusions_allowed"] is False


def test_conditional_orders_trigger_and_watchlist_targets(tmp_path: Path, freeze_time):
    freeze_time("2026-12-20 09:30:00")
    orders = tmp_path / "orders.json"
    orders.write_text(
        json.dumps(
            {
                "orders": [
                    {"id": "buy1", "code": "sz000001", "side": "buy", "trigger": "gte", "price": 9.5},
                    {"id": "sell1", "code": "sh600989", "side": "sell", "trigger": "lte", "price": 18.5},
                ]
            }
        ),
        encoding="utf-8",
    )
    manager = FakeManager(
        [_position()],
        [{"code": "sz000001", "name": "平安银行", "target_buy": 10.0, "target_sell": 15.0}],
    )
    quotes = _quotes_fn(
        [
            _quote(price=18.2),
            _quote("sz000001", "平安银行", price=9.8, prev_close=10.0, open_price=10.0, change_pct=-2.0),
        ]
    )
    snapshot = collect_snapshot(manager_factory=lambda: manager, quotes_fn=quotes, orders_path=orders)
    triggered = {order["id"] for order in snapshot["triggered_orders"]}
    assert triggered == {"buy1", "sell1"}
    assert len(gap_alerts(snapshot)) >= 2
    assert len(tail_alerts(snapshot)) >= 2
    rows, alerts = stop_rows(snapshot)
    assert rows and alerts
    assert COST_DISCIPLINE_PCT == -5.0 and STOP_LOSS_REF_PCT == -8.0
