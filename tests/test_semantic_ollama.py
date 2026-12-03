"""Scénarios d'analyse sémantique : jugement du LLM, score borné, cache et routes."""

import asyncio
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.persistence.llm_analysis import (
    cache_key,
    claim,
    enqueue,
    finish,
    lookup,
    recover,
)
from job_assistant.persistence.models import Base, StoredJob, now_utc
from job_assistant.semantic.ollama import analyze, validated_result
from job_assistant.semantic.settings import TaskSettings

SINGLE = TaskSettings(model="qwen2.5:3b")


def search():
    return SearchProfile(
        id="s",
        name="IA",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID],
        contract_types=[ContractType.CDI],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )


def offer():
    return JobOffer(
        title="AI Engineer",
        company="Acme",
        source_id="manual",
        external_id="123",
        description="Build Python models and deliver Machine Learning pipelines.",
        country_code="FR",
        remote_policy=RemotePolicy.HYBRID,
        contract_type=ContractType.CDI,
        seniority=SeniorityLevel.JUNIOR,
    )


def candidate():
    return Candidate(
        headline="AI Engineer", skills=["Python"], summary="I have built Python models at work."
    )


def response(**facts):
    """Réponse complète conforme au schéma ; les faits de l'offre sont surchargeables."""
    return {
        "offer_facts": {
            "city": None,
            "experience_years": None,
            "contract_label": None,
            "remote_label": None,
            "remote_days": None,
            **facts,
        },
        "missions": {
            "context": ["Équipe data qui industrialise des modèles."],
            "objectives": ["Livrer des pipelines ML"],
            "main_tasks": ["Développer des modèles Python"],
            "technologies": ["Python"],
            "potential_tasks": [],
            "job_nature": ["Développement logiciel et ML"],
        },
        "technical_fit": {
            "score": 78,
            "matching_skills": ["Python : expériences en entreprise"],
            "transferable_skills": [],
            "differentiating_strengths": ["Python en production"],
            "missing_skills": [],
            "unconfirmed_skills": [],
            "blocking_requirements": [],
        },
        "career_fit": {
            "score": 62,
            "positive_aspects": ["Modèles en production"],
            "negative_aspects": [],
            "learning_opportunities": [],
            "career_perspectives": [],
        },
        "additional_information": {
            "company": "Acme",
            "industry": None,
            "location": "Paris",
            "contract_type": "CDI",
            "contract_duration": None,
            "start_date": None,
            "salary": None,
            "remote_work": None,
            "benefits": [],
            "constraints": [],
            "questions_for_recruiter": ["Quelle part de recherche ?"],
        },
        "conclusion": {
            "recommendation": "recommended",
            "confidence": "medium",
            "main_arguments": ["Bon compromis technique."],
            "points_of_caution": [],
            "recommended_cv_title": "Ingénieur IA",
            "experiences_to_highlight": [],
            "projects_to_highlight": [],
            "skills_to_highlight": ["Python"],
        },
    }


def test_llm_judgement_is_kept_and_scores_are_rounded_to_five():
    value = response()
    value["technical_fit"]["score"] = 78
    value["career_fit"]["score"] = 62
    result = validated_result(value, offer(), candidate(), search())
    assert result["technical_fit"]["score"] == 80
    assert result["career_fit"]["score"] == 60
    assert result["skills_score"] == 80
    assert result["aspirations_score"] == 60
    assert result["score"] == 80
    assert result["missions"]["main_tasks"] == ["Développer des modèles Python"]
    assert result["technical_fit"]["matching_skills"] == ["Python : expériences en entreprise"]
    assert result["conclusion"]["recommendation"] == "recommended"
    assert result["additional_information"]["location"] == "Paris"
    assert "offer_facts" not in result


def test_missing_scores_fall_back_to_rules_without_inventing_one():
    value = response()
    value["technical_fit"]["score"] = None
    value["career_fit"]["score"] = None
    value["conclusion"]["recommendation"] = None
    value["conclusion"]["confidence"] = None
    result = validated_result(value, offer(), candidate(), search())
    assert result["skills_score"] is None
    assert result["aspirations_score"] is None
    assert result["score"] == result["rules_score"]
    assert result["conclusion"]["recommendation"] is None


