"""`scripts/dev/scheduled_task.py` 与 `data.config.is_trading_day` 的离线单测。

全部用 tmp_path + 注入 now，不触网、不依赖系统时钟与真实调度。
"""

from __future__ import annotations

import json
from datetime import date, datetime, time as dtime
from pathlib import Path

import pytest

from data.config import is_trading_day
from dev import scheduled_task as st


def _task(**kwargs) -> st.Task:
    base = {
        "name": "demo",
        "at": "15:05",
        "command": None,
        "deadline": "19:00",
        "require_data_date": False,
        "backfill_at": None,
    }
    base.update(kwargs)
    return st.Task(**base)


def _at(day: str, hh: int, mm: int) -> datetime:
    return datetime.combine(date.fromisoformat(day), dtime(hh, mm))


# ---------- is_trading_day ----------


def test_weekend_is_not_trading_day():
    assert is_trading_day(date(2026, 11, 21)) is False  # 周六
    assert is_trading_day(date(2026, 11, 22)) is False  # 周日


def test_weekday_is_trading_day():
    assert is_trading_day(date(2026, 11, 20)) is True  # 周五


def test_holiday_is_not_trading_day():
    assert is_trading_day(date(2026, 10, 1)) is False  # 国庆


@pytest.mark.parametrize(
    "hour,minute,open_now",
    [(8, 45, False), (9, 0, False), (10, 0, True), (12, 0, False), (15, 5, False)],
)
def test_is_trading_day_is_not_is_trading_hours(freeze_time, hour, minute, open_now):
    """同一交易日内，盘前、午休和收盘后都不在交易时段。"""
    from data.config import is_trading_hours

    now = _at("2026-11-20", hour, minute)
    freeze_time(now.strftime("%Y-%m-%d %H:%M:%S"))
    assert is_trading_day(now.date()) is True
    assert is_trading_hours() is open_now


# ---------- 幂等键与状态 ----------


def test_task_key_is_stable_and_colon_free():
    task = _task()
    key = st.task_key(date(2026, 11, 20), task)
    assert key == "2026-11-20__demo__1505"
    assert ":" not in key


def test_state_roundtrip(tmp_path: Path):
    key = "k1"
    assert st.read_state(tmp_path, key) == {}
    st.write_state(tmp_path, key, {"status": "ok", "exit": 0})
    assert st.read_state(tmp_path, key)["status"] == "ok"
    assert st.is_done(st.read_state(tmp_path, key)) is True


def test_corrupted_state_is_treated_as_empty(tmp_path: Path):
    (tmp_path / "k1.json").write_text("{not json", encoding="utf-8")
    assert st.read_state(tmp_path, "k1") == {}


# ---------- 单实例锁 ----------


def test_lock_is_exclusive(tmp_path: Path):
    task = _task()
    with st.task_lock(tmp_path, task) as first:
        assert first is True
        with st.task_lock(tmp_path, task) as second:
            assert second is False, "同一任务不能并发跑两个实例"


def test_lock_released_after_use(tmp_path: Path):
    task = _task()
    with st.task_lock(tmp_path, task) as acquired:
        assert acquired is True
    with st.task_lock(tmp_path, task) as acquired_again:
        assert acquired_again is True


# ---------- decide：什么情况下该跑 ----------


def test_decide_skips_on_non_trading_day():
    task = _task()
    assert st.decide(task, _at("2026-11-21", 15, 10), {}, trading=False) == ("skip_not_trading_day")


def test_decide_skips_before_slot():
    task = _task()
    assert st.decide(task, _at("2026-11-20", 15, 0), {}, trading=True) == "skip_not_due"


def test_decide_runs_after_slot():
    task = _task()
    assert st.decide(task, _at("2026-11-20", 15, 10), {}, trading=True) == "run"


def test_decide_skips_when_done():
    task = _task()
    state = {"status": "ok", "started_at": "2026-11-20T15:05:00"}
    assert st.decide(task, _at("2026-11-20", 16, 0), state, trading=True) == "skip_done"


