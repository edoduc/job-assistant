"""Contrats du prompt editable, de l'aperçu brut et des compteurs de tokens."""

import asyncio
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_semantic_ollama import offer

from job_assistant.domain.candidate import Candidate, Experience
from job_assistant.persistence.models import Base, LlmJobAnalysis, StoredJob, now_utc
from job_assistant.semantic.ollama import SYSTEM, _make_prompt, profile_fragments, profile_text
from job_assistant.semantic.settings import LlmSettings, TaskSettings, save_settings
from job_assistant.semantic.token_count import count_chat_tokens, count_tokens
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]


def test_profile_fragments_use_exact_saved_serialization():
    person = Candidate(
        presentation="Je souhaite travailler dans la robotique.",
        experiences=[
            Experience(
                job_title="Ingénieur IA",
                organization="Acme",
                description="Optimisation de pipelines Python.",
            )
        ],
        skills=["Python", "PyTorch"],
        qualities=["Autonomie"],
    )
    fragments = profile_fragments(person)
    assert "experiences:0" in fragments
    assert "Optimisation" in fragments["experiences:0"]
    assert "COMPÉTENCES\nPython\nPyTorch" == fragments["skills"]
    assert profile_text(person) == "\n".join(fragments.values())


def test_prompt_contains_source_location_profile_and_french_rule():
    listing = offer().model_copy(
        update={"location_text": "Lyon, France", "description": "5 ans d'expérience. CDI."}
    )
    prompt = _make_prompt(listing, Candidate(presentation="Je veux faire de l'IA."), retry=False)
    assert "Localisation source : Lyon, France" in prompt
    assert "5 ans d'expérience" in prompt
    assert "Je veux faire de l'IA" in prompt
    assert "français" in SYSTEM


def test_profile_template_has_per_record_token_indicators():
    template = (ROOT / "src/job_assistant/web/templates/profile.html").read_text()
    assert 'data-token-key="{{ kind }}:{{ loop.index0 }}"' in template
    assert 'data-token-group="{{ kind }}"' in template
    assert 'data-token-key="presentation"' in template
    assert 'data-token-key="{{ kind }}"' in template


def test_detail_template_exposes_prompt_and_raw_collected_payload():
    template = (ROOT / "src/job_assistant/web/templates/detail.html").read_text()
    assert 'id="analysis-prompt-dialog"' in template
    assert 'name="system_prompt"' in template
    assert 'name="user_prompt"' in template
    assert "stored.payload | tojson" in template
    assert "Données structurées extraites" not in template
    assert 'id="analysis-context-bar"' in template
    assert 'class="context-breakdown"' in template


def test_exact_ollama_token_count_and_truncation(monkeypatch):
    import job_assistant.semantic.token_count as tokens

    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"prompt_eval_count": 137})

    original = httpx.AsyncClient

    class MockClient(original):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(tokens.httpx, "AsyncClient", MockClient)
    cfg = TaskSettings(model="qwen2.5:3b", num_ctx=4096)
    assert asyncio.run(count_tokens("abc", cfg)) == 137
    assert asyncio.run(count_chat_tokens("system", "user", cfg, {})) == 137
    assert requests[0].url.path == "/api/generate"
    assert requests[1].url.path == "/api/chat"
    assert b'"num_predict":1' in requests[0].content
    assert b'"num_predict":1' in requests[1].content
    tokens._CACHE.clear()

    def limited(_request):
        return httpx.Response(200, json={"prompt_eval_count": 4095})

    class LimitedClient(original):
        def __init__(self, *args, **kwargs):
            super().__init__(transport=httpx.MockTransport(limited))

    monkeypatch.setattr(tokens.httpx, "AsyncClient", LimitedClient)
    assert asyncio.run(count_tokens("different", cfg)) is None