def test_invalid_enum_score_or_shape_is_rejected():
    value = response()
    value["conclusion"]["recommendation"] = "maybe"
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())
    value = response()
    value["technical_fit"]["score"] = 120
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())
    value = response()
    del value["conclusion"]
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())
    value = response()
    value["missions"]["context"] = ["point"] * 11
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())
    value = response()
    value["additional_information"]["salary"] = None
    del value["additional_information"]["company"]
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())


def test_blocking_or_unconfirmed_skills_send_the_offer_to_review():
    clean = validated_result(response(), offer(), candidate(), search())["compatibility"]
    assert clean != "INCOMPATIBLE"
    value = response()
    value["technical_fit"]["blocking_requirements"] = ["5 ans d'expérience en ML"]
    assert validated_result(value, offer(), candidate(), search())["compatibility"] == "REVIEW"
    value = response()
    value["technical_fit"]["unconfirmed_skills"] = ["MongoDB : pratique non renseignée"]
    assert validated_result(value, offer(), candidate(), search())["compatibility"] == "REVIEW"


def test_collected_facts_take_precedence_and_llm_fills_the_gaps():
    value = response(city="Lyon", experience_years=5, contract_label="FREELANCE", remote_days=2)
    result = validated_result(value, offer(), candidate(), search())
    assert result["contract_label"] == "CDI"
    assert result["city"] == "Lyon"
    assert result["experience_years"] == 5
    assert result["remote_days"] == 2


