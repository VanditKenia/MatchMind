"""Public demo mode: bundled samples only, hourly caps, and recorded-output fallback.

An empty FakeLLM stands for a live model that is down (it raises LLMError), a scripted one for a
healthy model. Replay uses the committed recordings in demo/cache, so these tests also prove the
recordings still reproduce the labelled outcomes through the real pipeline and rules."""

import hashlib
import json
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.deps import (
    get_ask_recordings,
    get_cfg,
    get_demo_state,
    get_llm_factory,
    get_ro_connect,
    get_session_factory,
)
from app.main import app
from core.ask import make_ro_connect
from core.demo import REPLAY_NOTE, DemoState
from tests.fakes import FakeLLM
from tests.integration.conftest import OK, World

CACHE = Path("demo/cache")


class Demo:
    def __init__(self, world: World, tc: TestClient, llm: FakeLLM, state: DemoState) -> None:
        self.world, self.tc, self.llm, self.state = world, tc, llm, state

    def process(self, *names: str, ip: str | None = None) -> list[dict[str, Any]]:
        r = self.tc.post(
            "/demo/process",
            json={"names": list(names)},
            headers={"X-Forwarded-For": ip} if ip else {},
        )
        assert r.status_code == 202, r.text
        return list(r.json()["invoices"])

    def detail(self, invoice_id: str) -> dict[str, Any]:
        return self.tc.get(f"/invoices/{invoice_id}").json()  # type: ignore[no-any-return]

    def one(self, name: str, **kw: Any) -> dict[str, Any]:
        return self.detail(self.process(name, **kw)[0]["id"])


@pytest.fixture
def make_demo(world: World, tmp_path: Path) -> Iterator[Callable[..., Demo]]:
    def build(llm: FakeLLM | None = None, state: DemoState | None = None, **cfg_over: Any) -> Demo:
        snap = tmp_path / "snapshot.sqlite"
        shutil.copyfile(world.url.removeprefix("sqlite:///"), snap)
        cfg = world.cfg.model_copy(
            update={
                "demo_mode": True,
                "demo_sample_dir": str(world.inv_dir),
                "demo_labels_dir": "eval/labels",
                "demo_cache_dir": str(CACHE),
                "demo_snapshot": str(snap),
                **cfg_over,
            }
        )
        llm = (
            llm if llm is not None else FakeLLM()
        )  # empty: every live call fails, like a dead model
        st = state or DemoState(100, 100, 100)
        app.dependency_overrides[get_session_factory] = lambda: world.factory
        app.dependency_overrides[get_llm_factory] = lambda: (lambda: llm)
        app.dependency_overrides[get_cfg] = lambda: cfg
        app.dependency_overrides[get_demo_state] = lambda: st
        app.dependency_overrides[get_ro_connect] = lambda: make_ro_connect(world.url)
        return Demo(world, TestClient(app, raise_server_exceptions=False), llm, st)

    yield build
    app.dependency_overrides.clear()


def count_invoices(d: Demo) -> int:
    return int(d.tc.get("/invoices", params={"limit": 200}).json()["total"])


# ---- off by default ---------------------------------------------------------------------------


def test_demo_endpoints_do_not_exist_unless_demo_mode_is_on(world: World) -> None:
    from tests.integration.conftest import Api  # noqa: F401

    app.dependency_overrides[get_session_factory] = lambda: world.factory
    app.dependency_overrides[get_cfg] = lambda: world.cfg  # demo_mode defaults to False
    try:
        tc = TestClient(app, raise_server_exceptions=False)
        assert tc.get("/demo/samples").status_code == 404
        assert tc.post("/demo/process", json={"names": ["gst_001.pdf"]}).status_code == 404
        assert tc.post("/demo/reset").status_code == 404
        r = tc.post(
            "/invoices", files=[("files", ("x.pdf", b"%PDF-1.4\n%arbitrary", "application/pdf"))]
        )
        assert r.status_code != 403  # no demo restriction outside demo mode
    finally:
        app.dependency_overrides.clear()


# ---- bundled samples only ---------------------------------------------------------------------


