from decimal import Decimal as D

from core.models import ExceptionCode as C
from core.models import FieldConfidence
from core.validate import check_extraction
from tests.unit.factories import invoice, line

FIELDS = [
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "currency",
    "subtotal",
    "total",
    "line_items",
]


def confident(**kw: float) -> list[FieldConfidence]:
    return [FieldConfidence(field=f, confidence=kw.get(f, 0.95)) for f in FIELDS]


def test_clean_extraction_has_no_findings() -> None:
    assert check_extraction(invoice(confidences=confident())) == []


def test_low_confidence_required_field() -> None:
    f = check_extraction(invoice(confidences=confident(invoice_number=0.5)))
    assert [x.code for x in f] == [C.LOW_EXTRACTION_CONFIDENCE]
    assert "invoice_number" in f[0].message and f[0].severity == "WARN"


def test_threshold_is_inclusive_and_missing_confidence_is_untrusted() -> None:
    assert check_extraction(invoice(confidences=confident(total=0.7))) == []
    assert len(check_extraction(invoice(confidences=[]))) == len(FIELDS)


def test_line_arithmetic_misread_is_flagged() -> None:
    bad = line(amount=D("9000.00"))  # 10 x 1000 != 9000
    f = check_extraction(invoice(line_items=[bad], subtotal=D("9000.00"), confidences=confident()))
    assert len(f) == 1 and "line 1" in f[0].message


def test_subtotal_vs_lines_is_flagged() -> None:
    f = check_extraction(invoice(subtotal=D("9000.00"), confidences=confident()))
    assert [x.code for x in f] == [C.LOW_EXTRACTION_CONFIDENCE] and "subtotal" in f[0].message


def test_wrong_printed_total_is_not_an_extraction_issue() -> None:
    # that is TOTAL_MISMATCH in rules/match.py, not a misread
    assert check_extraction(invoice(total=D("12050.00"), confidences=confident())) == []
