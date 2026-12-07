import time

import streamlit as st
from matchmind_ui import client, fmt, widgets

widgets.setup("Upload")
st.title("Upload invoices")

try:
    cfg = client.config()
except client.ApiError as err:
    widgets.api_error(err)
    st.stop()

st.session_state.setdefault("uploader_key", 0)
if cfg.get("demo_mode"):
    # Public demo: pick from the bundled synthetic invoices. There is no file picker.
    try:
        samples = client.demo_samples()
    except client.ApiError as err:
        widgets.api_error(err)
        st.stop()
    titles = {s["name"]: s["title"] for s in samples}
    st.markdown("**Pick sample invoices** (synthetic; each one demonstrates something different)")
    chosen = st.multiselect(
        "Sample invoices",
        list(titles),
        format_func=lambda n: f"{n.removesuffix('.pdf')} · {titles[n]}",
        max_selections=6,
        label_visibility="collapsed",
        placeholder="Choose up to 6",
    )
    st.caption(
        "Process fixtures `fx_*` last, as the evaluation does: `fx_001` is a smudged copy of `gst_001` "
        "against the same PO, so it uses up that PO's quantity. Processing a sample twice flags the "
        "second as a duplicate (that is the point of the duplicate check): use **Reset demo** to start over."
    )
    left, right = st.columns([1, 1])
    if chosen and left.button("Process selected samples", type="primary"):
        try:
            res = client.demo_process(chosen)
        except client.ApiError as err:
            widgets.api_error(err)
            st.stop()
        st.session_state["uploads"] = res["invoices"]
        st.session_state["rejected"] = res["rejected"]
    if right.button(
        "Reset demo data", help="Clears every invoice and starts from the seeded sandbox"
    ):
        try:
            client.demo_reset()
            st.session_state["uploads"] = []
            st.session_state["rejected"] = []
            st.toast("Demo data reset.")
        except client.ApiError as err:
            st.warning(err.message)
else:
    files = st.file_uploader(
        "Drag and drop invoices here",
        type=["pdf", "png", "jpg", "jpeg"],
        accept_multiple_files=True,
        key=f"uploader-{st.session_state['uploader_key']}",
        help=f"PDF, PNG or JPG, up to {cfg['max_upload_mb']} MB each and "
        f"{cfg['max_files_per_upload']} files at a time.",
    )
    st.caption(
        f"PDF, PNG or JPG · up to {cfg['max_upload_mb']} MB each · "
        f"up to {cfg['max_files_per_upload']} files"
    )
    st.caption("Only upload sample or synthetic invoices while the free LLM tier is in use.")

    if files and st.button("Upload and process", type="primary"):
        try:
            res = client.upload(
                [(f.name, f.getvalue(), f.type or "application/pdf") for f in files]
            )
        except client.ApiError as err:
            widgets.api_error(err)
            st.stop()
        st.session_state["uploads"] = res["invoices"]
        st.session_state["rejected"] = res["rejected"]
        st.session_state["uploader_key"] += 1  # empties the uploader for the next batch

for r in st.session_state.get("rejected", []):
    st.error(f"{r['filename']} — {r['message']}")

uploads = st.session_state.get("uploads", [])
if uploads:
    st.subheader("Progress")
    bar = st.progress(0.0)
    rows = st.empty()
    MAX_POLLS = 300  # about ten minutes at the default interval
    for poll in range(MAX_POLLS):
        state = []
        for u in uploads:
            try:
                d = client.detail(u["id"])
            except client.ApiError as err:
                widgets.api_error(err)
                st.stop()
            state.append((u, d["status"], len(d["findings"])))
        done = sum(1 for _, s, _ in state if s in fmt.FINAL)
        bar.progress(done / len(state))
        with rows.container():
            for u, status, n in state:
                st.text(f"{u['filename']} · {fmt.progress_text(status, n)}")
        if done == len(state):
            break
        if not widgets.AUTO_REFRESH:
            break
        time.sleep(widgets.POLL_SECONDS)
    else:
        widgets.empty("Still processing. You can leave this page; check the Queue in a minute.")

    if done == len(state):
        st.success(f"Finished: {len(state)} invoice{'s' if len(state) != 1 else ''} processed.")
        for u, status, _ in state:
            if status in ("EXCEPTION", "BLOCKED"):
                if st.button(f"Open {u['filename']}", key=f"open-{u['id']}"):
                    st.session_state["invoice_id"] = u["id"]
                    widgets.go("pages/3_Invoice.py")
        widgets.link("pages/2_Queue.py", "Go to the queue →")
        if st.button("Clear"):
            st.session_state["uploads"] = []
            st.session_state["rejected"] = []
            st.rerun()
elif not st.session_state.get("rejected"):
    widgets.empty("Choose one or more invoices to begin.")
