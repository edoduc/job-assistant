"""Scénarios d'analyse sémantique : jugement du LLM, score borné, cache et routes."""

import asyncio
from datetime import UTC, datetime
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
from job_assistant.semantic import ollama as ollama_module
from job_assistant.semantic.llm_client import ChatReply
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
        "offer_metadata": {
            field: {
                "status": "unknown",
                "value": None,
                "evidence": None,
                "confidence": "low",
                "invalidates_existing": False,
            }
            for field in ("title", "company", "location", "experience", "contract", "telework")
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
            "confidence": "high",
            "matching_skills": ["Python : expériences en entreprise"],
            "transferable_skills": [],
            "differentiating_strengths": ["Python en production"],
            "missing_skills": [],
            "unconfirmed_skills": [],
            "blocking_requirements": [],
        },
        "career_fit": {
            "score": 62,
            "confidence": "low",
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
    assert result["technical_fit"]["confidence"] == "high"
    assert result["career_fit"]["score"] == 60
    assert result["career_fit"]["confidence"] == "low"
    assert result["skills_score"] == 80
    assert result["aspirations_score"] == 60
    assert result["score"] == 80
    assert result["missions"]["main_tasks"] == ["Développer des modèles Python"]
    assert result["technical_fit"]["matching_skills"] == ["Python : expériences en entreprise"]
    assert result["conclusion"]["recommendation"] == "recommended"
    assert result["additional_information"]["location"] is None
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


def test_missing_dimension_confidence_defaults_to_low():
    value = response()
    value["technical_fit"].pop("confidence")
    value["career_fit"].pop("confidence")
    result = validated_result(value, offer(), candidate(), search())
    assert result["technical_fit"]["confidence"] == "low"
    assert result["career_fit"]["confidence"] == "low"


def test_invalid_enum_score_or_shape_is_rejected():
    value = response()
    value["conclusion"]["recommendation"] = "maybe"
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())


def test_default_confidence_does_not_make_an_empty_analysis_valid(monkeypatch):
    value = response()
    sections = (
        "missions",
        "technical_fit",
        "career_fit",
        "additional_information",
        "conclusion",
    )
    for section in sections:
        for key, item in value[section].items():
            if key == "confidence":
                value[section][key] = "low"
            elif isinstance(item, list):
                value[section][key] = []
            else:
                value[section][key] = None
    calls = []

    async def empty_chat(*args, **kwargs):
        calls.append(None)
        return ChatReply(content=__import__("json").dumps(value))

    monkeypatch.setattr(ollama_module, "chat", empty_chat)
    with pytest.raises(ValueError, match="résultat inexploitable"):
        asyncio.run(
            analyze(
                offer(),
                candidate(),
                search(),
                model="qwen2.5:3b",
                base_url="http://localhost:11434",
                settings=SINGLE,
            )
        )
    assert len(calls) == 2


