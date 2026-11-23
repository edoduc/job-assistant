"""Initial persistence for jobs, source runs, and history.

Revision ID: 0001
Revises:
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "job_offers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("external_id", sa.String(256), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("canonical_url", sa.Text()),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("missing_successful_runs", sa.Integer(), nullable=False),
        sa.UniqueConstraint("source_id", "external_id", name="uq_job_source_external"),
    )
    op.create_index("ix_job_offers_source_id", "job_offers", ["source_id"])
    op.create_index("ix_jobs_status_last_seen", "job_offers", ["status", "last_seen_at"])
    op.create_table(
        "collection_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created", sa.Integer(), nullable=False),
        sa.Column("updated", sa.Integer(), nullable=False),
        sa.Column("unchanged", sa.Integer(), nullable=False),
        sa.Column("reopened", sa.Integer(), nullable=False),
        sa.Column("possibly_closed", sa.Integer(), nullable=False),
    )
    op.create_table(
        "source_runs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("collection_runs.id"), nullable=False),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("success", sa.Boolean(), nullable=False),
        sa.Column("received", sa.Integer(), nullable=False),
        sa.Column("skipped", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.UniqueConstraint("run_id", "source_id", name="uq_run_source"),
    )
    op.create_table(
        "job_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("collection_runs.id"), nullable=False),
        sa.Column("job_id", sa.Integer(), sa.ForeignKey("job_offers.id"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("previous_fingerprint", sa.String(64)),
        sa.Column("new_fingerprint", sa.String(64)),
    )
    op.create_index("ix_events_job_run", "job_events", ["job_id", "run_id"])


def downgrade() -> None:
    op.drop_index("ix_events_job_run", table_name="job_events")
    op.drop_table("job_events")
    op.drop_table("source_runs")
    op.drop_table("collection_runs")
    op.drop_index("ix_jobs_status_last_seen", table_name="job_offers")
    op.drop_index("ix_job_offers_source_id", table_name="job_offers")
    op.drop_table("job_offers")
