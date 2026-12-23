import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models.bank_import_draft import utc_now


# A source file stays blocked for its bar while it has a pending draft whose
# document is still present, or while it has a confirmed draft regardless of
# document deletion. Only discarded, failed or voided drafts release it.
SOURCE_GUARD_PREDICATE = (
    "(status = 'pending' AND document_deleted_at IS NULL) OR status = 'confirmed'"
)


class SalesImportDraft(Base):
    __tablename__ = "sales_import_drafts"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'discarded', 'failed', 'voided')",
            name="ck_sales_import_drafts_status",
        ),
        CheckConstraint(
            "extraction_method IN ('pdf_text', 'ocr', 'mixed', 'csv')",
            name="ck_sales_import_drafts_method",
        ),
        CheckConstraint(
            "extraction_status IN ('complete', 'partial', 'review_required', 'ocr_required')",
            name="ck_sales_import_drafts_extraction_status",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_sales_import_drafts_version",
        ),
        CheckConstraint(
            "status <> 'confirmed' OR confirmed_at IS NOT NULL",
            name="ck_sales_import_drafts_confirmed_at",
        ),
        CheckConstraint(
            "status <> 'discarded' OR discarded_at IS NOT NULL",
            name="ck_sales_import_drafts_discarded_at",
        ),
        UniqueConstraint(
            "document_id",
            name="uq_sales_import_drafts_document",
        ),
        # Target of composite foreign keys that keep child rows in the same bar.
        UniqueConstraint(
            "id",
            "bar_id",
            name="uq_sales_import_drafts_id_bar",
        ),
        Index(
            "ix_sales_import_drafts_bar_status",
            "bar_id",
            "status",
        ),
        Index(
            "uq_sales_import_drafts_source_guard",
            "bar_id",
            "source_sha256",
            unique=True,
            sqlite_where=text(SOURCE_GUARD_PREDICATE),
            postgresql_where=text(SOURCE_GUARD_PREDICATE),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    bar_id: Mapped[int] = mapped_column(
        ForeignKey("bars.id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"),
        nullable=False,
    )
    created_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    document_deleted_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    register_key: Mapped[str | None] = mapped_column(String(64), nullable=True)

    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    extraction_method: Mapped[str] = mapped_column(String(16), nullable=False)
    extraction_status: Mapped[str] = mapped_column(String(24), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    extraction_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False,
    )
    confirmation_result: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True,
    )

    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    discarded_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    discarded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    discard_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False,
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )

    document = relationship("Document")

    rows = relationship(
        "SalesImportDraftRow",
        back_populates="draft",
        cascade="all, delete-orphan",
        order_by="SalesImportDraftRow.position",
        passive_deletes=True,
    )


class SalesImportDraftRow(Base):
    __tablename__ = "sales_import_draft_rows"

    __table_args__ = (
        UniqueConstraint(
            "draft_id",
            "position",
            name="uq_sales_import_draft_rows_position",
        ),
        CheckConstraint(
            "position >= 1",
            name="ck_sales_import_draft_rows_position",
        ),
        CheckConstraint(
            "granularity IS NULL OR granularity IN ('day', 'period')",
            name="ck_sales_import_draft_rows_granularity",
        ),
        CheckConstraint(
            "sale_date IS NULL OR (period_start IS NULL AND period_end IS NULL)",
            name="ck_sales_import_draft_rows_single_scope",
        ),
        CheckConstraint(
            "period_start IS NULL OR period_end IS NULL OR period_start <= period_end",
            name="ck_sales_import_draft_rows_period_order",
        ),
        CheckConstraint(
            "plu_code IS NULL OR length(plu_code) > 0",
            name="ck_sales_import_draft_rows_plu_code",
        ),
        CheckConstraint(
            "source_page IS NULL OR source_page >= 1",
            name="ck_sales_import_draft_rows_source_page",
        ),
        CheckConstraint(
            "source_row IS NULL OR source_row >= 1",
            name="ck_sales_import_draft_rows_source_row",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    draft_id: Mapped[int] = mapped_column(
        ForeignKey("sales_import_drafts.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    granularity: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sale_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    period_start: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)

    plu_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    product_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True,
    )

    # Fractional quantities keep four decimals; revenue stays NULL when unknown.
    quantity: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    original_values: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False,
    )
    flags: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False,
    )

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    edited_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    edited_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    draft = relationship(
        "SalesImportDraft",
        back_populates="rows",
    )


class SalesImportOverlapDecision(Base):
    """Explicit choice for a period or product already confirmed for the bar.

    Decisions are bound to the draft version they were taken on, so editing
    the draft invalidates them. Acknowledging a warning is not a decision.
    """

    __tablename__ = "sales_import_overlap_decisions"

    __table_args__ = (
        ForeignKeyConstraint(
            ["draft_id", "bar_id"],
            ["sales_import_drafts.id", "sales_import_drafts.bar_id"],
            name="fk_sales_import_overlap_decisions_draft_bar",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["conflicting_import_id", "bar_id"],
            ["sales_imports.id", "sales_imports.bar_id"],
            name="fk_sales_import_overlap_decisions_import_bar",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "draft_id",
            "conflicting_import_id",
            name="uq_sales_import_overlap_decisions_pair",
        ),
        CheckConstraint(
            "decision IN ('replace_conflicting_import', 'exclude_overlapping_rows')",
            name="ck_sales_import_overlap_decisions_decision",
        ),
        CheckConstraint(
            "draft_version >= 1",
            name="ck_sales_import_overlap_decisions_version",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    bar_id: Mapped[int] = mapped_column(
        ForeignKey("bars.id", ondelete="RESTRICT"),
        nullable=False,
    )
    draft_id: Mapped[int] = mapped_column(Integer, nullable=False)
    conflicting_import_id: Mapped[int] = mapped_column(Integer, nullable=False)

    draft_version: Mapped[int] = mapped_column(Integer, nullable=False)
    decision: Mapped[str] = mapped_column(String(32), nullable=False)

    decided_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decided_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
