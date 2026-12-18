"""Retrait des collectes et du classement. Préserve toutes les annonces et analyses.

Revision ID: 0012
Revises: 0011
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Les dépendances historiques ne sont plus utilisées par le suivi des candidatures.
    for table in (
        "collection_tasks",
        "automation_control",
        "job_notifications",
        "job_events",
        "source_runs",
        "collection_runs",
        "job_reviews",
    ):
        op.drop_table(table)
    op.drop_column("job_offers", "missing_successful_runs")
    op.drop_column("llm_job_analyses", "search_snapshot")
    # Ne jamais soumettre au nouveau fournisseur une demande destinée à un ancien modèle.
    analyses = sa.table(
        "llm_job_analyses",
        sa.column("model", sa.String),
        sa.column("status", sa.String),
        sa.column("error", sa.Text),
    )
    op.execute(
        analyses.update()
        .where(analyses.c.status.in_(["PENDING", "RUNNING"]), ~analyses.c.model.like("openai:%"))
        .values(status="FAILED", error="Ancien modèle retiré : relancer l'analyse.")
    )


def downgrade() -> None:
    raise RuntimeError("Retour V2 : restaurer la sauvegarde PostgreSQL réalisée avant migration.")
