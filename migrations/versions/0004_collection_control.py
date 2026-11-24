"""Pilotage web persistant des collectes.

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "automation_control",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("worker_seen_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "collection_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("active_slot", sa.Integer()),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("source_total", sa.Integer(), nullable=False),
        sa.Column("source_done", sa.Integer(), nullable=False),
        sa.Column("current_source", sa.String(128)),
        sa.Column("run_id", sa.Integer(), sa.ForeignKey("collection_runs.id")),
        sa.Column("notification_count", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.UniqueConstraint("active_slot", name="uq_collection_task_active"),
    )
    op.create_index("ix_collection_tasks_status", "collection_tasks", ["status", "id"])


def downgrade() -> None:
    op.drop_index("ix_collection_tasks_status", table_name="collection_tasks")
    op.drop_table("collection_tasks")
    op.drop_table("automation_control")
