"""Demo-only tests: no network or access to personal configuration."""

import json
import shutil

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from seed import (
    FIXTURES, URL_PREFIX, load_offers, queue, require_demo_database, reset_alto, seed, status,
)

from job_assistant.connectors.source_config import load_sources
from job_assistant.core.config import load_profile, load_searches
from job_assistant.cv.compiler import LocalCompiler
from job_assistant.cv.personal import load_personal
from job_assistant.cv.privacy import build_context
from job_assistant.domain.mobility import without_relocation_sentences
from job_assistant.persistence.collection_control import automation_state
from job_assistant.persistence.llm_analysis import claim, finish
from job_assistant.persistence.models import Base, LlmJobAnalysis, StoredJob
from job_assistant.semantic.settings import load_settings
from job_assistant.web.features import load_features

CONFIG = FIXTURES / "config"


@pytest.fixture
def environment(tmp_path, monkeypatch):
    cfg = tmp_path / "config"
    shutil.copytree(CONFIG, cfg)
    for key, name in (
        ("PROFILE_CONFIG_PATH", "profile"), ("PERSONAL_CONFIG_PATH", "personal"),
        ("SEARCH_CONFIG_PATH", "searches"), ("SOURCES_CONFIG_PATH", "sources"),
        ("LLM_CONFIG_PATH", "llm"), ("WEB_FEATURES_PATH", "web_features"),
    ):
        monkeypatch.setenv(key, str(cfg / f"{name}.yaml"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("HF_TOKEN", raising=False)
    engine = create_engine(f"sqlite:///{tmp_path / 'demo.db'}")
    Base.metadata.create_all(engine)
    try:
        yield engine, cfg
    finally:
        engine.dispose()


def test_fictional_config(environment):
    _, cfg = environment
    candidate = load_profile(cfg / "profile.yaml").candidate
    personal = load_personal(cfg / "personal.yaml")
    assert personal.config.name == "Camille Martin"
    assert personal.config.contact.email.endswith("@example.com")
    assert personal.config.contact.phone_display == "+33 6 XX XX XX XX"
    assert not personal.config.contact.phone_uri and personal.photo is None
    assert personal.config.contact.linkedin.url.startswith("https://linkedin.example.invalid/")
    assert len(candidate.experiences) == 3 and len(candidate.skills) >= 20
    assert "mobilité" not in without_relocation_sentences(candidate.presentation)
    assert "Auvergne-Rhône-Alpes" not in without_relocation_sentences(candidate.presentation)
    assert load_searches(cfg / "searches.yaml").searches[0].enabled
    assert load_sources(cfg / "sources.yaml").sources == []
    settings = load_settings(cfg / "llm.yaml")
    assert all(settings.for_task(task).num_predict == 8192 for task in ("analysis", "cv", "letter"))
    features = load_features(cfg / "web_features.yaml")
    assert features.home == "/jobs" and features.tabs.profile and features.tabs.settings
    assert not features.tabs.dashboard and not features.tabs.runs
    assert not features.prompt_editor and not features.token_counter


def test_offer_fixtures():
    fixtures = load_offers()
    assert len(fixtures) == 15
    offers = [item.to_offer() for item in fixtures]
    assert all(offer.canonical_url.startswith(URL_PREFIX) for offer in offers)
    assert all("Annonce fictive" in offer.description for offer in offers)
    assert len({offer.external_id for offer in offers}) == 15
    assert any(item.applied for item in fixtures)
    assert any(item.remote_days == 0 for item in fixtures)
    assert any(item.title == "Ingénieur logiciel" for item in fixtures)


@pytest.mark.parametrize("language", ["fr", "en"])
def test_generalist_reference(environment, language):
    _, cfg = environment
    candidate = load_profile(cfg / "profile.yaml").candidate
    personal = load_personal(cfg / "personal.yaml")
    ctx = build_context(candidate, load_offers()[0].to_offer(), {}, personal, language)
    reference = ctx.payload["generalist_cv_reference"]
    assert len(reference["experiences"]) == 3
    assert len(reference["education"]) == 2
    assert len(reference["skills"]) == 4
    assert set(ctx.payload["required_source_refs"]) == {e.id for e in candidate.experiences}
    assert "Camille" not in json.dumps(ctx.payload)
    assert "@example.com" not in json.dumps(ctx.payload)
    fact = candidate.experiences[0].cv_highlights_en if language == "en" else (
        candidate.experiences[0].cv_highlights
    )
    assert all(item in reference["experiences"][0]["bullets"] for item in fact)


@pytest.mark.parametrize("language", ["fr", "en"])
def test_generalist_latex_one_page(language):
    if not shutil.which("pdflatex"):
        pytest.skip("pdflatex not installed in this image")
    path = CONFIG / "cv_examples" / f"cv_generaliste_{language}.tex"
    from job_assistant.cv.latex import render_contacts

    tex = path.read_text(encoding="utf-8")
    assert render_contacts(load_personal(CONFIG / "personal.yaml"), language) in tex
    result = LocalCompiler().compile_sync(tex, None)
    assert result.ok, result.errors
    assert result.pages == 1 and result.a4


def test_seed_is_idempotent_and_preserves_updates(environment):
    engine, _ = environment
    ids = seed(engine)
    assert len(ids) == 15 and not automation_state(engine).enabled
    with Session(engine) as session, session.begin():
        assert session.scalar(select(func.count()).select_from(StoredJob)) == 15
        assert session.scalar(select(func.count()).select_from(LlmJobAnalysis)) == 0
        first = session.get(StoredJob, ids[0])
        applied = session.get(StoredJob, ids[1])
        assert first.title == "Digital Marketing Manager" and first.remote_days == 2
        assert applied.applied_at and applied.favorite
        assert first.source_payload["fictional"] is True
        applied.applied_at = None
        first.favorite = False
    assert seed(engine) == ids
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(StoredJob)) == 15
        assert session.get(StoredJob, ids[1]).applied_at is None
        assert not session.get(StoredJob, ids[0]).favorite
    assert status(engine, ids)["unanalysed"] == 15


def test_queue_real_requests_without_inventing_scores(environment):
    engine, _ = environment
    ids = seed(engine)
    assert queue(engine, ids) == 15
    assert queue(engine, ids) == 0
    assert status(engine, ids)["pending"] == 15
    request = claim(engine)
    assert request and request[1].title == "Digital Marketing Manager"
    finish(engine, request[0], error="simulated provider unavailable")
    assert status(engine, ids)["failed"] == 1
    assert queue(engine, ids) == 1
    assert status(engine, ids)["pending"] == 15
    with Session(engine) as session:
        for row in session.scalars(select(LlmJobAnalysis)):
            assert row.status != "SUCCESS"
            assert not (row.result or {}).get("skills_score")


def test_database_guard(monkeypatch):
    monkeypatch.setenv("JOB_ASSISTANT_DEMO", "1")
    for url in (
        "sqlite:///personal.db", "postgresql+psycopg://jobassistant:pass@db:5432/jobassistant",
        "postgresql+psycopg://jobassistant_demo:pass@localhost:5432/jobassistant_demo",
    ):
        monkeypatch.setenv("DATABASE_URL", url)
        with pytest.raises(RuntimeError, match="Refusing to seed"):
            require_demo_database()
    valid = "postgresql+psycopg://jobassistant_demo:fake@db:5432/jobassistant_demo"
    monkeypatch.setenv("DATABASE_URL", valid)
    assert require_demo_database() == valid
    monkeypatch.delenv("JOB_ASSISTANT_DEMO")
    with pytest.raises(RuntimeError, match="Refusing to seed"):
        require_demo_database()


def test_actual_web_pages(environment):
    from fastapi.testclient import TestClient

    from job_assistant.web.app import create_app

    engine, _ = environment
    ids = seed(engine)
    with TestClient(create_app(engine=engine)) as client:
        jobs = client.get("/")
        assert jobs.status_code == 200 and str(jobs.url).endswith("/jobs")
        assert "Digital Marketing Manager" in jobs.text and "Ingénieur logiciel" in jobs.text
        assert 'aria-label="Postulée"' in jobs.text
        profile = client.get("/profile")
        assert profile.status_code == 200 and "NovaRetail" in profile.text
        assert "Horizon Media" in profile.text and "HubSpot" in profile.text
        settings = client.get("/settings")
        assert settings.status_code == 200
        detail = client.get(f"/jobs/{ids[0]}")
        assert detail.status_code == 200 and "Alto Commerce" in detail.text
        assert "Générer le CV" in detail.text
        assert "Générer la lettre de motivation" in detail.text
        assert client.get("/runs").status_code == 404


def test_document_pipeline_with_fictional_marketing_response(environment, monkeypatch):
    import asyncio

    from job_assistant.cover_letter import generation as letters
    from job_assistant.cover_letter.latex import render_letter
    from job_assistant.cv import generation as cv
    from job_assistant.cv.latex import render_cv
    from job_assistant.semantic.llm_client import ChatReply

    _, cfg = environment
    candidate = load_profile(cfg / "profile.yaml").candidate
    personal = load_personal(cfg / "personal.yaml")
    offer = load_offers()[0].to_offer()
    context = build_context(candidate, offer, {}, personal, "fr")
    ref = context.payload["generalist_cv_reference"]
    output = {
        "title": ref["title"], "subtitle": ref["subtitle"], "profile": ref["profile"],
        "experiences": [
            {"source_ref": e["source_ref"], "priority": "high", "bullets": e["bullets"]}
            for e in ref["experiences"]
        ],
        "skills": [{**s, "priority": "medium"} for s in ref["skills"]],
        "projects": [{**p, "priority": "high"} for p in ref["projects"]],
        "qualities": ref["qualities"][:4],
    }

    async def fake_cv(_client, _settings, system, user, _schema, **_kwargs):
        assert "Camille Martin" not in system + user
        assert "camille.martin@example.com" not in system + user
        return ChatReply(content=json.dumps(output, ensure_ascii=False))

    monkeypatch.setattr(cv, "chat", fake_cv)
    cv_content = asyncio.run(cv.generate_cv_content(context, "fr", personal))
    assert len(cv_content.experiences) == 3
    assert cv_content.experiences[0].company == "NovaRetail"
    body = [
        "Le poste proposé par Alto Commerce correspond à mon parcours en marketing digital.",
        "Je pilote des campagnes d'acquisition et des tests A/B, avec GA4 et HubSpot.",
        "Mon expérience du management et du suivi des budgets complète cette expertise.",
        "Je souhaite contribuer à la croissance rentable et à la fidélisation de vos clients.",
        "Je serais ravie d'échanger avec vous sur les missions proposées.",
    ]

    async def fake_letter(_client, _settings, system, user, _schema, **_kwargs):
        assert "Camille Martin" not in system + user
        assert "camille.martin@example.com" not in system + user
        assert "previous_cv_content" in user
        return ChatReply(content=json.dumps({"paragraphs": body}, ensure_ascii=False))

    monkeypatch.setattr(letters, "chat", fake_letter)
    payload = letters.letter_context(
        candidate, offer, {}, personal, "fr", "letter", cv_content.model_dump(mode="json")
    )
    settings = load_settings(cfg / "llm.yaml").for_task("letter")
    letter = asyncio.run(
        letters.generate_letter_content(payload, personal, settings, kind="letter")
    )
    assert letter.paragraphs == body
    letter_tex = render_letter(letter, personal, offer, "fr")
    cv_tex = render_cv(cv_content, personal, "fr", 2)
    for tex in (cv_tex, letter_tex):
        assert "Camille Martin" in tex
        assert "+33 6 XX XX XX XX" in tex
        assert "linkedin.example.invalid" in tex
    assert r"\faLinkedin" in cv_tex
    assert r"\faPhone" in cv_tex
    assert "camille-martin-demo" not in json.dumps(payload)
    if shutil.which("pdflatex"):
        cv_pdf = LocalCompiler().compile_sync(render_cv(cv_content, personal, "fr", 2), None)
        letter_pdf = LocalCompiler().compile_sync(
            render_letter(letter, personal, offer, "fr"), None
        )
        assert cv_pdf.ok and cv_pdf.pages == 1 and cv_pdf.a4
        assert letter_pdf.ok and letter_pdf.pages == 1 and letter_pdf.a4


def test_reanalyze_keeps_success_and_skips_active_requests(environment):
    engine, _ = environment
    ids = seed(engine)
    assert queue(engine, ids) == 15
    request = claim(engine)
    assert request is not None
    finish(engine, request[0], result={"skills_score": 85})
    assert status(engine, ids)["success"] == 1
    assert queue(engine, ids, reanalyze=True) == 1
    assert queue(engine, ids, reanalyze=True) == 0
    assert status(engine, ids)["pending"] == 15
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(LlmJobAnalysis)) == 16
        assert session.scalar(
            select(func.count()).select_from(LlmJobAnalysis).where(
                LlmJobAnalysis.status == "SUCCESS"
            )
        ) == 1


