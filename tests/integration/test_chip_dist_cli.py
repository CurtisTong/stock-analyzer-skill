"""成本分布 CLI 集成测试（需要真实网络）。

默认 skip；运行方式：
    pytest --run-network tests/integration/test_chip_dist_cli.py

回归目标（加固后）：
- CLI 输出的 tier 必须与核心 classify_tier 在同一组返回字段上重算的结果一致；
- 获利盘+套牢盘守恒、批量排序、取数失败项保留等与行情无关的不变量成立；
- 文本渲染在真实数据下不崩溃。

历史断言曾把 tier 绑死在"宝丰=筹码在脚下 / 中际=深度套牢 / 工行无主密集区"
等当时行情状态上，随行情漂移必然假红（代码行为其实正确）。本文件不再依赖
任何股票此刻的具体档位；main_cluster=None 的渲染路径由合成数据/单元测试覆盖。
"""

from __future__ import annotations

import json

import pytest

pytestmark = pytest.mark.network


def _single(cli_runner, code: str) -> dict:
    result = cli_runner.run("chip_dist.py", code, "-j")
    result.assert_ok()
    return json.loads(result.stdout)


def _assert_conservation(chip: dict) -> None:
    """获利盘 + 套牢盘守恒（与行情无关的硬不变量）。"""
    assert chip["profit_ratio"] + chip["trapped_ratio"] == pytest.approx(100.0, abs=0.2)


def _assert_tier_matches_core(chip: dict) -> None:
    """用 CLI 返回的字段重算 classify_tier，验证 CLI 分档与核心逻辑一致。

    不再断言"宝丰必须是脚下 / 中际必须是深套"这类随行情漂移的历史档位：
    无论此刻 profit_ratio / main_cluster / 需反弹取何值，CLI 的 tier 都必须
    等于核心函数在同一组输入上的输出。CLI 走子进程 + JSON 序列化，该断言能
    捕获"序列化字段与分档入参不一致 / 阈值漂移"等真实回归，而非验证历史价格。
    """
    from technical.chip_distribution import classify_tier

    main = chip.get("main_cluster") or {}
    contains_price = bool(main.get("contains_price"))
    expected = classify_tier(chip["profit_ratio"], contains_price, chip["rebound_to_main_pct"])
    assert chip["tier"] == expected, (
        f"CLI tier={chip['tier']!r} 与核心 classify_tier"
        f"({chip['profit_ratio']}, {contains_price}, {chip['rebound_to_main_pct']})"
        f"={expected!r} 不一致"
    )


class TestChipDistCli:
    """CLI 契约与真实数据回归。"""

    def test_single_json_schema(self, cli_runner):
        """单股 JSON 返回 {meta, chip}，获利盘+套牢盘守恒。"""
        payload = _single(cli_runner, "sh600989")
        assert set(payload) == {"meta", "chip"}
        assert payload["chip"] is not None
        assert payload["meta"]["adjust"] in {"raw", "qfq"}
        chip = payload["chip"]
        assert chip["profit_ratio"] + chip["trapped_ratio"] == pytest.approx(100.0, abs=0.2)

    def test_batch_sorted_desc_by_trapped(self, cli_runner):
        """批量模式按套牢盘降序返回。"""
        result = cli_runner.run("chip_dist.py", "--codes", "sh600989,sh601689", "-j")
        result.assert_ok()
        payload = json.loads(result.stdout)
        assert payload["count"] == 2
        trapped = [it["trapped_ratio"] for it in payload["items"]]
        assert trapped == sorted(trapped, reverse=True)

    def test_baofeng_chip_at_foot(self, cli_runner):
        """宝丰能源：CLI 分档与核心 classify_tier 一致（不再绑定历史档位）。

        旧断言 tier=="筹码在脚下" + 获利盘>10% + 需反弹<10% 依赖当时行情；
        当前代码在"上方有墙"结构下给出该档位是正确行为，故只验证逻辑一致性。
        """
        chip = _single(cli_runner, "sh600989")["chip"]
        assert chip is not None
        _assert_conservation(chip)
        _assert_tier_matches_core(chip)

    def test_zhongji_xuchuang_deep_trap(self, cli_runner):
        """中际旭创：CLI 分档与核心 classify_tier 一致（不再绑定历史档位）。

        旧断言 tier=="深度套牢" + 套牢>85% + 需反弹>15% 已随行情失效；
        当前获利盘过半且密集区含现价时代码给出"筹码在脚下"是正确的。
        """
        chip = _single(cli_runner, "sz300308")["chip"]
        assert chip is not None
        _assert_conservation(chip)
        _assert_tier_matches_core(chip)

    def test_text_mode_no_overhead_cluster_does_not_crash(self, cli_runner):
        """chip_dist.py 文本渲染在真实数据下不崩溃。

        CLI 走子进程，测试内无法 monkeypatch 注入合成数据，故不再用"工商银行
        必须无主密集区"这种会随行情漂移的样本去断言"主密集区 无"；这里只断言
        exit ok 且输出含"成本分布"。main_cluster=None 的渲染路径由单元测试
        tests/unit/test_chip_dist_render.py 用合成数据覆盖。
        """
        result = cli_runner.run("chip_dist.py", "sh601398")
        result.assert_ok()
        assert "成本分布" in result.stdout

    def test_batch_keeps_failed_code(self, cli_runner):
        """批量模式：取数失败的代码保留为行，不被静默丢弃。"""
        result = cli_runner.run("chip_dist.py", "--codes", "sh600989,sh999999")
        result.assert_ok()
        assert "sh999999" in result.stdout
        assert "取数失败" in result.stdout

    def test_technical_chip_flag_renders(self, cli_runner):
        """technical.py --chip 文本渲染在真实数据下不崩溃。

        同上：CLI 子进程无法注入合成数据，旧断言"主密集区 无"依赖工行长期
        处于 250 日新高，现已漂移。这里断言 exit ok + 含"成本分布"；
        chip_dist.py 的 main_cluster=None 渲染由 tests/unit/test_chip_dist_render.py
        覆盖，report.py 的 None 分支另在下方用合成数据直接验证。
        """
        result = cli_runner.run("technical.py", "sh601398", "--chip")
        result.assert_ok()
        assert "成本分布" in result.stdout

        # report.py 的 main_cluster=None 分支：直接调用渲染函数注入合成数据
        # （不依赖任何活股票此刻的行情状态），确保 None 不会进入 :+.1f 格式化。
        from technical.report import _render_chip_section

        section = _render_chip_section(
            {
                "chip_distribution": {
                    "main_cluster": None,
                    "rebound_to_main_pct": None,
                    "price_vs_avg_cost_pct": None,
                    "avg_cost": 7.2,
                    "profit_ratio": 99.9,
                    "trapped_ratio": 0.1,
                    "tier": "筹码在脚下",
                }
            }
        )
        text = "\n".join(section)
        assert "成本分布" in text
        assert "主密集区 无" in text
        assert "上方无筹码密集区" in text
