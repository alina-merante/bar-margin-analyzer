"""Add document soft deletion metadata."""

from alembic import op
import sqlalchemy as sa

revision = "20261216_0020"
down_revision = "20261210_0019"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("documents") as batch:
        batch.add_column(
            sa.Column(
                "deleted_at",
                sa.DateTime(timezone=True),
                nullable=True,
            )
        )
        batch.add_column(
            sa.Column("deleted_by_user_id", sa.Integer(), nullable=True)
        )
        batch.create_foreign_key(
            "fk_documents_deleted_by_user",
            "users",
            ["deleted_by_user_id"],
            ["id"],
            ondelete="SET NULL",
        )


    op.add_column(
        "bank_import_drafts",
        sa.Column(
            "document_deleted_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.drop_index(
        "uq_bank_import_drafts_active_source",
        table_name="bank_import_drafts",
    )

    active_source = sa.text(
        "status IN ('pending', 'confirmed') "
        "AND document_deleted_at IS NULL"
    )

    op.create_index(
        "uq_bank_import_drafts_active_source",
        "bank_import_drafts",
        ["bar_id", "source_sha256"],
        unique=True,
        sqlite_where=active_source,
        postgresql_where=active_source,
    )


def downgrade():
    connection = op.get_bind()

    if connection.execute(
        sa.text(
            "SELECT 1 FROM documents "
            "WHERE deleted_at IS NOT NULL LIMIT 1"
        )
    ).first() is not None:
        raise RuntimeError(
            "Cannot downgrade while deleted documents exist."
        )

    if connection.execute(
        sa.text(
            "SELECT 1 FROM bank_import_drafts "
            "WHERE document_deleted_at IS NOT NULL LIMIT 1"
        )
    ).first() is not None:
        raise RuntimeError(
            "Cannot downgrade while deleted bank drafts exist."
        )

    op.drop_index(
        "uq_bank_import_drafts_active_source",
        table_name="bank_import_drafts",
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

    op.drop_column(
        "bank_import_drafts", "document_deleted_at"
    )

    with op.batch_alter_table("documents") as batch:
        batch.drop_constraint(
            "fk_documents_deleted_by_user",
            type_="foreignkey",
        )
        batch.drop_column("deleted_by_user_id")
        batch.drop_column("deleted_at")
