"""The demo-mode UI: sample picker instead of a file picker, replay banners, reset, recorded Ask."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from app.deps import get_demo_state
from app.main import app
from core.demo import DemoState
from tests.ui.conftest import Stack, run_page, texts

MakeStack = Callable[..., Stack]


def demo_stack(make_stack: MakeStack, tmp_path: Path, **over: Any) -> Stack:
    import shutil

    s = make_stack()
    snap = tmp_path / "snap.sqlite"
    shutil.copyfile(s.world.url.removeprefix("sqlite:///"), snap)
    s.use_cfg(
        demo_mode=True,
        demo_force_cache=True,
        demo_sample_dir=str(s.world.inv_dir),
        demo_labels_dir="eval/labels",
        demo_cache_dir="demo/cache",
        demo_snapshot=str(snap),
        **over,
    )
    app.dependency_overrides[get_demo_state] = lambda: DemoState(100, 100, 100)
    return s


def test_demo_upload_page_offers_samples_not_a_file_picker(
    make_stack: MakeStack, tmp_path: Path
) -> None:
    demo_stack(make_stack, tmp_path)
    at = run_page("pages/1_Upload.py")
    assert not at.exception
    assert not at.get("file_uploader")  # nothing to upload from the visitor's computer
    options = at.multiselect[0].options
    assert len(options) == 24 and any(
        o.startswith("gst_009 · Planted: price variance") for o in options
    )
    page = texts(at)
    assert "Public demo: synthetic sample invoices only" in page  # sidebar notice
    assert "Reset demo" in page or any(b.label == "Reset demo data" for b in at.button)


def test_picking_samples_processes_them_from_recordings_and_shows_progress(
    make_stack: MakeStack, tmp_path: Path
) -> None:
    s = demo_stack(make_stack, tmp_path)
    at = run_page("pages/1_Upload.py")
    at.multiselect[0].select("gst_001.pdf").select("gst_009.pdf").run()
    next(b for b in at.button if b.label == "Process selected samples").click().run()
    assert not at.exception
    rows = [t.value for t in at.text]
    assert (
        "gst_001.pdf · ✓ Auto-approved" in rows and "gst_009.pdf · ⚠ Exception (1 finding)" in rows
    )
    assert "Finished: 2 invoices processed." in texts(at)
    items = s.tc.get("/invoices").json()["items"]
    assert len(items) == 2


def test_a_replayed_invoice_says_so_and_still_shows_live_checks(
    make_stack: MakeStack, tmp_path: Path
) -> None:
    s = demo_stack(make_stack, tmp_path)
    invoice_id = s.tc.post("/demo/process", json={"names": ["gst_009.pdf"]}).json()["invoices"][0][
        "id"
    ]
    at = run_page("pages/3_Invoice.py", invoice_id=invoice_id)
    assert not at.exception
    page = texts(at)
    assert "Processed from a recorded model run" in page and "computed just now" in page
    assert (
        "Price variance" in page and ":orange-badge[! Needs review]" in page
    )  # the rules ran for real


def test_a_normally_processed_invoice_has_no_replay_banner(make_stack: MakeStack) -> None:
    s = make_stack("gst_001")
    sid = s.upload("gst_001")
    assert "recorded model run" not in texts(run_page("pages/3_Invoice.py", invoice_id=sid))


def test_reset_button_clears_the_sandbox(make_stack: MakeStack, tmp_path: Path) -> None:
    s = demo_stack(make_stack, tmp_path)
    s.tc.post("/demo/process", json={"names": ["gst_001.pdf"]})
    assert s.tc.get("/invoices").json()["total"] == 1
    at = run_page("pages/1_Upload.py")
    next(b for b in at.button if b.label == "Reset demo data").click().run()
    assert not at.exception and s.tc.get("/invoices").json()["total"] == 0


def test_ask_page_says_when_an_answer_was_recorded(make_stack: MakeStack, tmp_path: Path) -> None:
    s = demo_stack(make_stack, tmp_path)
    s.tc.post("/demo/process", json={"names": ["gst_009.pdf"]})
    at = run_page("pages/5_Ask.py")
    next(b for b in at.button if b.label == "Vendors with most price variances").click().run()
    assert not at.exception
    assert at.dataframe[0].value.iloc[0, 1] == 1
    assert "Answered from a recorded model answer" in texts(at)
    at.text_input(key="ask_input").set_value("Who is the most expensive vendor?")
    next(b for b in at.button if b.label == "Ask").click().run()
    assert any("example questions above still work" in w.value for w in [*at.error, *at.warning])
