"""Stockage exclusif du profil dans un YAML, sans table de versions."""

import os
import tempfile
from pathlib import Path
from threading import RLock

import yaml
from sqlalchemy.engine import Engine

from job_assistant.core.config import load_profile
from job_assistant.domain.candidate import Candidate

_LOCK = RLock()


def profile_path() -> Path:
    return Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))


def current_profile(engine: Engine | None = None, fallback: Path | None = None) -> Candidate:
    """L'argument engine est conservé pour les autres composants, sans accès SQL."""
    return load_profile(fallback or profile_path()).candidate


def candidate_data(candidate: Candidate) -> dict:
    """Schéma YAML public minimal, sans champs historiques ou métadonnées techniques."""
    return {
        "presentation": candidate.presentation,
        "experiences": [
            {
                k: getattr(item, k)
                for k in (
                    "job_title",
                    "organization",
                    "url",
                    "start_date",
                    "end_date",
                    "description",
                )
            }
            for item in candidate.experiences
        ],
        "education": [
            {
                k: getattr(item, k)
                for k in (
                    "qualification",
                    "institution",
                    "url",
                    "field_of_study",
                    "start_date",
                    "end_date",
                    "description",
                )
            }
            for item in candidate.education
        ],
        "projects": [
            {k: getattr(item, k) for k in ("name", "url", "description")}
            for item in candidate.projects
        ],
        "languages": [item.model_dump() for item in candidate.languages],
        "skills": [item.name for item in candidate.skills],
        "qualities": candidate.qualities,
        "urls": [item.model_dump() for item in candidate.urls],
    }


def save_profile(engine: Engine | None, candidate: Candidate, *, reason: str = "") -> None:
    """Validation, écriture sur disque et remplacement atomique. N'écrit jamais en BDD."""
    path = profile_path()
    candidate = Candidate.model_validate(candidate.model_dump())
    content = yaml.safe_dump(
        {"candidate": candidate_data(candidate)}, allow_unicode=True, sort_keys=False, width=100
    )
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=".profile-",
                suffix=".yaml.tmp",
                delete=False,
            ) as temp:
                temp_name = temp.name
                temp.write(content)
                temp.flush()
                os.fsync(temp.fileno())
            load_profile(Path(temp_name))  # ne jamais remplacer par du YAML invalide
            os.replace(temp_name, path)
        finally:
            if temp_name is not None:
                Path(temp_name).unlink(missing_ok=True)
