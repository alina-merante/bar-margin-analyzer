"""Store the original bank document date range.

Revision ID: 20261209_0018
Revises: 20261120_0017
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261209_0018"
down_revision: Union[str, None] = "20261120_0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("period_start", sa.Date(), nullable=True),
    )
    op.add_column(
        "documents",
        sa.Column("period_end", sa.Date(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("documents", "period_end")
    op.drop_column("documents", "period_start")
