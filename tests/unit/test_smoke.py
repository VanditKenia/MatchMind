from fastapi.testclient import TestClient

import core
from app.main import app
from core.decide import decide
from core.models import ExceptionCode, Finding


def _f(sev: str) -> Finding:
    return Finding(code=ExceptionCode.PRICE_VARIANCE, severity=sev, message="x")  # type: ignore[arg-type]


def test_import_core() -> None:
    assert core


def test_health() -> None:
    assert TestClient(app).get("/health").json() == {"status": "ok"}


def test_decide_branches() -> None:
    assert decide([]) == "AUTO_APPROVED"
    assert decide([_f("INFO")]) == "AUTO_APPROVED"
    assert decide([_f("INFO"), _f("WARN")]) == "EXCEPTION"
    assert decide([_f("WARN"), _f("BLOCK")]) == "BLOCKED"
