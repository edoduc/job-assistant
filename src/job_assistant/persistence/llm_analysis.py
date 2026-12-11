"""File durable et cache d'analyses LLM : aucune requête réseau côté web."""

import hashlib
import json
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.persistence.job_metadata import field_metadata_for_offer, merge_analysis_fields
from job_assistant.persistence.models import LlmJobAnalysis, StoredJob, now_utc
from job_assistant.persistence.repository import fingerprint, initial_job_fields
from job_assistant.semantic.versions import ANALYSIS_PROMPT_VERSION, ANALYSIS_SCHEMA_VERSION


def digest(data: object) -> str:
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def cache_key(
    offer: JobOffer,
    candidate: Candidate,
    search: SearchProfile,
    model: str,
    prompts: dict[str, str] | None = None,
) -> str:
    return digest(
        {
            "offer": offer.model_dump(mode="json"),
            "profile": candidate.model_dump(mode="json"),
            "search": search.model_dump(mode="json"),
            "model": model,
            "prompt": ANALYSIS_PROMPT_VERSION,
            "prompt_overrides": prompts or {},
            "schema": ANALYSIS_SCHEMA_VERSION,
        }
    )


@dataclass(frozen=True)
class AnalysisRequest:
    id: int
    job_id: int
    key: str
    status: str
    model: str
    result: dict | None
    error: str | None


def _view(row: LlmJobAnalysis) -> AnalysisRequest:
    return AnalysisRequest(
        row.id, row.job_id, row.cache_key, row.status, row.model, row.result, row.error
    )


def lookup(engine: Engine, job_id: int, key: str) -> AnalysisRequest | None:
    with Session(engine) as session:
        row = session.scalar(
            select(LlmJobAnalysis).where(
                LlmJobAnalysis.job_id == job_id, LlmJobAnalysis.cache_key == key
            )
        )
        return _view(row) if row is not None else None


def enqueue(
    engine: Engine,
    job_id: int,
    candidate: Candidate,
    search: SearchProfile,
    model: str,
    *,
    force: bool = False,
    settings: dict | None = None,
    prompts: dict[str, str] | None = None,
) -> AnalysisRequest:
    if not model.strip() or len(model) > 128:
        raise ValueError("Modèle Ollama invalide")
    with Session(engine) as session:
        job = session.get(StoredJob, job_id)
        if job is None:
            raise LookupError("Annonce introuvable")
        offer = JobOffer.model_validate(job.payload)
        key = uuid.uuid4().hex if force else cache_key(offer, candidate, search, model, prompts)
    with Session(engine) as session:
        existing = session.scalar(
            select(LlmJobAnalysis).where(
                LlmJobAnalysis.job_id == job_id, LlmJobAnalysis.cache_key == key
            )
        )
        if existing is not None:
            return _view(existing)
        row = LlmJobAnalysis(
            job_id=job_id,
            cache_key=key,
            model=model,
            status="PENDING",
            offer_snapshot=offer.model_dump(mode="json"),
            profile_snapshot=candidate.model_dump(mode="json"),
            search_snapshot=search.model_dump(mode="json"),
            result={
                **({"_settings": settings} if settings else {}),
                **({"_prompts": prompts} if prompts else {}),
            }
            or None,
            created_at=now_utc(),
            updated_at=now_utc(),
        )
        session.add(row)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.scalar(
                select(LlmJobAnalysis).where(
                    LlmJobAnalysis.job_id == job_id, LlmJobAnalysis.cache_key == key
                )
            )
            if existing is None:
                raise
            return _view(existing)
        return _view(row)


def retry_failed(engine: Engine, job_id: int, key: str) -> bool:
    """Réarmer uniquement une analyse en échec ; pas de double exécution."""
    with Session(engine) as session, session.begin():
        row = session.scalar(
            select(LlmJobAnalysis).where(
                LlmJobAnalysis.job_id == job_id, LlmJobAnalysis.cache_key == key
            )
        )
        if row is None or row.status != "FAILED":
            return False
        row.status = "PENDING"
        row.error = None
        row.updated_at = now_utc()
        return True