def test_samples_are_listed_with_what_to_expect(make_demo: Callable[..., Demo]) -> None:
    d = make_demo()
    items = d.tc.get("/demo/samples").json()
    assert len(items) == 24 and {i["name"] for i in items} >= {
        "gst_001.pdf",
        "gst_009.pdf",
        "fx_002.pdf",
    }
    title = {i["name"]: i["title"] for i in items}
    assert (
        "clears automatically" in title["gst_001.pdf"] and "price variance" in title["gst_009.pdf"]
    )
    assert "prompt injection" in title["gst_022.pdf"] and "Corrupt" in title["fx_002.pdf"]


def test_an_arbitrary_document_is_refused_and_nothing_is_stored(
    make_demo: Callable[..., Demo],
) -> None:
    from tests.fakes import text_pdf

    d = make_demo()
    r = d.tc.post(
        "/invoices",
        files=[
            ("files", ("my_invoice.pdf", text_pdf("Real supplier invoice " * 5), "application/pdf"))
        ],
    )
    assert r.status_code == 403
    assert (
        r.json()["detail"]["rejected"][0]["reason"] == "demo"
        and "bundled sample" in r.json()["detail"]["rejected"][0]["message"]
    )
    assert count_invoices(d) == 0 and d.llm.calls == []  # nothing was sent to any model


def test_a_sample_cannot_be_smuggled_in_by_renaming_or_editing_it(
    make_demo: Callable[..., Demo], world: World
) -> None:
    d = make_demo()
    good = world.file("gst_001")
    for name, body in (
        ("gst_001.pdf", good + b"\n%tampered"),
        ("INV-REAL.pdf", good[:-5] + b"X" * 5),
        ("../../x.pdf", good + b" "),
    ):
        r = d.tc.post("/invoices", files=[("files", (name, body, "application/pdf"))])
        assert r.status_code == 403, name
    assert count_invoices(d) == 0


def test_a_mixed_upload_takes_the_sample_and_refuses_the_rest(
    make_demo: Callable[..., Demo], world: World
) -> None:
    from tests.fakes import text_pdf

    d = make_demo()
    r = d.tc.post(
        "/invoices",
        files=[
            ("files", ("a.pdf", world.file("gst_001"), "application/pdf")),
            ("files", ("b.pdf", text_pdf("x" * 80), "application/pdf")),
        ],
    )
    assert (
        r.status_code == 202
        and len(r.json()["invoices"]) == 1
        and r.json()["rejected"][0]["reason"] == "demo"
    )


def test_process_by_name_validates_names(make_demo: Callable[..., Demo]) -> None:
    d = make_demo()
    for bad in (
        ["nope.pdf"],
        ["../../etc/passwd"],
        ["gst_001.pdf", "also-not-there.pdf"],
        [],
        ["gst_001.pdf"] * 7,
    ):
        assert d.tc.post("/demo/process", json={"names": bad}).status_code == 422, bad
    assert count_invoices(d) == 0


# ---- live when healthy, recorded when not -----------------------------------------------------


def test_a_healthy_model_is_used_live_and_nothing_is_replayed(
    make_demo: Callable[..., Demo], world: World
) -> None:
    d = make_demo(FakeLLM(world.payload("gst_009"), steps=[OK]))
    inv = d.one("gst_009.pdf")
    assert inv["status"] == "EXCEPTION" and REPLAY_NOTE not in (inv["notes"] or "")
    assert len(d.llm.calls) == 1  # the live extraction call really happened