def test_analysis_debug_is_opt_in_and_redacts_personal_prompt_values(monkeypatch, tmp_path):
    import json

    from job_assistant.semantic.llm_client import ChatReply

    personal = tmp_path / "personal.yaml"
    personal.write_text(
        'name: "Jane Candidate"\ncontact:\n  email: "jane.candidate@example.org"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(personal))
    monkeypatch.setenv("LLM_DEBUG", "1")
    candidate_with_private_text = Candidate(
        presentation="Jane Candidate jane.candidate@example.org, Python en production"
    )

    async def fake_chat(*args, **kwargs):
        return ChatReply(content=json.dumps(response()))

    monkeypatch.setattr(ollama_module, "chat", fake_chat)
    result = asyncio.run(
        analyze(
            offer(),
            candidate_with_private_text,
            search(),
            model=SINGLE.model,
            base_url="http://localhost:11434",
            settings=SINGLE,
        )
    )
    debug = json.dumps(result["analysis_metadata"]["debug_trace"], ensure_ascii=False).casefold()
    assert "jane candidate" not in debug
    assert "jane.candidate@example.org" not in debug
    assert "python en production" in debug
    monkeypatch.delenv("LLM_DEBUG")
    result = asyncio.run(
        analyze(
            offer(),
            candidate_with_private_text,
            search(),
            model=SINGLE.model,
            base_url="http://localhost:11434",
            settings=SINGLE,
        )
    )
    assert "debug_trace" not in result["analysis_metadata"]
    trace = {}
    result = asyncio.run(
        analyze(
            offer(),
            candidate_with_private_text,
            search(),
            model=SINGLE.model,
            base_url="http://localhost:11434",
            settings=SINGLE,
            trace=trace,
        )
    )
    assert trace["debug_calls"][0]["raw_response"] == json.dumps(response())
    assert "debug_trace" not in result["analysis_metadata"]


def test_analysis_rejects_personal_data_returned_by_model(monkeypatch, tmp_path):
    import json

    from job_assistant.semantic.llm_client import ChatReply

    personal = tmp_path / "personal.yaml"
    personal.write_text(
        'name: "Jane Candidate"\ncontact:\n  email: "jane.candidate@example.org"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(personal))
    value = response()
    value["conclusion"]["main_arguments"] = ["Contact jane.candidate@example.org"]
    calls = []
    trace = {}

    async def leaking_chat(*args, **kwargs):
        calls.append(None)
        return ChatReply(content=json.dumps(value))

    monkeypatch.setattr(ollama_module, "chat", leaking_chat)
    with pytest.raises(ValueError, match="données personnelles"):
        asyncio.run(
            analyze(
                offer(),
                candidate(),
                search(),
                model=SINGLE.model,
                base_url="http://localhost:11434",
                settings=SINGLE,
                trace=trace,
            )
        )
    assert len(calls) == 2
    assert len(trace["debug_calls"]) == 2
    assert all(
        call["raw_response"] == "[masquée : donnée personnelle détectée]"
        for call in trace["debug_calls"]
    )
    assert "jane.candidate@example.org" not in json.dumps(trace)
    value = response()
    value["technical_fit"]["score"] = 120
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())
    value = response()
    value["career_fit"]["confidence"] = "certain"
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
    value["offer_facts"]["salary_min"] = 100_000
    value["offer_facts"]["salary_max"] = 50_000
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())
    value = response()
    value["additional_information"]["salary"] = None
    del value["additional_information"]["constraints"]
    with pytest.raises(ValidationError):
        validated_result(value, offer(), candidate(), search())


def test_structured_offer_salary_and_publication_override_llm_facts():
    value = response()
    value["offer_facts"].update(
        {
            "published_date": "2020-01-02",
            "job_reference": "REF-42",
            "salary_min": 40_000,
            "salary_max": 70_000,
            "salary_currency": "USD",
            "salary_period": "monthly",
        }
    )
    source = offer().model_copy(
        update={
            "company": "Entreprise officielle",
            "location_text": "Lyon, France",
            "description": offer().description + " Référence de l'offre : REF-42.",
            "published_at": datetime(2026, 12, 8, tzinfo=UTC),
            "salary_min": 50_000,
            "salary_max": 65_000,
            "salary_currency": "EUR",
            "salary_period": "annual",
        }
    )
    result = validated_result(value, source, candidate(), search())
    info = result["additional_information"]
    assert info["salary"] == "50 000–65 000 EUR par an"
    assert info["publication_date"] == "2026-12-08"
    assert info["reference"] == "REF-42"
    assert info["company"] == "Entreprise officielle"
    assert info["location"] == "Lyon, France"
    assert info["contract_type"] == "CDI"
    assert info["remote_work"] == "Mode hybride"


def test_reference_not_found_in_offer_is_not_displayed():
    value = response()
    value["offer_facts"]["job_reference"] = "REFERENCE-INVENTEE"
    result = validated_result(value, offer(), candidate(), search())
    assert result["additional_information"]["reference"] is None


