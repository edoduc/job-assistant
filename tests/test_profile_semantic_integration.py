"""Double évaluation, longueur des prompts et migration non destructive."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_semantic_ollama import offer, response, search

from job_assistant.domain.candidate import Candidate
from job_assistant.persistence.export_legacy_profile import export
from job_assistant.persistence.models import Base, CandidateProfileVersion, now_utc
from job_assistant.semantic.ollama import profile_text, validated_result
from job_assistant.semantic.settings import TaskSettings


def test_dual_scores_are_independent():
    person = Candidate(
        presentation="Je souhaite développer des modèles Python en santé", skills=["Python"]
    )
    result = response()
    result["technical_fit"]["score"] = 90
    result["career_fit"]["score"] = 55
    tested = validated_result(result, offer(), person, search())
    assert tested["skills_score"] == 90
    assert tested["aspirations_score"] == 55
    result["career_fit"]["score"] = None
    tested = validated_result(result, offer(), person, search())
    assert tested["aspirations_score"] is None
    assert tested["skills_score"] == 90


def test_profile_is_never_truncated_inside_serialization():
    person = Candidate(presentation="Évolution IA" * 1000)
    assert profile_text(person).count("Évolution IA") == 1000


def test_analysis_serializes_skill_proficiency_and_language_certification():
    from job_assistant.domain.candidate import Language
    from job_assistant.domain.skills import Skill

    person = Candidate(
        skills=[
            Skill(
                name="Python",
                category="Programmation",
                level="ADVANCED",
                years_practice=3,
            )
        ],
        languages=[
            Language(
                name="Anglais",
                level="Professionnel",
                certification_name="Certification C1",
                certification_score=85,
                certification_max_score=100,
            )
        ],
    )
    text = profile_text(person)
    assert "Python; catégorie : Programmation; niveau : ADVANCED" in text
    assert "années de pratique : 3" in text
    assert "certification : Certification C1 85/100" in text


def test_context_configuration():
    assert TaskSettings(model="qwen2.5:3b", num_ctx=8192).num_ctx == 8192
    assert TaskSettings(model="llama3.2:1b", num_ctx=4096).num_ctx == 4096


def test_export_legacy_profile_does_not_overwrite(tmp_path):
    database = tmp_path / "db.sqlite"
    url = f"sqlite:///{database}"
    engine = create_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        session.add(
            CandidateProfileVersion(
                data={
                    "headline": "Développeur IA",
                    "summary": "Biographie",
                    "skills": [{"name": "Python", "category": "Langages"}],
                },
                reason="v1",
                created_at=now_utc(),
            )
        )
    engine.dispose()
    target = tmp_path / "export.yaml"
    assert export(url, target) == 1
    text = target.read_text(encoding="utf-8")
    assert "Biographie" in text
    assert "Python" in text
    with pytest.raises(FileExistsError):
        export(url, target)


def test_semantic_cv_analysis_accepts_only_quoted_evidence(monkeypatch):
    import asyncio

    import httpx

    import job_assistant.semantic.cv_import as cv

    payload = {
        "suggestions": [
            {"kind": "skills", "fields": {"name": "Python"}, "evidence": "Python"},
            {"kind": "skills", "fields": {"name": "Go"}, "evidence": "C++"},
        ]
    }

    def handler(request):
        import json

        return httpx.Response(200, json={"message": {"content": json.dumps(payload)}})

    class MockClient(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(cv.httpx, "AsyncClient", MockClient)
    suggestions = asyncio.run(cv.analyze_cv("Expérience Python en entreprise, plusieurs années"))
    assert len(suggestions) == 1
    assert suggestions[0]["fields"]["name"] == "Python"


def test_online_cv_import_scrubs_private_values_before_llm(monkeypatch, tmp_path):
    import asyncio
    import json

    from cv_support import EMAIL, GITHUB, LINKEDIN, NAME, PHONE, write_personal

    import job_assistant.semantic.cv_import as cv
    from job_assistant.semantic.llm_client import ChatReply
    from job_assistant.semantic.settings import LlmSettings, TaskSettings

    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(write_personal(tmp_path / "cfg")))
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    settings = LlmSettings(llm=TaskSettings(), cv_model="hf:meta-llama/Llama-3.3-70B-Instruct")
    monkeypatch.setattr(cv, "load_settings", lambda: settings)
    requests = []

    async def fake_chat(client, model_settings, system, user, schema, **kwargs):
        requests.append((model_settings.model, user))
        return ChatReply(content=json.dumps({"suggestions": []}))

    monkeypatch.setattr(cv, "chat", fake_chat)
    text = (
        f"{NAME}\n{EMAIL}\n{PHONE}\n{LINKEDIN}\n{GITHUB}\n"
        "Ingénieur IA. Développement Python et Computer Vision."
    )
    assert asyncio.run(cv.analyze_cv(text)) == []
    model, sent = requests[0]
    assert model == "hf:meta-llama/Llama-3.3-70B-Instruct"
    for private in (NAME, EMAIL, PHONE, "linkedin.com", "github.com", "jdupont"):
        assert private.casefold() not in sent.casefold()
    assert "Computer Vision" in sent


def test_online_cv_import_requires_personal_config(monkeypatch, tmp_path):
    import asyncio

    import job_assistant.semantic.cv_import as cv
    from job_assistant.semantic.settings import LlmSettings, TaskSettings

    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(tmp_path / "absent.yaml"))
    settings = LlmSettings(llm=TaskSettings(), cv_model="openai:gpt-6.2-sol")
    monkeypatch.setattr(cv, "load_settings", lambda: settings)

    async def no_call(*args, **kwargs):
        raise AssertionError("L'import cloud doit être bloqué avant le fournisseur.")

    monkeypatch.setattr(cv, "chat", no_call)
    with pytest.raises(cv.CvImportPrivacyError, match="personal.yaml"):
        asyncio.run(cv.analyze_cv("Jane Candidate jane@example.org"))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Janvier 2026", "2026-01"),
        ("janv. 2026", "2026-01"),
        ("Février 2025", "2025-02"),
        ("septembre 2024", "2024-09"),
        ("décembre 2023", "2023-12"),
        ("01/2026", "2026-01"),
        ("1/2026", "2026-01"),
        ("2026-01", "2026-01"),
    ],
)
def test_cv_dates_are_normalized_into_yaml_month(raw, expected):
    from job_assistant.domain.candidate import Education, Experience

    assert Experience(job_title="Stage", organization="Acme", start_date=raw).start_date == expected
    assert Education(qualification="Master", institution="École", end_date=raw).end_date == expected


def test_cv_unknown_dates_are_not_invented():
    from pydantic import ValidationError

    from job_assistant.domain.candidate import Experience

    with pytest.raises(ValidationError):
        Experience(job_title="Stage", organization="Acme", start_date="2026")
    with pytest.raises(ValidationError):
        Experience(job_title="Stage", organization="Acme", start_date="été 2026")


def test_cv_llm_dates_are_normalized_before_review(monkeypatch):
    import asyncio
    import json

    import httpx

    import job_assistant.semantic.cv_import as cv

    text = "Stage chez Acme de Janvier 2026 à février 2026 en Python."
    payload = {
        "suggestions": [
            {
                "kind": "experiences",
                "fields": {
                    "job_title": "Stage",
                    "organization": "Acme",
                    "start_date": "Janvier 2026",
                    "end_date": "février 2026",
                    "description": "Python",
                },
                "evidence": "Stage chez Acme",
            }
        ]
    }

    def handler(request):
        return httpx.Response(200, json={"message": {"content": json.dumps(payload)}})

    class MockClient(httpx.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(cv.httpx, "AsyncClient", MockClient)
    suggestions = asyncio.run(cv.analyze_cv(text))
    assert suggestions[0]["fields"]["start_date"] == "2026-01"
    assert suggestions[0]["fields"]["end_date"] == "2026-02"
