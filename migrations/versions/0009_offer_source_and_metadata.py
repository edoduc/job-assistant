"""Conserver la source et la provenance des champs d'annonce."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("job_offers", sa.Column("source_payload", sa.JSON(), nullable=True))
    op.add_column("job_offers", sa.Column("source_payload_kind", sa.String(24), nullable=True))
    op.add_column("job_offers", sa.Column("field_metadata", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("job_offers", "field_metadata")
    op.drop_column("job_offers", "source_payload_kind")
    op.drop_column("job_offers", "source_payload")