def test_llm_cannot_invent_contract_remote_city_or_salary():
    value = response(city="Paris", contract_label="CDI", remote_label="ONSITE")
    value["additional_information"].update(
        {
            "contract_type": "CDI",
            "remote_work": "Présentiel obligatoire",
            "salary": "50 000–65 000 EUR par an",
            "publication_date": "2026-12-01",
        }
    )
    value["offer_facts"].update(
        {
            "city_evidence": None,
            "experience_years": 5,
            "experience_evidence": None,
            "salary_min": 50_000,
            "salary_max": 65_000,
            "salary_currency": "EUR",
            "salary_period": "annual",
            "salary_evidence": None,
        }
    )
    source = offer().model_copy(
        update={
            "description": "Permanent full-time role.",
            "contract_type": ContractType.UNKNOWN,
            "remote_policy": RemotePolicy.UNKNOWN,
        }
    )
    result = validated_result(value, source, candidate(), search())
    facts = result["additional_information"]
    assert result.get("city") is None
    assert result.get("contract_label") is None
    assert result.get("remote_label") is None
    assert result.get("experience_years") is None
    assert facts["contract_type"] is None
    assert facts["remote_work"] is None
    assert facts["salary"] is None
    assert facts["publication_date"] is None


def test_llm_salary_requires_exact_advertisement_evidence():
    value = response()
    value["offer_facts"].update(
        {
            "salary_min": 50_000,
            "salary_max": 65_000,
            "salary_currency": "EUR",
            "salary_period": "annual",
            "salary_evidence": "50 000 € à 65 000 € brut par an",
        }
    )
    source = offer().model_copy(
        update={"description": "Salaire : 50 000 € à 65 000 € brut par an."}
    )
    result = validated_result(value, source, candidate(), search())
    assert result["additional_information"]["salary"] == "50 000–65 000 EUR par an"


def test_blocking_or_unconfirmed_skills_send_the_offer_to_review():
    clean = validated_result(response(), offer(), candidate(), search())["compatibility"]
    assert clean != "INCOMPATIBLE"
    value = response()
    value["technical_fit"]["blocking_requirements"] = ["5 ans d'expérience en ML"]
    assert validated_result(value, offer(), candidate(), search())["compatibility"] == "REVIEW"


def test_job_city_does_not_change_scores_for_same_llm_result():
    candidate_profile = candidate()
    assert "mobility" not in candidate_profile.model_dump(mode="json")
    judgement = response()
    paris = offer().model_copy(update={"location_text": "Paris, France"})
    lyon = offer().model_copy(update={"location_text": "Lyon, France"})

    paris_result = validated_result(judgement, paris, candidate_profile, search())
    lyon_result = validated_result(judgement, lyon, candidate_profile, search())

    for key in (
        "score",
        "skills_score",
        "aspirations_score",
        "rules_score",
        "compatibility",
        "reasons",
    ):
        assert paris_result[key] == lyon_result[key]
    value = response()
    value["technical_fit"]["unconfirmed_skills"] = ["MongoDB : pratique non renseignée"]
    assert validated_result(value, offer(), candidate(), search())["compatibility"] == "REVIEW"


def test_collected_facts_take_precedence_and_llm_fills_the_gaps():
    value = response(city="Lyon", experience_years=5, contract_label="FREELANCE", remote_days=2)
    value["offer_facts"]["city_evidence"] = "Lyon"
    value["offer_facts"]["experience_evidence"] = "5 years of Machine Learning experience"
    source = offer().model_copy(
        update={
            "location_text": "Lyon, France",
            "description": (
                "Build Python models. At least 5 years of Machine Learning experience; "
                "hybrid with 2 days remote per week."
            ),
        }
    )
    result = validated_result(value, source, candidate(), search())
    assert result["contract_label"] == "CDI"
    assert result["city"] == "Lyon"
    assert result["experience_years"] == 5
    assert result["remote_days"] == 2