def test_reset_alto_only_and_first_open_queues_analysis(environment):
    import re
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient

    from job_assistant.web.app import create_app

    engine, _ = environment
    ids = seed(engine)
    assert queue(engine, ids) == 15
    for _ in range(2):
        request = claim(engine)
        assert request is not None
        finish(engine, request[0], result={"skills_score": 85, "aspirations_score": 90})
    with Session(engine) as session, session.begin():
        alto = session.get(StoredJob, ids[0])
        alto.applied_at = alto.opened_at = datetime.now(UTC)
        alto.status = "REJECTED"
        alto.last_seen_at = datetime(2020, 1, 1, tzinfo=UTC)
        original = (alto.payload, alto.field_metadata, alto.favorite, alto.canonical_url)
        other = session.get(StoredJob, ids[1])
        other_applied = other.applied_at
        other_analyses = session.scalars(
            select(LlmJobAnalysis.id).where(LlmJobAnalysis.job_id != ids[0])
        ).all()
    assert reset_alto(engine) == ids[0]
    assert reset_alto(engine) == ids[0]  # safe on repeat
    with Session(engine) as session:
        alto = session.get(StoredJob, ids[0])
        assert alto.applied_at is None and alto.opened_at is None and alto.status == "OPEN"
        assert (alto.payload, alto.field_metadata, alto.favorite, alto.canonical_url) == original
        assert session.get(StoredJob, ids[1]).applied_at == other_applied
        assert set(session.scalars(select(LlmJobAnalysis.id))) == set(other_analyses)
    with TestClient(create_app(engine=engine)) as client:
        listing = client.get("/jobs?sort=recent").text
        first = re.search(r"<tbody>\s*<tr>(.*?)</tr>", listing, re.S)[1]
        assert "Alto Commerce" in first
        assert '<span class="muted">—</span> / <span class="muted">—</span>' in first
        assert 'aria-label="Non postulée"' in first
        assert status(engine, ids)["unanalysed"] == 1
        client.get(f"/jobs/{ids[0]}")
        assert status(engine, ids)["unanalysed"] == 0
        client.get(f"/jobs/{ids[0]}")
        with Session(engine) as session:
            requests = session.scalars(
                select(LlmJobAnalysis).where(LlmJobAnalysis.job_id == ids[0])
            ).all()
            assert len(requests) == 1 and requests[0].status == "PENDING"