def test_decide_alerts_only_when_never_started():
    """19:00 判的是「仍未开始跑」——18:50 开跑、19:25 结束是正常的，不能误报。"""
    task = _task()
    late = _at("2026-11-20", 19, 5)
    assert st.decide(task, late, {}, trading=True) == "alert_not_started"
    running = {"status": "running", "started_at": "2026-11-20T18:50:00"}
    assert st.decide(task, late, running, trading=True) == "skip_running"


# ---------- run_task：幂等、dry-run、数据未就绪 ----------


def test_run_task_marks_done_and_is_idempotent(tmp_path: Path, capsys):
    task = _task()
    now = _at("2026-11-20", 15, 10)

    assert st.run_task(task, now, tmp_path) == st.EXIT_OK
    key = st.task_key(now.date(), task)
    assert st.read_state(tmp_path, key)["status"] == "ok"

    # 第二次直接跳过，不重复执行
    assert st.run_task(task, now, tmp_path) == st.EXIT_OK
    assert "已完成" in capsys.readouterr().out


def test_dry_run_does_not_mark_done(tmp_path: Path):
    task = _task()
    now = _at("2026-11-20", 15, 10)
    assert st.run_task(task, now, tmp_path, dry_run=True) == st.EXIT_OK
    assert st.read_state(tmp_path, st.task_key(now.date(), task)) == {}


def test_data_not_ready_does_not_mark_done(tmp_path: Path, monkeypatch):
    task = _task(require_data_date=True, canaries=("sh601857",))
    now = _at("2026-11-20", 18, 0)
    monkeypatch.setattr(st, "probe_data_date", lambda codes: {c: "2026-11-19" for c in codes})

    assert st.run_task(task, now, tmp_path) == st.EXIT_DATA_NOT_READY
    state = st.read_state(tmp_path, st.task_key(now.date(), task))
    assert state["status"] == "data_not_ready"
    assert st.is_done(state) is False, "未就绪不能写完成标记，否则重试逻辑失效"


def test_data_ready_runs_command(tmp_path: Path, monkeypatch):
    task = _task(
        require_data_date=True,
        canaries=("sh601857",),
        command=("true",),
    )
    now = _at("2026-11-20", 18, 0)
    monkeypatch.setattr(st, "probe_data_date", lambda codes: {c: "2026-11-20" for c in codes})

    assert st.run_task(task, now, tmp_path) == st.EXIT_OK
    assert st.is_done(st.read_state(tmp_path, st.task_key(now.date(), task)))


def test_failed_command_records_failure_and_retries(tmp_path: Path):
    task = _task(command=("false",))
    now = _at("2026-11-20", 16, 0)

    assert st.run_task(task, now, tmp_path) == 1
    key = st.task_key(now.date(), task)
    state = st.read_state(tmp_path, key)
    assert state["status"] == "failed"
    assert st.decide(task, _at("2026-11-20", 16, 5), state, trading=True) == "run"


# ---------- tick：整轮心跳 ----------


def test_tick_without_tasks_is_noop(tmp_path: Path):
    assert st.tick(_at("2026-11-20", 15, 5), (), tmp_path) == st.EXIT_OK


def test_tick_runs_due_task_once(tmp_path: Path):
    task = _task()
    now = _at("2026-11-20", 15, 10)

    assert st.tick(now, (task,), tmp_path) == st.EXIT_OK
    assert st.is_done(st.read_state(tmp_path, st.task_key(now.date(), task)))

    # 心跳再来一次（launchd 每 5 分钟）：幂等跳过
    before = st.state_path(tmp_path, st.task_key(now.date(), task)).stat().st_mtime
    assert st.tick(_at("2026-11-20", 15, 15), (task,), tmp_path) == st.EXIT_OK
    after = st.state_path(tmp_path, st.task_key(now.date(), task)).stat().st_mtime
    assert before == after


def test_tick_skips_on_non_trading_day(tmp_path: Path, capsys):
    task = _task()
    assert st.tick(_at("2026-11-21", 15, 10), (task,), tmp_path) == st.EXIT_OK
    assert "非交易日" in capsys.readouterr().out
    assert st.read_state(tmp_path, st.task_key(date(2026, 11, 21), task)) == {}


