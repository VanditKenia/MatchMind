"""The only door from the UI to the system: HTTP calls to the FastAPI backend.

The UI never imports `core` and never opens the database. Tests inject a client with
`set_http_client` (a mock transport, or Starlette's TestClient wrapped around the real app).
"""

import os
from typing import Any

import httpx

API_URL = os.environ.get("MATCHMIND_API_URL", "http://127.0.0.1:8000")
TIMEOUT = 60.0  # an email draft makes a model call

_override: httpx.Client | None = None


class ApiError(Exception):
    """Something the UI should show to the user, already worded safely."""

    def __init__(self, message: str, status: int | None = None, rejected: list[Any] | None = None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.rejected = rejected or []

    @property
    def unreachable(self) -> bool:
        return self.status is None


def set_http_client(client: httpx.Client | None) -> None:
    global _override
    _override = client


def _send(method: str, path: str, actor: str | None = None, **kw: Any) -> httpx.Response:
    headers = {"X-Reviewer": actor} if actor else {}
    try:
        if _override is not None:
            return _override.request(method, path, headers=headers, **kw)
        with httpx.Client(base_url=API_URL, timeout=TIMEOUT) as c:
            return c.request(method, path, headers=headers, **kw)
    except httpx.HTTPError as exc:
        raise ApiError(f"Can't reach the MatchMind API at {API_URL}.") from exc


def _detail(resp: httpx.Response) -> tuple[str, list[Any]]:
    try:
        d = resp.json().get("detail")
    except ValueError:
        d = None
    if isinstance(d, dict):
        return str(d.get("message", "Request failed.")), list(d.get("rejected", []))
    if isinstance(d, list):  # FastAPI validation errors
        return "; ".join(str(e.get("msg", "invalid input")) for e in d if isinstance(e, dict)), []
    return (str(d) if d else f"Request failed ({resp.status_code})."), []


def _json(method: str, path: str, actor: str | None = None, **kw: Any) -> Any:
    resp = _send(method, path, actor, **kw)
    if resp.status_code >= 400:
        message, rejected = _detail(resp)
        raise ApiError(message, resp.status_code, rejected)
    return resp.json()


def health() -> dict[str, Any]:
    return _json("GET", "/health")  # type: ignore[no-any-return]


def config() -> dict[str, Any]:
    return _json("GET", "/config")  # type: ignore[no-any-return]


def metrics() -> dict[str, Any]:
    return _json("GET", "/metrics")  # type: ignore[no-any-return]


def list_invoices(
    status: str | None = None, vendor: str | None = None, sort: str = "severity", limit: int = 200
) -> dict[str, Any]:
    params: dict[str, Any] = {"sort": sort, "limit": limit}
    if status:
        params["status"] = status
    if vendor:
        params["vendor"] = vendor
    return _json("GET", "/invoices", params=params)  # type: ignore[no-any-return]


def detail(invoice_id: str) -> dict[str, Any]:
    return _json("GET", f"/invoices/{invoice_id}")  # type: ignore[no-any-return]


def file_bytes(invoice_id: str) -> tuple[bytes, str]:
    resp = _send("GET", f"/invoices/{invoice_id}/file")
    if resp.status_code >= 400:
        raise ApiError(*_detail(resp)[:1], status=resp.status_code)
    return resp.content, resp.headers.get("content-type", "application/octet-stream")


def upload(files: list[tuple[str, bytes, str]]) -> dict[str, Any]:
    """Returns {"invoices": [...], "rejected": [...]}. If every file is refused the API answers
    4xx; that is returned the same way so the page can list each reason."""
    resp = _send("POST", "/invoices", files=[("files", f) for f in files])
    if resp.status_code == 202:
        return resp.json()  # type: ignore[no-any-return]
    message, rejected = _detail(resp)
    if rejected:
        return {"invoices": [], "rejected": rejected}
    raise ApiError(message, resp.status_code)


def act(invoice_id: str, action: str, comment: str | None, actor: str) -> dict[str, Any]:
    return _json(  # type: ignore[no-any-return]
        "POST",
        f"/invoices/{invoice_id}/actions",
        actor,
        json={"action": action, "comment": comment},
    )


def reprocess(invoice_id: str, actor: str) -> dict[str, Any]:
    return _json("POST", f"/invoices/{invoice_id}/reprocess", actor)  # type: ignore[no-any-return]


def email_draft(invoice_id: str, actor: str) -> dict[str, Any]:
    return _json("POST", f"/invoices/{invoice_id}/email-draft", actor)  # type: ignore[no-any-return]


def ask(question: str) -> dict[str, Any]:
    """Natural-language question -> {sql, columns, rows, row_count, truncated, chart_hint}.
    A refused or unanswerable question raises ApiError(422) with a sentence safe to show."""
    return _json("POST", "/ask", json={"question": question})  # type: ignore[no-any-return]


def demo_samples() -> list[dict[str, Any]]:
    return _json("GET", "/demo/samples")  # type: ignore[no-any-return]


def demo_process(names: list[str]) -> dict[str, Any]:
    return _json("POST", "/demo/process", json={"names": names})  # type: ignore[no-any-return]


def demo_reset() -> dict[str, Any]:
    return _json("POST", "/demo/reset")  # type: ignore[no-any-return]
