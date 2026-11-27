"""Prompts personnalisés par annonce, distincts des données collectées."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job_offers", sa.Column("analysis_prompts", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("job_offers", "analysis_prompts")
