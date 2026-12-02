"""screener JSON 输出契约版本参数（决策 A1 方案 C）回归测试。

背景（决策 A1 选方案 C）：``screener -j`` 默认输出**裸数组**（``jq '.[]'`` 兼容），
``--json-envelope`` 可选输出 ``{rows, data_quality, disclaimer}`` 信封。方案 C
新增契约版本参数 ``--json-contract append|envelope``（默认 ``append``=现状），
为 v2 翻转默认留灰度路径；``--json-envelope`` 保留为等价简写
（= ``--json-contract envelope``），二者同时出现且矛盾时报参数错误（exit 2）。

测试策略（全部离线）：
- monkeypatch ``screener.run_screening`` 返回固定 rows / halted，直接调
  ``screener._run_main(args, parser)`` + capsys：与
  ``test_cli_contract_aggregators.py::test_screener_halted_emits_json_error_and_exit_code``
  同风格，不触网、不依赖数据源（单元层 conftest 本身也禁止外网）。
- 锁定：默认裸数组且与旧输出逐字节一致、``append`` 显式值等价默认、
  ``envelope`` 与 ``--json-envelope`` 输出一致、冲突/非 JSON 模式 exit 2、
  失败/空结果/halted 的 ``{error, error_code}`` 错误结构不因契约参数改变。
"""

from __future__ import annotations

import argparse
import json

import pytest

# 固定 rows：一条有 price、一条 price=None（走 data_quality degraded 路径），
# 保证信封模式确实带上事实性 data_quality，而不是空壳。
ROWS = [
    {
        "code": "sh600519",
        "name": "贵州茅台",
        "price": 100.0,
        "score": 88.0,
        "rejected": False,
        "board": "主板",
        "industry": "白酒",
    },
    {
        "code": "sz000001",
        "name": "平安银行",
        "price": None,
        "score": 70.0,
        "rejected": True,
        "board": "主板",
        "industry": "银行",
    },
]


def _parse(*argv: str):
    """构造 screener argparse 解析器并解析 argv（返回同一 parser 供 error 渲染）。"""
    import screener

    parser = screener._build_parser()
    return parser, parser.parse_args(list(argv))


def _run(capsys, *argv: str):
    """离线跑一次 ``_run_main``，返回 capsys（out=stdout，err=stderr）。"""
    import screener

    parser, args = _parse(*argv)
    screener._run_main(args, parser)
    return capsys.readouterr()


def _offline_rows(calls: dict):
    """run_screening 替身：每次返回全新 rows，避免跨调用 dict 被污染。"""

    def fake_run_screening(*args, **kwargs):
        calls["count"] += 1
        return {"halted": False, "rows": [dict(r) for r in ROWS], "data_warnings": []}

    return fake_run_screening


@pytest.fixture
def offline(monkeypatch):
    """离线筛选：返回固定成功结果，并记录 run_screening 调用次数（断言"未触网"）。"""
    import screener

    calls = {"count": 0}
    monkeypatch.setattr(screener, "run_screening", _offline_rows(calls))
    return calls


# ═══════════════════════════════════════════════════════════════
# 1. 默认 append：裸数组 + 与旧输出逐字节一致
# ═══════════════════════════════════════════════════════════════


def test_parser_defaults_to_append(offline):
    """--json-contract 默认值为 append，且未显式传入时显式标记为 False。"""
    import screener

    parser = screener._build_parser()
    args = parser.parse_args(["-j"])
    assert args.json_contract == "append"
    assert args.json_contract_explicit is False

    args_explicit = parser.parse_args(["-j", "--json-contract", "append"])
    assert args_explicit.json_contract == "append"
    assert args_explicit.json_contract_explicit is True


def test_default_json_is_bare_array(offline, capsys):
    """默认（无契约参数）输出裸数组，含旧有的 _validation_* 字段。"""
    out = _run(capsys, "-j", "--codes", "sh600519").out
    payload = json.loads(out)
    assert isinstance(payload, list)
    assert [row["code"] for row in payload] == ["sh600519", "sz000001"]
    assert payload[0]["_validation_status"] == "in_sample"
    assert "_validation_note" in payload[0]
    assert offline["count"] == 1


def test_default_output_byte_identical_to_legacy_emit(offline, capsys):
    """默认路径逐字节等于旧 ``_emit_json_with_validation`` 裸数组分支。"""
    import screener

    out = _run(capsys, "-j", "--codes", "sh600519").out

    screener._emit_json_with_validation([dict(r) for r in ROWS], "balanced")
    legacy = capsys.readouterr().out
    assert out == legacy


def test_explicit_append_equals_default(offline, capsys):
    """显式 ``--json-contract append`` 与不传参数输出逐字节一致。"""
    default_out = _run(capsys, "-j", "--codes", "sh600519").out
    append_out = _run(capsys, "-j", "--json-contract", "append", "--codes", "sh600519").out
    assert append_out == default_out
    assert isinstance(json.loads(append_out), list)


