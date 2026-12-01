"""check_doc_numbers.py 的单元测试（review 2026-11-30 §13.5-5 / §14.5-5）。

覆盖：AST fetcher 计数（39/37）、exact/floor/drift 三类判定规则、声明规则在真实仓库中
全部命中、真实仓库对账门禁为绿，以及 ``--fix`` 自动回写（drift 回写 / exact·floor 不动 /
幂等 / 无规则匹配不改 / 采集失败只告警 / 全量 passed·skipped 解析）。
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("check_doc_numbers", _REPO / "scripts" / "dev" / "check_doc_numbers.py")
chk = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(chk)


def _rule(kind: str, tolerance: float = 0.0) -> chk.Rule:
    return chk.Rule(
        doc="docs/INDEX.md",
        metric=chk.DOCS_TOTAL,
        pattern=re.compile(r"(\d+)"),
        kind=kind,
        tolerance=tolerance,
    )


class TestFetcherCount:
    def test_repo_fetcher_counts_are_39_and_37(self):
        total, core = chk.count_fetcher_classes(_REPO / "scripts" / "fetchers")
        assert (total, core) == (39, 37)

    def test_indirect_bulk_subclasses_are_not_core(self):
        total, core = chk.count_fetcher_classes(_REPO / "scripts" / "fetchers")
        assert total - core == 2  # akshare_quote / efinance_quote


class TestRuleVerdict:
    def test_exact_requires_equality(self):
        assert chk.rule_verdict(_rule("exact"), declared=39, actual=39)[0] is True
        assert chk.rule_verdict(_rule("exact"), declared=39, actual=40)[0] is False

    def test_floor_allows_growth_but_not_shrink(self):
        assert chk.rule_verdict(_rule("floor"), declared=3800, actual=3962)[0] is True
        assert chk.rule_verdict(_rule("floor"), declared=3800, actual=3799)[0] is False

    def test_drift_tolerates_small_delta(self):
        rule = _rule("drift", tolerance=0.10)
        assert chk.rule_verdict(rule, declared=3869, actual=3962)[0] is True  # +2.4%
        assert chk.rule_verdict(rule, declared=3000, actual=3962)[0] is False  # +32%

    def test_drift_boundary_uses_absolute_ratio(self):
        rule = _rule("drift", tolerance=0.05)
        assert chk.rule_verdict(rule, declared=242, actual=242)[0] is True
        assert chk.rule_verdict(rule, declared=232, actual=242)[0] is True  # 10/242 ≈ 4.1% < 5%
        assert chk.rule_verdict(rule, declared=222, actual=242)[0] is False  # 20/242 ≈ 8.3% > 5%


class TestDeclarations:
    def test_all_rules_hit_real_docs(self):
        """任何一条规则在文档中都找不到声明 → 说明文档改写后规则失效，需同步脚本。"""
        _declarations, missing = chk.collect_declarations(_REPO)
        assert missing == [], "\n".join(finding.message for finding in missing)

    def test_declarations_include_fetcher_and_docs_counts(self):
        declarations, _missing = chk.collect_declarations(_REPO)
        metrics = {decl.rule.metric for decl in declarations}
        assert chk.FETCHER_TOTAL in metrics
        assert chk.FETCHER_CORE in metrics
        assert chk.DOCS_TOTAL in metrics
        assert chk.DOCS_LINKS in metrics

    def test_evaluate_reports_mismatch(self):
        declarations, _missing = chk.collect_declarations(_REPO)
        broken = chk.evaluate(declarations, {metric: -1 for metric in chk.METRIC_LABELS})
        assert broken  # 全 -1 必然与任何声明不一致


class TestRepoGate:
    def test_repo_doc_numbers_are_consistent(self):
        """真实仓库的 positioning / README / product-architecture / INDEX 数字必须过门禁。"""
        assert chk.check(_REPO) == 0


class TestCliExitCode:
    def _broken_actuals(self, monkeypatch):
        monkeypatch.setattr(
            chk,
            "collect_actuals",
            lambda repo_root: ({metric: 0 for metric in chk.METRIC_LABELS}, []),
        )

    def test_check_mode_exits_one_on_mismatch(self, monkeypatch):
        self._broken_actuals(monkeypatch)
        assert chk.main(["--repo-root", str(_REPO), "--check"]) == 1

    def test_default_mode_reports_but_exits_zero(self, monkeypatch):
        self._broken_actuals(monkeypatch)
        assert chk.main(["--repo-root", str(_REPO)]) == 0


class TestFullRunOutcomeParsing:
    """--fix 用的全量运行结果解析（不真跑全量，注入假输出）。"""

    def test_parses_passed_and_skipped(self, monkeypatch):
        import types

        def fake_run(*_args, **_kwargs):
            return types.SimpleNamespace(
                stdout="1 failed, 4054 passed, 19 skipped, 2 warnings in 318.90s",
                stderr="",
                returncode=1,
            )

        monkeypatch.setattr(chk.subprocess, "run", fake_run)
        assert chk.count_test_outcomes(_REPO) == (4054, 19, 1)

    def test_parses_clean_run_as_zero_failed(self, monkeypatch):
        import types

        def fake_run(*_args, **_kwargs):
            return types.SimpleNamespace(stdout="4074 passed, 19 skipped in 300s", stderr="", returncode=0)

        monkeypatch.setattr(chk.subprocess, "run", fake_run)
        assert chk.count_test_outcomes(_REPO) == (4074, 19, 0)

    def test_raises_when_passed_not_parsable(self, monkeypatch):
        import types

        def fake_run(*_args, **_kwargs):
            return types.SimpleNamespace(stdout="no tests ran", stderr="boom", returncode=4)

        monkeypatch.setattr(chk.subprocess, "run", fake_run)
        try:
            chk.count_test_outcomes(_REPO)
        except chk.CollectionError as exc:
            assert "N passed" in str(exc)
        else:  # pragma: no cover - 解析失败必须抛错，不能静默返回 0
            raise AssertionError("解析失败时应抛 CollectionError")


def _tmp_rule(
    doc: str = "docs/x.md",
    metric: str = chk.DOCS_TOTAL,
    pattern: str = r"共\s*(\d+)\s*份",
    kind: str = "drift",
    tolerance: float = 0.50,
    fix_metric: str | None = None,
    check_optional: bool = False,
) -> chk.Rule:
    return chk.Rule(
        doc=doc,
        metric=metric,
        pattern=re.compile(pattern),
        kind=kind,
        tolerance=tolerance,
        fix_metric=fix_metric,
        check_optional=check_optional,
    )


class TestFix:
    """--fix 自动回写（review 2026-11-30 §14.5-5）。"""

    def _write(self, tmp_path: Path, rel: str, text: str) -> Path:
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_rewrites_drift_declaration(self, tmp_path):
        path = self._write(tmp_path, "docs/x.md", "共 80 份说明\n")
        changes, warnings, used = chk.apply_fixes(
            tmp_path,
            actuals={chk.DOCS_TOTAL: 87},
            rules=(_tmp_rule(),),
        )
        assert [(c.doc, c.line, c.old, c.new) for c in changes] == [("docs/x.md", 1, 80, 87)]
        assert warnings == []
        assert used[chk.DOCS_TOTAL] == 87
        assert path.read_text(encoding="utf-8") == "共 87 份说明\n"

    def test_fix_is_idempotent(self, tmp_path):
        self._write(tmp_path, "docs/x.md", "共 80 份说明\n")
        rules = (_tmp_rule(),)
        first, _, _ = chk.apply_fixes(tmp_path, actuals={chk.DOCS_TOTAL: 87}, rules=rules)
        second, _, _ = chk.apply_fixes(tmp_path, actuals={chk.DOCS_TOTAL: 87}, rules=rules)
        assert len(first) == 1
        assert second == []  # 第二次无改动
        assert (tmp_path / "docs/x.md").read_text(encoding="utf-8") == "共 87 份说明\n"

    def test_exact_and_floor_are_not_auto_fixed(self, tmp_path):
        path = self._write(tmp_path, "docs/x.md", "共 80 份说明\n")
        rules = (
            _tmp_rule(kind="exact"),
            _tmp_rule(kind="floor"),
        )
        changes, _, _ = chk.apply_fixes(tmp_path, actuals={chk.DOCS_TOTAL: 87}, rules=rules)
        assert changes == []
        assert path.read_text(encoding="utf-8") == "共 80 份说明\n"

    def test_no_rule_match_leaves_file_untouched(self, tmp_path):
        path = self._write(tmp_path, "docs/x.md", "没有可回写的数字\n")
        changes, warnings, _ = chk.apply_fixes(tmp_path, actuals={chk.DOCS_TOTAL: 87}, rules=(_tmp_rule(),))
        assert changes == []
        assert warnings == []
        assert path.read_text(encoding="utf-8") == "没有可回写的数字\n"

    def test_collection_failure_warns_without_touching_file(self, tmp_path):
        path = self._write(tmp_path, "docs/x.md", "共 80 份说明\n")
        changes, warnings, _ = chk.apply_fixes(tmp_path, actuals={}, rules=(_tmp_rule(),))
        assert changes == []
        assert any("采集失败" in warning for warning in warnings)
        assert path.read_text(encoding="utf-8") == "共 80 份说明\n"

    def test_readme_passed_and_skipped_pair_uses_full_run_metrics(self, tmp_path):
        """README 的 passed 用全量 passed 回写（不是 collect 数），skipped 用全量 skipped。"""
        path = self._write(
            tmp_path,
            "README.md",
            "- 🧪 **测试覆盖** | 单元测试 + 元数据测试 + 端到端冒烟测试（全量 3857 passed / 16 skipped，2026-11-30）\n",
        )
        rules = (
            _tmp_rule(
                doc="README.md",
                metric=chk.TESTS_COLLECTED,
                pattern=r"全量\s*(\d+)\s*passed",
                fix_metric=chk.TESTS_PASSED,
            ),
            _tmp_rule(
                doc="README.md",
                metric=chk.TESTS_SKIPPED,
                pattern=r"(\d+)\s*skipped",
                check_optional=True,
            ),
        )
        actuals = {chk.TESTS_COLLECTED: 4081, chk.TESTS_PASSED: 4054, chk.TESTS_SKIPPED: 19}
        changes, _, _ = chk.apply_fixes(tmp_path, actuals=actuals, rules=rules)
        text = path.read_text(encoding="utf-8")
        assert "全量 4054 passed / 19 skipped" in text
        assert {(c.old, c.new) for c in changes} == {(3857, 4054), (16, 19)}

    def test_fix_cli_reports_changes(self, tmp_path, capsys):
        self._write(tmp_path, "docs/x.md", "共 80 份说明\n")
        rc = chk.fix(
            tmp_path,
            actuals={chk.DOCS_TOTAL: 87},
            rules=(_tmp_rule(),),
            check_after=False,
        )
        out = capsys.readouterr().out
        assert rc == 0
        assert "docs/x.md:1" in out
        assert "80 → 87" in out
