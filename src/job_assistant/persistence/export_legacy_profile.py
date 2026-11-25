"""Export manuel, non destructif, du dernier profil PostgreSQL de la v1."""

import argparse
import os
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from job_assistant.domain.candidate import Candidate
from job_assistant.persistence.models import CandidateProfileVersion
from job_assistant.persistence.profile_store import candidate_data
from job_assistant.persistence.repository import new_engine


def export(database_url: str, destination: Path) -> int:
    if destination.exists():
        raise FileExistsError(f"Refus d'écraser : {destination}")
    engine = new_engine(database_url)
    try:
        with Session(engine) as session:
            record = session.scalar(
                select(CandidateProfileVersion).order_by(CandidateProfileVersion.id.desc()).limit(1)
            )
            if record is None:
                raise LookupError("Aucun profil PostgreSQL historique à exporter")
            profile = Candidate.model_validate(record.data)
        content = yaml.safe_dump(
            {"candidate": candidate_data(profile)}, sort_keys=False, allow_unicode=True
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as output:
            output.write(content)
        return record.id
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Exporter le profil v1 vers un YAML séparé")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    url = os.getenv("DATABASE_URL")
    if not url:
        parser.error("DATABASE_URL non défini")
    revision = export(url, args.output)
    print(f"Profil PostgreSQL #{revision} exporté vers {args.output}")
    print("Vérifie le contenu avant de remplacer manuellement config/profile.yaml")


if __name__ == "__main__":
    main()
