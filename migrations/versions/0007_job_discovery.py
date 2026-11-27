"""Présentation, favoris et rejet durable des annonces."""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "job_offers",
        sa.Column("favorite", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("job_offers", sa.Column("opened_at", sa.DateTime(timezone=True)))
    op.add_column("job_offers", sa.Column("cv_generated_at", sa.DateTime(timezone=True)))
    op.add_column("job_offers", sa.Column("city", sa.String(150)))
    op.add_column("job_offers", sa.Column("experience_years", sa.Integer()))
    op.add_column("job_offers", sa.Column("remote_days", sa.Integer()))
    op.add_column("job_offers", sa.Column("contract_label", sa.String(40)))
    op.add_column("job_offers", sa.Column("remote_label", sa.String(40)))


def downgrade() -> None:
    for name in ("remote_label", "contract_label", "remote_days", "experience_years",
                 "city", "cv_generated_at", "opened_at", "favorite"):
        op.drop_column("job_offers", name)
