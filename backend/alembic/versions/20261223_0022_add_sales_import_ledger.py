"""Add sales import drafts, confirmed import ledger and PLU sale lines.

Revision ID: 20261223_0022
Revises: 20261217_0021
"""

from alembic import op
import sqlalchemy as sa


revision = "20261223_0022"
down_revision = "20261217_0021"
branch_labels = None
depends_on = None


SOURCE_GUARD = sa.text(
    "(status = 'pending' AND document_deleted_at IS NULL) OR status = 'confirmed'"
)


def upgrade() -> None:
    op.create_table(
        "sales_import_drafts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bar_id", sa.Integer(),
                  sa.ForeignKey("bars.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("document_id", sa.Integer(),
                  sa.ForeignKey("documents.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("created_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("document_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("register_key", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("extraction_method", sa.String(16), nullable=False),
        sa.Column("extraction_status", sa.String(24), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("extraction_metadata", sa.JSON(), nullable=False),
        sa.Column("confirmation_result", sa.JSON(), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("discarded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discarded_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("discard_reason", sa.String(1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'discarded', 'failed', 'voided')",
            name="ck_sales_import_drafts_status",
        ),
        sa.CheckConstraint(
            "extraction_method IN ('pdf_text', 'ocr', 'mixed', 'csv')",
            name="ck_sales_import_drafts_method",
        ),
        sa.CheckConstraint(
            "extraction_status IN ('complete', 'partial', 'review_required', 'ocr_required')",
            name="ck_sales_import_drafts_extraction_status",
        ),
        sa.CheckConstraint("version >= 1", name="ck_sales_import_drafts_version"),
        sa.CheckConstraint(
            "status <> 'confirmed' OR confirmed_at IS NOT NULL",
            name="ck_sales_import_drafts_confirmed_at",
        ),
        sa.CheckConstraint(
            "status <> 'discarded' OR discarded_at IS NOT NULL",
            name="ck_sales_import_drafts_discarded_at",
        ),
        sa.UniqueConstraint("document_id", name="uq_sales_import_drafts_document"),
        sa.UniqueConstraint("id", "bar_id", name="uq_sales_import_drafts_id_bar"),
    )
    op.create_index(
        "ix_sales_import_drafts_bar_status",
        "sales_import_drafts",
        ["bar_id", "status"],
    )
    op.create_index(
        "uq_sales_import_drafts_source_guard",
        "sales_import_drafts",
        ["bar_id", "source_sha256"],
        unique=True,
        sqlite_where=SOURCE_GUARD,
        postgresql_where=SOURCE_GUARD,
    )

    op.create_table(
        "sales_import_draft_rows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("draft_id", sa.Integer(),
                  sa.ForeignKey("sales_import_drafts.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("granularity", sa.String(16), nullable=True),
        sa.Column("sale_date", sa.Date(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("source_row", sa.Integer(), nullable=True),
        sa.Column("plu_code", sa.String(32), nullable=True),
        sa.Column("product_name", sa.String(255), nullable=True),
        sa.Column("product_id", sa.Integer(),
                  sa.ForeignKey("products.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=True),
        sa.Column("total", sa.Numeric(14, 2), nullable=True),
        sa.Column("original_values", sa.JSON(), nullable=False),
        sa.Column("flags", sa.JSON(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("edited_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("draft_id", "position", name="uq_sales_import_draft_rows_position"),
        sa.CheckConstraint("position >= 1", name="ck_sales_import_draft_rows_position"),
        sa.CheckConstraint(
            "granularity IS NULL OR granularity IN ('day', 'period')",
            name="ck_sales_import_draft_rows_granularity",
        ),
        sa.CheckConstraint(
            "sale_date IS NULL OR (period_start IS NULL AND period_end IS NULL)",
            name="ck_sales_import_draft_rows_single_scope",
        ),
        sa.CheckConstraint(
            "period_start IS NULL OR period_end IS NULL OR period_start <= period_end",
            name="ck_sales_import_draft_rows_period_order",
        ),
        sa.CheckConstraint(
            "plu_code IS NULL OR length(plu_code) > 0",
            name="ck_sales_import_draft_rows_plu_code",
        ),
        sa.CheckConstraint(
            "source_page IS NULL OR source_page >= 1",
            name="ck_sales_import_draft_rows_source_page",
        ),
        sa.CheckConstraint(
            "source_row IS NULL OR source_row >= 1",
            name="ck_sales_import_draft_rows_source_row",
        ),
    )

    op.create_table(
        "sales_imports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bar_id", sa.Integer(),
                  sa.ForeignKey("bars.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("draft_id", sa.Integer(), nullable=False),
        sa.Column("document_id", sa.Integer(),
                  sa.ForeignKey("documents.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_filename", sa.String(255), nullable=False),
        sa.Column("register_key", sa.String(64), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("void_reason", sa.String(1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["draft_id", "bar_id"],
            ["sales_import_drafts.id", "sales_import_drafts.bar_id"],
            name="fk_sales_imports_draft_bar",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'voided')",
            name="ck_sales_imports_status",
        ),
        sa.CheckConstraint(
            "status <> 'active' OR voided_at IS NULL",
            name="ck_sales_imports_active_not_voided",
        ),
        sa.CheckConstraint(
            "status <> 'voided' OR (voided_at IS NOT NULL AND voided_by_user_id IS NOT NULL)",
            name="ck_sales_imports_voided_metadata",
        ),
        sa.UniqueConstraint("draft_id", name="uq_sales_imports_draft"),
        sa.UniqueConstraint("id", "bar_id", name="uq_sales_imports_id_bar"),
    )
    op.create_index(
        "ix_sales_imports_bar_status",
        "sales_imports",
        ["bar_id", "status"],
    )
    active_import = sa.text("status = 'active'")
    op.create_index(
        "uq_sales_imports_active_source",
        "sales_imports",
        ["bar_id", "source_sha256"],
        unique=True,
        sqlite_where=active_import,
        postgresql_where=active_import,
    )

    op.create_table(
        "sales_import_overlap_decisions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bar_id", sa.Integer(),
                  sa.ForeignKey("bars.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("draft_id", sa.Integer(), nullable=False),
        sa.Column("conflicting_import_id", sa.Integer(), nullable=False),
        sa.Column("draft_version", sa.Integer(), nullable=False),
        sa.Column("decision", sa.String(32), nullable=False),
        sa.Column("decided_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["draft_id", "bar_id"],
            ["sales_import_drafts.id", "sales_import_drafts.bar_id"],
            name="fk_sales_import_overlap_decisions_draft_bar",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["conflicting_import_id", "bar_id"],
            ["sales_imports.id", "sales_imports.bar_id"],
            name="fk_sales_import_overlap_decisions_import_bar",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint(
            "draft_id",
            "conflicting_import_id",
            name="uq_sales_import_overlap_decisions_pair",
        ),
        sa.CheckConstraint(
            "decision IN ('replace_conflicting_import', 'exclude_overlapping_rows')",
            name="ck_sales_import_overlap_decisions_decision",
        ),
        sa.CheckConstraint(
            "draft_version >= 1",
            name="ck_sales_import_overlap_decisions_version",
        ),
    )

    op.create_table(
        "sales_import_lines",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("bar_id", sa.Integer(),
                  sa.ForeignKey("bars.id", ondelete="RESTRICT"),
                  nullable=False),
        sa.Column("import_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("draft_row_id", sa.Integer(),
                  sa.ForeignKey("sales_import_draft_rows.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("granularity", sa.String(16), nullable=False),
        sa.Column("sale_date", sa.Date(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("plu_code", sa.String(32), nullable=True),
        sa.Column("product_name", sa.String(255), nullable=False),
        sa.Column("product_id", sa.Integer(),
                  sa.ForeignKey("products.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("quantity", sa.Numeric(14, 4), nullable=False),
        sa.Column("total", sa.Numeric(14, 2), nullable=True),
        sa.Column("source_page", sa.Integer(), nullable=True),
        sa.Column("source_row", sa.Integer(), nullable=True),
        sa.Column("original_values", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["import_id", "bar_id"],
            ["sales_imports.id", "sales_imports.bar_id"],
            name="fk_sales_import_lines_import_bar",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("import_id", "position", name="uq_sales_import_lines_position"),
        sa.CheckConstraint("position >= 1", name="ck_sales_import_lines_position"),
        sa.CheckConstraint(
            "granularity IN ('day', 'period')",
            name="ck_sales_import_lines_granularity",
        ),
        sa.CheckConstraint(
            "(granularity = 'day' AND sale_date IS NOT NULL "
            "AND period_start IS NULL AND period_end IS NULL) "
            "OR (granularity = 'period' AND sale_date IS NULL "
            "AND period_start IS NOT NULL AND period_end IS NOT NULL "
            "AND period_start <= period_end)",
            name="ck_sales_import_lines_time_scope",
        ),
        sa.CheckConstraint(
            "length(product_name) > 0",
            name="ck_sales_import_lines_product_name",
        ),
        sa.CheckConstraint(
            "plu_code IS NULL OR length(plu_code) > 0",
            name="ck_sales_import_lines_plu_code",
        ),
        sa.CheckConstraint(
            "source_page IS NULL OR source_page >= 1",
            name="ck_sales_import_lines_source_page",
        ),
        sa.CheckConstraint(
            "source_row IS NULL OR source_row >= 1",
            name="ck_sales_import_lines_source_row",
        ),
    )
    op.create_index(
        "ix_sales_import_lines_bar_date",
        "sales_import_lines",
        ["bar_id", "sale_date"],
    )
    op.create_index(
        "ix_sales_import_lines_bar_period",
        "sales_import_lines",
        ["bar_id", "period_start", "period_end"],
    )
    op.create_index(
        "ix_sales_import_lines_product",
        "sales_import_lines",
        ["product_id"],
    )


def downgrade() -> None:
    connection = op.get_bind()

    # Confirmed sales must not be dropped silently.
    confirmed = connection.execute(
        sa.text("SELECT 1 FROM sales_imports LIMIT 1")
    ).first()
    if confirmed is not None:
        raise RuntimeError(
            "Cannot downgrade 20261223_0022: confirmed sales imports exist. "
            "Remove or export them manually first."
        )

    op.drop_index("ix_sales_import_lines_product", table_name="sales_import_lines")
    op.drop_index("ix_sales_import_lines_bar_period", table_name="sales_import_lines")
    op.drop_index("ix_sales_import_lines_bar_date", table_name="sales_import_lines")
    op.drop_table("sales_import_lines")
    op.drop_table("sales_import_overlap_decisions")
    op.drop_index("uq_sales_imports_active_source", table_name="sales_imports")
    op.drop_index("ix_sales_imports_bar_status", table_name="sales_imports")
    op.drop_table("sales_imports")
    op.drop_table("sales_import_draft_rows")
    op.drop_index("uq_sales_import_drafts_source_guard", table_name="sales_import_drafts")
    op.drop_index("ix_sales_import_drafts_bar_status", table_name="sales_import_drafts")
    op.drop_table("sales_import_drafts")
