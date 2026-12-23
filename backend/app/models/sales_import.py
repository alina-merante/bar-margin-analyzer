import datetime as dt
from decimal import Decimal
from typing import Any

from sqlalchemy import (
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


class SalesImport(Base):
    """Ledger entry for a confirmed PLU report.

    It is never removed when the source document is soft-deleted, so the
    source hash keeps blocking a second count of the same file. Voiding is
    the only way to release it, and keeps the lines for audit.
    """

    __tablename__ = "sales_imports"

    __table_args__ = (
        ForeignKeyConstraint(
            ["draft_id", "bar_id"],
            ["sales_import_drafts.id", "sales_import_drafts.bar_id"],
            name="fk_sales_imports_draft_bar",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "status IN ('active', 'voided')",
            name="ck_sales_imports_status",
        ),
        CheckConstraint(
            "status <> 'active' OR voided_at IS NULL",
            name="ck_sales_imports_active_not_voided",
        ),
        CheckConstraint(
            "status <> 'voided' OR (voided_at IS NOT NULL AND voided_by_user_id IS NOT NULL)",
            name="ck_sales_imports_voided_metadata",
        ),
        UniqueConstraint(
            "draft_id",
            name="uq_sales_imports_draft",
        ),
        UniqueConstraint(
            "id",
            "bar_id",
            name="uq_sales_imports_id_bar",
        ),
        Index(
            "ix_sales_imports_bar_status",
            "bar_id",
            "status",
        ),
        Index(
            "uq_sales_imports_active_source",
            "bar_id",
            "source_sha256",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    bar_id: Mapped[int] = mapped_column(
        ForeignKey("bars.id", ondelete="RESTRICT"),
        nullable=False,
    )
    # Composite foreign key with bar_id: the draft must belong to the same bar.
    draft_id: Mapped[int] = mapped_column(Integer, nullable=False)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="RESTRICT"),
        nullable=False,
    )

    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    register_key: Mapped[str | None] = mapped_column(String(64), nullable=True)

    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)

    confirmed_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    confirmed_by_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )

    voided_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    void_reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False,
    )

    lines = relationship(
        "SalesImportLine",
        back_populates="sales_import",
        order_by="SalesImportLine.position",
        passive_deletes=True,
    )


class SalesImportLine(Base):
    """Confirmed sale line from a PLU report.

    A line is either a single day (`sale_date`) or a period
    (`period_start`/`period_end`). Period lines never receive an invented
    day; a monthly report is a period whose bounds span one calendar month.
    `total` is NULL when the report does not state revenue. Rows are
    identified by `position`, not by content, so identical rows are kept.
    """

    __tablename__ = "sales_import_lines"

    __table_args__ = (
        ForeignKeyConstraint(
            ["import_id", "bar_id"],
            ["sales_imports.id", "sales_imports.bar_id"],
            name="fk_sales_import_lines_import_bar",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "import_id",
            "position",
            name="uq_sales_import_lines_position",
        ),
        CheckConstraint(
            "position >= 1",
            name="ck_sales_import_lines_position",
        ),
        CheckConstraint(
            "granularity IN ('day', 'period')",
            name="ck_sales_import_lines_granularity",
        ),
        CheckConstraint(
            "(granularity = 'day' AND sale_date IS NOT NULL "
            "AND period_start IS NULL AND period_end IS NULL) "
            "OR (granularity = 'period' AND sale_date IS NULL "
            "AND period_start IS NOT NULL AND period_end IS NOT NULL "
            "AND period_start <= period_end)",
            name="ck_sales_import_lines_time_scope",
        ),
        CheckConstraint(
            "length(product_name) > 0",
            name="ck_sales_import_lines_product_name",
        ),
        CheckConstraint(
            "plu_code IS NULL OR length(plu_code) > 0",
            name="ck_sales_import_lines_plu_code",
        ),
        CheckConstraint(
            "source_page IS NULL OR source_page >= 1",
            name="ck_sales_import_lines_source_page",
        ),
        CheckConstraint(
            "source_row IS NULL OR source_row >= 1",
            name="ck_sales_import_lines_source_row",
        ),
        Index(
            "ix_sales_import_lines_bar_date",
            "bar_id",
            "sale_date",
        ),
        Index(
            "ix_sales_import_lines_bar_period",
            "bar_id",
            "period_start",
            "period_end",
        ),
        Index(
            "ix_sales_import_lines_product",
            "product_id",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)

    bar_id: Mapped[int] = mapped_column(
        ForeignKey("bars.id", ondelete="RESTRICT"),
        nullable=False,
    )
    import_id: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    # Review row that produced this line; kept as NULL if the review row is removed.
    draft_row_id: Mapped[int | None] = mapped_column(
        ForeignKey("sales_import_draft_rows.id", ondelete="SET NULL"),
        nullable=True,
    )

    granularity: Mapped[str] = mapped_column(String(16), nullable=False)
    sale_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    period_start: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[dt.date | None] = mapped_column(Date, nullable=True)

    plu_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    product_name: Mapped[str] = mapped_column(String(255), nullable=False)
    product_id: Mapped[int | None] = mapped_column(
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=True,
    )

    quantity: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    total: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)

    source_page: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    original_values: Mapped[dict[str, Any]] = mapped_column(
        JSON, default=dict, nullable=False,
    )

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, nullable=False,
    )

    sales_import = relationship(
        "SalesImport",
        back_populates="lines",
    )