def test_reset_refuses_unmarked_offer(environment):
    engine, _ = environment
    ids = seed(engine)
    with Session(engine) as session, session.begin():
        session.get(StoredJob, ids[0]).source_payload = {"fictional": False}
    with pytest.raises(RuntimeError, match="Refusing reset"):
        reset_alto(engine)


def test_pointer_only_loaded_in_demo(environment, monkeypatch):
    from fastapi.testclient import TestClient

    from job_assistant.web.app import create_app

    engine, _ = environment
    with TestClient(create_app(engine=engine)) as client:
        monkeypatch.delenv("JOB_ASSISTANT_DEMO", raising=False)
        assert "demo-pointer.js" not in client.get("/jobs").text
        monkeypatch.setenv("JOB_ASSISTANT_DEMO", "1")
        assert "demo-pointer.js?v=" in client.get("/jobs").text
        assert "demo-pointer.js?v=" in client.get("/profile").text
        assert client.get("/static/demo-pointer.js").status_code == 200


def test_demo_pointer_browser():
    playwright = pytest.importorskip("playwright.sync_api")
    executable = shutil.which("chromium") or shutil.which("chromium-browser")
    if not executable:
        pytest.skip("Chromium not installed")
    root = FIXTURES.parents[1]
    path = root / "src/job_assistant/web/static/demo-pointer.js"
    if not path.exists():
        # Inside the mounted demo tests, use the installed package assets.
        from importlib.resources import files

        script = files("job_assistant.web").joinpath("static/demo-pointer.js").read_text(
            encoding="utf-8"
        )
    else:
        script = path.read_text(encoding="utf-8")
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable, headless=True, args=["--no-sandbox"]
        )
        try:
            page = browser.new_page(viewport={"width": 1000, "height": 700})
            page.set_content('''<button id="open">Open</button>
                <dialog id="modal"><button id="action">Action</button></dialog>
                <script>
                openButton = document.querySelector('#open');
                openButton.onclick = () => document.querySelector('#modal').showModal();
                document.querySelector('#action').onclick = () => window.clicked = true;
                </script>''')
            page.add_script_tag(content=script)
            page.locator("#open").hover()
            assert page.locator(".demo-pointer-dot").evaluate(
                "el => el.classList.contains('visible')"
            )
            page.locator("#open").click()
            page.locator("#action").hover()
            assert page.locator("#modal > .demo-pointer-layer").count() == 1
            page.locator("#action").click()
            assert page.evaluate("window.clicked") is True
            assert page.locator(".demo-pointer-wave").count() >= 1
            assert page.locator("#action").evaluate("el => getComputedStyle(el).cursor") == "none"
            page.wait_for_timeout(1900)
            assert not page.locator(".demo-pointer-dot").evaluate(
                "el => el.classList.contains('visible')"
            )
            page.keyboard.press("Alt+Shift+P")
            assert page.locator("#action").evaluate("el => getComputedStyle(el).cursor") != "none"
        finally:
            browser.close()
