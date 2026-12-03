"""per-org product and customer master, learned aliases, item resolution

Revision ID: 0006
Revises: 0005
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def _json() -> sa.types.TypeEngine:
    return sa.JSON(none_as_null=True).with_variant(
        postgresql.JSONB(none_as_null=True), "postgresql"
    )


def upgrade() -> None:
    op.create_table(
        "products",
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("unit", sa.String(length=32), nullable=False),
        sa.Column("moq", sa.Integer(), nullable=True),
        sa.Column("max_qty", sa.Integer(), nullable=True),
        sa.Column("price_cents", sa.BigInteger(), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("org_id", "sku"),
    )
    op.create_table(
        "customers",
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("senders", _json(), nullable=False),
        sa.PrimaryKeyConstraint("org_id", "code"),
    )
    op.create_table(
        "aliases",
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("customer_code", sa.String(length=64), nullable=False),
        sa.Column("mention", sa.String(length=255), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("uses", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("org_id", "customer_code", "mention"),
    )

    with op.batch_alter_table("review_items") as batch:
        batch.add_column(sa.Column("sender", sa.String(length=320), nullable=True))
        batch.add_column(sa.Column("customer_name_text", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("picks", _json(), nullable=True))
        batch.add_column(sa.Column("resolution", _json(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("review_items") as batch:
        for column in ("resolution", "picks", "customer_name_text", "sender"):
            batch.drop_column(column)
    op.drop_table("aliases")
    op.drop_table("customers")
    op.drop_table("products")
