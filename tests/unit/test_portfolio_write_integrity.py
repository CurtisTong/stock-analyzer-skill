"""用隔离文件和交错写入检验持仓、撤销快照及交易流水。"""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from portfolio.manager import PortfolioManager
from portfolio.trade_log import TradeLog

CODE = "sh600001"
OTHER = "sh600002"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.delenv("STOCK_LOCK_DIR", raising=False)
    monkeypatch.setattr("portfolio.manager.data_dir", lambda: tmp_path)
    monkeypatch.setattr("data.get_quotes", lambda *args, **kwargs: pytest.fail("不得拉取行情"))


@pytest.fixture
def pm(tmp_path):
    path = tmp_path / "portfolio.json"
    path.write_text(json.dumps({"version": 2, "positions": [], "watchlist": []}))
    manager = PortfolioManager(str(path))
    manager.add_position(CODE, "测试", 10, 100)
    return manager


def test_undo_uses_latest_committed_snapshot(pm):
    stale = PortfolioManager(pm.data_path)
    pm.update_position(CODE, cost=12)
    stale.add_position(CODE, "测试", 14, 100)
    last = stale.oplog_history()[-1]
    assert (last["cost_before"], last["cost_after"]) == (12, 13)
    assert stale.undo()["restored"]
    assert stale.get_position(CODE) == pm.get_position(CODE)


def test_concurrent_adds_undo_one_at_a_time(pm):
    writers = [PortfolioManager(pm.data_path) for _ in range(4)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda writer: writer.add_position(CODE, "测试", 10, 1), writers))
    pm.reload()
    assert pm.get_position(CODE)["quantity"] == 104
    for expected in (103, 102, 101, 100):
        assert pm.undo()["restored"]
        assert pm.get_position(CODE)["quantity"] == expected


def test_failed_or_missing_change_has_no_undo_entry(pm, monkeypatch):
    history = pm.oplog_history()
    assert not pm.remove_position(OTHER, sell_price=10)
    assert pm.oplog_history() == history

    def fail(*args):
        raise OSError("模拟写入失败")

    monkeypatch.setattr("portfolio.manager._raw_write", fail)
    with pytest.raises(OSError):
        pm.remove_position(CODE, sell_price=9)
    assert pm.get_position(CODE)["quantity"] == 100
    assert pm.oplog_history() == history
    assert not pm.trade_log().query()


def test_atomic_update_supports_documented_inplace_callback(pm):
    pm.atomic_update(lambda data: data["watchlist"].append({"code": OTHER}))
    assert PortfolioManager(pm.data_path).get_watch(OTHER) == {"code": OTHER}


@pytest.mark.parametrize(
    "result",
    [
        [],
        "bad",
        {"positions": None},
        {"positions": [], "watchlist": [], "total_assets": float("inf")},
        {"positions": [{"code": CODE, "quantity": 0.5}], "watchlist": []},
    ],
)
def test_invalid_update_keeps_disk_and_memory(pm, result):
    before = pm.to_dict()
    with pytest.raises(ValueError):
        pm.atomic_update(lambda data: result)
    assert pm.to_dict() == PortfolioManager(pm.data_path).to_dict() == before


def test_invalid_undo_snapshot_is_not_applied(pm):
    pm._oplog().push("update_position", snapshot_before={"positions": None})
    before = pm.to_dict()
    assert pm.undo() is None
    assert pm.to_dict() == PortfolioManager(pm.data_path).to_dict() == before


def test_failed_write_keeps_undo_and_pending_trades_for_retry(pm, monkeypatch):
    def fail(*args):
        raise OSError("模拟写入失败")

    log = pm.trade_log()
    log.record(CODE, quantity=1, auto_save=False)
    with monkeypatch.context() as patch:
        patch.setattr("portfolio.manager._raw_write", fail)
        patch.setattr("portfolio.trade_log._raw_write", fail)
        assert pm.undo() is None
        with pytest.raises(OSError):
            log.record(OTHER, quantity=2)
        assert [r["quantity"] for r in log.query()] == [1]
    assert pm.undo()["restored"]
    log.record(OTHER, quantity=2)
    log.save()
    assert [r["quantity"] for r in pm.trade_log().query()] == [2, 1]


