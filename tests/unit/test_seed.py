import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text

from core.models import ExceptionCode
from core.rules.gst import gstin_is_valid
from scripts.build_seed import build


def _run(tmp: Path):
    out = build(f"sqlite:///{tmp / 'db.sqlite'}", tmp / "inv", tmp / "labels")
    return out, create_engine(f"sqlite:///{tmp / 'db.sqlite'}")


def test_seed_covers_every_code_and_is_deterministic(tmp_path: Path) -> None:
    out, eng = _run(tmp_path / "a")
    with eng.connect() as c:
        codes = {r[0] for r in c.execute(text("SELECT expected_code FROM ground_truth"))}
        assert codes == {e.value for e in ExceptionCode}
        assert c.execute(text("SELECT count(*) FROM vendors")).scalar() == 11
        assert c.execute(text("SELECT count(*) FROM purchase_orders")).scalar() >= 20
        assert c.execute(text("SELECT count(*) FROM goods_receipts")).scalar() > 0
        # bank accounts are last 4 digits only
        assert all(
            len(r[0]) == 4 for r in c.execute(text("SELECT bank_account_last4 FROM vendors"))
        )
    out2, _ = _run(tmp_path / "b")
    assert out["sha"] == out2["sha"]


def test_labels_and_duplicate_files(tmp_path: Path) -> None:
    out, _ = _run(tmp_path)
    labels = out["labels"]
    clean = [l for l in labels.values() if not l["expected_findings"]]
    assert len(clean) == 8 and all(l["expected_status"] == "AUTO_APPROVED" for l in clean)
    assert out["sha"]["gst_021"] == out["sha"]["gst_004"]  # byte-identical re-upload
    assert len(set(out["sha"].values())) == len(out["sha"]) - 1
    on_disk = json.loads((tmp_path / "labels" / "gst_009.json").read_text())
    assert on_disk["expected_status"] == "EXCEPTION"
    assert Decimal(on_disk["fields"]["total"]) > 0
    assert gstin_is_valid(labels["gst_001"]["fields"]["vendor_gstin"])
    assert not gstin_is_valid(labels["gst_016"]["fields"]["vendor_gstin"])
