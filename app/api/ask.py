from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


class AskRequest(BaseModel):
    question: str = Field(max_length=500)


@router.post("/ask", status_code=501)
def ask(body: AskRequest) -> None:
    """Natural-language questions arrive in Phase 7."""
    raise HTTPException(501, "Ask-your-invoices is not implemented yet.")
