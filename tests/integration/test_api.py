"""API tests: FastAPI TestClient, scripted LLM, seeded SQLite. No network.

TestClient runs background tasks before it returns, so after POST /invoices the invoice is
already processed when we GET it.
"""

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.deps import get_cfg, get_llm_factory, get_session_factory
from app.main import app
from core.config import Settings
from core.db import models as m
from core.db import repo
from core.llm import LLMError
from tests.fakes import FakeLLM, blank_pdf, final
from tests.integration.conftest import World

OK = final(
    '{"summary": "Checked.", "suggested_po": null, "reviewer_hint": null, "email_needed": false}'
)
EMAIL = {
    "subject": "Invoice question",
    "intro": "Dear supplier, we reviewed your invoice.",
    "closing": "Kind regards, Accounts Payable",
}


class Api:
    def __init__(self, world: World, client: TestClient, llm: FakeLLM) -> None:
        self.world, self.client, self.llm = world, client, llm

    def upload(self, inv_id: str) -> str:
        data = self.world.file(inv_id)
        r = self.client.post(
            "/invoices", files=[("files", (f"{inv_id}.pdf", data, "application/pdf"))]
        )
        assert r.status_code == 202, r.text
        return str(r.json()["invoices"][0]["id"])

    def detail(self, invoice_id: str) -> dict[str, Any]:
        r = self.client.get(f"/invoices/{invoice_id}")
        assert r.status_code == 200
        return r.json()  # type: ignore[no-any-return]

    def act(
        self, invoice_id: str, action: str, comment: str | None = None, who: str = "priya"
    ) -> Any:
        return self.client.post(
            f"/invoices/{invoice_id}/actions",
            json={"action": action, "comment": comment},
            headers={"X-Reviewer": who},
        )

    def use_cfg(self, **over: Any) -> Settings:
        cfg = self.world.cfg.model_copy(update=over)
        app.dependency_overrides[get_cfg] = lambda: cfg
        return cfg


@pytest.fixture
def make_api(world: World) -> Iterator[Callable[..., Api]]:
    def build(*ids: str, extra: list[Any] | None = None, steps: int | None = None) -> Api:
        llm = FakeLLM(
            *[world.payload(i) for i in ids],
            *(extra or []),
            steps=[OK] * (steps if steps is not None else len(ids)),
        )
        app.dependency_overrides[get_session_factory] = lambda: world.factory
        app.dependency_overrides[get_llm_factory] = lambda: (lambda: llm)
        app.dependency_overrides[get_cfg] = lambda: world.cfg
        return Api(world, TestClient(app, raise_server_exceptions=False), llm)

    yield build
    app.dependency_overrides.clear()


