import logging
from decimal import Decimal as D

import pytest

from core.models import ExceptionCode as C
from core.models import TaxLine
from core.rules.gst import check_gst, gstin_checksum, gstin_is_valid
from tests.unit.factories import gstin, invoice, line


def codes(inv):  # type: ignore[no-untyped-def]
    return [f.code for f in check_gst(inv)]


def test_checksum_known_valid_and_corrupted() -> None:
    assert gstin_checksum("27AAACZ1234F1Z") == "L"
    assert gstin_is_valid("27AAACZ1234F1ZL")
    assert not gstin_is_valid("27AAACZ1234F1ZM")  # wrong checksum
    assert not gstin_is_valid("27aaacz1234f1zl")  # lowercase fails format


def test_clean_intra_state_passes() -> None:
    assert codes(invoice()) == []


def test_gstin_invalid_and_missing() -> None:
    assert codes(invoice(vendor_gstin=gstin()[:14] + ("1" if gstin()[14] == "0" else "0"))) == [
        C.GSTIN_INVALID
    ]
    assert codes(invoice(vendor_gstin=None)) == [C.GSTIN_INVALID]


def test_inter_state_needs_igst() -> None:
    igst = [TaxLine(type="IGST", rate_pct=D(18), amount=D("1800.00"))]
    ok = invoice(vendor_gstin=gstin("29"), taxes=igst)
    assert codes(ok) == []
    assert codes(invoice(vendor_gstin=gstin("29"))) == [C.TAX_TYPE_MISMATCH]  # CGST+SGST
    assert codes(invoice(taxes=igst)) == [C.TAX_TYPE_MISMATCH]  # IGST on intra-state


def test_tax_amount_cgst_sgst_and_rate() -> None:
    uneven = [
        TaxLine(type="CGST", rate_pct=D(9), amount=D("900.00")),
        TaxLine(type="SGST", rate_pct=D(9), amount=D("940.00")),
    ]
    assert C.TAX_AMOUNT_MISMATCH in codes(invoice(taxes=uneven, total=D("11840.00")))
    low = [
        TaxLine(type="CGST", rate_pct=D(9), amount=D("800.00")),
        TaxLine(type="SGST", rate_pct=D(9), amount=D("800.00")),
    ]
    assert C.TAX_AMOUNT_MISMATCH in codes(invoice(taxes=low, total=D("11600.00")))
    near = [
        TaxLine(type="CGST", rate_pct=D(9), amount=D("900.50")),
        TaxLine(type="SGST", rate_pct=D(9), amount=D("899.50")),
    ]  # within Rs1
    assert codes(invoice(taxes=near)) == []


@pytest.mark.parametrize(
    "hsn,flagged",
    [
        ("8544", False),
        ("854411", False),
        ("85441100", False),
        ("854", True),
        ("85441", True),
        ("85A4", True),
        (None, True),
    ],
)
def test_hsn(hsn: str | None, flagged: bool) -> None:
    f = check_gst(invoice(line_items=[line(hsn_sac=hsn)]))
    assert (C.HSN_INVALID in [x.code for x in f]) is flagged
    assert all(x.severity == "INFO" for x in f)


def test_non_indian_invoice_skips_gst(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO):
        assert check_gst(invoice(jurisdiction="OTHER", vendor_gstin=None)) == []
    assert "GST not applicable (jurisdiction: OTHER)" in caplog.text
