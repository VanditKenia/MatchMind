"""SQLAlchemy mappings. DDL source of truth is schema.sql; keep the two in step."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class Money(TypeDecorator[Decimal]):
    """Decimal in, Decimal out. Plain Numeric would round-trip through float on SQLite."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Dialect) -> str | None:
        return None if value is None else str(value)

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:
        return None if value is None else Decimal(str(value))


class Base(DeclarativeBase):
    pass


class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    gstin: Mapped[str | None]
    state_code: Mapped[str | None]
    country: Mapped[str | None]
    bank_account_last4: Mapped[str | None]
    email: Mapped[str | None]


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    po_number: Mapped[str] = mapped_column(primary_key=True)
    vendor_id: Mapped[str | None] = mapped_column(ForeignKey("vendors.id"))
    po_date: Mapped[date | None]
    currency: Mapped[str | None]
    status: Mapped[str | None]


class PoLine(Base):
    __tablename__ = "po_lines"
    po_number: Mapped[str] = mapped_column(
        ForeignKey("purchase_orders.po_number"), primary_key=True
    )
    line_no: Mapped[int] = mapped_column(primary_key=True)
    description: Mapped[str | None]
    hsn_sac: Mapped[str | None]
    quantity: Mapped[Decimal] = mapped_column(Money)
    unit_price: Mapped[Decimal] = mapped_column(Money)
    tax_rate_pct: Mapped[Decimal | None] = mapped_column(Money, nullable=True)


class GoodsReceipt(Base):
    __tablename__ = "goods_receipts"
    grn_number: Mapped[str] = mapped_column(primary_key=True)
    po_number: Mapped[str | None] = mapped_column(ForeignKey("purchase_orders.po_number"))
    received_date: Mapped[date | None]


class GrnLine(Base):
    __tablename__ = "grn_lines"
    grn_number: Mapped[str] = mapped_column(
        ForeignKey("goods_receipts.grn_number"), primary_key=True
    )
    po_line_no: Mapped[int] = mapped_column(primary_key=True)
    quantity_received: Mapped[Decimal] = mapped_column(Money)


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[str] = mapped_column(primary_key=True)
    file_path: Mapped[str | None]
    file_sha256: Mapped[str | None] = mapped_column(unique=True)
    vendor_id: Mapped[str | None]
    invoice_number: Mapped[str | None]
    invoice_date: Mapped[date | None]
    po_number: Mapped[str | None]
    currency: Mapped[str | None]
    total: Mapped[Decimal | None] = mapped_column(Money, nullable=True)
    extracted_json: Mapped[str | None]
    status: Mapped[str]
    agent_summary: Mapped[str | None]
    email_draft: Mapped[str | None]
    notes: Mapped[str | None]
    created_at: Mapped[datetime | None]
    updated_at: Mapped[datetime | None]


class FindingRow(Base):
    __tablename__ = "findings"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    invoice_id: Mapped[str | None] = mapped_column(ForeignKey("invoices.id"))
    code: Mapped[str | None]
    severity: Mapped[str | None]
    line_no: Mapped[int | None]
    expected: Mapped[str | None]
    actual: Mapped[str | None]
    message: Mapped[str | None]
    source: Mapped[str | None]


class AgentStep(Base):
    __tablename__ = "agent_steps"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    invoice_id: Mapped[str | None]
    step: Mapped[int | None]
    tool_name: Mapped[str | None]
    tool_input: Mapped[str | None]
    tool_output: Mapped[str | None]
    reasoning: Mapped[str | None]
    latency_ms: Mapped[int | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    invoice_id: Mapped[str | None]
    actor: Mapped[str | None]
    action: Mapped[str | None]
    from_status: Mapped[str | None]
    to_status: Mapped[str | None]
    comment: Mapped[str | None]
    at: Mapped[datetime | None]


class GroundTruth(Base):
    __tablename__ = "ground_truth"
    # schema.sql declares no PK; the ORM needs one, so the whole row is the key.
    invoice_id: Mapped[str] = mapped_column(primary_key=True)
    expected_code: Mapped[str] = mapped_column(primary_key=True)
    line_no: Mapped[int | None] = mapped_column(primary_key=True, nullable=True)
