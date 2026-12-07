"""Ask your invoices: natural language -> one read-only SELECT -> rows (CLAUDE.md rule 6).

The model sees the schema of three views and the question, never any row data, and its output is
not trusted: it must pass `guard_sql` (parsed with sqlglot, single SELECT, allowlisted views and
functions, LIMIT forced) and then runs on a read-only SQLite connection with a time limit. The
guard's re-serialised SQL is what executes, never the model's text. Results go to the user only;
they are never sent back to the model.
"""

import logging
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from core.config import Settings, settings
from core.llm import LLMClient, LLMError
from core.models import ExceptionCode

log = logging.getLogger(__name__)

PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "ask.md"
REFUSAL = "I can only answer read-only questions about invoices, vendors and findings."

# Column names and meanings shown to the model. Must match core/db/views.sql.
VIEW_DOCS: dict[str, list[tuple[str, str, str]]] = {
    "v_invoices": [
        ("id", "TEXT", "invoice id"),
        ("status", "TEXT", "workflow status"),
        ("invoice_number", "TEXT", "number printed on the invoice"),
        ("invoice_date", "TEXT", "ISO date YYYY-MM-DD"),
        ("po_number", "TEXT", "purchase order number"),
        ("currency", "TEXT", "ISO currency code, e.g. INR"),
        ("total", "REAL", "invoice total in its own currency"),
        ("vendor_id", "TEXT", "vendor id"),
        ("vendor_name", "TEXT", "vendor name"),
        ("created_at", "TEXT", "when it was uploaded, 'YYYY-MM-DD HH:MM:SS' in UTC"),
        ("updated_at", "TEXT", "last status change, same format"),
    ],
    "v_findings": [
        ("id", "INTEGER", "finding id"),
        ("invoice_id", "TEXT", "joins to v_invoices.id"),
        ("invoice_number", "TEXT", "invoice number"),
        ("vendor_name", "TEXT", "vendor name"),
        ("code", "TEXT", "exception code, e.g. PRICE_VARIANCE"),
        ("severity", "TEXT", "INFO, WARN or BLOCK"),
        ("line_no", "INTEGER", "invoice line the finding refers to, or NULL"),
        ("expected", "TEXT", "expected value"),
        ("actual", "TEXT", "actual value"),
        ("message", "TEXT", "plain-language explanation"),
    ],
    "v_vendors": [
        ("id", "TEXT", "vendor id"),
        ("name", "TEXT", "vendor name"),
        ("gstin", "TEXT", "GST registration number"),
        ("state_code", "TEXT", "GST state code"),
        ("country", "TEXT", "country code"),
    ],
}
ALLOWED_VIEWS = frozenset(VIEW_DOCS)
STATUSES = [
    "RECEIVED",
    "EXTRACTED",
    "AUTO_APPROVED",
    "EXCEPTION",
    "BLOCKED",
    "ON_HOLD",
    "APPROVED",
    "REJECTED",
]

# sqlglot node classes that are safe to use (found by parsing realistic queries). Everything else,
# e.g. random(), sqlite_version(), json_*, is refused.
ALLOWED_FUNC_CLASSES = frozenset(
    {
        "Count",
        "Sum",
        "Avg",
        "Min",
        "Max",
        "Round",
        "Abs",
        "Coalesce",
        "Length",
        "Lower",
        "Upper",
        "Substring",
        "Trim",
        "Case",
        "Cast",
        "If",
        "Nullif",
        "Replace",
        "GroupConcat",
        "RowNumber",
        "Rank",
        "DenseRank",
        "TimeToStr",
        "TsOrDsToTimestamp",
        "And",
        "Or",
        "Not",
    }
)
# Functions sqlglot leaves as plain names (SQLite date/time and a few aggregates).
ALLOWED_ANON_FUNCS = frozenset(
    {"DATE", "DATETIME", "TIME", "JULIANDAY", "STRFTIME", "TOTAL", "IFNULL", "MEDIAN"}
)


class AskRejected(Exception):
    """The question or the generated SQL was refused. Safe to show `message` to the user."""

    http_status = 422

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message


class AskError(Exception):
    def __init__(self, message: str, http_status: int = 503) -> None:
        super().__init__(message)
        self.message = message
        self.http_status = http_status


@dataclass
class AskResult:
    sql: str
    columns: list[str]
    rows: list[list[Any]]
    truncated: bool
    chart_hint: dict[str, str] | None
    source: str = "model"  # "recorded" when answered from a recorded model answer (demo)


