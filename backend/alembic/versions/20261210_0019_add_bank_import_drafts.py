"""Add bank import drafts and review rows.

Revision ID: 20261210_0019
Revises: 20261120_0017
"""

from alembic import op
import sqlalchemy as sa


revision = "20261210_0019"
down_revision = "20261120_0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "bank_import_drafts",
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
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("extraction_method", sa.String(16), nullable=False),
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
            "status IN ('pending', 'confirmed', 'discarded', 'failed')",
            name="ck_bank_import_drafts_status",
        ),
        sa.CheckConstraint(
            "extraction_method IN ('pdf_text', 'ocr', 'mixed')",
            name="ck_bank_import_drafts_method",
        ),
        sa.CheckConstraint(
            "version >= 1",
            name="ck_bank_import_drafts_version",
        ),
        sa.UniqueConstraint(
            "document_id",
            name="uq_bank_import_drafts_document",
        ),
    )

    op.create_index(
        "ix_bank_import_drafts_bar_status",
        "bank_import_drafts",
        ["bar_id", "status"],
    )

    active_source = sa.text(
        "status IN ('pending', 'confirmed')"
    )

    op.create_index(
        "uq_bank_import_drafts_active_source",
        "bank_import_drafts",
        ["bar_id", "source_sha256"],
        unique=True,
        sqlite_where=active_source,
        postgresql_where=active_source,
    )

    op.create_table(
        "bank_import_draft_rows",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("draft_id", sa.Integer(),
                  sa.ForeignKey("bank_import_drafts.id", ondelete="CASCADE"),
                  nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("booking_date", sa.Date(), nullable=True),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("amount", sa.Numeric(12, 2), nullable=True),
        sa.Column("original_values", sa.JSON(), nullable=False),
        sa.Column("flags", sa.JSON(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), nullable=False),
        sa.Column("edited_by_user_id", sa.Integer(),
                  sa.ForeignKey("users.id", ondelete="RESTRICT"),
                  nullable=True),
        sa.Column("edited_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "draft_id", "position",
            name="uq_bank_import_draft_rows_position",
        ),
        sa.CheckConstraint(
            "position >= 1",
            name="ck_bank_import_draft_rows_position",
        ),
    )


def downgrade() -> None:
    connection = op.get_bind()

    existing = connection.execute(
        sa.text("SELECT 1 FROM bank_import_drafts LIMIT 1")
    ).first()

    if existing is not None:
        raise RuntimeError(
            "Cannot downgrade while bank import drafts exist."
        )

    op.drop_table("bank_import_draft_rows")

    op.drop_index(
        "uq_bank_import_drafts_active_source",
        table_name="bank_import_drafts",
    )
    op.drop_index(
        "ix_bank_import_drafts_bar_status",
        table_name="bank_import_drafts",
    )

    op.drop_table("bank_import_drafts")
