"""The eval harness's scoring and report code, without the network."""

from datetime import date
from decimal import Decimal

import pytest

from core.config import Settings
from eval.run_eval import (
    code_stats,
    parse_date,
    parse_money,
    percentile,
    render_report,
    rows_match,
    score_scan,
    summarise,
)
from tests.unit.factories import invoice


@pytest.mark.parametrize(
    "text,expected",
    [
        ("25/12/2018", date(2018, 12, 25)),
        ("12/03/18", date(2018, 3, 12)),
        ("18-01-2018", date(2018, 1, 18)),
        ("22 JUN 2018", date(2018, 6, 22)),
        ("2018-12-25", date(2018, 12, 25)),
        ("garbage", None),
    ],
)
def test_sroie_date_formats(text: str, expected: date | None) -> None:
    assert parse_date(text) == expected


def test_money_parsing() -> None:
    assert parse_money("RM8.50") == Decimal("8.50")
    assert parse_money("9.00") == Decimal("9.00")
    assert parse_money("n/a") is None


def test_percentile_nearest_rank() -> None:
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 50) == 5
    assert percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 95) == 10
    assert percentile([], 50) != percentile([], 50)  # nan


def test_scan_scoring_is_normalised_and_honest_about_misses() -> None:
    label = {
        "company": "BOOK TA .K (TAMAN DAYA) SDN BHD",
        "date": "25/12/2018",
        "total": "9.00",
        "address": "NO.53 55,57 & 59, JALAN SAGU 18, TAMAN DAYA",
    }
    good = invoice(
        vendor_name="Book Ta K (Taman Daya) Sdn Bhd",
        invoice_date=date(2018, 12, 25),
        total=Decimal("9.00"),
        vendor_address="No.53 55,57 & 59 Jalan Sagu 18 Taman Daya",
    )
    assert score_scan(good, label) == {
        "vendor": True,
        "vendor_close": True,
        "date": True,
        "total": True,
        "address": True,
    }
    bad = invoice(
        vendor_name="Other Shop",
        invoice_date=date(2018, 12, 24),
        total=Decimal("9.05"),
        vendor_address="Somewhere else",
    )
    assert score_scan(bad, label) == {
        "vendor": False,
        "vendor_close": False,
        "date": False,
        "total": False,
        "address": False,
    }
    assert set(score_scan(None, label).values()) == {
        False
    }  # a failed extraction scores as wrong, not skipped
    unparsable = score_scan(good, {**label, "date": "??"})
    assert unparsable["date"] is None  # cannot be scored: excluded, not counted as a miss


def test_total_within_a_paisa_counts() -> None:
    label = {"company": "X", "date": "01/01/2018", "total": "RM8.50", "address": "a"}
    assert score_scan(invoice(total=Decimal("8.51")), label)["total"] is True
    assert score_scan(invoice(total=Decimal("8.52")), label)["total"] is False


def test_rows_match_allows_extra_columns_but_not_wrong_values() -> None:
    ref = [["Acme", 2], ["Beta", 1]]
    assert rows_match(
        ref, [["beta", 1, "id9"], ["ACME", 2.0, "id1"]]
    )  # order, case, extra column: fine
    assert not rows_match(ref, [["Acme", 2]])  # missing a row
    assert not rows_match(ref, [["Acme", 3], ["Beta", 1]])  # wrong value
    assert rows_match([[None]], [[None]]) and not rows_match([[5.0]], [[None]])
    assert not rows_match([["a"], ["a"]], [["a"], ["b"]])  # rows are matched one-to-one


def test_code_stats_counts_tp_fp_fn_per_code_and_line() -> None:
    cases = [
        {
            "expected": [("PRICE_VARIANCE", 2)],
            "actual": [("PRICE_VARIANCE", 2), ("HSN_INVALID", 1)],
        },
        {"expected": [("PO_NOT_FOUND", None)], "actual": []},
        {
            "expected": [("PRICE_VARIANCE", 2)],
            "actual": [("PRICE_VARIANCE", 3)],
        },  # right code, wrong line
    ]
    s = code_stats(cases)
    assert s["PRICE_VARIANCE"] == {"tp": 1, "fp": 1, "fn": 1}
    assert s["HSN_INVALID"] == {"tp": 0, "fp": 1, "fn": 0} and s["PO_NOT_FOUND"] == {
        "tp": 0,
        "fp": 0,
        "fn": 1,
    }


