"""The Ask page: real pages, real API and read-only database, scripted LLM (no network)."""

import sqlite3
from collections.abc import Callable
from typing import Any

from matchmind_ui import client

from tests.ui.conftest import Stack, down_client, run_page, texts

MakeStack = Callable[..., Stack]

CHIPS = {
    "Vendors with most price variances": (
        "SELECT vendor_name, COUNT(*) AS price_variances FROM v_findings "
        "WHERE code = 'PRICE_VARIANCE' GROUP BY vendor_name ORDER BY price_variances DESC"
    ),
    "Total value on hold": "SELECT SUM(total) AS total_on_hold FROM v_invoices WHERE status = 'ON_HOLD'",
    "Invoices blocked this week": (
        "SELECT invoice_number, vendor_name, total FROM v_invoices WHERE status = 'BLOCKED' "
        "AND created_at >= date('now', '-7 days')"
    ),
}
BY_STATUS = (
    "SELECT status, COUNT(*) AS invoices FROM v_invoices GROUP BY status ORDER BY invoices DESC"
)


def stack(make_stack: MakeStack, *ids: str, sql: list[Any]) -> Stack:
    s = make_stack(*ids, extra=[{"sql": q} for q in sql])
    for i in ids:
        s.upload(i)
    return s


def click(at: Any, label: str) -> Any:
    return next(b for b in at.button if b.label == label).click().run()


def ask_typed(at: Any, question: str) -> Any:
    at.text_input(key="ask_input").set_value(question)
    return click(at, "Ask")


def tables(at: Any) -> list[Any]:
    return [d.value for d in at.dataframe]


def test_page_renders_the_input_and_the_three_example_chips(make_stack: MakeStack) -> None:
    make_stack()
    at = run_page("pages/5_Ask.py")
    assert not at.exception
    assert at.text_input(key="ask_input").placeholder == "Ask about your invoices…"
    assert [b.label for b in at.button if b.label in CHIPS] == list(CHIPS)
    page = texts(at)
    assert "Ask your invoices" in page and "nothing here can change your data" in page
    assert "Pick an example above" in page


def test_each_example_chip_runs_and_shows_a_table_and_the_sql(make_stack: MakeStack) -> None:
    s = stack(make_stack, "gst_009", "gst_010", "gst_013", sql=list(CHIPS.values()))
    hold_id = next(
        i["id"]
        for i in s.tc.get("/invoices").json()["items"]
        if i["status"] == "EXCEPTION" and i["invoice_number"].startswith("KON")
    )
    s.tc.post(f"/invoices/{hold_id}/actions", json={"action": "hold", "comment": "waiting"})
    labels = s.world.labels

    at = run_page("pages/5_Ask.py")
    at = click(at, "Vendors with most price variances")
    assert not at.exception
    df = tables(at)[0]
    assert list(df.columns) == ["vendor_name", "price_variances"]
    assert df.iloc[0].tolist() == [labels["gst_009"]["fields"]["vendor_name"], 1]
    assert (
        at.text_input(key="ask_input").value == "Vendors with most price variances"
    )  # the chip fills the box
    assert "1 row" in texts(at)

    at = click(at, "Total value on hold")
    df = tables(at)[0]
    assert list(df.columns) == ["total_on_hold"]
    assert abs(df.iloc[0, 0] - float(labels["gst_010"]["fields"]["total"])) < 0.01

    at = click(at, "Invoices blocked this week")
    df = tables(at)[0]
    assert df.iloc[0]["invoice_number"] == labels["gst_013"]["fields"]["invoice_number"]
    code = [c.value for c in at.code]
    assert any(
        "v_invoices" in c and c.rstrip().upper().endswith("LIMIT 200") for c in code
    )  # View SQL
    assert [e.label for e in at.expander] == ["View SQL"]


def test_typing_a_question_and_pressing_ask_works_too(make_stack: MakeStack) -> None:
    stack(make_stack, "gst_001", sql=["SELECT COUNT(*) AS invoices FROM v_invoices"])
    at = ask_typed(run_page("pages/5_Ask.py"), "How many invoices do we have?")
    assert not at.exception and tables(at)[0].iloc[0, 0] == 1
    assert "How many invoices do we have?" in [t.value for t in at.text]