def test_user_edited_prompts_are_queued_and_protected(tmp_path, monkeypatch):
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    # Configuration LLM isolee : aucune dependance aux reglages personnels.
    llm_path = tmp_path / "llm.yaml"
    save_settings(
        LlmSettings(llm=TaskSettings(model="qwen2.5:3b", num_ctx=4096, num_predict=2048)),
        llm_path,
    )
    monkeypatch.setenv("LLM_CONFIG_PATH", str(llm_path))
    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.db'}")
    Base.metadata.create_all(engine)
    listing = offer()
    with Session(engine) as session, session.begin():
        session.add(
            StoredJob(
                source_id="manual",
                external_id="prompt-test",
                title=listing.title,
                company=listing.company,
                status="OPEN",
                fingerprint="c" * 64,
                canonical_url=None,
                payload=listing.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    app = create_app(engine=engine)
    with TestClient(app) as client:
        bad = client.post(
            "/jobs/1/analyze",
            data={
                "csrf_token": "wrong",
                "system_prompt": "A",
                "user_prompt": "B",
            },
        )
        assert bad.status_code == 403
        custom = client.post(
            "/jobs/1/analyze",
            data={
                "csrf_token": app.state.csrf_token,
                "system_prompt": "Réponds uniquement en français, JSON.",
                "user_prompt": "OFFRE ... PROFIL ...",
            },
            follow_redirects=False,
        )
        assert custom.status_code == 303
        with Session(engine) as session:
            entries = session.query(LlmJobAnalysis).all()
            assert len(entries) == 1
            assert entries[0].result["_prompts"]["user"] == "OFFRE ... PROFIL ..."
        detail = client.get("/jobs/1")
        assert detail.status_code == 200
        assert "Prompt d'analyse" in detail.text
        with Session(engine) as session:
            entries = session.query(LlmJobAnalysis).all()
            assert len(entries) == 1
        data = client.post(
            "/jobs/1/tokens",
            json={
                "csrf_token": "wrong",
                "system_prompt": "system",
                "user_prompt": "user",
            },
        )
        assert data.status_code == 403
    engine.dispose()


def test_source_location_can_prove_extracted_city():
    from test_semantic_ollama import candidate, search

    from job_assistant.semantic.ollama import validated_result

    listing = offer().model_copy(
        update={"location_text": "Lyon, France", "description": "Travail sur des modèles Python."}
    )
    result = validated_result(
        {
            "city": "Lyon",
            "city_evidence": "Lyon, France",
            "missions": [
                {
                    "text": "Travail sur des modèles Python",
                    "evidence": "Travail sur des modèles Python",
                }
            ],
        },
        listing,
        candidate(),
        search(),
    )
    assert result["city"] == "Lyon"


def test_web_counting_uses_real_chat_total(tmp_path, monkeypatch):
    import job_assistant.web.app as module

    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    # Configuration LLM isolee : aucune dependance aux reglages personnels.
    llm_path = tmp_path / "llm.yaml"
    save_settings(
        LlmSettings(llm=TaskSettings(model="qwen2.5:3b", num_ctx=4096, num_predict=2048)),
        llm_path,
    )
    monkeypatch.setenv("LLM_CONFIG_PATH", str(llm_path))

    async def fake_many(_texts, _settings):
        return {"Profil": 90, "Annonce": 160, "Instructions": 60}

    async def fake_chat(system, user, settings, schema):
        assert "français" in system
        assert "PROFIL" in user
        assert schema
        return 320

    monkeypatch.setattr(module, "count_many", fake_many)
    monkeypatch.setattr(module, "count_chat_tokens", fake_chat)
    engine = create_engine(f"sqlite:///{tmp_path / 'count.db'}")
    Base.metadata.create_all(engine)
    listing = offer()
    with Session(engine) as session, session.begin():
        session.add(
            StoredJob(
                source_id="manual",
                external_id="count-test",
                title=listing.title,
                company=listing.company,
                status="OPEN",
                fingerprint="d" * 64,
                canonical_url=None,
                payload=listing.model_dump(mode="json"),
                first_seen_at=now_utc(),
                last_seen_at=now_utc(),
                missing_successful_runs=0,
            )
        )
    app = create_app(engine=engine)
    with TestClient(app) as client:
        data = client.get("/jobs/1/tokens").json()
        assert data["prompt_total"] == 320
        assert data["reserved"] == 2048
        assert data["parts"]["Profil"] == 90
        assert data["max"] == 4096
    engine.dispose()