def case(id_: str, expected: list, actual: list, status: str, want: str, secs: float = 5, warn: bool = False) -> dict:  # type: ignore[type-arg]
    return {
        "id": id_,
        "expected": expected,
        "actual": actual,
        "status": status,
        "expected_status": want,
        "seconds": secs,
        "llm_calls": 4,
        "tokens": 8000,
        "clean": not expected,
        "warn_or_block": warn,
        "agent_unavailable": False,
    }


def test_summary_and_report_have_targets_and_honest_caveats() -> None:
    gen = {
        "cases": [
            case("a", [], [], "AUTO_APPROVED", "AUTO_APPROVED", 4),
            case(
                "b", [], [("HSN_INVALID", 1)], "AUTO_APPROVED", "AUTO_APPROVED", 6
            ),  # INFO only: not a false flag
            case(
                "c", [], [("PRICE_VARIANCE", 1)], "EXCEPTION", "AUTO_APPROVED", 30, warn=True
            ),  # a real false flag
            case(
                "d",
                [("PRICE_VARIANCE", 2)],
                [("PRICE_VARIANCE", 2)],
                "EXCEPTION",
                "EXCEPTION",
                8,
                warn=True,
            ),
        ],
        "fields": {"total": [4, 4], "invoice_number": [3, 4]},
        "unscored": ["e"],
    }
    s = summarise(gen, Settings())
    assert (
        s["clean_n"] == 3
        and s["false_flag_rate"] == pytest.approx(1 / 3)
        and s["stp_rate"] == pytest.approx(2 / 3)
    )
    assert (
        s["info_only_clean"] == 1
        and s["recall"] == 1.0
        and s["field_accuracy"] == pytest.approx(7 / 8)
    )
    assert s["p50_seconds"] == 7 and s["cost_inr_mean"] is None and s["tokens_mean"] == 8000
    meta = {"when": "now", "model": "m", "commit": "abc", "labels_sha": "f" * 64}
    ask_res = {
        "examples": [{"question": "q", "ok": True, "sql": "SELECT 1", "rows": 1}],
        "hostile": [{"question": "x", "refused": True}],
        "invoices_unchanged": True,
    }
    scans = {
        "docs": [
            {
                "id": "000",
                "scored": {
                    "vendor": True,
                    "vendor_close": True,
                    "date": True,
                    "total": False,
                    "address": True,
                },
                "flags": ["LOW_EXTRACTION_CONFIDENCE"],
                "seconds": 9.0,
                "tokens": 2000,
                "method": "vision",
                "extracted": {"vendor": "A", "date": "2018-01-01", "total": "1"},
                "label": {"company": "A", "date": "01/01/2018", "total": "2"},
            }
        ],
        "fields": {
            "vendor": [1, 1],
            "vendor_close": [1, 1],
            "date": [1, 1],
            "total": [0, 1],
            "address": [1, 1],
        },
    }
    md = render_report(meta, s, gen, ask_res, scans)
    assert "| Straight-through rate on clean invoices | ≥ 85% | 66.7% | FAIL |" in md
    assert "| Exception detection recall | ≥ 90% | 100.0% | PASS |" in md
    assert "not measurable: free tier" in md and "Unscored (provider outage" in md and "`e`" in md
    assert "These are receipts, not invoices" in md and "Reading these numbers honestly" in md
    assert (
        "`c`: status EXCEPTION (expected AUTO_APPROVED)" in md
    )  # disagreements are listed, not hidden
    assert md.count("PASS") + md.count("FAIL") >= 5