def test_previous_trading_day_skips_weekend():
    assert st.previous_trading_day(date(2026, 11, 23)) == date(2026, 11, 20)


# ---------- main：CLI 行为 ----------


def test_main_unknown_task_fails(tmp_path: Path):
    assert st.main(["--task", "nope", "--state-dir", str(tmp_path)]) == st.EXIT_FAILED


def test_main_list_shows_placeholder(tmp_path: Path, capsys):
    assert st.main(["--list", "--state-dir", str(tmp_path)]) == st.EXIT_OK
    out = capsys.readouterr().out
    assert "trading_day" in out


def test_state_files_are_json(tmp_path: Path):
    task = _task()
    now = _at("2026-11-20", 15, 10)
    st.run_task(task, now, tmp_path)
    payload = json.loads(st.state_path(tmp_path, st.task_key(now.date(), task)).read_text())
    assert payload["task"] == "demo"
    assert payload["slot"] == "15:05"


# ---------- canary 探针必须穿透缓存 ----------


def test_probe_uses_no_cache(monkeypatch):
    """回归：走缓存会拿到旧 K 线，导致「数据未就绪」永远成立、重试到 19:00 也过不去。"""
    import data as data_mod

    seen: list[bool] = []

    class _Bar:
        def to_dict(self):
            return {"day": "2026-11-20"}

    def _fake(code, scale, datalen, use_cache=True):
        seen.append(use_cache)
        return [_Bar()]

    monkeypatch.setattr(data_mod, "get_kline", _fake, raising=False)

    assert st.probe_data_date(("sh601857",)) == {"sh601857": "2026-11-20"}
    assert seen == [False], "canary 探针必须 use_cache=False"


# ---------- 节假日表覆盖（2027 缺失必须能发现） ----------


def test_holiday_table_covers_2026_not_2027():
    from data.config import holiday_table_years, is_holiday_table_covering

    assert 2026 in holiday_table_years()
    assert is_holiday_table_covering(date(2026, 11, 20)) is True
    # 2027 尚未录入：整年会静默把休市日当交易日，必须有告警路径
    assert is_holiday_table_covering(date(2027, 1, 4)) is False


def test_tick_alerts_when_holiday_table_missing_year(tmp_path: Path, capsys):
    st.tick(_at("2027-01-04", 15, 10), (), tmp_path)
    assert "节假日表未覆盖 2027" in capsys.readouterr().out


# ---------- --no-cache 不再是空开关 ----------


