"""Suivi manuel indépendant de l'état de publication de l'annonce."""

from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.persistence.models import JobReview, StoredJob


class ReviewStatus(StrEnum):
    SAVED = "SAVED"
    APPLIED = "APPLIED"
    REJECTED = "REJECTED"


def set_review(
    engine: Engine,
    source_id: str,
    external_id: str,
    status: ReviewStatus,
    *,
    note: str | None = None,
) -> JobReview:
    if not source_id.strip() or not external_id.strip():
        raise ValueError("source_id et external_id sont requis")
    if note is not None and len(note) > 2000:
        raise ValueError("La note ne peut pas dépasser 2000 caractères")
    with Session(engine) as session, session.begin():
        job = session.scalar(
            select(StoredJob).where(
                StoredJob.source_id == source_id, StoredJob.external_id == external_id
            )
        )
        if job is None:
            raise ValueError(f"Offre introuvable : {source_id}/{external_id}")
        review = session.scalar(select(JobReview).where(JobReview.job_id == job.id))
        if review is None:
            review = JobReview(
                job_id=job.id, status=status.value, note=note, updated_at=datetime.now(UTC)
            )
            session.add(review)
        else:
            review.status = status.value
            if note is not None:
                review.note = note
            review.updated_at = datetime.now(UTC)
        session.flush()
        session.expunge(review)
        return review


def list_reviews(
    engine: Engine, *, status: ReviewStatus | None = None, limit: int = 30
) -> list[tuple[JobReview, StoredJob]]:
    if not 1 <= limit <= 500:
        raise ValueError("limit doit être compris entre 1 et 500")
    with Session(engine) as session:
        statement = select(JobReview, StoredJob).join(StoredJob, JobReview.job_id == StoredJob.id)
        if status is not None:
            statement = statement.where(JobReview.status == status.value)
        items = session.execute(
            statement.order_by(JobReview.updated_at.desc(), JobReview.job_id.desc()).limit(limit)
        ).all()
        result = [(review, job) for review, job in items]
        session.expunge_all()
        return result