def test_upload_process_approve_and_audit_trail(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_009")
    inv_id = api.upload("gst_009")

    d = api.detail(inv_id)
    assert d["status"] == "EXCEPTION"
    assert [f["code"] for f in d["findings"]] == ["PRICE_VARIANCE"]
    assert d["extracted"]["invoice_number"] and d["po"]["po_number"] == "PO-1009" and d["grns"]
    assert d["agent_summary"]["summary"] == "Checked." and d["agent_steps"]
    assert [(a["actor"], a["action"], a["from_status"], a["to_status"]) for a in d["audit"]] == [
        ("system", "process", "EXTRACTED", "EXCEPTION")
    ]

    r = api.act(inv_id, "approve", "within contract tolerance")
    assert r.status_code == 200
    assert r.json() == {
        "id": inv_id,
        "status": "APPROVED",
        "previous_status": "EXCEPTION",
        "actor": "priya",
    }

    d = api.detail(inv_id)
    assert d["status"] == "APPROVED"
    last = d["audit"][-1]
    assert (
        last["actor"],
        last["action"],
        last["from_status"],
        last["to_status"],
        last["comment"],
    ) == ("priya", "approve", "EXCEPTION", "APPROVED", "within contract tolerance")
    assert last["at"]
    assert (
        api.client.get("/invoices", params={"status": "APPROVED"}).json()["items"][0]["id"]
        == inv_id
    )

    m_ = api.client.get("/metrics").json()
    assert m_["invoices"] == 1 and m_["by_status"] == {"APPROVED": 1}
    assert m_["stp_rate"] == 0.0 and m_["decided"] == 1  # reviewer-approved is not straight-through
    assert m_["exceptions_by_code"] == {"PRICE_VARIANCE": 1}
    assert m_["llm_calls"] == 2 and m_["llm_input_tokens"] > 0  # extraction + agent final turn
    assert m_["avg_processing_seconds"] is not None and m_["avg_processing_seconds"] >= 0


def test_status_is_extracted_while_the_agent_runs(world: World) -> None:
    seen: list[str] = []

    class Spy(FakeLLM):
        def generate_step(self, *a: Any, **kw: Any) -> Any:
            with world.factory() as s:
                seen.append(s.scalars(select(m.Invoice.status)).one())
            return super().generate_step(*a, **kw)

    from core.pipeline import process_invoice

    llm = Spy(world.payload("gst_001"), steps=[OK])
    r = process_invoice(world.file("gst_001"), world.session, llm, world.cfg)
    assert seen == ["EXTRACTED"] and r.status == "AUTO_APPROVED"


def test_straight_through_rate(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_001", "gst_009")
    api.upload("gst_001")
    api.upload("gst_009")
    mt = api.client.get("/metrics").json()
    assert mt["stp_count"] == 1 and mt["decided"] == 2 and mt["stp_rate"] == 0.5


# ---- illegal transitions -------------------------------------------------------------------


def test_actions_on_terminal_and_auto_approved_invoices_are_409(
    make_api: Callable[..., Api],
) -> None:
    api = make_api("gst_001", "gst_009")
    auto, exc = api.upload("gst_001"), api.upload("gst_009")
    assert api.detail(auto)["status"] == "AUTO_APPROVED"
    for action in ("approve", "reject", "hold"):
        assert api.act(auto, action, "some comment").status_code == 409
    assert api.act(exc, "approve").status_code == 200  # approving an exception needs no comment
    for action in ("approve", "reject", "hold"):
        r = api.act(exc, action, "again")
        assert r.status_code == 409 and "APPROVED" in r.json()["detail"]


def test_comment_required_to_reject_or_hold(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_009")
    inv = api.upload("gst_009")
    assert api.act(inv, "reject").status_code == 422
    assert api.act(inv, "hold", "   ").status_code == 422
    assert api.client.post(f"/invoices/{inv}/actions", json={"action": "delete"}).status_code == 422
    assert api.detail(inv)["status"] == "EXCEPTION"  # nothing changed
    assert len(api.detail(inv)["audit"]) == 1


def test_unknown_invoice_is_404(make_api: Callable[..., Api]) -> None:
    api = make_api()
    assert api.client.get("/invoices/nope").status_code == 404
    assert api.act("nope", "reject", "x").status_code == 404
    assert api.client.post("/invoices/nope/reprocess").status_code == 404
    assert api.client.post("/invoices/nope/email-draft").status_code == 404
    assert api.client.get("/invoices/nope/file").status_code == 404


def test_blocked_invoice_cannot_be_approved_by_default(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_013")
    inv = api.upload("gst_013")
    assert api.detail(inv)["status"] == "BLOCKED"
    r = api.act(inv, "approve", "I have checked this invoice thoroughly, please pay")
    assert r.status_code == 409 and "BLOCKED" in r.json()["detail"]
    assert api.detail(inv)["status"] == "BLOCKED"
    assert api.act(inv, "hold", "waiting for supplier").status_code == 200
    assert api.detail(inv)["status"] == "ON_HOLD"
    assert api.act(inv, "approve", "ok go ahead and pay it now").status_code == 409  # not from hold
    assert api.act(inv, "reject", "supplier never replied").status_code == 200
    assert api.detail(inv)["status"] == "REJECTED"
    assert [a["to_status"] for a in api.detail(inv)["audit"]] == ["BLOCKED", "ON_HOLD", "REJECTED"]


def test_blocked_override_when_enabled_needs_a_real_reason(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_013")
    inv = api.upload("gst_013")
    api.use_cfg(allow_blocked_approval=True)
    assert api.act(inv, "approve", "too short").status_code == 422
    assert api.act(inv, "approve").status_code == 422
    assert api.act(inv, "approve", "Vendor confirmed by phone, PO reassigned").status_code == 200
    assert api.detail(inv)["status"] == "APPROVED"


def test_action_on_an_invoice_still_processing_is_409(
    make_api: Callable[..., Api], world: World
) -> None:
    api = make_api()
    repo.insert_received(world.session, "stuck", str(world.inv_dir / "gst_001.pdf"), None)
    assert api.act("stuck", "approve").status_code == 409
    assert api.client.post("/invoices/stuck/reprocess").status_code == 409


def test_stale_status_loses_the_compare_and_set(world: World) -> None:
    repo.insert_received(world.session, "x1", "p", None)
    repo.set_status(world.session, "x1", "EXCEPTION")
    assert repo.transition(world.session, "x1", "EXCEPTION", "REJECTED", "a", "reject", "c")
    assert not repo.transition(world.session, "x1", "EXCEPTION", "APPROVED", "b", "approve", None)
    assert world.session.get(m.Invoice, "x1").status == "REJECTED"  # type: ignore[union-attr]
    assert (
        len(world.session.scalars(select(m.AuditLog).where(m.AuditLog.invoice_id == "x1")).all())
        == 1
    )


# ---- upload checks ------------------------------------------------------------------------


def post_files(api: Api, *files: tuple[str, bytes]) -> Any:
    return api.client.post(
        "/invoices", files=[("files", (n, b, "application/pdf")) for n, b in files]
    )


def test_executable_renamed_pdf_is_rejected_415(make_api: Callable[..., Api]) -> None:
    api = make_api()
    r = post_files(api, ("invoice.pdf", b"MZ\x90\x00" + b"\x00" * 200))
    assert r.status_code == 415
    assert r.json()["detail"]["rejected"][0]["reason"] == "type"
    assert api.client.get("/invoices").json()["total"] == 0  # nothing stored


def test_oversize_and_page_cap_and_file_count(make_api: Callable[..., Api]) -> None:
    api = make_api()
    api.use_cfg(max_upload_mb=1)
    assert post_files(api, ("big.pdf", b"%PDF-1.4" + b"0" * (1024 * 1024 + 10))).status_code == 413
    api.use_cfg(max_pdf_pages=2)
    assert post_files(api, ("long.pdf", blank_pdf(3))).status_code == 422
    api.use_cfg(max_files_per_upload=2)
    three = [(f"{i}.pdf", blank_pdf()) for i in range(3)]
    assert post_files(api, *three).status_code == 422
    assert api.client.post("/invoices").status_code == 422  # no files at all
    assert api.client.get("/invoices").json()["total"] == 0


def test_mixed_batch_accepts_good_files_and_reports_bad_ones(
    make_api: Callable[..., Api], world: World
) -> None:
    api = make_api("gst_001")
    r = post_files(
        api,
        ("evil.pdf", b"MZ\x90\x00" + b"\x00" * 50),
        ("../../etc/passwd.pdf", world.file("gst_001")),
    )
    assert r.status_code == 202
    body = r.json()
    assert len(body["invoices"]) == 1 and body["rejected"][0]["reason"] == "type"
    assert body["invoices"][0]["filename"] == "passwd.pdf"  # path stripped, name never used on disk
    stored = Path(world.cfg.upload_dir)
    assert all(p.name.startswith(body["invoices"][0]["id"]) for p in stored.iterdir())


def test_corrupt_pdf_is_accepted_then_blocked_without_leaking(make_api: Callable[..., Api]) -> None:
    api = make_api()
    r = post_files(api, ("scan.pdf", b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog\n\x00\xff truncated"))
    assert r.status_code == 202
    d = api.detail(r.json()["invoices"][0]["id"])
    assert d["status"] == "BLOCKED" and d["findings"][0]["code"] == "EXTRACTION_FAILED"
    assert "Traceback" not in json.dumps(d)


# ---- list, file, reprocess, email ----------------------------------------------------------


def test_list_filters_and_sorting(make_api: Callable[..., Api], world: World) -> None:
    ids = ["gst_001", "gst_009", "gst_010", "gst_013"]
    api = make_api(*ids)
    by = {i: api.upload(i) for i in ids}
    items = api.client.get("/invoices").json()["items"]
    assert items[0]["id"] == by["gst_013"] and items[0]["status"] == "BLOCKED"  # blocked first
    assert items[0]["top_finding"] == "VENDOR_MISMATCH"
    assert items[-1]["id"] == by["gst_001"]  # auto-approved last
    exc = [i for i in items if i["status"] == "EXCEPTION"]
    assert [float(i["total"]) for i in exc] == sorted(
        (float(i["total"]) for i in exc), reverse=True
    )

    got = api.client.get("/invoices", params={"status": "exception,blocked"}).json()
    assert got["total"] == 3 and {i["status"] for i in got["items"]} == {"EXCEPTION", "BLOCKED"}
    name = world.labels["gst_009"]["fields"]["vendor_name"]
    v = api.client.get("/invoices", params={"vendor": name[:6].lower()}).json()
    assert by["gst_009"] in {i["id"] for i in v["items"]} and all(i["vendor"] for i in v["items"])
    amt = api.client.get("/invoices", params={"sort": "amount"}).json()["items"]
    assert [float(i["total"]) for i in amt] == sorted(
        (float(i["total"]) for i in amt), reverse=True
    )
    names = [
        i["vendor"] for i in api.client.get("/invoices", params={"sort": "vendor"}).json()["items"]
    ]
    assert names == sorted(names)
    page = api.client.get("/invoices", params={"limit": 2, "offset": 1}).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    assert api.client.get("/invoices", params={"sort": "colour"}).status_code == 422
    assert api.client.get("/invoices", params={"status": "DONE"}).status_code == 422
    assert api.client.get("/invoices", params={"limit": 0}).status_code == 422


def test_original_file_is_served_and_a_tampered_path_is_not(
    make_api: Callable[..., Api], world: World
) -> None:
    api = make_api("gst_001")
    inv = api.upload("gst_001")
    r = api.client.get(f"/invoices/{inv}/file")
    assert r.status_code == 200 and r.content == world.file("gst_001")
    assert (
        r.headers["content-type"] == "application/pdf"
        and r.headers["x-content-type-options"] == "nosniff"
    )
    row = world.session.get(m.Invoice, inv)
    assert row is not None
    row.file_path = str(world.inv_dir / "gst_002.pdf")  # a real file, but outside the upload dir
    world.session.commit()
    assert api.client.get(f"/invoices/{inv}/file").status_code == 404


def test_reprocess_reruns_the_pipeline_and_keeps_the_audit_history(
    make_api: Callable[..., Api],
) -> None:
    api = make_api("gst_013", "gst_013")
    inv = api.upload("gst_013")
    before = api.detail(inv)["findings"]
    assert api.act(inv, "hold", "asked supplier for corrected invoice").status_code == 200
    r = api.client.post(f"/invoices/{inv}/reprocess", headers={"X-Reviewer": "rahul"})
    assert r.status_code == 202
    d = api.detail(inv)
    assert d["status"] == "BLOCKED" and d["findings"] == before  # replaced, not duplicated
    assert [(a["action"], a["to_status"]) for a in d["audit"]] == [
        ("process", "BLOCKED"),
        ("hold", "ON_HOLD"),
        ("reprocess", "RECEIVED"),
        ("process", "BLOCKED"),
    ]
    assert d["audit"][2]["actor"] == "rahul"
    assert api.client.get("/metrics").json()["decided"] == 1  # still one invoice


def test_reprocess_is_refused_for_closed_invoices(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_001", "gst_009")
    auto, exc = api.upload("gst_001"), api.upload("gst_009")
    api.act(exc, "reject", "not ours")
    assert api.client.post(f"/invoices/{auto}/reprocess").status_code == 409
    assert api.client.post(f"/invoices/{exc}/reprocess").status_code == 409


def test_email_draft_uses_rule_messages_and_is_never_sent(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_009", extra=[EMAIL])
    inv = api.upload("gst_009")
    msg = api.detail(inv)["findings"][0]["message"]
    r = api.client.post(f"/invoices/{inv}/email-draft", headers={"X-Reviewer": "priya"})
    assert r.status_code == 200
    body = r.json()
    assert body["sent"] is False and body["to"].endswith(".example")
    assert msg in body["body"]  # the discrepancy text is the rule's, not the model's
    assert body["body"].startswith(EMAIL["intro"]) and body["body"].endswith(EMAIL["closing"])
    d = api.detail(inv)
    assert d["email_draft"]["body"] == body["body"]
    assert d["audit"][-1]["action"] == "email_draft" and d["audit"][-1]["actor"] == "priya"
    assert d["status"] == "EXCEPTION"  # drafting changes nothing about the status
    assert api.client.get("/metrics").json()["llm_calls"] == 3  # extract + agent + email


def test_email_does_not_leak_master_bank_or_gstin_details(
    make_api: Callable[..., Api], world: World
) -> None:
    api = make_api("gst_014", extra=[EMAIL])
    inv = api.upload("gst_014")
    body = api.client.post(f"/invoices/{inv}/email-draft").json()["body"]
    master = world.session.scalar(select(m.Vendor.bank_account_last4).where(m.Vendor.id == "V011"))
    assert "bank details" in body and f"ending {master}" not in body
    assert "PO" in body  # the PO_CLOSED point is still there, in the rule's words


def test_email_refused_when_nothing_is_supplier_facing(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_001", "gst_022", extra=[EMAIL])
    clean, injected = api.upload("gst_001"), api.upload("gst_022")
    assert api.client.post(f"/invoices/{clean}/email-draft").status_code == 409
    r = api.client.post(f"/invoices/{injected}/email-draft")  # only an internal flag
    assert r.status_code == 409 and "supplier" in r.json()["detail"]


def test_email_llm_failure_is_503_and_generic(make_api: Callable[..., Api]) -> None:
    api = make_api("gst_009", extra=[LLMError("boom sk-SECRET-1234567890")])
    inv = api.upload("gst_009")
    r = api.client.post(f"/invoices/{inv}/email-draft")
    assert r.status_code == 503 and "SECRET" not in r.text
    api.llm.responses.append({"subject": "x"})  # wrong shape from the model
    assert api.client.post(f"/invoices/{inv}/email-draft").status_code == 503


def test_nothing_in_the_app_can_send_email_or_edit_the_audit_log() -> None:
    src = "".join(
        p.read_text(encoding="utf-8")
        for p in [*Path("app").rglob("*.py"), Path("core/email_draft.py")]
    )
    for banned in (
        "smtplib",
        "sendmail",
        "send_message",
        "httpx",
        "requests",
        "mailgun",
        "sendgrid",
    ):
        assert banned not in src, banned
    everything = "".join(
        p.read_text(encoding="utf-8")
        for p in [*Path("app").rglob("*.py"), *Path("core").rglob("*.py")]
    )
    assert "delete(m.AuditLog" not in everything and "update(m.AuditLog" not in everything


# ---- robustness ---------------------------------------------------------------------------


def test_background_crash_blocks_the_invoice_without_leaking(
    make_api: Callable[..., Api], world: World
) -> None:
    api = make_api()

    def boom() -> Any:
        raise RuntimeError("secret-key-ABC123 at C:\\Users\\x\\app.py line 9")

    app.dependency_overrides[get_llm_factory] = lambda: boom
    inv = api.upload("gst_001")
    d = api.detail(inv)
    assert d["status"] == "BLOCKED" and d["findings"][0]["code"] == "EXTRACTION_FAILED"
    assert "secret-key" not in json.dumps(d) and "Users" not in json.dumps(d)


def test_unhandled_error_returns_a_generic_500(
    make_api: Callable[..., Api], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = make_api()
    monkeypatch.setattr(
        "core.db.queries.metrics",
        lambda s: (_ for _ in ()).throw(ValueError("boom C:\\secret\\path")),
    )
    r = api.client.get("/metrics")
    assert r.status_code == 500 and r.json() == {"detail": "Internal server error."}


def test_docs_openapi_health_and_ask_stub(make_api: Callable[..., Api]) -> None:
    api = make_api()
    assert api.client.get("/docs").status_code == 200
    paths = api.client.get("/openapi.json").json()["paths"]
    assert {
        "/invoices",
        "/invoices/{invoice_id}",
        "/invoices/{invoice_id}/file",
        "/invoices/{invoice_id}/actions",
        "/invoices/{invoice_id}/email-draft",
        "/invoices/{invoice_id}/reprocess",
        "/metrics",
        "/ask",
        "/health",
    } <= set(paths)
    assert api.client.get("/health").json() == {"status": "ok"}
    assert api.client.post("/ask", json={"question": "top vendors?"}).status_code == 501
    empty = api.client.get("/metrics").json()
    assert empty["invoices"] == 0 and empty["stp_rate"] is None and empty["llm_calls"] == 0


# ---- additions for the UI (Phase 6) -------------------------------------------------------


def test_public_config_is_a_whitelist_and_follows_settings(make_api: Callable[..., Api]) -> None:
    api = make_api()
    body = api.client.get("/config").json()
    assert set(body) == {
        "allow_blocked_approval",
        "override_min_chars",
        "max_upload_mb",
        "max_files_per_upload",
        "min_extraction_confidence",
    }
    assert body["allow_blocked_approval"] is False
    api.use_cfg(allow_blocked_approval=True)
    assert api.client.get("/config").json()["allow_blocked_approval"] is True
    assert "key" not in api.client.get("/config").text.lower()


def test_comparison_pairs_lines_and_flags_come_from_the_findings(
    make_api: Callable[..., Api],
) -> None:
    api = make_api("gst_009", "gst_010", "gst_011", "gst_012", "gst_001")
    price, receipt, po_qty, no_po, clean = (
        api.upload(i) for i in ("gst_009", "gst_010", "gst_011", "gst_012", "gst_001")
    )

    rows = api.detail(price)["comparison"]
    assert [r["flags"] for r in rows if r["line_no"] == 2] == [["price"]]
    assert all(r["flags"] == [] for r in rows if r["line_no"] != 2)
    r2 = next(r for r in rows if r["line_no"] == 2)
    assert float(r2["inv_price"]) > float(r2["po_price"]) and r2["po_qty"] and r2["grn_qty"]

    assert api.detail(receipt)["comparison"][0]["flags"] == ["qty_receipt"]
    assert float(api.detail(receipt)["comparison"][0]["grn_qty"]) < float(
        api.detail(receipt)["comparison"][0]["inv_qty"]
    )
    assert api.detail(po_qty)["comparison"][0]["flags"] == ["qty_po"]

    missing = api.detail(no_po)["comparison"]  # PO not found: invoice side only, nothing to flag
    assert missing and all(
        r["po_qty"] is None and r["po_price"] is None and r["flags"] == [] for r in missing
    )
    assert all(r["flags"] == [] for r in api.detail(clean)["comparison"])


def test_metrics_for_home_and_analytics(make_api: Callable[..., Api], world: World) -> None:
    api = make_api("gst_001", "gst_009", "gst_013")
    ids = {i: api.upload(i) for i in ("gst_001", "gst_009", "gst_013")}
    mt = api.client.get("/metrics").json()

    open_total = sum(float(world.labels[i]["fields"]["total"]) for i in ("gst_009", "gst_013"))
    assert float(mt["value_at_risk_inr"]) == pytest.approx(open_total)  # EXCEPTION + BLOCKED only
    assert mt["value_at_risk_other_currency_invoices"] == 0
    assert (
        len(mt["stp_by_day"]) == 1
        and mt["stp_by_day"][0]["decided"] == 3
        and mt["stp_by_day"][0]["stp"] == 1
    )
    vendors = {v["vendor"]: v for v in mt["top_vendors"]}
    assert (
        sum(v["flagged_invoices"] for v in vendors.values()) == 2
    )  # the clean invoice is not flagged
    assert sum(float(v["value_at_risk"]) for v in vendors.values()) == pytest.approx(open_total)
    # closing an invoice removes it from value at risk
    api.act(ids["gst_009"], "reject", "not ours")
    after = api.client.get("/metrics").json()
    assert float(after["value_at_risk_inr"]) == pytest.approx(
        float(world.labels["gst_013"]["fields"]["total"])
    )
