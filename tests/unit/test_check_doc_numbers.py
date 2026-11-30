"""check_doc_numbers.py 的单元测试（review 2026-11-30 §13.5-5）。

覆盖：AST fetcher 计数（39/37）、exact/floor/drift 三类判定规则、
声明规则在真实仓库中全部命中，以及真实仓库对账门禁为绿。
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
