from decimal import Decimal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    gemini_api_key: str = Field(default="", repr=False)  # never shown if the settings are printed
    llm_model: str = "gemini-3.5-flash-lite"
    llm_max_output_tokens: int = 8192
    llm_timeout_ms: int = 60000
    max_pdf_pages: int = 20
    upload_dir: str = "data/uploads"
    eval_call_delay_s: float = 7.0
    # Public demo mode (off by default): only bundled synthetic invoices, hourly caps on live LLM
    # use, and recorded model outputs replayed when the model is unavailable or a cap is hit.
    demo_mode: bool = False
    demo_force_cache: bool = False  # always replay recorded outputs (no live LLM calls at all)
    demo_max_live_per_hour: int = 12  # invoices (and email drafts) processed live, all visitors
    demo_max_ask_per_hour: int = 20  # live /ask questions, all visitors
    demo_max_per_ip_per_hour: int = 6  # per visitor, for each of the two kinds above
    demo_cache_dir: str = "demo/cache"
    demo_sample_dir: str = "data/processed/invoices"
    demo_labels_dir: str = "eval/labels"
    demo_snapshot: str = "data/demo_snapshot.sqlite"  # the seeded DB that /demo/reset restores
    # Optional: set paid-tier prices (INR per million tokens) so `make eval` can estimate cost.
    llm_price_in_inr_per_mtok: float = 0.0
    llm_price_out_inr_per_mtok: float = 0.0
    llm_max_agent_steps: int = 8
    db_url: str = "sqlite:///data/matchmind.db"
    buyer_gstin: str = "27AAACZ1234F1ZL"
    buyer_state_code: str = "27"
    # Price passes if within pct OR within abs (open question 1: max(%, absolute)).
    price_tolerance_pct: Decimal = Decimal("2.0")
    price_tolerance_abs: Decimal = Decimal("5.00")
    total_tolerance_abs: Decimal = Decimal("1.00")
    duplicate_window_days: int = 7
    extraction_min_confidence: float = 0.7
    max_upload_mb: int = 10
    # Open question 2: a BLOCKED invoice cannot be approved through the API (reject or hold only).
    # Flip to true to allow an override; it then needs a comment of override_min_chars or more.
    allow_blocked_approval: bool = False
    override_min_chars: int = 15
    max_files_per_upload: int = 50
    # Ask your invoices: row cap and wall-clock limit for the generated query.
    ask_row_limit: int = 200
    ask_timeout_seconds: float = 3.0
    # Open question 3: invoice against GRN-to-date; no waiting for full receipt.
    match_against: str = "GRN_TO_DATE"
    docile_token: str = ""


settings = Settings()