def test_single_call_sends_the_whole_offer_and_profile(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(kwargs["json"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": __import__("json").dumps(response())}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    listing = offer().model_copy(
        update={"description": "Build Python models. " + "remplissage " * 8000 + "FIN-OFFRE"}
    )
    person = Candidate(presentation="PRESENTATION " * 3000 + "FIN-PROFIL")
    asyncio.run(
        analyze(
            listing,
            person,
            search(),
            model="qwen2.5:3b",
            base_url="http://host.docker.internal:11434",
            settings=SINGLE,
        )
    )
    assert len(calls) == 1
    user = calls[0]["messages"][1]["content"]
    assert "FIN-OFFRE" in user
    assert "FIN-PROFIL" in user
    assert calls[0]["options"]["num_predict"] == SINGLE.num_predict


def test_collected_contract_is_not_overridden_by_llm_guess():
    value = response(contract_label="FREELANCE")
    assert validated_result(value, offer(), candidate(), search())["contract_label"] == "CDI"


def test_cache_changes_with_profile_model_search_and_offer():
    base = cache_key(offer(), candidate(), search(), "qwen2.5:3b")
    assert base != cache_key(offer(), candidate(), search(), "model-new")
    assert base != cache_key(offer(), Candidate(summary="Different"), search(), "qwen2.5:3b")
    assert base != cache_key(
        offer().model_copy(update={"title": "Data Scientist"}), candidate(), search(), "qwen2.5:3b"
    )
    assert base != cache_key(
        offer(), candidate(), search().model_copy(update={"minimum_score": 90}), "qwen2.5:3b"
    )


def test_queue_claim_finish_and_dedupe(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'llm.db'}")
    Base.metadata.create_all(engine)
    from sqlalchemy.orm import Session

    with Session(engine) as session, session.begin():
        job = offer()
        session.add(
            StoredJob(
                source_id="manual",
                external_id="123",
                title=job.title,
                company=job.company,
                canonical_url=None,
                status="OPEN",
                fingerprint="x" * 64,
                payload=job.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    first = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b")
    again = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b")
    assert first.id == again.id
    task = claim(engine)
    assert task is not None and task[0] == first.id
    assert claim(engine) is None
    assert recover(engine) == 1
    assert claim(engine) is not None
    finish(engine, first.id, result={"score": 50})
    assert lookup(engine, 1, first.key).result == {"score": 50}
    assert recover(engine) == 0


def test_ollama_payload_and_local_host(monkeypatch):
    async def fake_post(self, url, **kwargs):
        assert url == "http://host.docker.internal:11434/api/chat"
        assert kwargs["json"]["options"]["temperature"] == 0.2
        schema = kwargs["json"]["format"]
        assert schema["properties"]["technical_fit"]["$ref"].endswith("TechnicalFit")
        assert {
            "offer_facts",
            "missions",
            "technical_fit",
            "career_fit",
            "additional_information",
            "conclusion",
        } == set(schema["required"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": __import__("json").dumps(response())}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            offer(),
            candidate(),
            search(),
            model="qwen2.5:3b",
            base_url="http://host.docker.internal:11434",
            settings=SINGLE,
        )
    )
    assert result["technical_fit"]["matching_skills"] == ["Python : expériences en entreprise"]
    assert result["analysis_seconds"] >= 0


def test_extraction_is_requested_in_french_and_job_facts_are_returned(monkeypatch):
    requests = []
    facts = response(city="Paris", experience_years=7, contract_label="CDI", remote_label="ONSITE")

    async def fake_post(self, url, **kwargs):
        requests.append(kwargs["json"])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"message": {"content": __import__("json").dumps(facts)}},
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    listing = offer().model_copy(
        update={
            "location_text": "Paris, France",
            "remote_policy": RemotePolicy.UNKNOWN,
            "contract_type": ContractType.UNKNOWN,
            "description": (
                "Permanent position (CDI) based in Paris or Bordeaux, "
                "with 4 days on-site per week. "
                "You have 7+ years in Software Engineering."
            ),
        }
    )
    result = asyncio.run(
        analyze(
            listing,
            candidate(),
            search(),
            model="qwen2.5:3b",
            base_url="http://host.docker.internal:11434",
            settings=SINGLE,
        )
    )
    assert len(requests) == 1
    payload = requests[0]
    system, user = (message["content"] for message in payload["messages"])
    assert "Tu agis comme un conseiller personnel du candidat" in system
    assert "offer_facts" in system
    assert "Paris, France" in user
    assert "7+ years" in user
    assert result["city"] == "Paris"
    assert result["experience_years"] == 7
    assert result["contract_label"] == "CDI"
    assert result["remote_label"] == "ONSITE"
    assert "remote_days" not in result


def test_truncated_json_retries_with_smaller_prompt(monkeypatch):
    requests = []

    async def fake_post(self, url, **kwargs):
        requests.append(kwargs["json"])
        if len(requests) == 1:
            return httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "done_reason": "length",
                    "message": {"content": '{"missions": [{"text": "unfinished'},
                },
            )
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "done_reason": "stop",
                "message": {"content": __import__("json").dumps(response())},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            offer(),
            candidate(),
            search(),
            model="qwen2.5:3b",
            base_url="http://host.docker.internal:11434",
            settings=SINGLE,
        )
    )
    assert result["technical_fit"]["matching_skills"] == ["Python : expériences en entreprise"]
    assert len(requests) == 2
    assert requests[1]["options"]["num_predict"] == requests[0]["options"]["num_predict"]
    assert "Réponse très courte" in requests[1]["messages"][1]["content"]


def test_truncated_json_twice_gives_readable_error(monkeypatch):
    attempts = []

    async def fake_post(self, url, **kwargs):
        attempts.append(1)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "done_reason": "length",
                "message": {"content": '{"summary": "incomplet'},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    with pytest.raises(ValueError, match="JSON incomplet après deux tentatives"):
        asyncio.run(
            analyze(
                offer(),
                candidate(),
                search(),
                model="qwen2.5:3b",
                base_url="http://host.docker.internal:11434",
                settings=SINGLE,
            )
        )
    assert len(attempts) == 2


def test_no_external_ollama():
    with pytest.raises(ValueError):
        asyncio.run(
            analyze(
                offer(),
                candidate(),
                search(),
                model="qwen2.5:3b",
                base_url="https://example.com",
                settings=SINGLE,
            )
        )


def test_migration_0006(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect, text

    root = Path(__file__).parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'migration.db'}")
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    assert "llm_job_analyses" in inspect(engine).get_table_names()
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == "0008"


