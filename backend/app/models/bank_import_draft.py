import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now():
    return dt.datetime.now(dt.timezone.utc)


class BankImportDraft(Base):
    __tablename__ = "bank_import_drafts"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'confirmed', 'discarded', 'failed')",
            name="ck_bank_import_drafts_status",
        ),
        CheckConstraint(
            "extraction_method IN ('pdf_text', 'ocr', 'mixed')",
            name="ck_bank_import_drafts_method",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_bank_import_drafts_version",
        ),
        UniqueConstraint(
            "document_id",
            name="uq_bank_import_drafts_document",
        ),
        Index(
            "ix_bank_import_drafts_bar_status",
            "bar_id",
            "status",
        ),
        Index(
            "uq_bank_import_drafts_active_source",
            "bar_id",
            "source_sha256",
            unique=True,
            sqlite_where=text("status IN ('pending', 'confirmed') AND document_deleted_at IS NULL"),
            postgresql_where=text("status IN ('pending', 'confirmed') AND document_deleted_at IS NULL"),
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

    source_sha256: Mapped[str] = mapped_column(
        String(64), nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(16), default="pending", nullable=False,
    )
    extraction_method: Mapped[str] = mapped_column(
        String(16), nullable=False,
    )
    version: Mapped[int] = mapped_column(
        Integer, default=1, nullable=False,
    )

    extraction_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False,
    )
    confirmation_result: Mapped[dict[str, Any] | None] = mapped_column(
        JSON, nullable=True,
    )

    confirmed_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    confirmed_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )

    discarded_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    discarded_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    discard_reason: Mapped[str | None] = mapped_column(
        String(1000), nullable=True,
    )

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
        "BankImportDraftRow",
        back_populates="draft",
        cascade="all, delete-orphan",
        order_by="BankImportDraftRow.position",
        passive_deletes=True,
    )


class BankImportDraftRow(Base):
    __tablename__ = "bank_import_draft_rows"

    __table_args__ = (
        UniqueConstraint(
            "draft_id",
            "position",
            name="uq_bank_import_draft_rows_position",
        ),
        CheckConstraint(
            "position >= 1",
            name="ck_bank_import_draft_rows_position",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    draft_id: Mapped[int] = mapped_column(
        ForeignKey("bank_import_drafts.id", ondelete="CASCADE"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    booking_date: Mapped[dt.date | None] = mapped_column(
        Date, nullable=True,
    )
    value_date: Mapped[dt.date | None] = mapped_column(
        Date, nullable=True,
    )
    description: Mapped[str | None] = mapped_column(
        Text, nullable=True,
    )
    amount: Mapped[Decimal | None] = mapped_column(
        Numeric(12, 2), nullable=True,
    )

    original_values: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False,
    )
    flags: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, default=list, nullable=False,
    )

    is_deleted: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False,
    )
    edited_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    edited_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )

    draft = relationship(
        "BankImportDraft",
        back_populates="rows",
    )