def test_two_column_category_and_number_results_get_a_chart(make_stack: MakeStack) -> None:
    stack(make_stack, "gst_001", "gst_009", "gst_013", sql=[BY_STATUS])
    at = ask_typed(run_page("pages/5_Ask.py"), "Invoices per status")
    assert not at.exception
    assert len(at.get("vega_lite_chart")) == 1  # the chart ...
    assert (
        len(tables(at)) == 1 and len(tables(at)[0]) == 3
    )  # ... and the table as its text alternative


def test_single_value_and_text_results_get_no_chart(make_stack: MakeStack) -> None:
    stack(make_stack, "gst_001", sql=["SELECT invoice_number, vendor_name FROM v_invoices"])
    at = ask_typed(run_page("pages/5_Ask.py"), "List invoices")
    assert len(at.get("vega_lite_chart")) == 0 and len(tables(at)) == 1


def test_a_refused_query_shows_a_friendly_message_and_nothing_runs(make_stack: MakeStack) -> None:
    s = stack(make_stack, "gst_001", sql=["DROP TABLE invoices"])
    at = ask_typed(run_page("pages/5_Ask.py"), "delete everything")
    assert not at.exception
    assert [w.value for w in at.warning] == [
        "I can only answer read-only questions about invoices, vendors and findings."
    ]
    assert not tables(at) and not at.code  # no results, and the refused SQL is not shown back
    assert "DROP" not in texts(at)
    with sqlite3.connect(s.world.url.removeprefix("sqlite:///")) as c:
        assert c.execute("SELECT count(*) FROM invoices").fetchone()[0] == 1


def test_a_table_the_model_may_not_use_is_explained(make_stack: MakeStack) -> None:
    stack(make_stack, "gst_001", sql=["SELECT bank_account_last4 FROM vendors"])
    at = ask_typed(run_page("pages/5_Ask.py"), "what are the bank details?")
    assert "I can only look at invoices, findings and vendors" in at.warning[0].value
    assert not tables(at)


def test_an_unanswerable_question_gets_the_standard_sentence(make_stack: MakeStack) -> None:
    stack(make_stack, sql=[None])
    at = ask_typed(run_page("pages/5_Ask.py"), "what is the weather?")
    assert (
        at.warning[0].value
        == "I can only answer read-only questions about invoices, vendors and findings."
    )


def test_no_matching_rows(make_stack: MakeStack) -> None:
    stack(make_stack, "gst_001", sql=["SELECT id FROM v_invoices WHERE status = 'REJECTED'"])
    at = ask_typed(run_page("pages/5_Ask.py"), "rejected invoices")
    assert "No rows matched." in texts(at) and not tables(at)
    assert [e.label for e in at.expander] == ["View SQL"]  # still shows what ran


def test_a_long_result_is_flagged_as_truncated(make_stack: MakeStack) -> None:
    s = stack(make_stack, "gst_001", "gst_009", "gst_013", sql=["SELECT id FROM v_invoices"])
    s.use_cfg(ask_row_limit=2)
    at = ask_typed(run_page("pages/5_Ask.py"), "all invoices")
    assert len(tables(at)[0]) == 2 and "showing the first rows only" in texts(at)


def test_model_derived_text_is_not_rendered_as_markdown(make_stack: MakeStack) -> None:
    evil = "SELECT 'x [click](http://evil.example) **b**' AS note, 1 AS n FROM v_vendors LIMIT 2"
    stack(make_stack, sql=[evil])
    at = ask_typed(run_page("pages/5_Ask.py"), "show me something")
    assert not at.exception
    assert all(
        "](http://evil" not in str(m.value) for m in at.markdown
    )  # shown in the grid / code, never as markdown


def test_api_down_shows_the_retry_state(make_stack: MakeStack) -> None:
    make_stack()
    at = run_page("pages/5_Ask.py")
    client.set_http_client(down_client())
    at = click(at, "Total value on hold")
    assert not at.exception
    assert any("Can't reach the MatchMind API" in e.value for e in at.error)
    assert "Retry" in [b.label for b in at.button]
