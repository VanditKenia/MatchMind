from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.deps import ROConnect, get_cfg, get_llm_factory, get_ro_connect
from core.ask import AskError, AskRejected, ask
from core.config import Settings
from core.llm import LLMClient, LLMError

router = APIRouter()


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)


@router.post("/ask")
def ask_endpoint(
    body: AskRequest,
    llm_factory: Callable[[], LLMClient] = Depends(get_llm_factory),
    connect: ROConnect = Depends(get_ro_connect),
    cfg: Settings = Depends(get_cfg),
) -> Any:
    """Question -> one guarded, read-only SELECT -> rows. A refused query is never run (422)."""
    try:
        llm = llm_factory()
        result = ask(body.question, llm, connect, cfg)
    except AskRejected as exc:
        raise HTTPException(
            exc.http_status, {"message": exc.message, "reason": exc.reason}
        ) from exc
    except AskError as exc:
        raise HTTPException(exc.http_status, exc.message) from exc
    except LLMError as exc:  # e.g. no API key configured
        raise HTTPException(503, "The question could not be answered right now.") from exc
    return {
        "sql": result.sql,
        "columns": result.columns,
        "rows": result.rows,
        "row_count": len(result.rows),
        "truncated": result.truncated,
        "chart_hint": result.chart_hint,
    }