def test_web_llm_queue_and_cached_result(tmp_path, monkeypatch):
    from sqlalchemy.orm import Session

    from job_assistant.web.app import create_app

    root = Path(__file__).parents[1]
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(root / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(root / "config/profile.demo.yaml"))
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")
    engine = create_engine(f"sqlite:///{tmp_path / 'web-llm.db'}")
    Base.metadata.create_all(engine)
    job = offer()
    with Session(engine) as session, session.begin():
        session.add(
            StoredJob(
                source_id=job.source_id,
                external_id=job.external_id,
                title=job.title,
                company=job.company,
                status="OPEN",
                fingerprint="x" * 64,
                canonical_url=None,
                payload=job.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    app = create_app(engine=engine)
    with TestClient(app) as client:
        assert "Analyser" in client.get("/jobs/1").text
        assert client.post("/jobs/1/analyze", data={"csrf_token": "incorrect"}).status_code == 403
        queued = client.post(
            "/jobs/1/analyze", data={"csrf_token": app.state.csrf_token}, follow_redirects=False
        )
        assert queued.status_code == 303
        assert "Analyse de l'annonce en cours" in client.get("/jobs/1").text
        assert len(client.get("/ranking?min_score=0").text) > 0
        task = claim(engine)
        assert task is not None
        from job_assistant.semantic.ollama import validated_result

        finish(engine, task[0], error="Ollama unavailable")
        # La première ouverture a déjà demandé une analyse automatique ;
        # la demande explicite reste en attente tant qu'elle n'est pas traitée.
        second = claim(engine)
        assert second is not None
        finish(engine, second[0], error="Ollama unavailable")
        assert "Dernière analyse échouée" in client.get("/jobs/1").text
        assert client.post("/jobs/1/analyze/retry", data={"csrf_token": "wrong"}).status_code == 403
        assert (
            client.post(
                "/jobs/1/analyze/retry", data={"csrf_token": app.state.csrf_token}
            ).status_code
            == 200
        )
        task = claim(engine)
        assert task is not None
        result = validated_result(response(), job, task[2], task[3])
        finish(engine, task[0], result=result)
        page = client.get("/jobs/1").text
        assert "Compatibilité technique" in page
        assert "Compatibilité aspirations" in page
        assert "Recommandée" in page
        assert "1. Missions" in page
        assert "Développer des modèles Python" in page
        assert "Correspondances directes" in page
        # Les tableaux vides et les champs null sont masqués.
        assert "analysis-sub bad" not in page
        assert "<strong>Rémunération :</strong>" not in page
        assert (
            "Annonces" in client.get("/ranking?min_score=0").text
            or client.get("/ranking?min_score=0").status_code == 200
        )
    engine.dispose()


def test_web_batch_queue(tmp_path, monkeypatch):
    from sqlalchemy import func, select
    from sqlalchemy.orm import Session

    from job_assistant.persistence.models import LlmJobAnalysis
    from job_assistant.web.app import create_app

    root = Path(__file__).parents[1]
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(root / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(root / "config/profile.demo.yaml"))
    engine = create_engine(f"sqlite:///{tmp_path / 'batch.db'}")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        for index in range(13):
            job = offer().model_copy(update={"external_id": str(index)})
            session.add(
                StoredJob(
                    source_id="manual",
                    external_id=str(index),
                    title=job.title,
                    company=job.company,
                    status="OPEN",
                    fingerprint="x" * 64,
                    canonical_url=None,
                    payload=job.model_dump(mode="json"),
                    first_seen_at=now_utc(),
                    last_seen_at=now_utc(),
                    missing_successful_runs=0,
                )
            )
    app = create_app(engine=engine)
    with TestClient(app) as client:
        assert client.post("/ranking/analyze-batch", data={"csrf_token": "bad"}).status_code == 403
        result = client.post(
            "/ranking/analyze-batch",
            data={"csrf_token": app.state.csrf_token},
            follow_redirects=False,
        )
        assert result.status_code == 303
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(LlmJobAnalysis)) == 10
        client.post("/ranking/analyze-batch", data={"csrf_token": app.state.csrf_token})
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(LlmJobAnalysis)) == 20
    engine.dispose()


def test_manual_semantic_match_can_recover_title_but_not_location():
    unrelated_title = offer().model_copy(update={"title": "Consultant solutions"})
    result = validated_result(response(), unrelated_title, candidate(), search())
    assert result["compatibility"] == "REVIEW"
    outside_country = unrelated_title.model_copy(update={"country_code": "US"})
    result = validated_result(response(), outside_country, candidate(), search())
    assert result["compatibility"] == "INCOMPATIBLE"
