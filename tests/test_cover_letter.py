"""Génération, confidentialité, compilation et commandes des lettres de motivation."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from cv_support import (
    EMAIL,
    NAME,
    generation_data,
    sample_analysis,
    sample_candidate,
    sample_content,
    sample_offer,
    sample_personal,
)
from test_cv_generation import FakeChat
from test_cv_routes import add_analysis, env, post  # noqa: F401

from job_assistant.cover_letter import generation as letters
from job_assistant.cover_letter.generation import LetterContent, MessageContent
from job_assistant.cover_letter.latex import render_letter
from job_assistant.cover_letter.pipeline import build_letter
from job_assistant.cv import generation as cv_generation
from job_assistant.cv.compiler import CompileResult, LocalCompiler
from job_assistant.cv.privacy import build_context
from job_assistant.domain.mobility import needs_relocation
from job_assistant.semantic.document_prompts import prompt_defaults
from job_assistant.semantic.llm_client import ChatReply
from job_assistant.semantic.settings import LlmSettings, TaskSettings, load_settings, save_settings
from job_assistant.web import cv_routes, document_routes
from job_assistant.web.features import WebFeatures

BODY = [
    "Mon parcours associe ingénierie et apprentissage automatique. Le poste m'intéresse.",
    "J'ai conçu un prototype en Python pour analyser des images et évaluer les résultats.",
    "Je souhaite contribuer à la mise en production des modèles de vision par ordinateur.",
    "Je serais ravi d'échanger avec vous sur les missions proposées.",
]


def structured_body(paragraphs):
    return letters.StructuredLetter(
        company_and_motivation=paragraphs[0],
        candidate_fit=paragraphs[1],
        additional_fit=None,
        future_collaboration=paragraphs[2],
        conclusion=paragraphs[3],
    ).model_dump()


@pytest.mark.parametrize(
    "place,country,residence_region,residence_country,open_to_relocation,expected",
    [
        ("Paris", "FR", "Île-de-France", "France", True, False),
        ("Palaiseau (91)", "FR", "Île-de-France", "France", True, False),
        ("Versailles, Île-de-France, France", "FR", "Île-de-France", "France", True, False),
        ("Lyon, Auvergne-Rhône-Alpes, France", "FR", "Île-de-France", "France", True, True),
        ("Bordeaux, Nouvelle-Aquitaine, France", "FR", "Île-de-France", "France", True, True),
        ("Grenoble (38)", "FR", "Île-de-France", "France", True, True),
        ("Genève", "CH", "Île-de-France", "France", True, True),
        ("Paris ou Lyon", "FR", "Île-de-France", "France", True, False),
        ("Remote", "DE", "Île-de-France", "France", True, False),
        (None, "FR", "Île-de-France", "France", True, False),
        ("France", "FR", "Île-de-France", "France", True, False),
        ("Unknown", "DE", "Île-de-France", "France", True, False),
        ("Lyon", "FR", None, "France", True, False),
        ("Lyon", "FR", "Île-de-France", "France", False, False),
        ("Munich, Bavaria, Germany", "DE", "Bavaria", "Germany", True, False),
        ("Berlin, Berlin, Germany", "DE", "Bavaria", "Germany", True, True),
        ("Barcelona, Catalonia, Spain", "ES", "Catalonia", "Spain", True, False),
        ("Madrid, Community of Madrid, Spain", "ES", "Catalonia", "Spain", True, True),
    ],
)
def test_mobility(
    place, country, residence_region, residence_country, open_to_relocation, expected
):
    offer = sample_offer().model_copy(update={"location_text": place, "country_code": country})
    assert (
        needs_relocation(
            offer,
            residence_region=residence_region,
            residence_country=residence_country,
            open_to_relocation=open_to_relocation,
        )
        is expected
    )


def test_cv_uses_presentation_for_mobility_and_honors_prompt_override(monkeypatch, tmp_path):
    personal = sample_personal(tmp_path)
    presentation = "Actuellement basé en Île-de-France, je suis ouvert à la mobilité."
    candidate = sample_candidate().model_copy(update={"presentation": presentation})
    offer = sample_offer().model_copy(update={"location_text": "Lyon"})
    context = build_context(candidate, offer, sample_analysis(), personal, "fr")
    assert "open_to_relocation" not in context.payload
    assert context.payload["candidate_profile"]["presentation_and_aspirations"] == presentation
    fake = FakeChat(generation_data())
    monkeypatch.setattr(cv_generation, "chat", fake)
    overrides = {"standard": {"system": "Instructions personnalisées", "user": "Test\n{{context}}"}}
    asyncio.run(
        cv_generation.generate_cv_content(
            context,
            "fr",
            personal,
            settings=TaskSettings(),
            prompt_overrides=overrides,
        )
    )
    assert fake.calls[0]["system"] == "Instructions personnalisées"
    assert fake.calls[0]["user"].startswith("Test\n{")
    assert presentation in fake.calls[0]["user"]
    assert '"open_to_relocation"' not in fake.calls[0]["user"]


def test_letter_context_is_sanitized_and_works_with_legacy_analysis(tmp_path):
    personal = sample_personal(tmp_path)
    cv = sample_content(profile=f"Contexte du CV, {EMAIL}")
    offer = sample_offer(f"Python. Contact {EMAIL}")
    context = letters.letter_context(
        sample_candidate(),
        offer,
        {"missions": ["ancienne analyse"]},
        personal,
        "fr",
        "letter",
        cv.model_dump(mode="json"),
    )
    raw = json.dumps(context, ensure_ascii=False)
    assert "Contexte du CV" in raw
    assert EMAIL not in raw and NAME not in raw
    assert "generalist_cv_reference" not in context


def test_letter_context_receives_mobility_only_from_presentation(tmp_path):
    personal = sample_personal(tmp_path)
    presentation = "Actuellement basé en Île-de-France, je suis ouvert à la mobilité."
    candidate = sample_candidate().model_copy(update={"presentation": presentation})
    offer = sample_offer().model_copy(update={"location_text": "Lyon, France"})

    context = letters.letter_context(candidate, offer, sample_analysis(), personal, "fr", "letter")
    serialized = json.dumps(context, ensure_ascii=False)

    assert context["candidate_profile"]["presentation_and_aspirations"] == presentation
    assert "open_to_relocation" not in context
    assert "residence_region" not in serialized
    assert "residence_country" not in serialized
    assert "Île-de-France" in serialized


def test_document_prompts_use_explicit_profile_mobility_and_job_location():
    cv_system = prompt_defaults("cv")["standard"]["system"]
    letter_system = prompt_defaults("letter")["letter"]["system"]

    assert "candidate_profile.presentation_and_aspirations" in cv_system
    assert "job_offer.location" in cv_system
    assert "clairement situé hors de cette région" in cv_system
    assert "présentation du candidat" in letter_system
    assert "n'hésite pas à le faire" in letter_system
    assert "ne mentionne pas spontanément" not in letter_system


def test_generation_validates_and_repairs_without_leaking(monkeypatch, tmp_path):
    personal = sample_personal(tmp_path)
    context = letters.letter_context(
        sample_candidate(), sample_offer(), sample_analysis(), personal, "fr", "letter"
    )
    seen = []

    async def chat(_client, _settings, system, user, schema, **_kwargs):
        seen.append((system, user, schema))
        raw = {"paragraphs": [EMAIL]} if len(seen) == 1 else structured_body(BODY)
        return SimpleNamespace(content=json.dumps(raw, ensure_ascii=False))

    monkeypatch.setattr(letters, "chat", chat)
    content = asyncio.run(
        letters.generate_letter_content(context, personal, TaskSettings(), kind="letter")
    )
    assert content.paragraphs == BODY and len(seen) == 2
    assert EMAIL not in seen[0][1] and EMAIL not in seen[1][1]
    assert "problems" in seen[1][1]


def test_letter_generation_accepts_a_non_ai_specialist(monkeypatch, tmp_path):
    from job_assistant.domain.candidate import Candidate, Education, Experience

    personal = sample_personal(tmp_path)
    candidate = Candidate(
        presentation="Spécialiste en médiation culturelle.",
        experiences=[
            Experience(
                job_title="Médiatrice culturelle",
                organization="Association Exemple",
                description="Conception d'ateliers et coordination des partenaires locaux.",
            )
        ],
        education=[
            Education(qualification="Master en médiation", institution="Université Exemple")
        ],
        skills=[{"name": "Médiation culturelle", "category": "Culture"}],
    )
    offer = sample_offer().model_copy(
        update={
            "title": "Responsable de médiation",
            "company": "Centre culturel Exemple",
            "description": "Concevoir les programmes publics et coordonner les intervenants.",
        }
    )
    payload = letters.letter_context(candidate, offer, {}, personal, "fr", "letter")
    paragraphs = [
        "Votre poste de médiation culturelle m'intéresse.",
        "Mon expérience m'a appris à concevoir des ateliers accessibles.",
        "J'ai coordonné des partenaires autour de projets locaux.",
        "Je serais ravie d'échanger avec vous.",
    ]

    async def fake_chat(*_args, **_kwargs):
        return SimpleNamespace(content=json.dumps(structured_body(paragraphs), ensure_ascii=False))

    monkeypatch.setattr(letters, "chat", fake_chat)
    result = asyncio.run(
        letters.generate_letter_content(payload, personal, TaskSettings(), kind="letter")
    )

    assert result.paragraphs == paragraphs
    assert "Médiation culturelle" in json.dumps(payload, ensure_ascii=False)
    assert "intelligence artificielle" not in json.dumps(payload, ensure_ascii=False).lower()


@pytest.mark.parametrize("language", ["fr", "en"])
def test_template_renders_and_compiles(language, tmp_path):
    personal = sample_personal(tmp_path)
    offer = sample_offer("Une offre R&D référence AB-123.").model_copy(
        update={"title": "R&D Engineer", "company": "Example & Co"}
    )
    content = LetterContent(paragraphs=BODY)
    tex = render_letter(content, personal, offer, language, reference="AB-123")
    assert r"Example \& Co" in tex and r"R\&D Engineer" in tex
    assert "AB-123" in tex and NAME in tex and EMAIL in tex
    assert "%%LETTER:" not in tex and tex.count("\\par\n") >= 4
    if language == "en":
        assert r"\usepackage[american]{babel}" in tex
    compiler = LocalCompiler()
    if compiler.unavailable_reason():
        pytest.skip(compiler.unavailable_reason())
    result = compiler.compile_sync(tex, None)
    if any("carlito.sty" in error for error in result.errors):
        pytest.skip("Police Carlito indisponible sur le système de test")
    assert result.ok and result.pages == 1 and result.a4, result.log_excerpt


def test_compaction_and_rewrite(tmp_path):
    personal = sample_personal(tmp_path)
    content = LetterContent(paragraphs=BODY)
    calls = []

    class Compiler:
        async def compile(self, tex, photo):
            assert photo is None
            calls.append(tex)
            if len(calls) < 3:
                return CompileResult(ok=False, pages=2, a4=True, pdf=b"two pages")
            return CompileResult(ok=True, pages=1, a4=True, pdf=b"one page")

    async def shorter(previous):
        assert previous == content
        return content.model_copy(update={"paragraphs": ["Révisé."] * 4})

    async def cancelled():
        return False

    tex, result, steps = asyncio.run(
        build_letter(
            content,
            personal,
            sample_offer(),
            "fr",
            Compiler(),
            shorter=shorter,
            cancelled=cancelled,
        )
    )
    assert result.ok and len(steps) == 3 and "Révisé" in tex
    assert r"\newcommand{\letterDensity}{1}" in calls[1]


def test_letter_and_message_routes(env, monkeypatch):  # noqa: F811
    http, app, engine = env
    add_analysis(engine)
    seen = []

    async def fake(payload, personal, settings, *, kind, **kwargs):
        seen.append((payload, settings, kwargs))
        if kind == "letter":
            return LetterContent(paragraphs=BODY)
        return MessageContent(text="Je souhaite contribuer à vos projets de vision.")

    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    save_settings(LlmSettings(letter_model="openai:gpt-6.1-terra", letter_reasoning_effort="high"))
    generated = post(
        http,
        app,
        "/jobs/1/letter/generate",
        language="fr",
        kind="letter",
        cv_content=sample_content().model_dump(mode="json"),
    )
    assert generated.status_code == 200 and generated.headers["cache-control"] == "no-store"
    data = generated.json()
    assert data["conform"] and data["generation_metadata"]["cv_context_used"]
    assert seen[0][1].model == "openai:gpt-6.1-terra"
    assert seen[0][1].reasoning_effort == "high" and NAME not in str(seen[0][0])
    assert app.state.cv_compiler.calls[0][1] is None
    response = post(http, app, "/jobs/1/letter/compile", tex=data["tex"])
    assert response.status_code == 200 and response.json()["conform"]
    message = post(http, app, "/jobs/1/letter/generate", language="en", kind="message")
    assert message.json()["text"].startswith("Hello,") and NAME in message.json()["text"]
    assert len(app.state.cv_compiler.calls) == 2  # le message ne compile rien
    assert http.post("/jobs/1/letter/generate", json={}).status_code == 403
    assert post(http, app, "/jobs/1/letter/generate", language="de").status_code == 422


def test_prompts_tokens_and_features(env, monkeypatch):  # noqa: F811
    http, app, engine = env
    add_analysis(engine)
    save_settings(
        LlmSettings(
            analysis_model="openai:gpt-6.1-terra",
            analysis_reasoning_effort="high",
            cv_model="hf:openai/gpt-oss-120b",
            letter_model="qwen2.5:3b",
        )
    )
    page = http.get("/jobs/1").text
    assert 'id="analysis-context"' not in page and 'id="cv-context"' not in page
    assert 'id="letter-context"' in page and page.count('class="task-context-legend"') == 1
    assert "openai:gpt-6.1-terra | Raisonnement : high" in page
    assert "hf:openai/gpt-oss-120b</p>" in page
    assert 'id="cv-letter"' in page and 'id="letter-open"' in page
    defaults = post(http, app, "/jobs/1/documents/cv/prompts", language="en").json()
    assert set(defaults["defaults"]) == {"standard", "fuller", "shorter", "repair"}
    assert '"language": "en"' in defaults["preview"]["user"]
    custom = {"message": {"system": "Mon prompt", "user": "Instruction\n{{context}}"}}
    edited = post(http, app, "/jobs/1/documents/letter/prompts", kind="message", prompts=custom)
    assert edited.json()["preview"]["system"] == "Mon prompt"
    bad = {"letter": {"system": EMAIL, "user": "{{context}}"}}
    assert post(http, app, "/jobs/1/documents/letter/prompts", prompts=bad).status_code == 422

    async def counts(_texts, _settings):
        return {"Profil": 100, "Annonce": 50}

    async def total(_system, _user, _settings, schema):
        assert "conclusion" in schema["properties"]
        return 200

    monkeypatch.setattr(document_routes, "count_many", counts)
    monkeypatch.setattr(document_routes, "count_chat_tokens", total)
    result = post(http, app, "/jobs/1/documents/letter/tokens").json()
    assert result["parts"] == {"Profil": 100, "Annonce": 50, "Instructions": 50}
    assert result["prompt_total"] == 200
    assert "unavailable" in post(http, app, "/jobs/1/documents/cv/tokens").json()
    app.state.features = WebFeatures(prompt_editor=False, token_counter=False)
    page = http.get("/jobs/1").text
    assert 'id="document-prompt-dialog"' not in page and 'id="letter-context"' not in page
    assert post(http, app, "/jobs/1/documents/letter/prompts").status_code == 404
    assert post(http, app, "/jobs/1/documents/letter/tokens").status_code == 404
    assert post(http, app, "/jobs/1/letter/generate", prompts=custom).status_code == 404


def test_letter_settings_independent():
    settings = LlmSettings(
        analysis_model="openai:gpt-6.1-terra",
        cv_model="hf:openai/gpt-oss-120b",
        letter_model="qwen2.5:3b",
        letter_num_predict=1024,
    )
    save_settings(settings)
    restored = load_settings()
    assert restored.for_task("analysis").model == settings.analysis_model
    assert restored.for_task("cv").model == settings.cv_model
    assert restored.for_task("letter").num_predict == 1024
    assert len(prompt_defaults("letter")) == 4


@pytest.mark.parametrize("store_on,meta_on", [(False, True), (True, True), (True, False)])
def test_document_controls_in_browser(env, monkeypatch, store_on, meta_on):  # noqa: F811
    import os
    import re
    import shutil

    playwright = pytest.importorskip("playwright.sync_api")
    executable = (
        os.getenv("CHROMIUM_EXECUTABLE")
        or shutil.which("chromium")
        or shutil.which("chromium-browser")
    )
    if not executable:
        pytest.skip("Chromium n'est pas installé")
    http, app, engine = env
    app.state.features.document_storage = store_on
    app.state.features.llm_metadata = meta_on
    add_analysis(engine)
    save_settings(
        LlmSettings(
            analysis_model="openai:gpt-6.1-terra",
            cv_model="hf:openai/gpt-oss-120b",
            letter_model="openai:gpt-6.1-terra",
        )
    )

    received = []

    async def fake(payload, *_args, kind, **_kwargs):
        received.append((kind, payload.get("additional_instructions")))
        _kwargs["usage"].append(
            ChatReply(
                content="{}",
                prompt_tokens=200,
                completion_tokens=40,
                reasoning_tokens=10,
                cost_usd_estimate=0.01,
            )
        )
        return (
            LetterContent(paragraphs=BODY)
            if kind == "letter"
            else MessageContent(text="Je souhaite contribuer à vos projets de vision.")
        )

    async def fake_cv(context, *_args, **_kwargs):
        received.append(("cv", context.payload.get("additional_instructions")))
        return sample_content()

    monkeypatch.setattr(cv_routes, "generate_cv_content", fake_cv)
    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    with playwright.sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=executable,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})

            def test_fetch(path, method, body):
                response = http.request(
                    method,
                    path,
                    content=body,
                    headers={"Content-Type": "application/json"} if method == "POST" else {},
                )
                return {"status": response.status_code, "body": response.text}

            html = http.get("/jobs/1").text
            css_url = re.search(r'<link rel="stylesheet" href="([^"]+)"', html)[1]
            css = http.get(css_url).text
            html = re.sub(r'<link rel="stylesheet"[^>]*>', "", html)
            scripts = re.findall(r'<script src="([^"]+)" defer></script>', html)
            html = re.sub(r'<script src="[^"]+" defer></script>', "", html)
            page.set_content(html)
            page.add_style_tag(content=css)
            page.expose_function("testFetch", test_fetch)
            page.evaluate("""() => {
                window.fetch = async (path, opts = {}) => {
                    const data = await window.testFetch(
                        path, opts.method || 'GET', opts.body || '');
                    return new Response(data.body, {status: data.status});
                };
                history.replaceState = () => {};
            }""")
            for url in dict.fromkeys(scripts):
                page.add_script_tag(content=http.get(url).text)
            rows = page.locator(".task-row")
            assert rows.count() == 3
            geometry = rows.evaluate_all("""rows => rows.map(row => {
                const button = row.querySelector('button').getBoundingClientRect();
                return [button.x, button.width, button.y];
            })""")
            assert len({(row[0], row[1]) for row in geometry}) == 1
            assert geometry[0][2] < geometry[1][2] < geometry[2][2]
            page.locator("#letter-prompt-open").click()
            page.wait_for_function(
                "document.getElementById('document-prompt-user').value.length > 0"
            )
            assert "{{context}}" in page.locator("#document-prompt-user").input_value()
            page.locator("#document-prompt-close").click()
            page.locator("#cv-open").click()
            page.locator("#cv-instructions").fill("Valoriser les projets opérationnels.")
            page.locator('[data-cv-language="fr"]').click()
            page.locator("#cv-workspace").wait_for(state="visible")
            page.locator("#cv-letter").click()
            page.locator("#letter-instructions").wait_for(state="visible")
            assert page.locator("#letter-instructions").input_value() == (
                "Valoriser les projets opérationnels."
            )
            assert page.locator("#message-instructions").input_value() == (
                "Valoriser les projets opérationnels."
            )
            page.locator("#message-instructions").fill("Insister sur les résultats.")
            page.locator('[data-letter-kind="message"][data-letter-language="fr"]').click()
            page.locator("#message-workspace").wait_for(state="visible")
            assert "Je souhaite contribuer" in page.locator("#message-source").input_value()
            if meta_on:
                assert "Message estimé $0.01000 USD" in page.locator("#letter-model").inner_text()
                assert "200 tokens entrée" in page.locator("#letter-model").inner_text()
            else:
                assert page.locator("#letter-model").is_hidden()
                assert page.locator("#letter-model").text_content() == ""
            page.locator("#letter-close").click()
            page.locator("#letter-open").click()
            page.locator("#letter-instructions").wait_for(state="visible")
            assert page.locator("#letter-instructions").input_value() == (
                "Valoriser les projets opérationnels."
            )
            assert page.locator("#message-instructions").input_value() == (
                "Insister sur les résultats."
            )
            page.locator("#letter-instructions").fill("")
            page.locator('[data-letter-kind="letter"][data-letter-language="en"]').click()
            page.locator("#letter-workspace").wait_for(state="visible")
            assert "1 page A4" in page.locator("#letter-status").inner_text()
            assert "\\letterBody" in page.locator("#letter-source").input_value()
            if meta_on:
                assert "Lettre estimée $0.01000 USD" in page.locator("#letter-model").inner_text()
                assert "10 raisonnement" in page.locator("#letter-model").inner_text()
            else:
                assert page.locator("#letter-model").is_hidden()
                assert page.locator("#letter-model").text_content() == ""
            assert received == [
                ("cv", "Valoriser les projets opérationnels."),
                ("message", "Insister sur les résultats."),
                ("letter", None),
            ]
            if store_on:
                # Une nouvelle page ne dispose d'aucune préférence en mémoire JS.
                reopened = browser.new_page(viewport={"width": 1440, "height": 900})
                reopened.set_content(html)
                reopened.add_style_tag(content=css)
                reopened.expose_function("testFetch", test_fetch)
                reopened.evaluate("""() => {
                    window.fetch = async (path, opts = {}) => {
                        const data = await window.testFetch(
                            path, opts.method || 'GET', opts.body || '');
                        return new Response(data.body, {status: data.status});
                    };
                    history.replaceState = () => {};
                }""")
                for url in dict.fromkeys(scripts):
                    reopened.add_script_tag(content=http.get(url).text)
                reopened.locator("#letter-open").click()
                reopened.locator("#letter-instructions").wait_for(state="visible")
                # La lettre a explicitement été générée sans commentaire.
                assert reopened.locator("#letter-instructions").input_value() == ""
                assert reopened.locator("#message-instructions").input_value() == (
                    "Insister sur les résultats."
                )
                reopened.locator("#letter-choice-close").click()
                reopened.locator("#cv-open").click()
                reopened.locator("#cv-instructions").wait_for(state="visible")
                assert reopened.locator("#cv-instructions").input_value() == (
                    "Valoriser les projets opérationnels."
                )
                reopened.close()
        finally:
            browser.close()
