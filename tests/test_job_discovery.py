"""Liste d'annonces, extraction attestée, favoris et rejet durable."""

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from test_semantic_ollama import response

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.ingestion.pipeline import CollectionResult
from job_assistant.persistence.llm_analysis import claim, enqueue, finish
from job_assistant.persistence.models import Base, LlmJobAnalysis, StoredJob
from job_assistant.persistence.repository import save_collection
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


def test_llm_fields_require_source_evidence():
    offer = sample_offer()
    raw = response(
        city="Paris",
        experience_years=5,
        contract_label="CDI",
        remote_label="HYBRID",
        remote_days=2,
    )
    raw["offer_facts"]["city_evidence"] = "Le poste se situe à Paris."
    raw["offer_facts"]["experience_evidence"] = "Nous demandons 5 ans d'expérience"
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
    assert result["remote_label"] == "HYBRID"
    assert result["remote_days"] == 2
    unsupported = validated_result(response(city="Paris"), offer, Candidate(), search)
    assert "city" not in unsupported
    raw["offer_facts"].update({"city": None, "remote_label": None, "remote_days": None})
    result = validated_result(raw, offer, Candidate(), search)
    assert "city" not in result
    assert result["remote_days"] == 2


def test_collected_experience_requirement_is_kept_when_llm_gives_none():
    offer = sample_offer().model_copy(
        update={
            "experience_requirements": [
                {"min_years": 7, "max_years": None, "mandatory": True, "evidence": "7+ years"}
            ],
        }
    )
    search = SearchProfile(
        id="test",
        name="Test",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=["ONSITE"],
        contract_types=["CDI"],
        seniority_levels=["SENIOR"],
    )
    raw = response(remote_label="ONSITE")
    result = validated_result(raw, offer, Candidate(), search)
    assert result["experience_years"] == 7
    assert result["remote_label"] == "HYBRID"


def test_offer_facts_schema_requires_all_keys():
    from job_assistant.semantic.ollama import Analysis, OfferFacts

    required = set(OfferFacts.model_json_schema()["required"])
    assert {
        "city",
        "experience_years",
        "contract_label",
        "remote_label",
        "remote_days",
    } <= required
    analysis_schema = Analysis.model_json_schema()
    assert "offer_metadata" in analysis_schema["required"]
    metadata_ref = analysis_schema["properties"]["offer_metadata"]["$ref"].split("/")[-1]
    assert {
        "title",
        "company",
        "location",
        "experience",
        "contract",
        "telework",
    } <= set(analysis_schema["$defs"][metadata_ref]["properties"])


def test_llm_can_invalidate_an_extracted_false_experience_requirement(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'invalidate-experience.db'}")
    Base.metadata.create_all(engine)
    job = sample_offer().model_copy(
        update={
            "description": "Fort de plus de 130 ans d'expérience, le groupe recrute.",
            "experience_requirements": [
                {
                    "min_years": 30,
                    "max_years": None,
                    "mandatory": False,
                    "evidence": "30 ans d'expérience",
                }
            ],
        }
    )
    save_collection(engine, CollectionResult(offers=[job], counts={"demo": 1}, skipped={"demo": 0}))
    with Session(engine) as session:
        stored = session.scalar(select(StoredJob))
        stored.field_metadata = {
            **stored.field_metadata,
            "experience": {
                "provenance": "extracted",
                "status": "known",
                "evidence": "30 ans d'expérience",
                "manual_override": False,
            },
        }
    enqueue(
        engine,
        1,
        Candidate(),
        SearchProfile(
            id="test",
            name="Test",
            target_roles=["AI Engineer"],
            country_codes=["FR"],
            remote_policies=["HYBRID"],
            contract_types=["CDI"],
            seniority_levels=["JUNIOR"],
        ),
        "qwen2.5:3b",
    )
    claimed = claim(engine)
    assert claimed is not None
    finish(
        engine,
        claimed[0],
        result={
            "metadata_proposals": {
                "experience": {
                    "status": "invalidated",
                    "value": None,
                    "evidence": "Fort de plus de 130 ans d'expérience",
                    "confidence": "high",
                    "invalidates_existing": True,
                }
            }
        },
    )
    with Session(engine) as session:
        stored = session.get(StoredJob, 1)
        assert stored.payload["experience_requirements"] == []
        assert stored.field_metadata["experience"]["status"] == "invalidated"
        assert stored.experience_years is None
    engine.dispose()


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


