from typing import Any

from fastapi import APIRouter, Depends

from app.deps import get_cfg
from core.config import Settings

router = APIRouter()


@router.get("/config")
def public_config(cfg: Settings = Depends(get_cfg)) -> Any:
    """Settings the UI needs to behave consistently. Whitelisted: no keys, URLs or paths."""
    return {
        "allow_blocked_approval": cfg.allow_blocked_approval,
        "override_min_chars": cfg.override_min_chars,
        "max_upload_mb": cfg.max_upload_mb,
        "max_files_per_upload": cfg.max_files_per_upload,
        "min_extraction_confidence": cfg.extraction_min_confidence,
    }
