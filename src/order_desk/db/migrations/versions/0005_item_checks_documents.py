"""review_items: checks, documents and the stored message an item came from

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _json() -> sa.types.TypeEngine:
    return sa.JSON(none_as_null=True).with_variant(
        postgresql.JSONB(none_as_null=True), "postgresql"
    )


def upgrade() -> None:
    with op.batch_alter_table("review_items") as batch:
        batch.add_column(sa.Column("checks", _json(), nullable=True))
        batch.add_column(sa.Column("documents", _json(), nullable=True))
        batch.add_column(sa.Column("inbound_id", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("review_items") as batch:
        batch.drop_column("inbound_id")
        batch.drop_column("documents")
        batch.drop_column("checks")