def test_unchanged_collection_backfills_known_job_fields(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'backfill.db'}")
    Base.metadata.create_all(engine)
    offer = sample_offer().model_copy(
        update={
            "contract_type": ContractType.CDI,
            "experience_requirements": [
                {"min_years": 7, "max_years": None, "mandatory": True, "evidence": "7 ans"}
            ],
        }
    )
    collection = CollectionResult(offers=[offer], counts={"demo": 1}, skipped={"demo": 0})
    save_collection(engine, collection)
    with Session(engine) as session, session.begin():
        stored = session.scalar(select(StoredJob))
        stored.contract_label = None
        stored.experience_years = None
    save_collection(engine, collection)
    with Session(engine) as session:
        stored = session.scalar(select(StoredJob))
        assert stored.contract_label == "CDI"
        assert stored.experience_years == 7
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
        assert "2 jours/semaine" in listing.text
        with Session(engine) as session:
            stored = session.get(StoredJob, 1)
            assert stored.payload["location_text"] == "Paris"
            assert stored.field_metadata["location"]["provenance"] == "llm"
        assert '<span>76</span> / <span class="score-high">89</span>' in listing.text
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


def test_llm_analysis_does_not_replace_manual_metadata(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'manual-metadata-analysis.db'}")
    Base.metadata.create_all(engine)
    job = sample_offer().model_copy(update={"location_text": "Aix-les-Bains"})
    save_collection(engine, CollectionResult(offers=[job], counts={"demo": 1}, skipped={"demo": 0}))
    search = SearchProfile(
        id="test",
        name="Test",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=["HYBRID"],
        contract_types=["CDI"],
        seniority_levels=["JUNIOR"],
    )
    with Session(engine) as session, session.begin():
        stored = session.get(StoredJob, 1)
        stored.field_metadata = {
            **stored.field_metadata,
            "location": {
                "provenance": "manual",
                "status": "known",
                "evidence": None,
                "manual_override": True,
            },
        }
        stored.payload = {**stored.payload, "location_text": "Correction manuelle"}
        stored.city = "Correction manuelle"
    enqueue(engine, 1, Candidate(), search, "qwen2.5:3b")
    claimed = claim(engine)
    assert claimed is not None
    finish(
        engine,
        claimed[0],
        result={
            "city": "Lyon",
            "metadata_proposals": {
                "location": {
                    "status": "identified",
                    "value": "Lyon",
                    "evidence": "Le poste se situe à Lyon.",
                    "confidence": "high",
                    "invalidates_existing": False,
                }
            },
        },
    )
    with Session(engine) as session:
        stored = session.get(StoredJob, 1)
        assert stored.payload["location_text"] == "Correction manuelle"
        assert stored.city == "Correction manuelle"
        assert stored.field_metadata["location"]["provenance"] == "manual"
    engine.dispose()


def test_source_llm_conflict_is_flagged_without_replacing_source_value():
    from job_assistant.persistence.job_metadata import (
        display_offer_metadata,
        field_metadata_for_offer,
        merge_analysis_fields,
    )

    source = sample_offer().model_copy(
        update={
            "location_text": "Aix-les-Bains",
            "description": "Le site est situé à Lyon selon une autre phrase de l'annonce.",
        }
    )
    raw = response(city="Lyon")
    raw["offer_facts"]["city_evidence"] = "Le site est situé à Lyon"
    raw["offer_metadata"]["location"] = {
        "status": "identified",
        "value": "Lyon",
        "evidence": "Le site est situé à Lyon",
        "confidence": "high",
        "invalidates_existing": False,
    }
    analyzed = validated_result(
        raw,
        source,
        Candidate(),
        SearchProfile(
            id="test",
            name="Test",
            target_roles=["AI Engineer"],
            country_codes=["FR"],
            remote_policies=["HYBRID"],
            contract_types=["CDI"],
            seniority_levels=["JUNIOR"],
        ),
    )
    metadata = field_metadata_for_offer(source)

    merged, metadata = merge_analysis_fields(source, metadata, analyzed)

    assert merged.location_text == "Aix-les-Bains"
    assert display_offer_metadata(merged, metadata)["location"] == "Aix-les-Bains"
    assert metadata["location"]["conflict"]["proposed_value"] == "Lyon"
