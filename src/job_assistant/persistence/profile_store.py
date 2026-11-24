"""Profil maître versionné, avec repli sur la configuration YAML historique."""

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.core.config import load_profile
from job_assistant.domain.candidate import Candidate
from job_assistant.persistence.models import CandidateProfileVersion, CvDocument, now_utc


def current_profile(engine: Engine, fallback: Path) -> Candidate:
    with Session(engine) as session:
        version = session.scalar(
            select(CandidateProfileVersion).order_by(CandidateProfileVersion.id.desc()).limit(1)
        )
        if version is not None:
            return Candidate.model_validate(version.data)
    return load_profile(fallback).candidate


def latest_profile(engine: Engine) -> CandidateProfileVersion | None:
    with Session(engine) as session:
        return session.scalar(
            select(CandidateProfileVersion).order_by(CandidateProfileVersion.id.desc()).limit(1)
        )


def save_profile(engine: Engine, candidate: Candidate, *, reason: str = "Modification") -> int:
    with Session(engine) as session, session.begin():
        current = session.scalar(
            select(CandidateProfileVersion).order_by(CandidateProfileVersion.id.desc()).limit(1)
        )
        data = candidate.model_dump(mode="json")
        if current is not None and current.data == data:
            return current.id
        revision = CandidateProfileVersion(data=data, reason=reason[:160], created_at=now_utc())
        session.add(revision)
        session.flush()
        return revision.id


def list_versions(engine: Engine, limit: int = 30) -> list[CandidateProfileVersion]:
    with Session(engine) as session:
        return list(
            session.scalars(
                select(CandidateProfileVersion)
                .order_by(CandidateProfileVersion.id.desc())
                .limit(limit)
            )
        )


def restore_version(engine: Engine, version_id: int) -> int | None:
    with Session(engine) as session:
        version = session.get(CandidateProfileVersion, version_id)
        if version is None:
            return None
        candidate = Candidate.model_validate(version.data)
    return save_profile(engine, candidate, reason=f"Restauration de la version {version_id}")


def list_documents(engine: Engine) -> list[CvDocument]:
    with Session(engine) as session:
        return list(session.scalars(select(CvDocument).order_by(CvDocument.id.desc()).limit(30)))
