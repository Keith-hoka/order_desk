"""an org's ERP connection, and where each approved order went

Revision ID: 0009
Revises: 0008
"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("org_settings") as batch:
        batch.add_column(
            sa.Column("erp_kind", sa.String(length=32), nullable=False, server_default="")
        )
        batch.add_column(
            sa.Column("erp_account", sa.String(length=255), nullable=False, server_default="")
        )
        batch.add_column(sa.Column("erp_key_enc", sa.Text(), nullable=False, server_default=""))
    with op.batch_alter_table("org_settings") as batch:
        for column in ("erp_kind", "erp_account", "erp_key_enc"):
            batch.alter_column(column, server_default=None)
    with op.batch_alter_table("orders") as batch:
        batch.add_column(sa.Column("erp_ref", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("erp_error", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("erp_in_doubt", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    with op.batch_alter_table("orders") as batch:
        batch.alter_column("erp_in_doubt", server_default=None)


def downgrade() -> None:
    with op.batch_alter_table("orders") as batch:
        batch.drop_column("erp_in_doubt")
        batch.drop_column("erp_error")
        batch.drop_column("erp_ref")
    with op.batch_alter_table("org_settings") as batch:
        for column in ("erp_key_enc", "erp_account", "erp_kind"):
            batch.drop_column(column)
