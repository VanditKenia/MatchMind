import ast
from pathlib import Path

from core.decide import decide_all
from core.models import ExceptionCode as C
from core.rules.base import finding
from core.rules.engine import run_all_rules
from tests.unit.factories import ctx, invoice


def test_decision_lists_every_flag_most_severe_first() -> None:
    d = decide_all(
        [
            finding(C.HSN_INVALID, "a", line_no=1),
            finding(C.PRICE_VARIANCE, "b", line_no=2),
            finding(C.BANK_DETAILS_CHANGED, "c"),
        ]
    )
    assert d.status == "BLOCKED"
    assert [f.code for f in d.findings] == [C.BANK_DETAILS_CHANGED, C.PRICE_VARIANCE, C.HSN_INVALID]
    assert all(f.message and f.code for f in d.findings)


def test_status_ignores_finding_source() -> None:
    f = finding(C.PRICE_VARIANCE, "x").model_copy(update={"source": "AGENT"})
    assert decide_all([f]).status == "EXCEPTION"


def test_engine_end_to_end_clean_and_blocked() -> None:
    assert decide_all(run_all_rules(invoice(), ctx())).status == "AUTO_APPROVED"
    bad = invoice(vendor_bank_account_last4="0000")
    assert decide_all(run_all_rules(bad, ctx())).status == "BLOCKED"


def test_mandatory_checks_run_without_po() -> None:
    d = decide_all(run_all_rules(invoice(vendor_gstin=None), ctx(po=None)))
    assert {f.code for f in d.findings} == {C.PO_NOT_FOUND, C.GSTIN_INVALID}


def test_rules_never_import_an_llm_client() -> None:
    for p in Path("core/rules").glob("*.py"):
        for node in ast.walk(ast.parse(p.read_text())):
            names = (
                [a.name for a in node.names]
                if isinstance(node, ast.Import)
                else ([node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            )
            assert not any(x in n for n in names for x in ("anthropic", "google", "core.llm")), p
