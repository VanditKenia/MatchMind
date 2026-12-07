from typing import Any

from fastapi import APIRouter, Depends

from app.deps import get_cfg, get_demo_state
from core.config import Settings
from core.demo import DemoState

router = APIRouter()


@router.get("/config")
def public_config(
    cfg: Settings = Depends(get_cfg), state: DemoState = Depends(get_demo_state)
) -> Any:
    """Settings the UI needs to behave consistently. Whitelisted: no keys, URLs or paths."""
    return {
        "allow_blocked_approval": cfg.allow_blocked_approval,
        "override_min_chars": cfg.override_min_chars,
        "max_upload_mb": cfg.max_upload_mb,
        "max_files_per_upload": cfg.max_files_per_upload,
        "min_extraction_confidence": cfg.extraction_min_confidence,
        "demo_mode": cfg.demo_mode,
        # how much live model use is left this hour (recorded outputs are used beyond that)
        "demo_live_remaining": state.remaining("live") if cfg.demo_mode else None,
        "demo_ask_remaining": state.remaining("ask") if cfg.demo_mode else None,
    }