# --------------------------------------------------------------------------------------------
# prompt


def schema_text() -> str:
    lines = []
    for view, cols in VIEW_DOCS.items():
        lines.append(f"{view}(")
        lines += [f"  {name} {typ}  -- {doc}" for name, typ, doc in cols]
        lines.append(")")
    return "\n".join(lines)


def system_prompt() -> str:
    """Static text: schema and fixed value lists only. No row data, ever."""
    codes = ", ".join(c.value for c in ExceptionCode)
    return (
        PROMPT.read_text(encoding="utf-8")
        .replace("{{SCHEMA}}", schema_text())
        .replace("{{STATUSES}}", ", ".join(STATUSES))
        .replace("{{CODES}}", codes)
        .replace("{{LIMIT}}", str(settings.ask_row_limit))
    )


SQL_SCHEMA = {
    "type": "object",
    "properties": {"sql": {"type": "string", "nullable": True}},
    "required": ["sql"],
}

# --------------------------------------------------------------------------------------------
# guard


def _reject(reason: str, message: str) -> AskRejected:
    return AskRejected(reason, message)


@dataclass(frozen=True)
class Guarded:
    sql: str
    capped: bool  # True if the guard added or lowered the LIMIT, so the result may be cut short


def guard_sql(sql: str, row_limit: int = 200) -> str:
    return guard(sql, row_limit).sql


def guard(sql: str, row_limit: int = 200) -> Guarded:
    """Return SQL that is safe to run, or raise AskRejected. Pure: touches nothing.

    What is returned is regenerated from the parse tree without comments, so nothing the model
    wrote outside the tree (comments, trailing statements) can reach SQLite.
    """
    if not sql or not sql.strip():
        raise _reject("empty", REFUSAL)
    try:
        trees = sqlglot.parse(sql, read="sqlite")
    except SqlglotError:
        raise _reject(
            "unparseable", "I couldn't turn that into a valid query. Try rephrasing it."
        ) from None
    stmts = [t for t in trees if t is not None and not isinstance(t, exp.Semicolon)]
    if len(stmts) != 1:
        raise _reject(
            "multiple_statements" if stmts else "empty",
            "I can only run one read-only query at a time.",
        )
    tree = stmts[0]
    if not isinstance(tree, exp.Select):  # DROP, UPDATE, PRAGMA, ATTACH, UNION, VACUUM ...
        raise _reject("not_select", REFUSAL)

    with_ = tree.args.get("with_") or tree.args.get("with")
    ctes: set[str] = set()
    if with_ is not None:
        if with_.args.get("recursive"):
            raise _reject("recursive", "That kind of query isn't supported.")
        ctes = {c.alias_or_name.lower() for c in with_.expressions}

    for t in tree.find_all(exp.Table):
        if not isinstance(
            t.this, exp.Identifier
        ):  # table-valued function, e.g. pragma_table_info()
            raise _reject("table_function", "That question needs data I'm not allowed to query.")
        if t.args.get("db") or t.args.get("catalog"):  # main.invoices, other.v_invoices
            raise _reject("qualified_table", "That question needs data I'm not allowed to query.")
        name = t.name.lower()
        if name in ctes:
            continue
        if name not in ALLOWED_VIEWS:
            raise _reject(
                "table_not_allowed",
                "I can only look at invoices, findings and vendors, so I can't answer that.",
            )

    for f in tree.find_all(exp.Func):
        if isinstance(f, exp.Anonymous):
            if f.name.upper() not in ALLOWED_ANON_FUNCS:
                raise _reject(
                    "function_not_allowed", "That query uses something I'm not allowed to run."
                )
        elif type(f).__name__ not in ALLOWED_FUNC_CLASSES:
            raise _reject(
                "function_not_allowed", "That query uses something I'm not allowed to run."
            )

    limit = tree.args.get("limit")
    n = limit.expression if limit is not None else None
    capped = not (isinstance(n, exp.Literal) and n.is_int and int(n.this) <= row_limit)
    if capped:
        tree = tree.limit(row_limit, copy=False)  # missing, too large, or not a plain number
    return Guarded(str(tree.sql(dialect="sqlite", comments=False)), capped)


# --------------------------------------------------------------------------------------------
# execution


def make_ro_connect(db_url: str) -> Callable[[], sqlite3.Connection]:
    """Connections to the database file opened read-only (SQLite URI mode=ro)."""
    path = db_url.removeprefix("sqlite:///")

    def connect() -> sqlite3.Connection:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        return sqlite3.connect(uri, uri=True, check_same_thread=False)

    return connect


