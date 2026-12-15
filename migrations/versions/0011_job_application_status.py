"""Suivi manuel des candidatures, indépendant des annonces et des CV."""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job_offers", sa.Column("applied_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("job_offers", "applied_at")
