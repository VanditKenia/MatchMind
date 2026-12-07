"""Defence in depth for CLAUDE.md rule 7 (never print or log the API key).

Code never logs the key on purpose, and `core.llm` redacts it from error text. This filter is the
backstop for everything else: a library's exception message, a traceback printed by the server,
a settings object that ends up in a log line. It scrubs the *current* key from the final text.
"""

import logging
import traceback

from core.config import settings

PLACEHOLDER = "[redacted]"


def redact(text: str, key: str | None = None) -> str:
    key = settings.gemini_api_key if key is None else key
    return text.replace(key, PLACEHOLDER) if key and len(key) >= 8 else text


class RedactSecrets(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        key = settings.gemini_api_key
        if not key:
            return True
        if key in record.getMessage():
            record.msg, record.args = redact(record.getMessage(), key), ()
        if record.exc_info and not record.exc_text:
            record.exc_text = redact(
                "".join(traceback.format_exception(*record.exc_info)).rstrip(), key
            )
        elif record.exc_text:
            record.exc_text = redact(record.exc_text, key)
        return True


_FILTER = RedactSecrets()


def install_redaction() -> None:
    """Attach the filter to every handler the server and the app log through (idempotent)."""
    names = ("", "uvicorn", "uvicorn.error", "uvicorn.access", "streamlit")
    for name in names:
        for handler in logging.getLogger(name).handlers:
            if _FILTER not in handler.filters:
                handler.addFilter(_FILTER)
