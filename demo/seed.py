"""Seed fictional offers via the real repository and optionally queue real LLM analyses."""

import argparse
import hashlib
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import NAMESPACE_URL, uuid5

import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session

from job_assistant.core.config import load_profile, load_searches
from job_assistant.domain.job import JobOffer
from job_assistant.persistence.collection_control import set_automation
from job_assistant.persistence.llm_analysis import enqueue, latest_for_job
from job_assistant.persistence.models import LlmJobAnalysis, StoredJob
from job_assistant.persistence.repository import new_engine, save_manual_job
from job_assistant.semantic.settings import load_settings, provider_of

FIXTURES = Path(__file__).resolve().parent / "fixtures"
URL_PREFIX = "https://jobs.example.invalid/job-assistant-demo/"


class DemoOffer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = Field(pattern=r"^[a-z0-9-]+$")
    title: str
    company: str
    city: str
    years: int = Field(ge=0, le=60)
    remote_days: int = Field(ge=0, le=5)
    contract: Literal["CDI", "CDD"] = "CDI"
    applied: bool = False
    favorite: bool = False
    description: str

    def to_offer(self) -> JobOffer:
        url = URL_PREFIX + self.slug
        text = (
            f"Annonce fictive — Démonstration Job Assistant.\n\n{self.description}\n\n"
            f"Lieu : {self.city}, France. Contrat : {self.contract}. "
            f"Expérience : {self.years} ans minimum. "
            f"Télétravail : {self.remote_days} jours par semaine."
        )
        return JobOffer(
            id=uuid5(NAMESPACE_URL, url),
            title=self.title,
            company=self.company,
            description=text,
            location_text=self.city,
            country_code="FR",
            contract_type=self.contract,
            remote_policy="REMOTE" if self.remote_days == 5 else (
                "HYBRID" if self.remote_days else "ONSITE"
            ),
            seniority="SENIOR" if self.years >= 5 else "MID",
            experience_requirements=[{
                "min_years": self.years,
                "max_years": None,
                "mandatory": True,
                "evidence": f"{self.years} ans minimum",
            }],
            canonical_url=url,
            source_id="manual",
            external_id=hashlib.sha256(url.encode()).hexdigest(),
        )


def load_offers() -> list[DemoOffer]:
    data = yaml.safe_load((FIXTURES / "offers.yaml").read_text(encoding="utf-8"))
    offers = [DemoOffer.model_validate(item) for item in data]
    if len({item.slug for item in offers}) != len(offers):
        raise ValueError("Duplicate demo offer slug")
    return offers


def require_demo_database() -> str:
    """Reject the personal stack even if invoked from the wrong directory."""
    raw = os.getenv("DATABASE_URL", "")
    url = make_url(raw) if raw else None
    if (
        os.getenv("JOB_ASSISTANT_DEMO") != "1"
        or url is None
        or url.drivername != "postgresql+psycopg"
        or url.host != "db"
        or url.port != 5432
        or url.database != "jobassistant_demo"
        or url.username != "jobassistant_demo"
    ):
        raise RuntimeError("Refusing to seed: use the isolated compose.demo.yaml app service.")
    return raw


def seed(engine: Engine) -> list[int]:
    # The repository preserves any modifications on repeated import.
    ids = []
    for item in reversed(load_offers()):
        offer = item.to_offer()
        job_id, created = save_manual_job(
            engine,
            offer,
            source_payload={
                "demo": True,
                "fictional": True,
                "source": "Job Assistant demo fixtures",
                "offer": item.model_dump(),
            },
            source_payload_kind="json",
            manual_fields={
                "title": item.title,
                "company": item.company,
                "location": item.city,
                "experience": item.years,
                "contract": item.contract,
                "telework": item.remote_days,
            },
        )
        with Session(engine) as session, session.begin():
            stored = session.get(StoredJob, job_id)
            if stored is None or stored.canonical_url != offer.canonical_url:
                raise RuntimeError("Unexpected demo offer identity")
            if created:
                stored.applied_at = datetime.now(UTC) if item.applied else None
                stored.favorite = item.favorite
                stored.remote_days = item.remote_days
        ids.append(job_id)
    set_automation(engine, False)
    return list(reversed(ids))


def queue(engine: Engine, ids: list[int], *, reanalyze: bool = False) -> int:
    candidate = load_profile(Path(os.environ["PROFILE_CONFIG_PATH"])).candidate
    search = next(
        item for item in load_searches(Path(os.environ["SEARCH_CONFIG_PATH"])).searches
        if item.enabled
    )
    settings = load_settings().for_task("analysis")
    provider = provider_of(settings.model)
    if provider == "openai" and not os.getenv("OPENAI_API_KEY", "").strip():
        raise RuntimeError("Configure DEMO_OPENAI_API_KEY in .env.demo first.")
    if provider == "huggingface" and not os.getenv("HF_TOKEN", "").strip():
        raise RuntimeError("Configure DEMO_HF_TOKEN in .env.demo first.")
    count = 0
    for job_id in ids:
        success, activity = latest_for_job(engine, job_id)
        if activity and activity.status in {"PENDING", "RUNNING"}:
            continue
        if success and not reanalyze:
            continue
        enqueue(
            engine, job_id, candidate, search, settings.model,
            force=reanalyze or activity is not None, settings=settings.model_dump(),
        )
        count += 1
    return count


def status(engine: Engine, ids: list[int]) -> dict[str, int]:
    counts = dict(success=0, pending=0, running=0, failed=0, unanalysed=0)
    for job_id in ids:
        success, activity = latest_for_job(engine, job_id)
        key = activity.status.lower() if activity else "success" if success else "unanalysed"
        counts[key] += 1
    return counts



def reset_alto(engine: Engine) -> int:
    """Prepare a new recording. Caller must stop demo web and worker first."""
    url = URL_PREFIX + "digital-marketing-manager"
    with Session(engine) as session, session.begin():
        job = session.scalar(
            select(StoredJob).where(StoredJob.canonical_url == url).with_for_update()
        )
        if (
            job is None
            or job.source_id != "manual"
            or job.external_id != hashlib.sha256(url.encode()).hexdigest()
            or not isinstance(job.source_payload, dict)
            or job.source_payload.get("fictional") is not True
            or job.source_payload.get("demo") is not True
        ):
            raise RuntimeError("Refusing reset: Alto Commerce demo offer not found.")
        session.execute(delete(LlmJobAnalysis).where(LlmJobAnalysis.job_id == job.id))
        job.applied_at = None
        job.opened_at = None
        job.status = "OPEN"
        # The normal 'Plus récentes' sort now places Alto first, without changing
        # the list implementation, the offer description or any other vacancy.
        job.last_seen_at = datetime.now(UTC)
        return job.id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument(
        "--queue", action="store_true", help="Queue real LLM analyses (may cost money)."
    )
    actions.add_argument(
        "--reanalyze", action="store_true", help="Requeue demo offers, including prior successes."
    )
    actions.add_argument(
        "--reset-alto", action="store_true",
        help="Reset only Alto Commerce before filming (stop web and worker first).",
    )
    args = parser.parse_args()
    engine = new_engine(require_demo_database())
    try:
        if args.reset_alto:
            job_id = reset_alto(engine)
            print(f"Alto Commerce (id {job_id}) reset. No analysis queued.")
            return
        ids = seed(engine)
        print(f"{len(ids)} fictional offers ready. No real offers fetched.")
        if args.queue or args.reanalyze:
            print(f"{queue(engine, ids, reanalyze=args.reanalyze)} real analyses queued.")
        print(status(engine, ids))
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