# ═══════════════════════════════════════════════════════════════
# 2. envelope：等价 --json-envelope（兼容简写）
# ═══════════════════════════════════════════════════════════════


def test_contract_envelope_equals_json_envelope_flag(offline, capsys):
    """``--json-contract envelope`` 与 ``--json-envelope`` 输出完全一致。"""
    via_contract = _run(capsys, "-j", "--json-contract", "envelope", "--codes", "sh600519").out
    via_flag = _run(capsys, "-j", "--json-envelope", "--codes", "sh600519").out
    assert via_contract == via_flag

    payload = json.loads(via_contract)
    assert isinstance(payload, dict)
    for key in ("rows", "data_quality", "disclaimer"):
        assert key in payload
    assert payload["rows"][0]["_validation_status"] == "in_sample"
    # price 部分缺失 → 信封可判 degraded（非 ok 空壳）
    assert payload["data_quality"]["status"] == "degraded"


def test_envelope_flag_with_envelope_contract_not_conflict(offline, capsys):
    """二者同向（都指 envelope）时不算冲突，输出仍是信封。"""
    out = _run(
        capsys,
        "-j",
        "--json-envelope",
        "--json-contract",
        "envelope",
        "--codes",
        "sh600519",
    ).out
    payload = json.loads(out)
    assert isinstance(payload, dict) and "data_quality" in payload


# ═══════════════════════════════════════════════════════════════
# 3. 参数组合错误：exit 2，且不触网/不跑筛选
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "argv",
    [
        ["-j", "--json-envelope", "--json-contract", "append", "--codes", "sh600519"],
        ["-j", "--json-contract", "append", "--json-envelope", "--codes", "sh600519"],
    ],
)
def test_conflict_envelope_flag_with_append_contract_exits_2(offline, capsys, argv):
    """``--json-envelope`` 与 ``--json-contract append`` 矛盾 → exit 2 中文报错。"""
    import screener

    parser, args = _parse(*argv)
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "冲突" in err
    assert "--json-contract append" in err
    assert offline["count"] == 0, "参数错误必须在触网/跑筛选之前退出"


@pytest.mark.parametrize(
    "argv",
    [
        ["--json-contract", "envelope", "--codes", "sh600519"],
        ["--json-contract", "append", "--codes", "sh600519"],
    ],
)
def test_contract_without_json_mode_exits_2(offline, capsys, argv):
    """``--json-contract`` 只在 -j/--json 下有意义，非 JSON 模式显式传入 → exit 2。"""
    import screener

    parser, args = _parse(*argv)
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)

    assert exc_info.value.code == 2
    err = capsys.readouterr().err
    assert "仅用于 -j/--json" in err
    assert offline["count"] == 0


def test_conflict_without_parser_still_exits_2(capsys):
    """内嵌/单测直接调用（无 parser）时，参数冲突仍以 exit 2 + stderr 退出。"""
    import screener

    args = argparse.Namespace(
        json_output=True,
        json_contract="append",
        json_contract_explicit=True,
        json_envelope=True,
    )
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args)

    assert exc_info.value.code == 2
    assert "冲突" in capsys.readouterr().err


# ═══════════════════════════════════════════════════════════════
# 4. 失败/空结果/halted：错误结构不因契约参数改变
# ═══════════════════════════════════════════════════════════════


def test_halted_error_shape_unchanged_under_envelope_contract(monkeypatch, capsys):
    """宏观 halted：信封契约下仍是 ``{error, error_code}``，不是 data_quality 信封。"""
    import screener

    parser, args = _parse("-j", "--json-contract", "envelope", "--codes", "sh600519")
    monkeypatch.setattr(
        screener,
        "run_screening",
        lambda *a, **k: {"halted": True, "rows": [], "data_warnings": []},
    )
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)

    assert exc_info.value.code == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "halted_by_risk"
    assert set(payload) == {"error", "error_code"}, "错误结构不因契约参数变成信封"


def test_empty_result_error_shape_unchanged_under_envelope_contract(monkeypatch, capsys):
    """空结果 no_data：信封契约下同样是 ``{error, error_code}`` + exit 1。"""
    import screener

    parser, args = _parse("-j", "--json-contract", "envelope", "--codes", "sh600519")
    monkeypatch.setattr(
        screener,
        "run_screening",
        lambda *a, **k: {"halted": False, "rows": [], "data_warnings": []},
    )
    with pytest.raises(SystemExit) as exc_info:
        screener._run_main(args, parser)

    assert exc_info.value.code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error_code"] == "no_data"
    assert set(payload) == {"error", "error_code"}


# ═══════════════════════════════════════════════════════════════
# 5. --help 暴露契约参数
# ═══════════════════════════════════════════════════════════════


def test_help_documents_json_contract():
    """--help 必须暴露新参数与默认值，避免"参数存在但不可发现"。"""
    import screener

    help_text = screener._build_parser().format_help()
    assert "--json-contract {append,envelope}" in help_text
    # argparse 会按终端宽度折行，断言前抹掉空白
    assert "等价--json-contractenvelope" in "".join(help_text.split())
