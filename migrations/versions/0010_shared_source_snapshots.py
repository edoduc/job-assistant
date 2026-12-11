"""Dédupliquer les snapshots source partagés par plusieurs offres."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "source_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("kind", "sha256", name="uq_source_snapshot_digest"),
    )
    with op.batch_alter_table("job_offers") as batch:
        batch.add_column(
            sa.Column(
                "source_snapshot_id",
                sa.Integer(),
                sa.ForeignKey("source_snapshots.id", name="fk_job_source_snapshot"),
                nullable=True,
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("job_offers") as batch:
        batch.drop_constraint("fk_job_source_snapshot", type_="foreignkey")
        batch.drop_column("source_snapshot_id")
    op.drop_table("source_snapshots")