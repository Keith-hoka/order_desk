"""org_settings.inbound_token_hash: the per-org inbound webhook credential

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

UNIQUE = "uq_org_settings_inbound_token_hash"


def upgrade() -> None:
    with op.batch_alter_table("org_settings") as batch:
        batch.add_column(sa.Column("inbound_token_hash", sa.String(length=64), nullable=True))
        batch.create_unique_constraint(UNIQUE, ["inbound_token_hash"])


def downgrade() -> None:
    with op.batch_alter_table("org_settings") as batch:
        batch.drop_constraint(UNIQUE, type_="unique")
        batch.drop_column("inbound_token_hash")