def test_kline_no_cache_flag_reaches_fetch(monkeypatch):
    """回归：--no-cache 只在 cli_base 声明、无人消费，加了也照样命中缓存。"""
    import kline

    seen = {}

    def _fake_fetch(symbol, scale, datalen, use_cache=True):
        seen["use_cache"] = use_cache
        # P0-5（2026-11-27）：空结果现在以 exit 1 + JSON 错误对象表达失败，
        # 本用例只验证 --no-cache 是否传到 fetch，故返回一条正常记录走成功路径。
        return [{"day": "2026-11-28", "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1}]

    monkeypatch.setattr(kline, "fetch", _fake_fetch)
    monkeypatch.setattr("sys.argv", ["kline.py", "sh601857", "--no-cache", "-j"])
    kline.main()

    assert seen["use_cache"] is False


def test_kline_empty_result_exits_nonzero_with_json(monkeypatch, capsys):
    """P0-5：K 线为空必须给非 0 退出码 + 合法 JSON，不能 [] + exit 0。"""
    import json as _json

    import kline

    monkeypatch.setattr(kline, "fetch", lambda symbol, scale, datalen, use_cache=True: [])
    monkeypatch.setattr("sys.argv", ["kline.py", "sh999999", "-j"])
    with pytest.raises(SystemExit) as exc:
        kline.main()
    assert exc.value.code == 1
    payload = _json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "no_data"


# ---------- 首版槽位：08:45 盘前 ----------


def test_premarket_slot_is_registered():
    """08:45 盘前探针（DSH owner）+ 15:05 收盘快照（runner owner）。"""
    names = [t.name for t in st.TASKS]
    assert names == ["premarket_probe", "close_snapshot"], f"实际 {names}"
    task = next(t for t in st.TASKS if t.name == "premarket_probe")
    assert task.at == "08:45"
    assert task.command and task.command[0], "命令必须是绝对可执行的解释器"
    assert Path(task.command[0]).is_absolute() or Path("/usr/bin"), "解释器应为绝对路径或 PATH 可解析"
    assert task.backfill_at is None, "盘前探针不做次日兜底"
    assert task.name.endswith("_probe"), "内容权在 DSH，runner 侧只能是探针"
    close_task = next(t for t in st.TASKS if t.name == "close_snapshot")
    assert close_task.at == "15:05"
    assert close_task.probe is False, "内容权移交给 runner 后不再按 probe 抑制"
    assert Path(close_task.command[1]).name == "close_snapshot.py"


def test_premarket_runs_on_trading_day_after_slot(tmp_path: Path):
    task = st.TASKS[0]
    now = _at("2026-11-20", 8, 50)
    assert st.decide(task, now, {}, trading=True) == "run"
    # 08:44 未到点
    assert st.decide(task, _at("2026-11-20", 8, 44), {}, trading=True) == "skip_not_due"


# ---------- stale running：进程被杀后不能永久 skip（review 2026-11-27 §4.10）----------


def test_stale_running_threshold_is_documented_constant():
    """阈值必须是模块常量，便于测试与运维调整；默认 2 小时。"""
    assert st.STALE_RUNNING_THRESHOLD.total_seconds() == 2 * 60 * 60


def test_fresh_running_is_still_skipped():
    task = _task()
    now = _at("2026-11-20", 18, 0)
    fresh = {"status": "running", "started_at": "2026-11-20T17:00:00"}
    assert st.decide(task, now, fresh, trading=True) == "skip_running"


def test_stale_running_is_detected_and_alerted():
    task = _task()
    now = _at("2026-11-20", 18, 0)
    stale = {"status": "running", "started_at": "2026-11-20T15:00:00"}
    assert st.decide(task, now, stale, trading=True) == "alert_stale_running"
    assert st.is_stale_running(stale, now) is True


def test_legacy_running_state_without_started_at_does_not_crash():
    """向后兼容：旧状态文件缺 started_at 不能崩；有 mtime 兜底时仍能判卡死。"""
    task = _task()
    now = _at("2026-11-20", 18, 0)
    legacy = {"status": "running"}
    assert st.decide(task, now, legacy, trading=True) == "skip_running"
    assert st.decide(task, now, legacy, trading=True, mtime=_at("2026-11-20", 10, 0)) == "alert_stale_running"
    # 非法时间字符串同样不能抛异常
    assert st.decide(task, now, {"status": "running", "started_at": "not-a-time"}, trading=True) == "skip_running"


def test_tick_reruns_stale_running_and_records_evidence(tmp_path: Path, capsys):
    task = _task(command=("true",))
    now = _at("2026-11-20", 18, 0)
    key = st.task_key(now.date(), task)
    st.write_state(
        tmp_path,
        key,
        {
            "task": "demo",
            "slot": "15:05",
            "date": "2026-11-20",
            "status": "running",
            "started_at": "2026-11-20T15:05:00",
        },
    )

    assert st.tick(now, (task,), tmp_path) == st.EXIT_OK
    out = capsys.readouterr().out
    assert "ALERT" in out, "卡死的 running 必须告警，不能静默 skip"
    state = st.read_state(tmp_path, key)
    assert st.is_done(state) is True, "重跑成功应恢复为 ok"
    assert state["stale_from"] == "2026-11-20T15:05:00", "应留下被 stale 判定重启的审计证据"


def test_tick_skips_fresh_running_without_alert(tmp_path: Path, capsys):
    task = _task(command=("true",))
    now = _at("2026-11-20", 16, 0)
    key = st.task_key(now.date(), task)
    st.write_state(
        tmp_path,
        key,
        {
            "task": "demo",
            "slot": "15:05",
            "date": "2026-11-20",
            "status": "running",
            "started_at": "2026-11-20T15:05:00",
        },
    )

    assert st.tick(now, (task,), tmp_path) == st.EXIT_OK
    out = capsys.readouterr().out
    assert "正在运行" in out
    assert "ALERT" not in out
    assert st.read_state(tmp_path, key)["status"] == "running"


# ---------- data_not_ready 到 deadline：必须告警并停止重试 ----------


def test_data_not_ready_before_deadline_still_retries():
    task = _task()
    state = {"status": "data_not_ready", "started_at": "2026-11-20T15:06:00"}
    assert st.decide(task, _at("2026-11-20", 18, 55), state, trading=True) == "run"


def test_data_not_ready_past_deadline_alerts_then_stops(tmp_path: Path, capsys):
    task = _task(require_data_date=True, canaries=("sh601857",))
    key = st.task_key(date(2026, 11, 20), task)
    st.write_state(
        tmp_path,
        key,
        {
            "task": "demo",
            "slot": "15:05",
            "date": "2026-11-20",
            "status": "data_not_ready",
            "started_at": "2026-11-20T18:00:00",
        },
    )

    late = _at("2026-11-20", 19, 5)
    assert st.decide(task, late, st.read_state(tmp_path, key), trading=True) == "alert_data_not_ready"

    # 第一次到点：告警 + 落 deadline_missed（非 EXIT_OK，失败信号可见）
    assert st.tick(late, (task,), tmp_path) == st.EXIT_DATA_NOT_READY
    assert "ALERT" in capsys.readouterr().out
    assert st.read_state(tmp_path, key)["status"] == "deadline_missed"

    # 后续心跳：停止重试、不再重复告警
    assert st.tick(_at("2026-11-20", 19, 10), (task,), tmp_path) == st.EXIT_OK
    out = capsys.readouterr().out
    assert "ALERT" not in out
    assert "停止重试" in out
    assert st.read_state(tmp_path, key)["status"] == "deadline_missed"


# ---------- P3：槽位配置化 / 归属规则 / 文档同步 ----------


def test_slots_config_valid_and_tasks_derived():
    slots = st.load_slots()
    names = [s["name"] for s in slots]
    assert names == [
        "overnight_external",
        "backfill_prev_day",
        "premarket_probe",
        "gap_check",
        "tail_decision",
        "close_snapshot",
        "stop_review",
        "screener",
        "backtest",
        "factor_ic",
        "post_review",
    ]
    assert len({s["at"] for s in slots}) == len(slots), "槽位时点必须唯一"
    assert len(set(names)) == len(names), "槽位名必须唯一"
    expected_tasks = [s["name"] for s in slots if s.get("runner_command")]
    assert [t.name for t in st.TASKS] == expected_tasks == ["premarket_probe", "close_snapshot"]
    assert [t.name for t in st.build_tasks(slots)] == expected_tasks


def test_validate_slots_rejects_duplicate_and_invalid_ownership():
    probe = dict(st.SLOTS[2])
    with pytest.raises(ValueError, match="name 重复|时点重复"):
        st.validate_slots([probe, dict(probe)])

    dup_time = dict(probe, name="other_probe")
    with pytest.raises(ValueError, match="时点重复"):
        st.validate_slots([probe, dup_time])

    unowned = dict(st.SLOTS[3], runner_command=["scripts/quote.py"])
    with pytest.raises(ValueError, match="不应配置 runner_command"):
        st.validate_slots([unowned])

    bad_probe = dict(probe, name="premarket")
    with pytest.raises(ValueError, match="_probe"):
        st.validate_slots([bad_probe])

    bad_state = dict(st.SLOTS[3], runner_state="unknown")
    with pytest.raises(ValueError, match="runner_state"):
        st.validate_slots([bad_state])

    bad_deadline = dict(probe, deadline="08:00")
    with pytest.raises(ValueError, match="deadline"):
        st.validate_slots([bad_deadline])

    owner_missing_cmd = dict(st.SLOTS[5], runner_state="owner", runner_command=None)
    with pytest.raises(ValueError, match="owner 槽位必须配置 runner_command"):
        st.validate_slots([owner_missing_cmd])


def test_probe_slots_and_owner_rule():
    """probe 名字必须以 _probe 结尾；owner 必须有命令；未接/机制槽位不得带命令。"""
    for slot in st.SLOTS:
        assert slot["content_owner"].strip(), f"{slot['name']}: 缺内容 owner"
        if slot["runner_state"] == "probe":
            assert slot["name"].endswith("_probe")
            assert slot["runner_command"], "probe 必须有可执行探针命令"
        elif slot["runner_state"] == "owner":
            assert slot["runner_command"], "owner 必须有可执行命令"
        else:
            assert slot.get("runner_command") is None


def test_scheduling_docs_tables_match_config():
    from dev import gen_scheduling_docs as gsd

    assert gsd.check_doc() == []
    text = (gsd.PKG_ROOT / "docs" / "scheduling.md").read_text(encoding="utf-8")
    for slot in st.SLOTS:
        assert f"`{{date}}__{slot['name']}__{slot['at'].replace(':', '')}`" in text


def test_main_slots_lists_all_planned_slots(capsys):
    assert st.main(["--slots"]) == st.EXIT_OK
    out = capsys.readouterr().out
    assert "premarket_probe" in out
    assert "screener" in out
    assert "not_connected" in out
    assert "mechanism" in out


def test_tick_dry_run_with_real_tasks_writes_nothing(tmp_path: Path, capsys):
    """dry-run 只打印，不执行探针命令、不写状态文件。"""
    now = _at("2026-11-20", 8, 50)
    assert st.tick(now, st.TASKS, tmp_path, dry_run=True) == st.EXIT_OK
    out = capsys.readouterr().out
    assert "DRY-RUN premarket_probe" in out
    assert not tmp_path.exists() or not any(tmp_path.iterdir())


# ---------- 次日兜底顺序 / 推送 / 探针静默 ----------


def test_tick_backfills_previous_day_in_window_before_due_tasks(tmp_path: Path, monkeypatch):
    """08:00-08:45 补跑上一交易日未完成槽，且先于当日到期任务串行执行。"""
    event_order: list[tuple[str, str | None]] = []
    real_run_task = st.run_task

    def tracking_run(task, now, state_dir, **kwargs):
        event_order.append((task.name, kwargs.get("target_date").isoformat() if kwargs.get("target_date") else None))
        return real_run_task(task, now, state_dir, **kwargs)

    monkeypatch.setattr(st, "run_task", tracking_run)
    backfill_task = _task(name="demo", at="15:05", backfill_at="08:00", command=("true",))
    due_task = _task(name="morning", at="08:30", command=("true",))
    now = _at("2026-11-20", 8, 35)
    assert st.tick(now, (due_task, backfill_task), tmp_path) == st.EXIT_OK
    assert event_order == [("demo", "2026-11-19"), ("morning", "2026-11-20")]
    prev_key = st.task_key(date(2026, 11, 19), backfill_task)
    assert st.is_done(st.read_state(tmp_path, prev_key))


def test_tick_backfill_window_stops_at_0845(tmp_path: Path, monkeypatch):
    calls = []
    monkeypatch.setattr(st, "run_task", lambda *a, **k: calls.append(a) or st.EXIT_OK)
    task = _task(name="demo", at="15:05", backfill_at="08:00", command=("true",))
    assert st.tick(_at("2026-11-20", 8, 46), (task,), tmp_path) == st.EXIT_OK
    assert calls == [], "08:45 后不再补跑，交给当日槽位"
    assert st.read_state(tmp_path, st.task_key(date(2026, 11, 19), task)) == {}


def test_tick_backfill_runs_once_and_failure_is_not_masked(tmp_path: Path, monkeypatch):
    task = _task(name="demo", at="15:05", backfill_at="08:00", command=("false",))
    assert st.tick(_at("2026-11-20", 8, 10), (task,), tmp_path) == st.EXIT_FAILED
    prev_key = st.task_key(date(2026, 11, 19), task)
    assert st.read_state(tmp_path, prev_key)["status"] == "failed"
    # 失败后再 tick 会重试到 08:45；不会因为当日 skip_not_due 被掩盖成 OK
    assert st.tick(_at("2026-11-20", 8, 15), (task,), tmp_path) == st.EXIT_FAILED


def test_tick_backfill_exports_target_date_env(tmp_path: Path, capfd):
    task = _task(
        name="envdemo",
        at="15:05",
        backfill_at="08:00",
        command=(
            "python3",
            "-c",
            "import os; print('TARGET=' + os.environ.get('TARGET_DATE', ''))",
        ),
    )
    assert st.tick(_at("2026-11-20", 8, 10), (task,), tmp_path) == st.EXIT_OK
    assert "TARGET=2026-11-19" in capfd.readouterr().out


def test_send_webhook_posts_text_json(monkeypatch):
    captured = {}

    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=0):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["ctype"] = req.headers.get("Content-type")
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _Response()

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    assert st._send_webhook("测试告警", "https://example.invalid/hook", timeout=3) is True
    assert captured["url"] == "https://example.invalid/hook"
    assert captured["timeout"] == 3
    assert captured["body"] == {"msgtype": "text", "text": {"content": "测试告警"}}


def test_notify_push_requires_env_and_handles_failure(monkeypatch, capsys):
    sent = []
    monkeypatch.delenv(st.WEBHOOK_ENV, raising=False)
    st._notify("告警A", True)
    assert "未配置" in capsys.readouterr().out
    monkeypatch.setenv(st.WEBHOOK_ENV, "https://example.invalid/hook")
    monkeypatch.setattr(st, "_send_webhook", lambda msg, url: sent.append((msg, url)) or True)
    st._notify("告警B", True)
    assert sent == [("告警B", "https://example.invalid/hook")]
    out = capsys.readouterr().out
    assert "ALERT 告警B" in out and "push 已发送" in out
    monkeypatch.setattr(st, "_send_webhook", lambda msg, url: False)
    st._notify("告警C", True)
    assert "push 发送失败" in capsys.readouterr().out


def test_probe_never_sends_webhook_even_with_push(tmp_path: Path, monkeypatch, capsys):
    sent = []
    monkeypatch.setenv(st.WEBHOOK_ENV, "https://example.invalid/hook")
    monkeypatch.setattr(st, "_send_webhook", lambda msg, url: sent.append(msg) or True)
    probe_task = _task(name="demo_probe", at="15:05", command=("false",), probe=True)
    assert st.tick(_at("2026-11-20", 16, 0), (probe_task,), tmp_path, push=True) == st.EXIT_FAILED
    assert sent == [], "探针强制关闭外部推送"
    out = capsys.readouterr().out
    assert "ALERT" in out and "push 已发送" not in out


# ---------- close_snapshot：15:05 合并快照落盘 ----------


def test_close_snapshot_capture_writes_atomic_payload(tmp_path: Path):
    from dev import close_snapshot as cs

    captured = {}

    def fake_analyze(fetch_portfolio=True):
        captured["fetch_portfolio"] = fetch_portfolio
        return {"as_of": "2026-12-19T15:05:00", "regime": "sideways", "data_quality": {"degraded_fields": []}}

    out = tmp_path / "close_snapshot.json"
    record = cs.capture_snapshot(out, analyze_fn=fake_analyze, now=datetime(2026, 12, 19, 15, 5))
    assert captured["fetch_portfolio"] is False
    assert record["slot"] == "close_snapshot"
    assert record["slot_at"] == "15:05"
    assert record["captured_at"] == "2026-12-19T15:05:00"
    stored = json.loads(out.read_text(encoding="utf-8"))
    assert stored == record
    assert not out.with_suffix(".json.tmp").exists()


def test_close_snapshot_main_handles_failure(tmp_path: Path, monkeypatch, capsys):
    from dev import close_snapshot as cs

    def boom(*args, **kwargs):
        raise RuntimeError("数据源异常")

    monkeypatch.setattr(cs, "capture_snapshot", boom)
    assert cs.main(["--output", str(tmp_path / "x.json")]) == 3
    captured = capsys.readouterr()
    assert "close_snapshot 失败" in captured.err