_ALLOWED_ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION}


def _authorizer(action: int, *_: Any) -> int:
    """Belt and braces: even a statement that slipped past the guard may only read."""
    return sqlite3.SQLITE_OK if action in _ALLOWED_ACTIONS else sqlite3.SQLITE_DENY


def run_readonly(
    connect: Callable[[], sqlite3.Connection], sql: str, timeout_s: float, row_limit: int
) -> tuple[list[str], list[list[Any]], bool]:
    """Execute on a read-only connection with a deadline. Returns (columns, rows, truncated)."""
    conn: sqlite3.Connection | None = None
    try:
        conn = connect()
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(_authorizer)
        deadline = time.monotonic() + timeout_s
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
        cur = conn.execute(sql)
        columns = [d[0] for d in cur.description or []]
        fetched = cur.fetchmany(row_limit + 1)
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc):
            raise AskRejected(
                "timeout", "That question took too long to answer. Try narrowing it."
            ) from None
        log.warning("ask query failed: %s", exc)
        raise AskRejected(
            "query_failed", "I couldn't run that query. Try rephrasing the question."
        ) from None
    except sqlite3.Error as exc:  # includes 'not authorized'
        log.warning("ask query refused by sqlite: %s", type(exc).__name__)
        raise AskRejected(
            "query_failed", "I couldn't run that query. Try rephrasing the question."
        ) from None
    finally:
        if conn is not None:
            conn.close()
    rows = [[_cell(v) for v in r] for r in fetched[:row_limit]]
    return columns, rows, len(fetched) > row_limit


def _cell(v: Any) -> Any:
    return "<binary>" if isinstance(v, (bytes, bytearray, memoryview)) else v


# --------------------------------------------------------------------------------------------
# result shaping and the main entry point

_DATE_LIKE = re.compile(r"^\d{4}-\d{2}(-\d{2})?")


def chart_hint(columns: list[str], rows: list[list[Any]]) -> dict[str, str] | None:
    """A chart only for exactly two columns: a category and a number, with two or more rows.
    Decided here, by code, from the result shape; the model has no say."""
    if len(columns) != 2 or len(rows) < 2:
        return None
    xs, ys = [r[0] for r in rows], [r[1] for r in rows]
    nums = [y for y in ys if y is not None]
    if not nums or not all(isinstance(y, (int, float)) and not isinstance(y, bool) for y in nums):
        return None
    if not all(isinstance(x, str) for x in xs):
        return None
    kind = "line" if all(_DATE_LIKE.match(x) for x in xs) else "bar"
    return {"type": kind, "x": columns[0], "y": columns[1]}


def ask(
    question: str,
    llm: LLMClient,
    connect: Callable[[], sqlite3.Connection],
    cfg: Settings = settings,
) -> AskResult:
    q = re.sub(r"[\x00-\x1f\x7f]+", " ", question or "").strip()
    if not q:
        raise AskRejected("empty", "Type a question about your invoices.")
    user = f"Write the SQL for this question.\n\n<question>\n{q[:500]}\n</question>"
    try:
        res = llm.extract_json(system_prompt(), user, None, SQL_SCHEMA, 512)
    except LLMError as exc:
        raise AskError("The question could not be answered right now. Please try again.") from exc
    sql = res.data.get("sql") if isinstance(res.data, dict) else None
    if not isinstance(sql, str) or not sql.strip():
        raise AskRejected("unanswerable", REFUSAL)
    return ask_from_sql(sql, connect, cfg)


def ask_from_sql(
    sql: str,
    connect: Callable[[], sqlite3.Connection],
    cfg: Settings = settings,
    source: str = "model",
) -> AskResult:
    """Guard and run SQL (from the model, or a recorded model answer in the public demo).
    Recorded SQL gets exactly the same guard and read-only execution as live SQL."""
    try:
        guarded = guard(sql, cfg.ask_row_limit)
    except AskRejected as exc:
        log.info("ask: SQL refused (%s)", exc.reason)  # reason only: not the SQL, not the question
        raise
    columns, rows, over = run_readonly(
        connect, guarded.sql, cfg.ask_timeout_seconds, cfg.ask_row_limit
    )
    # The cap lives inside the SQL, so the database never returns an extra row to prove there was
    # more. If the guard imposed the cap and the result reached it, say so.
    truncated = over or (guarded.capped and len(rows) >= cfg.ask_row_limit)
    return AskResult(guarded.sql, columns, rows, truncated, chart_hint(columns, rows), source)
