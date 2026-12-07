from decimal import Decimal as D

from core.models import ExceptionCode as C
from core.models import GrnData, PoLineData
from core.rules.match import check_match
from tests.unit.factories import ctx, invoice, line, po, prior


def codes(findings):  # type: ignore[no-untyped-def]
    return [f.code for f in findings]


def test_clean_match_passes() -> None:
    assert check_match(invoice(), ctx()) == []


def test_price_variance_fails_and_reports_line() -> None:
    inv = invoice(
        line_items=[line(price="1080.00")], subtotal=D("10800.00"), total=D("12744.00"), taxes=[]
    )
    f = check_match(inv, ctx())
    assert C.PRICE_VARIANCE in codes(f)
    assert next(x for x in f if x.code == C.PRICE_VARIANCE).line_no == 1


def test_price_within_pct_or_abs_passes() -> None:
    # exactly 2% on a large price passes; 2.5% on a cheap item passes via the Rs5 absolute bound
    big = invoice(line_items=[line(price="1020.00")], subtotal=D(10200), total=D(10200), taxes=[])
    assert C.PRICE_VARIANCE not in codes(check_match(big, ctx()))
    cheap_po = po(
        lines=[PoLineData(line_no=1, description="Item 1", quantity=D(10), unit_price=D("100.00"))]
    )
    cheap = invoice(line_items=[line(price="103.00")], subtotal=D(1030), total=D(1030), taxes=[])
    assert C.PRICE_VARIANCE not in codes(check_match(cheap, ctx(po=cheap_po)))


def test_qty_exceeds_receipt() -> None:
    short = ctx(grns=[GrnData(grn_number="G1", po_number="PO-1", received={1: D(6)})])
    assert C.QTY_EXCEEDS_RECEIPT in codes(check_match(invoice(), short))
    assert C.QTY_EXCEEDS_RECEIPT not in codes(check_match(invoice(), ctx()))


def test_no_grn_means_nothing_received() -> None:
    assert C.QTY_EXCEEDS_RECEIPT in codes(check_match(invoice(), ctx(grns=[])))


def test_qty_exceeds_po_is_cumulative() -> None:
    c = ctx(priors=[prior(line_qty={1: D(5)})])
    assert C.QTY_EXCEEDS_PO in codes(check_match(invoice(), c))
    # a blocked prior (e.g. a duplicate) does not consume PO quantity
    c2 = ctx(priors=[prior(line_qty={1: D(5)}, status="BLOCKED")])
    assert C.QTY_EXCEEDS_PO not in codes(check_match(invoice(), c2))


def test_po_not_found_and_closed_and_currency_and_vendor() -> None:
    assert codes(check_match(invoice(), ctx(po=None))) == [C.PO_NOT_FOUND]
    assert C.PO_CLOSED in codes(check_match(invoice(), ctx(po=po(status="CLOSED"))))
    assert C.CURRENCY_MISMATCH in codes(check_match(invoice(), ctx(po=po(currency="USD"))))
    assert C.VENDOR_MISMATCH in codes(check_match(invoice(), ctx(po=po(vendor_id="V2"))))
    assert check_match(invoice(), ctx()) == []


def test_total_mismatch_boundary() -> None:
    assert C.TOTAL_MISMATCH in codes(check_match(invoice(total=D("11800.01") + D(1)), ctx()))
    assert C.TOTAL_MISMATCH not in codes(check_match(invoice(total=D("11801.00")), ctx()))


def test_an_unreadable_total_does_not_also_raise_total_mismatch() -> None:
    from core.models import FieldConfidence

    placeholder = invoice(total=D(0), confidences=[FieldConfidence(field="total", confidence=0.0)])
    assert C.TOTAL_MISMATCH not in codes(
        check_match(placeholder, ctx())
    )  # already LOW_EXTRACTION_CONFIDENCE
    low_but_read = invoice(
        total=D("12000.00"), confidences=[FieldConfidence(field="total", confidence=0.5)]
    )
    assert C.TOTAL_MISMATCH in codes(
        check_match(low_but_read, ctx())
    )  # a value that was read is still checked
    no_confidences = invoice(total=D("12000.00"))
    assert C.TOTAL_MISMATCH in codes(
        check_match(no_confidences, ctx())
    )  # annotations carry none: unchanged