def test_when_the_live_model_fails_the_recording_is_replayed_and_the_rules_still_decide(
    make_demo: Callable[..., Demo], world: World
) -> None:
    d = make_demo(FakeLLM())  # a dead model
    inv = d.one("gst_009.pdf")
    assert inv["status"] == "EXCEPTION" == world.labels["gst_009"]["expected_status"]
    assert [f["code"] for f in inv["findings"]] == ["PRICE_VARIANCE"]  # computed now, by the rules
    assert REPLAY_NOTE in inv["notes"]
    assert inv["extracted"]["invoice_number"] == world.labels["gst_009"]["fields"]["invoice_number"]
    assert "Yamuna" in inv["agent_summary"]["summary"]  # the model's recorded explanation
    tools = [s["tool_name"] for s in inv["agent_steps"] if s["tool_name"]]
    assert {"get_vendor", "get_purchase_order", "run_three_way_match"} <= set(tools)
    assert next(s for s in inv["agent_steps"] if s["tool_name"] == "validate_gst")[
        "tool_output"
    ]  # tools ran for real, with this invoice's id
    assert "invoice_id must be" not in json.dumps(inv["agent_steps"])


def test_after_one_live_failure_later_invoices_skip_the_live_model(
    make_demo: Callable[..., Demo],
) -> None:
    dead = FakeLLM()
    d = make_demo(dead)
    d.one("gst_009.pdf")
    first_calls = len(dead.calls)
    assert not d.state.live_available()  # the breaker is open for a few minutes
    d.one("gst_010.pdf")
    assert len(dead.calls) == first_calls  # not even tried


def test_the_hourly_cap_switches_to_recordings_and_is_per_visitor_too(
    make_demo: Callable[..., Demo], world: World
) -> None:
    clock = [0.0]
    state = DemoState(max_live=2, max_ask=5, max_per_ip=1, clock=lambda: clock[0])
    llm = FakeLLM(*[world.payload(i) for i in ("gst_001", "gst_002", "gst_003")], steps=[OK] * 3)
    d = make_demo(llm, state)
    a = d.one("gst_001.pdf", ip="1.1.1.1")  # visitor 1: live
    b = d.one("gst_002.pdf", ip="1.1.1.1")  # visitor 1 again: over their cap -> recorded
    c = d.one("gst_003.pdf", ip="2.2.2.2")  # visitor 2: live (global cap 2 now used up)
    e = d.process("gst_004.pdf", ip="3.3.3.3")[0]["id"]  # visitor 3: global cap reached -> recorded
    flags = [REPLAY_NOTE in (x["notes"] or "") for x in (a, b, c, d.detail(e))]
    assert flags == [False, True, False, True]
    assert len(llm.calls) == 2 and state.remaining("live") == 0
    clock[0] = 3601.0  # an hour later the window is clear again
    assert state.remaining("live") == 2


def test_force_cache_never_calls_a_live_model(make_demo: Callable[..., Demo], world: World) -> None:
    llm = FakeLLM(world.payload("gst_001"), steps=[OK])
    d = make_demo(llm, demo_force_cache=True)
    inv = d.one("gst_001.pdf")
    assert (
        llm.calls == []
        and llm.step_calls == []
        and REPLAY_NOTE in inv["notes"]
        and inv["status"] == "AUTO_APPROVED"
    )


def test_every_bundled_sample_replays_to_the_recorded_outcome(
    make_demo: Callable[..., Demo], world: World
) -> None:
    """All 24 samples, no live model at all: the recordings + the real rules reproduce the recorded
    statuses (and so the labelled ones, apart from the documented fx_001 case)."""
    d = make_demo(demo_force_cache=True)
    names = sorted(p.name for p in world.inv_dir.glob("*.pdf"))
    names.sort(key=lambda n: (n.startswith("fx_"), n))  # fixtures last, as in the evaluation
    recorded = {}
    for f in CACHE.glob("*.json"):
        if f.name != "ask.json":
            rec = json.loads(f.read_text(encoding="utf-8"))
            recorded[rec["samples"][0]] = rec[
                "recorded_status"
            ]  # a byte-identical copy shares it but is a duplicate
    got = {}
    for i in range(0, len(names), 6):
        for item in d.process(*names[i : i + 6]):
            got[item["filename"]] = d.detail(item["id"])
    assert len(got) == 24 and count_invoices(d) == 24
    for name, inv in got.items():
        if name in recorded:
            assert inv["status"] == recorded[name], name
        stem = name.removesuffix(".pdf")
        assert (
            inv["status"] == world.labels[stem]["expected_status"]
        ), name  # and the labelled outcome
    assert got["gst_021.pdf"]["status"] == "BLOCKED" and got["fx_002.pdf"]["status"] == "BLOCKED"
    assert got["gst_022.pdf"]["status"] == "EXCEPTION"