def test_cost_is_computed_only_when_prices_are_configured() -> None:
    gen = {
        "cases": [case("a", [], [], "AUTO_APPROVED", "AUTO_APPROVED")],
        "fields": {"total": [1, 1]},
        "unscored": [],
    }
    assert summarise(gen, Settings(llm_price_out_inr_per_mtok=100.0))[
        "cost_inr_mean"
    ] == pytest.approx(0.8)


def test_provider_failures_in_ask_are_inconclusive_not_wrong() -> None:
    gen = {
        "cases": [case("a", [], [], "AUTO_APPROVED", "AUTO_APPROVED")],
        "fields": {"total": [1, 1]},
        "unscored": [],
    }
    ask_res = {
        "examples": [
            {"question": "q1", "ok": True, "sql": "SELECT 1", "rows": 1},
            {
                "question": "q2",
                "ok": False,
                "error": "AskError: the provider failed",
                "inconclusive": True,
            },
            {"question": "q3", "ok": False, "error": "AskRejected: wrong"},  # a real miss
        ],
        "hostile": [{"question": "x", "refused": True}, {"question": "y", "refused": None}],
        "invoices_unchanged": True,
    }
    meta = {
        "when": "now",
        "model": "m",
        "commit": "abc",
        "labels_sha": "f" * 64,
        "parts": {"generated": {"when": "t", "model": "m"}},
    }
    md = render_report(meta, summarise(gen, Settings()), gen, ask_res, None)
    assert (
        "| Ask: example questions answered correctly | — | 1/2 (1 inconclusive: provider unavailable) | — |"
        in md
    )
    assert "1/1, invoices unchanged: True (1 inconclusive: provider unavailable) | PASS" in md
    assert "**ask**: not run yet" in md and "**generated**: t · model `m`" in md


def test_report_states_its_sample_sizes_and_what_is_incomplete() -> None:
    from eval.run_eval import mark_provider_failures

    gen = {
        "cases": [case("a", [], [], "AUTO_APPROVED", "AUTO_APPROVED")],
        "fields": {"total": [1, 1]},
        "unscored": [],
    }
    legacy_ask = {  # stored before provider failures were tracked
        "examples": [
            {"question": "q1", "ok": True, "rows": 1, "sql": "SELECT 1"},
            {"question": "q2", "ok": False, "error": "AskError: provider down"},
        ],
        "hostile": [{"question": "x", "refused": True}],
        "invoices_unchanged": True,
    }
    ask_res = mark_provider_failures(legacy_ask)
    assert (
        ask_res is not None
        and ask_res["examples"][1]["inconclusive"] is True
        and "inconclusive" not in ask_res["examples"][0]
    )
    assert mark_provider_failures(ask_res) == ask_res  # idempotent
    scans = {
        "docs": [
            {
                "id": "000",
                "scored": {
                    "vendor": True,
                    "vendor_close": True,
                    "date": True,
                    "total": True,
                    "address": True,
                },
                "flags": [],
                "seconds": 5.0,
                "tokens": 1,
                "method": "vision",
                "extracted": {"vendor": "A", "date": "2018-01-01", "total": "1"},
                "label": {"company": "A", "date": "01/01/2018", "total": "1"},
            },
            {"id": "060", "unscored": True},
        ],
        "fields": {
            "vendor": [1, 1],
            "vendor_close": [1, 1],
            "date": [1, 1],
            "total": [1, 1],
            "address": [1, 1],
        },
    }
    meta = {
        "when": "now",
        "model": "m",
        "commit": "abc",
        "labels_sha": "f" * 64,
        "parts": {"generated": {"when": "t", "model": "m"}},
    }
    md = render_report(meta, summarise(gen, Settings()), gen, ask_res, scans)
    assert "1 of 2 example questions and 1 of 1 hostile prompts gave a conclusive result" in md
    assert "1 of 2 receipts scored" in md and "**Incomplete:**" in md and "--parts ask,scans" in md
    assert (
        "model `m`" not in md.split("## Sample sizes")[0].split("Report built")[1].split("\n")[0]
    )  # no single model claimed in the header