def claim(engine: Engine) -> tuple[int, JobOffer, Candidate, SearchProfile] | None:
    """Verrou de ligne PostgreSQL : un worker traite une demande à la fois."""
    with Session(engine) as session, session.begin():
        query = (
            select(LlmJobAnalysis)
            .where(LlmJobAnalysis.status == "PENDING")
            .order_by(LlmJobAnalysis.id)
            .limit(1)
        )
        if engine.dialect.name == "postgresql":
            query = query.with_for_update(skip_locked=True)
        row = session.scalar(query)
        if row is None:
            return None
        row.status = "RUNNING"
        row.updated_at = now_utc()
        return (
            row.id,
            JobOffer.model_validate(row.offer_snapshot),
            Candidate.model_validate(row.profile_snapshot),
            SearchProfile.model_validate(row.search_snapshot),
        )


def finish(
    engine: Engine, request_id: int, *, result: dict | None = None, error: str | None = None
) -> None:
    with Session(engine) as session, session.begin():
        row = session.get(LlmJobAnalysis, request_id)
        if row is None:
            raise LookupError("Analyse introuvable")
        row.status = "FAILED" if error else "SUCCESS"
        row.result = result if not error else None
        if result and not error:
            job = session.get(StoredJob, row.job_id)
            if job is not None and job.status != "REJECTED":
                offer = JobOffer.model_validate(job.payload)
                metadata = job.field_metadata or field_metadata_for_offer(offer)
                offer, metadata = merge_analysis_fields(offer, metadata, result)
                job.payload = offer.model_dump(mode="json")
                job.field_metadata = metadata
                job.title = offer.title
                job.company = offer.company
                job.fingerprint = fingerprint(offer)
                derived = initial_job_fields(offer)
                for field, metadata_field in (
                    ("city", "location"),
                    ("experience_years", "experience"),
                    ("contract_label", "contract"),
                    ("remote_label", "telework"),
                ):
                    state = metadata.get(metadata_field, {})
                    if state.get("manual_override"):
                        continue
                    value = derived.get(field)
                    if value is not None:
                        setattr(job, field, value)
                    elif state.get("status") == "invalidated":
                        setattr(job, field, None)
                telework_state = metadata.get("telework", {})
                if not telework_state.get("manual_override"):
                    remote_days = derived.get("remote_days")
                    if telework_state.get("status") in {"invalidated", "ambiguous"}:
                        job.remote_days = None
                    elif type(remote_days) is int:
                        job.remote_days = remote_days
                    elif type(result.get("remote_days")) is int and 0 <= result["remote_days"] <= 5:
                        job.remote_days = result["remote_days"]
        row.error = error[:500] if error else None
        row.updated_at = now_utc()


def recover(engine: Engine) -> int:
    """Réarmer les analyses interrompues après redémarrage du seul worker."""
    with Session(engine) as session, session.begin():
        rows = session.scalars(
            select(LlmJobAnalysis).where(LlmJobAnalysis.status == "RUNNING")
        ).all()
        for row in rows:
            row.status = "PENDING"
            row.updated_at = now_utc()
        return len(rows)


def latest_for_job(
    engine: Engine, job_id: int
) -> tuple[AnalysisRequest | None, AnalysisRequest | None]:
    """Afficher le dernier succès même si une tentative plus récente échoue."""
    with Session(engine) as session:
        success = session.scalar(
            select(LlmJobAnalysis)
            .where(LlmJobAnalysis.job_id == job_id, LlmJobAnalysis.status == "SUCCESS")
            .order_by(LlmJobAnalysis.id.desc())
            .limit(1)
        )
        activity = session.scalar(
            select(LlmJobAnalysis)
            .where(
                LlmJobAnalysis.job_id == job_id,
                LlmJobAnalysis.status.in_(["PENDING", "RUNNING", "FAILED"]),
            )
            .order_by(LlmJobAnalysis.id.desc())
            .limit(1)
        )
        if success and activity and activity.id < success.id:
            activity = None
        return (_view(success) if success else None, _view(activity) if activity else None)