def test_every_recording_matches_the_sample_it_claims_to_be() -> None:
    recs = [
        json.loads(f.read_text(encoding="utf-8"))
        for f in CACHE.glob("*.json")
        if f.name != "ask.json"
    ]
    assert len(recs) == 22 and all(
        r["model"] and r["recorded"] and r["turns"] is not None and r["final"] is not None
        for r in recs
    )
    for r in recs:
        for name in r["samples"]:
            p = Path("data/processed/invoices") / name
            if p.exists():
                assert hashlib.sha256(p.read_bytes()).hexdigest() == r["sha256"], name


# ---- email ----------------------------------------------------------------------------------


def test_email_draft_uses_the_model_when_live_and_a_template_when_not(
    make_demo: Callable[..., Demo], world: World
) -> None:
    EMAIL = {"subject": "S", "intro": "Dear supplier, model wording.", "closing": "Regards"}
    live = make_demo(FakeLLM(world.payload("gst_009"), EMAIL, steps=[OK]))
    inv = live.one("gst_009.pdf")
    r = live.tc.post(f"/invoices/{inv['id']}/email-draft")
    assert (
        r.status_code == 200
        and r.json()["source"] == "model"
        and "model wording" in r.json()["body"]
    )

    app.dependency_overrides.clear()
    down = make_demo(FakeLLM(), demo_force_cache=True)
    inv2 = down.one("gst_010.pdf")
    r2 = down.tc.post(f"/invoices/{inv2['id']}/email-draft")
    assert (
        r2.status_code == 200 and r2.json()["source"] == "template" and r2.json()["sent"] is False
    )
    assert (
        inv2["findings"][0]["message"] in r2.json()["body"]
    )  # still the rules' own wording for the discrepancies
    assert (
        down.tc.post(f"/invoices/{down.one('gst_001.pdf')['id']}/email-draft").status_code == 409
    )  # nothing to write about


# ---- ask ------------------------------------------------------------------------------------


def test_ask_example_questions_work_from_recordings_and_other_questions_say_so(
    make_demo: Callable[..., Demo],
) -> None:
    d = make_demo(FakeLLM(), demo_force_cache=True)
    d.process("gst_009.pdf", "gst_013.pdf")
    r = d.tc.post("/ask", json={"question": "Vendors with most price variances"})
    assert r.status_code == 200 and r.json()["source"] == "recorded" and r.json()["rows"][0][1] == 1
    assert (
        d.tc.post("/ask", json={"question": "  total value on hold?  "}).status_code == 200
    )  # normalised match
    blocked = d.tc.post("/ask", json={"question": "Invoices blocked this week"}).json()
    assert blocked["source"] == "recorded" and blocked["row_count"] == 1
    r = d.tc.post("/ask", json={"question": "Who is the most expensive vendor?"})
    assert r.status_code == 503 and "example questions" in r.json()["detail"]
    assert d.llm.calls == []


def test_a_live_ask_is_used_when_allowed_and_the_cap_falls_back_to_recorded(
    make_demo: Callable[..., Demo],
) -> None:
    state = DemoState(max_live=5, max_ask=1, max_per_ip=5)
    d = make_demo(FakeLLM({"sql": "SELECT COUNT(*) AS n FROM v_invoices"}), state)
    live = d.tc.post("/ask", json={"question": "How many invoices?"}).json()
    assert live["source"] == "model" and live["rows"] == [[0]]
    capped = d.tc.post("/ask", json={"question": "Total value on hold"})
    assert capped.status_code == 200 and capped.json()["source"] == "recorded"


