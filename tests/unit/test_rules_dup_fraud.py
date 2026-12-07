from datetime import date
from decimal import Decimal as D

from core.models import ExceptionCode as C
from core.models import VendorData
from core.rules.duplicates import check_duplicates
from core.rules.fraud import check_fraud
from tests.unit.factories import ctx, gstin, invoice, prior


def codes(f):  # type: ignore[no-untyped-def]
    return [x.code for x in f]


def test_no_priors_is_clean() -> None:
    assert check_duplicates(invoice(), ctx()) == []


def test_same_vendor_and_number_is_duplicate_ignoring_formatting() -> None:
    c = ctx(priors=[prior(invoice_number="inv 1")])
    assert codes(check_duplicates(invoice(invoice_number="INV-1"), c)) == [C.DUPLICATE_INVOICE]


def test_same_number_other_vendor_is_not_duplicate() -> None:
    c = ctx(priors=[prior(vendor_id="V9", invoice_number="INV-1", total=D("1.00"))])
    assert check_duplicates(invoice(), c) == []


def test_same_file_hash_is_duplicate_even_if_vendor_unknown() -> None:
    c = ctx(vendor=None, file_sha256="abc", priors=[prior(file_sha256="abc")])
    assert codes(check_duplicates(invoice(), c)) == [C.DUPLICATE_INVOICE]


def test_near_duplicate_window() -> None:
    inv = invoice(invoice_date=date(2026, 10, 8))
    assert codes(check_duplicates(inv, ctx(priors=[prior()]))) == [C.POSSIBLE_DUPLICATE]  # 7 days
    late = invoice(invoice_date=date(2026, 10, 9))
    assert check_duplicates(late, ctx(priors=[prior()])) == []  # 8 days
    diff_total = ctx(priors=[prior(total=D("11800.01"))])
    assert check_duplicates(inv, diff_total) == []


def test_rejected_prior_is_not_a_duplicate() -> None:
    assert (
        check_duplicates(invoice(), ctx(priors=[prior(invoice_number="INV-1", status="REJECTED")]))
        == []
    )


def test_bank_change() -> None:
    assert codes(check_fraud(invoice(vendor_bank_account_last4="9999"), ctx())) == [
        C.BANK_DETAILS_CHANGED
    ]
    assert check_fraud(invoice(), ctx()) == []
    assert check_fraud(invoice(vendor_bank_account_last4=None), ctx()) == []


def test_gstin_not_matching_master_is_blocking_vendor_mismatch() -> None:
    f = check_fraud(invoice(vendor_gstin=gstin("29")), ctx())
    assert codes(f) == [C.VENDOR_MISMATCH] and f[0].severity == "BLOCK"


def test_unknown_vendor_raises_no_fraud_flags() -> None:
    assert check_fraud(invoice(), ctx(vendor=None)) == []
    assert check_fraud(invoice(), ctx(vendor=VendorData(id="V1", name="Acme"))) == []
