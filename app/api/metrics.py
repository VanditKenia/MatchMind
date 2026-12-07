from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.deps import get_session
from core.db import queries

router = APIRouter()


@router.get("/metrics")
def get_metrics(session: Session = Depends(get_session)) -> Any:
    return queries.metrics(session)