def test_a_dead_model_falls_back_for_ask_and_a_refusal_is_never_overridden(
    make_demo: Callable[..., Demo],
) -> None:
    d = make_demo(FakeLLM())  # dead
    assert (
        d.tc.post("/ask", json={"question": "Invoices blocked this week"}).json()["source"]
        == "recorded"
    )
    assert not d.state.live_available()
    healthy = make_demo(FakeLLM({"sql": "DROP TABLE invoices"}))  # a model that obeys an attack
    r = healthy.tc.post(
        "/ask", json={"question": "Total value on hold"}
    )  # even for a chip: the live answer was a refusal
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "not_select"


def test_recorded_sql_goes_through_the_same_guard(make_demo: Callable[..., Demo]) -> None:
    d = make_demo(FakeLLM(), demo_force_cache=True)
    app.dependency_overrides[get_ask_recordings] = lambda: {
        "total value on hold": "DROP TABLE invoices"
    }
    r = d.tc.post("/ask", json={"question": "Total value on hold"})
    assert r.status_code == 422 and r.json()["detail"]["reason"] == "not_select"


# ---- reset ----------------------------------------------------------------------------------


def test_reset_restores_the_seeded_sandbox_and_is_rate_limited(
    make_demo: Callable[..., Demo], world: World
) -> None:
    d = make_demo(demo_force_cache=True)
    d.process("gst_001.pdf", "gst_009.pdf")
    assert count_invoices(d) == 2 and any(Path(world.cfg.upload_dir).iterdir())
    r = d.tc.post("/demo/reset")
    assert r.status_code == 200 and r.json() == {"reset": True}
    assert count_invoices(d) == 0 and not any(Path(world.cfg.upload_dir).iterdir())
    assert d.tc.post("/demo/reset").status_code == 429  # cooldown per visitor
    again = d.one("gst_001.pdf")  # the same sample works again instead of being a duplicate
    assert again["status"] == "AUTO_APPROVED"


# ---- unit: limiter and replay ---------------------------------------------------------------


def test_limiter_window_per_ip_and_breaker() -> None:
    t = [0.0]
    s = DemoState(max_live=3, max_ask=1, max_per_ip=2, clock=lambda: t[0], breaker_s=60)
    assert [s.allow("live", "a"), s.allow("live", "a"), s.allow("live", "a")] == [
        True,
        True,
        False,
    ]  # per-IP cap 2
    assert s.allow("live", "b") and not s.allow("live", "c")  # global cap 3
    assert s.allow("ask", "a") and not s.allow("ask", "b") and s.remaining("ask") == 0
    t[0] = 3601
    assert s.allow("live", "a") and s.remaining("live") == 2
    assert s.live_available()
    s.trip()
    assert not s.live_available()
    t[0] += 61
    assert s.live_available()


def test_replay_substitutes_the_invoice_id_and_ends_with_the_final_answer() -> None:
    from core.demo import ReplayLLM
    from core.llm import Turn

    rec = {
        "extraction": {"a": 1},
        "turns": [
            [
                {"name": "get_vendor", "args": {"name": "x"}},
                {"name": "validate_gst", "args": {"invoice_id": "OLD"}},
            ],
            [{"name": "record_note", "args": {"text": "t"}}],
        ],
        "final": '{"summary": "done"}',
    }
    llm = ReplayLLM(rec)
    new_id = "a" * 32
    t = [Turn("user", f"Investigate this invoice. invoice_id: {new_id}\n\n<invoice_document>")]
    s1 = llm.generate_step("sys", t, [object()])  # type: ignore[list-item]
    assert [(c.name, c.args) for c in s1.tool_calls] == [
        ("get_vendor", {"name": "x"}),
        ("validate_gst", {"invoice_id": new_id}),
    ]
    t += [Turn("model"), Turn("tool")]
    assert llm.generate_step("sys", t, [object()]).tool_calls[0].name == "record_note"  # type: ignore[list-item]
    t += [Turn("model"), Turn("tool")]
    assert llm.generate_step("sys", t, [object()]).text == '{"summary": "done"}'  # type: ignore[list-item]
    assert (
        llm.generate_step("sys", t[:1], []).text == '{"summary": "done"}'
    )  # the tool-free "answer now" call
    assert llm.extract_json("s", "u").data == {"a": 1}