def test_deferred_save_uses_empty_account_and_publishes_once(tmp_path):
    example = {"version": 2, "positions": [{"code": OTHER, "cost": 10, "quantity": 1}], "watchlist": []}
    (tmp_path / "portfolio_example.json").write_text(json.dumps(example))
    pm = PortfolioManager()
    pm.save()
    assert not Path(pm.data_path).exists()
    pm.add_position(CODE, "测试", 10, 100, auto_save=False)
    pm.reduce_position(CODE, 20, sell_price=11, auto_save=False)
    assert not pm.oplog_history()
    assert not pm.trade_log().query()
    pm.save()
    pm.save()
    saved = PortfolioManager(pm.data_path)
    assert saved.export_codes() == [CODE]
    assert saved.get_position(CODE)["quantity"] == 80
    assert len(saved.trade_log().query()) == 1
    assert len(saved.oplog_history()) == 2


def test_stale_batch_does_not_erase_another_writer(pm):
    batch = PortfolioManager(pm.data_path)
    batch.remove_position(CODE, sell_price=8, auto_save=False)
    pm.add_watch(OTHER)
    with pytest.raises(ValueError, match="重新加载"):
        batch.save()
    assert not pm.trade_log().query()
    assert PortfolioManager(pm.data_path).to_dict() == pm.to_dict()
    batch.reload()
    batch.save()
    assert not batch.trade_log().query()


@pytest.mark.parametrize(
    "method,args,fields",
    [
        ("add_position", (OTHER, "测试", float("nan"), 100), {}),
        ("add_position", (OTHER, "测试", 1, True), {}),
        ("update_position", (CODE,), {"quantity": None}),
        ("update_position", (CODE,), {"cost": float("inf")}),
        ("reduce_position", (CODE, 0.5), {"sell_price": 10}),
        ("reduce_position", (CODE, 10), {"sell_price": -10}),
        ("remove_position", (CODE,), {"sell_price": float("nan")}),
        ("add_watch", (OTHER,), {"target_buy": True}),
        ("add_watch", (OTHER,), {"target_sell": float("inf")}),
    ],
)
def test_invalid_input_has_no_side_effects(pm, method, args, fields):
    before = pm.to_dict()
    history = pm.oplog_history()
    with pytest.raises(ValueError):
        getattr(pm, method)(*args, **fields)
    assert pm.to_dict() == PortfolioManager(pm.data_path).to_dict() == before
    assert pm.oplog_history() == history
    assert not pm.trade_log().query()


@pytest.mark.parametrize("auto_save", [False, True])
def test_batch_log_appends_only_pending_trades(tmp_path, auto_save):
    path = tmp_path / "trade_log.json"
    batch = TradeLog(path)
    batch.record(CODE, quantity=1, auto_save=False)
    TradeLog(path).record(OTHER, quantity=2)
    batch.record(CODE, quantity=3, auto_save=auto_save)
    batch.save()
    batch.save()
    assert [r["quantity"] for r in TradeLog(path).query()] == [3, 1, 2]


def test_corrupt_log_cannot_be_replaced_by_new_trade(tmp_path):
    path = tmp_path / "trade_log.json"
    log = TradeLog(path)
    broken = b'{"records":[{"code":"sh600001"}'
    path.write_bytes(broken)
    with pytest.raises(ValueError):
        log.record(OTHER, quantity=1)
    assert path.read_bytes() == broken
    assert not log.query()


@pytest.mark.parametrize("fields", [{"cost": float("nan")}, {"quantity": 1.5}, {"sell_price": -1}])
def test_trade_log_rejects_invalid_numbers(tmp_path, fields):
    path = tmp_path / "trade_log.json"
    log = TradeLog(path)
    with pytest.raises(ValueError):
        log.record(CODE, **fields)
    assert not log.query()
    assert not path.exists()
