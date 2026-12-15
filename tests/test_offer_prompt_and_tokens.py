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
    assert "Localisation : Lyon, France" in prompt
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
    template = (ROOT / "src/job_assistant/web/templates/detail.html").read_text(encoding="utf-8")
    assert 'id="analysis-prompt-dialog"' in template
    assert 'name="system_prompt"' in template
    assert 'name="user_prompt"' in template
    assert "Données exploitées par l'application" in template
    assert "Données brutes de la source" in template
    assert "stored.source_payload" in template
    assert 'id="{{ task }}-context-bar"' in template
    assert 'class="context-breakdown task-context"' in template
    assert 'class="task-context-legend"' in template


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


def _stored_job(session, listing, *, external_id, fingerprint):
    session.add(
        StoredJob(
            source_id="manual",
            external_id=external_id,
            title=listing.title,
            company=listing.company,
            status="OPEN",
            fingerprint=fingerprint * 64,
            canonical_url=None,
            payload=listing.model_dump(mode="json"),
            first_seen_at=now_utc(),
            last_seen_at=now_utc(),
            missing_successful_runs=0,
        )
    )


def _environment(tmp_path, monkeypatch, name, **llm):
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    # Configuration LLM isolee : aucune dependance aux reglages personnels.
    llm_path = tmp_path / "llm.yaml"
    save_settings(LlmSettings(llm=TaskSettings(model="qwen2.5:3b", num_ctx=16384, **llm)), llm_path)
    monkeypatch.setenv("LLM_CONFIG_PATH", str(llm_path))
    engine = create_engine(f"sqlite:///{tmp_path / name}")
    Base.metadata.create_all(engine)
    return engine


def test_user_edited_prompts_are_queued_and_protected(tmp_path, monkeypatch):
    engine = _environment(tmp_path, monkeypatch, "jobs.db", num_predict=2048)
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="prompt-test", fingerprint="c")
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


def test_city_given_by_the_model_is_kept():
    from test_semantic_ollama import candidate, response, search

    from job_assistant.semantic.ollama import validated_result

    listing = offer().model_copy(update={"location_text": "Lyon, France"})
    value = response(city="Lyon")
    value["offer_facts"]["city_evidence"] = "Lyon"
    result = validated_result(value, listing, candidate(), search())
    assert result["city"] == "Lyon"


def test_counting_splits_profile_and_offer_and_uses_the_real_chat_total(tmp_path, monkeypatch):
    import job_assistant.web.app as module

    engine = _environment(tmp_path, monkeypatch, "single.db", num_predict=2048)

    async def fake_many(texts, _settings):
        assert set(texts) == {"Profil", "Annonce", "Instructions"}
        assert "<presentation>" in texts["Profil"]
        assert "Description :" in texts["Annonce"]
        return {"Profil": 90, "Annonce": 160, "Instructions": 60}

    async def fake_chat(system, user, settings, schema):
        assert "# PROFIL CANDIDAT" in user
        assert schema["required"][0] == "offer_facts"
        return 320

    monkeypatch.setattr(module, "count_many", fake_many)
    monkeypatch.setattr(module, "count_chat_tokens", fake_chat)
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="single-test", fingerprint="a")
    app = create_app(engine=engine)
    with TestClient(app) as client:
        data = client.get("/jobs/1/tokens").json()
        assert "steps" not in data
        assert data["prompt_total"] == 320
        assert data["reserved"] == 2048
        assert data["max"] == 16384
        assert data["parts"] == {"Profil": 90, "Annonce": 160, "Instructions": 70}
    engine.dispose()


def test_free_prompt_without_the_model_tags_has_no_breakdown(tmp_path, monkeypatch):
    import job_assistant.web.app as module

    engine = _environment(tmp_path, monkeypatch, "free.db")

    async def fake_chat(system, user, settings, schema):
        return 500

    monkeypatch.setattr(module, "count_chat_tokens", fake_chat)
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="free-test", fingerprint="e")
    app = create_app(engine=engine)
    with TestClient(app) as client:
        data = client.post(
            "/jobs/1/tokens",
            json={
                "csrf_token": app.state.csrf_token,
                "system_prompt": "système libre",
                "user_prompt": "prompt libre",
            },
        ).json()
        assert data["prompt_total"] == 500
        assert data["parts"] == {"Profil": None, "Annonce": None, "Instructions": None}
    engine.dispose()


def test_prompt_popup_shows_the_single_prompt_and_custom_prompts(tmp_path, monkeypatch):
    engine = _environment(tmp_path, monkeypatch, "popup.db")
    with Session(engine) as session, session.begin():
        _stored_job(session, offer(), external_id="popup-test", fingerprint="f")
    app = create_app(engine=engine)
    with TestClient(app) as client:
        page = client.get("/jobs/1").text
        assert 'class="prompt-step"' not in page
        assert "Analyse en un seul appel : prompts envoyés" in page
        assert "Ces deux messages sont envoyés en un seul appel" in page
        assert "Tu agis comme un conseiller personnel du candidat" in page
        assert "# OFFRE D’EMPLOI" in page
        assert "Des prompts personnalisés sont enregistrés" not in page
        client.post(
            "/jobs/1/prompt",
            data={
                "csrf_token": app.state.csrf_token,
                "system_prompt": "Prompt système perso",
                "user_prompt": "Prompt utilisateur perso",
            },
        )
        page = client.get("/jobs/1").text
        assert "Des prompts personnalisés sont enregistrés" in page
        assert "Prompt système perso" in page
    engine.dispose()


def test_detail_shows_filled_sections_and_translates_enumerations(tmp_path, monkeypatch):
    from test_semantic_ollama import response

    from job_assistant.persistence.llm_analysis import claim, finish
    from job_assistant.semantic.ollama import validated_result

    engine = _environment(tmp_path, monkeypatch, "sections.db")
    listing = offer().model_copy(update={"description": offer().description + " Salaire 45-55 k€."})
    with Session(engine) as session, session.begin():
        _stored_job(session, listing, external_id="sections", fingerprint="9")
    app = create_app(engine=engine)
    value = response()
    value["conclusion"]["recommendation"] = "not_recommended"
    value["conclusion"]["confidence"] = "high"
    value["additional_information"]["salary"] = "45-55 k€"
    value["offer_facts"].update(
        {
            "salary_min": 45000,
            "salary_max": 55000,
            "salary_currency": "EUR",
            "salary_period": "annual",
            "salary_evidence": "Salaire 45-55 k€",
        }
    )
    value["technical_fit"]["blocking_requirements"] = ["Habilitation défense exigée"]
    with TestClient(app) as client:
        # l'ouverture de la fiche demande l'analyse automatique
        client.get("/jobs/1")
        task = claim(engine)
        result = validated_result(value, listing, task[2], task[3])
        result["analysis_seconds"] = 42.4
        finish(engine, task[0], result=result)
        page = client.get("/jobs/1").text
    assert "Durée d’analyse : 42 secondes" in page
    assert "Déconseillée" in page
    assert "reco-badge bad" in page
    assert "Confiance : élevée" in page
    assert "<strong>Rémunération :</strong> 45 000–55 000 EUR par an" in page
    assert 'analysis-sub bad">Prérequis bloquants' in page
    assert "Habilitation défense exigée" in page
    assert page.count("data-md-field") == 2
    engine.dispose()


def test_prompt_markdown_preview_never_injects_html():
    js = (ROOT / "src/job_assistant/web/static/job_detail.js").read_text(encoding="utf-8")
    assert "function renderMarkdown" in js
    assert "innerHTML" not in js
    assert "insertAdjacentHTML" not in js
