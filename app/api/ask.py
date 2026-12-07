from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.invoices import client_ip
from app.deps import (
    ROConnect,
    get_ask_recordings,
    get_cfg,
    get_demo_state,
    get_llm_factory,
    get_ro_connect,
)
from core.ask import AskError, AskRejected, AskResult, ask, ask_from_sql
from core.config import Settings
from core.demo import DemoState, normalise_question
from core.llm import LLMClient, LLMError

router = APIRouter()


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


def payload(result: AskResult) -> dict[str, Any]:
    return {
        "sql": result.sql,
        "columns": result.columns,
        "rows": result.rows,
        "row_count": len(result.rows),
        "truncated": result.truncated,
        "chart_hint": result.chart_hint,
        "source": result.source,
    }


def _refused(exc: AskRejected) -> HTTPException:
    return HTTPException(exc.http_status, {"message": exc.message, "reason": exc.reason})


@router.post("/ask")
def ask_endpoint(
    body: AskRequest,
    request: Request,
    llm_factory: Callable[[], LLMClient] = Depends(get_llm_factory),
    connect: ROConnect = Depends(get_ro_connect),
    cfg: Settings = Depends(get_cfg),
    state: DemoState = Depends(get_demo_state),
    recorded: dict[str, str] = Depends(get_ask_recordings),
) -> Any:
    """Question -> one guarded, read-only SELECT -> rows. A refused query is never run (422)."""
    if cfg.demo_mode:
        return _demo_ask(body.question, request, llm_factory, connect, cfg, state, recorded)
    try:
        return payload(ask(body.question, llm_factory(), connect, cfg))
    except AskRejected as exc:
        raise _refused(exc) from exc
    except AskError as exc:
        raise HTTPException(exc.http_status, exc.message) from exc
    except LLMError as exc:  # e.g. no API key configured
        raise HTTPException(503, "The question could not be answered right now.") from exc


def _demo_ask(
    question: str,
    request: Request,
    llm_factory: Callable[[], LLMClient],
    connect: ROConnect,
    cfg: Settings,
    state: DemoState,
    recorded: dict[str, str],
) -> Any:
    """Live model while allowed and healthy; otherwise a recorded answer for the example questions.
    Recorded SQL goes through the same guard and read-only connection as live SQL."""
    live_ok = (
        not cfg.demo_force_cache
        and state.live_available()
        and state.allow("ask", client_ip(request))
    )
    if live_ok:
        try:
            return payload(ask(question, llm_factory(), connect, cfg))
        except AskRejected as exc:  # a real answer (a refusal): not a reason to fall back
            raise _refused(exc) from exc
        except (AskError, LLMError):
            state.trip()
    sql = recorded.get(normalise_question(question))
    if sql is None:
        raise HTTPException(
            503,
            "The live model is busy or the demo's hourly limit was reached. "
            "The example questions above still work.",
        )
    try:
        return payload(ask_from_sql(sql, connect, cfg, source="recorded"))
    except AskRejected as exc:
        raise _refused(exc) from exc
