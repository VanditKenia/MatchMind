import json
from pathlib import Path

import pytest

from core.models import ExtractedInvoice
from eval.run_extract import score_fields


def _label() -> dict:  # type: ignore[type-arg]
    p = Path("eval/labels/gst_001.json")
    if not p.exists():
        pytest.skip("run `python -m scripts.build_seed` first")
    return json.loads(p.read_text())["fields"]  # type: ignore[no-any-return]


def test_perfect_extraction_scores_100() -> None:
    label = _label()
    t, misses = score_fields(ExtractedInvoice.model_validate(label), label)
    assert misses == [] and all(a == b for a, b in t.values())


def test_wrong_values_are_counted() -> None:
    label = _label()
    bad = {**label, "total": "1.00", "invoice_number": "X"}
    t, misses = score_fields(ExtractedInvoice.model_validate(bad), label)
    assert t["total"] == [0, 1] and t["invoice_number"] == [0, 1] and len(misses) == 2


def test_money_within_a_paisa_is_correct() -> None:
    label = _label()
    near = {**label, "total": str(float(label["total"]) + 0.01)}
    t, _ = score_fields(ExtractedInvoice.model_validate(near), label)
    assert t["total"] == [1, 1]
