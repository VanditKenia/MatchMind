from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from matchmind_ui import fmt

from core.models import ExceptionCode


@pytest.mark.parametrize(
    "value,expected",
    [
        (0, "0"),
        (999, "999"),
        (1000, "1,000"),
        (100000, "1,00,000"),
        (412300, "4,12,300"),
        ("12345678.5", "1,23,45,678.50"),
        ("1359.38", "1,359.38"),
        (-4123, "-4,123"),
        ("x", "—"),
    ],
)
def test_indian_digit_grouping(value: object, expected: str) -> None:
    assert fmt.number(value) == expected


def test_money_uses_rupee_with_indian_grouping_and_iso_code_otherwise() -> None:
    assert fmt.money("412300.00", "INR") == "₹4,12,300"
    assert fmt.money("41230.75", "INR") == "₹41,230.75"
    assert fmt.money("1234567.5", "USD") == "USD 1,234,567.50"
    assert fmt.money(None) == "—"


def test_quantity_has_no_trailing_zeros() -> None:
    assert [fmt.quantity(x) for x in ("10", "10.000", "2.5", "100")] == ["10", "10", "2.5", "100"]


def test_age() -> None:
    now = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

    def iso(**kw: float) -> str:
        return (now - timedelta(**kw)).replace(tzinfo=None).isoformat()

    assert fmt.age(iso(seconds=10), now) == "just now"
    assert fmt.age(iso(minutes=30), now) == "30 min"
    assert fmt.age(iso(hours=5), now) == "5 h"
    assert fmt.age(iso(days=4), now) == "4 d"
    assert fmt.age(None) == "—" and fmt.age("garbage") == "—"


def test_every_status_has_an_icon_and_a_text_label() -> None:
    for status, (icon, label, color) in fmt.STATUS.items():
        assert icon and label and color, status
        assert label in fmt.status_text(status) and label in fmt.status_markdown(status)


def test_status_colours_follow_the_design_system() -> None:
    color = {s: v[2] for s, v in fmt.STATUS.items()}
    assert color["AUTO_APPROVED"] == "green" and color["EXCEPTION"] == "orange"
    assert color["BLOCKED"] == "red" and color["ON_HOLD"] == "blue"
    assert color["APPROVED"] == color["REJECTED"] == "gray"


def test_every_exception_code_has_a_plain_title() -> None:
    assert {c.value for c in ExceptionCode} <= set(fmt.CODE_TITLES)


def test_upload_progress_wording() -> None:
    assert fmt.progress_text("RECEIVED") == "Extracting…"
    assert fmt.progress_text("EXTRACTED") == "Matching…"
    assert fmt.progress_text("EXCEPTION", 2) == "⚠ Exception (2 findings)"
    assert fmt.progress_text("EXCEPTION", 1) == "⚠ Exception (1 finding)"
    assert fmt.progress_text("AUTO_APPROVED") == "✓ Auto-approved"


def test_safe_escapes_markdown_so_model_text_cannot_format_or_link() -> None:
    hostile = "[click](http://evil) **bold** <img src=x> :green-badge[ok] $x$"
    out = fmt.safe(hostile)
    for ch in "[]()*<>:$":
        assert out.count(ch) == out.count("\\" + ch), ch  # every special char is escaped


def test_ui_never_touches_core_or_the_database() -> None:
    banned = ("import core", "from core", "sqlalchemy", "sqlite", "import app", "from app")
    for p in Path("ui").rglob("*.py"):
        src = p.read_text(encoding="utf-8")
        assert not any(b in src for b in banned), (p, [b for b in banned if b in src])