def test_offer_metadata_proposals_require_exact_evidence_and_keep_ranges():
    value = response()
    value["offer_metadata"]["location"] = {
        "status": "identified",
        "value": "Paris",
        "evidence": "Le poste se situe à Paris.",
        "confidence": "high",
        "invalidates_existing": False,
    }
    value["offer_metadata"]["experience"] = {
        "status": "identified",
        "value": "3 à 5 ans d'expérience en Data Science",
        "evidence": "Entre 3 et 5 ans d'expérience en Data Science.",
        "confidence": "high",
        "invalidates_existing": False,
    }
    source = offer().model_copy(
        update={
            "location_text": None,
            "description": (
                "Le poste se situe à Paris. Entre 3 et 5 ans d'expérience en Data Science."
            ),
        }
    )
    result = validated_result(value, source, candidate(), search())
    assert result["metadata_proposals"]["location"]["status"] == "identified"
    assert result["metadata_proposals"]["experience"]["value"].startswith("3 à 5")

    value["offer_metadata"]["location"]["evidence"] = "Le poste se situe à Lyon."
    unsupported = validated_result(value, source, candidate(), search())
    assert unsupported["metadata_proposals"]["location"]["status"] == "ambiguous"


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
    assert base != cache_key(
        offer(), candidate(), search(), "qwen2.5:3b", prompts={"system": "custom"}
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
            "offer_metadata",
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
    metadata = result["analysis_metadata"]
    assert metadata["model"] == "qwen2.5:3b"
    assert metadata["prompt_version"] == "v10-canonical-offer-fields"
    assert metadata["schema_version"] == "analysis-v5-interim"
    assert metadata["provider"] == "ollama"
    assert metadata["input_tokens"] is None
    assert metadata["output_tokens"] is None
    assert metadata["cost_usd_estimate"] is None
    assert metadata["custom_prompt"] is False
    assert metadata["attempts"] == 1 and metadata["repair_attempts"] == 0
    assert metadata["validation"] == "passed"
    for key in (
        "prompt_fingerprint",
        "profile_fingerprint",
        "offer_fingerprint",
        "search_fingerprint",
    ):
        assert len(metadata[key]) == 64
    assert metadata["generated_at"].endswith("+00:00")


def test_extraction_is_requested_in_french_and_job_facts_are_returned(monkeypatch):
    requests = []
    facts = response(city="Paris", experience_years=7, contract_label="CDI", remote_label="ONSITE")
    facts["offer_facts"]["city_evidence"] = "Paris"
    facts["offer_facts"]["experience_evidence"] = "7+ years in Software Engineering"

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
    assert "remote_label" not in result
    assert result["additional_information"]["remote_work"] is None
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


def test_latest_migrations_include_source_snapshots(tmp_path):
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from sqlalchemy import inspect, text

    root = Path(__file__).parents[1]
    config = Config()
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{tmp_path / 'migration.db'}")
    command.upgrade(config, "head")
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    inspector = inspect(engine)
    assert "llm_job_analyses" in inspector.get_table_names()
    assert "source_snapshots" in inspector.get_table_names()
    assert "source_snapshot_id" in {
        column["name"] for column in inspector.get_columns("job_offers")
    }
    with engine.connect() as conn:
        current = conn.scalar(text("SELECT version_num FROM alembic_version"))
        assert current == ScriptDirectory.from_config(config).get_current_head()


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


@pytest.mark.parametrize(
    ("demo", "url", "expected"),
    [
        ("1", "https://jobs.example.invalid/job-assistant-demo/marketing", True),
        ("0", "https://jobs.example.invalid/job-assistant-demo/marketing", False),
        ("1", "https://example.com/offer", False),
    ],
)
def test_demo_simulation_instruction_is_scoped(monkeypatch, demo, url, expected):
    import json

    monkeypatch.setenv("JOB_ASSISTANT_DEMO", demo)
    job = offer().model_copy(update={"canonical_url": url})
    seen = []

    async def fake_chat(_client, _settings, system, user, _schema, **_kwargs):
        seen.append(system)
        return ChatReply(content=json.dumps(response()))

    monkeypatch.setattr(ollama_module, "chat", fake_chat)
    result = asyncio.run(
        analyze(
            job,
            candidate(),
            search(),
            model=SINGLE.model,
            base_url="http://localhost:11434",
            settings=SINGLE,
            system_override="Consignes personnalisées.",
        )
    )
    assert len(seen) == 1
    assert seen[0].startswith("Consignes personnalisées.")
    assert ("Simulation de candidature" in seen[0]) is expected
    assert result["skills_score"] == 80
