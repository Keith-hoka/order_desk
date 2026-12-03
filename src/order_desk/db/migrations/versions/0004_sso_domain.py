"""org_settings: the email domain an org claims for single sign-on

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

INDEX = "ix_org_settings_sso_domain"


def upgrade() -> None:
    with op.batch_alter_table("org_settings") as batch:
        batch.add_column(sa.Column("sso_domain", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("sso_domain_token", sa.String(length=64), nullable=True))
        batch.add_column(
            sa.Column(
                "sso_domain_verified", sa.Boolean(), nullable=False, server_default=sa.false()
            )
        )
        batch.create_index(INDEX, ["sso_domain"])


def downgrade() -> None:
    with op.batch_alter_table("org_settings") as batch:
        batch.drop_index(INDEX)
        batch.drop_column("sso_domain_verified")
        batch.drop_column("sso_domain_token")
        batch.drop_column("sso_domain")
