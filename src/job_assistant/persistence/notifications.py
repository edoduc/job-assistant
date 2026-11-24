"""Notifications locales dédupliquées pour les nouvelles offres pertinentes."""

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.domain.job import JobOffer
from job_assistant.domain.models import ProfileConfig
from job_assistant.domain.search import SearchConfig
from job_assistant.ingestion.filtering import Compatibility
from job_assistant.matching import rank_job
from job_assistant.persistence.models import JobEvent, JobNotification, StoredJob


@dataclass(frozen=True)
class NotificationSummary:
    created: int
    considered: int


def notify_new_jobs(
    engine: Engine, run_id: int, profile: ProfileConfig, searches: SearchConfig
) -> NotificationSummary:
    """Notifier uniquement les créations du run, pour chaque recherche active.

    La clé unique (offre, recherche) évite une seconde alerte sur une réapparition
    ou lorsqu'une même collecte est évaluée deux fois. Aucune alerte pour les
    postes incompatibles ou sous le seuil du profil de recherche.
    """
    with Session(engine) as session, session.begin():
        jobs = session.scalars(
            select(StoredJob)
            .join(JobEvent, JobEvent.job_id == StoredJob.id)
            .where(JobEvent.run_id == run_id, JobEvent.kind == "CREATED")
        ).all()
        created = 0
        for stored in jobs:
            offer = JobOffer.model_validate(stored.payload)
            for search in searches.searches:
                if not search.enabled:
                    continue
                ranked = rank_job(offer, profile.candidate, search)
                if (
                    ranked.compatibility == Compatibility.INCOMPATIBLE
                    or ranked.score < search.minimum_score
                ):
                    continue
                existing = session.scalar(
                    select(JobNotification.id).where(
                        JobNotification.job_id == stored.id,
                        JobNotification.search_id == search.id,
                    )
                )
                if existing is not None:
                    continue
                session.add(
                    JobNotification(
                        job_id=stored.id,
                        search_id=search.id,
                        run_id=run_id,
                        score=ranked.score,
                        compatibility=ranked.compatibility.value,
                    )
                )
                created += 1
        return NotificationSummary(created=created, considered=len(jobs))


def list_notifications(engine: Engine, *, unread_only: bool = False, limit: int = 100):
    if not 1 <= limit <= 500:
        raise ValueError("limit doit être compris entre 1 et 500")
    with Session(engine) as session:
        statement = select(JobNotification, StoredJob).join(
            StoredJob, StoredJob.id == JobNotification.job_id
        )
        if unread_only:
            statement = statement.where(JobNotification.read_at.is_(None))
        rows = session.execute(statement.order_by(JobNotification.id.desc()).limit(limit)).all()
        session.expunge_all()
        return rows


def mark_notification_read(engine: Engine, notification_id: int) -> bool:
    from datetime import UTC, datetime

    with Session(engine) as session, session.begin():
        notification = session.get(JobNotification, notification_id)
        if notification is None:
            return False
        if notification.read_at is None:
            notification.read_at = datetime.now(UTC)
        return True
