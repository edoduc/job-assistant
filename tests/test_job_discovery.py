"""Liste d'annonces, extraction attestée, favoris et rejet durable."""

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.llm_analysis import claim, finish
from job_assistant.persistence.models import Base, LlmJobAnalysis, StoredJob
from job_assistant.persistence.repository import save_collection
from job_assistant.semantic.offer_fields import required_years
from job_assistant.semantic.ollama import validated_result
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def sample_offer(source="demo"):
    return JobOffer(
        title="AI Engineer",
        company="Exemple",
        source_id=source,
        external_id="id",
        country_code="FR",
        canonical_url="https://example.org/jobs/id",
        description=(
            "Le poste se situe à Paris. CDI, 2 jours de télétravail par semaine. "
            "Nous demandons 5 ans d'expérience dont 3 ans en Python."
        ),
    )


def test_minimum_years_and_specialty():
    assert required_years("3-5 ans d'expérience") == 3
    assert required_years("3 à 5 ans d'expérience") == 3
    assert required_years("5 ans dont 3 ans en Python") == 5
    assert required_years("5 années dont 3 années en IA") == 5
    assert required_years("Une solide expérience") is None


def test_llm_fields_need_exact_evidence():
    offer = sample_offer()
    raw = {
        "city": "Paris",
        "city_evidence": "Le poste se situe à Paris",
        "experience_evidence": "5 ans d'expérience dont 3 ans en Python",
        "contract_label": "CDI",
        "contract_evidence": "CDI",
        "remote_label": "HYBRID",
        "remote_evidence": "2 jours de télétravail par semaine",
        "remote_days": 2,
    }
    search = SearchProfile(
        id="test",
        name="Test",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=["HYBRID"],
        contract_types=["CDI"],
        seniority_levels=["JUNIOR"],
    )
    result = validated_result(raw, offer, Candidate(), search)
    assert result["city"] == "Paris"
    assert result["experience_years"] == 5
    assert result["contract_label"] == "CDI"
    assert result["remote_days"] == 2
    raw["city_evidence"] = "Localisation imaginaire"
    assert "city" not in validated_result(raw, offer, Candidate(), search)
    raw["remote_evidence"] = "2 jours sur site"
    raw["remote_days"] = 2
    assert "remote_days" not in validated_result(raw, offer, Candidate(), search)


def test_rejected_job_is_not_recollected(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'reject.db'}")
    Base.metadata.create_all(engine)
    offer = sample_offer()
    result = CollectionResult(offers=[offer], counts={"demo": 1}, skipped={"demo": 0})
    save_collection(engine, result)
    with Session(engine) as session, session.begin():
        session.scalar(select(StoredJob)).status = "REJECTED"
    newer = offer.model_copy(update={"title": "AI Engineer updated"})
    save_collection(
        engine, CollectionResult(offers=[newer], counts={"demo": 1}, skipped={"demo": 0})
    )
    with Session(engine) as session:
        stored = session.scalar(select(StoredJob))
        assert stored.status == "REJECTED"
        assert stored.title == offer.title
    engine.dispose()


def test_rejected_url_is_not_recollected_under_new_source(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'same-url.db'}")
    Base.metadata.create_all(engine)
    initial = sample_offer("first_source")
    save_collection(
        engine,
        CollectionResult(offers=[initial], counts={"first_source": 1}, skipped={"first_source": 0}),
    )
    with Session(engine) as session, session.begin():
        session.scalar(select(StoredJob)).status = "REJECTED"
    another = initial.model_copy(
        update={
            "source_id": "second_source",
            "external_id": "different",
        }
    )
    save_collection(
        engine,
        CollectionResult(
            offers=[another],
            counts={"second_source": 1},
            skipped={"second_source": 0},
        ),
    )
    with Session(engine) as session:
        jobs = session.scalars(select(StoredJob)).all()
        assert len(jobs) == 1
        assert jobs[0].status == "REJECTED"
    engine.dispose()


def test_listing_opened_favorite_and_result_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.example.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'listing.db'}")
    Base.metadata.create_all(engine)
    save_collection(
        engine, CollectionResult(offers=[sample_offer()], counts={"demo": 1}, skipped={"demo": 0})
    )
    app = create_app(engine=engine)
    with TestClient(app) as web:
        assert "Expérience" in web.get("/jobs").text
        assert web.get("/jobs?page_size=7").status_code == 422
        assert web.get("/jobs?favorite=invalid").status_code == 422
        assert web.get("/jobs?sort=invalid").status_code == 422
        assert web.get("/jobs/1").status_code == 200
        with Session(engine) as session:
            assert session.get(StoredJob, 1).opened_at is not None
            assert session.scalar(select(LlmJobAnalysis)).status == "PENDING"
        task = claim(engine)
        assert task is not None
        finish(
            engine,
            task[0],
            result={
                "skills_score": 76,
                "aspirations_score": 89,
                "city": "Paris",
                "experience_years": 5,
                "contract_label": "CDI",
                "remote_label": "HYBRID",
                "remote_days": 2,
            },
        )
        listing = web.get("/jobs")
        assert "Paris" in listing.text
        assert "5 ans" in listing.text
        assert "2 j/sem." in listing.text
        assert "76 / 89" in listing.text
        token = app.state.csrf_token
        web.post("/jobs/1/favorite", data={"csrf_token": token})
        assert "AI Engineer" in web.get("/jobs?favorite=true").text
        assert "AI Engineer" in web.get("/jobs?city=Par&contract=CDI&remote=HYBRID").text
        assert "AI Engineer" in web.get("/jobs?sort=skills").text
        web.post("/jobs/1/reject", data={"csrf_token": token})
        assert "AI Engineer" not in web.get("/jobs").text
        assert "AI Engineer" in web.get("/jobs?rejected=true").text
        web.post("/jobs/1/restore", data={"csrf_token": token})
        assert "AI Engineer" in web.get("/jobs").text
    engine.dispose()
