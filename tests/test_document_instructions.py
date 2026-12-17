"""Instructions ponctuelles : contrats HTTP, confidentialité et persistance."""

import asyncio

import pytest
from cv_support import (
    EMAIL,
    generation_data,
    sample_analysis,
    sample_candidate,
    sample_offer,
    sample_personal,
)
from pydantic import ValidationError
from test_cv_generation import FakeChat
from test_cv_routes import env, generated, post  # noqa: F401
from test_saved_documents import doc, storage  # noqa: F401

from job_assistant.cover_letter import generation as letters
from job_assistant.cover_letter.generation import LetterContent, MessageContent
from job_assistant.cv import generation as cvs
from job_assistant.cv.compiler import CompileResult
from job_assistant.cv.instructions import INSTRUCTIONS_KEY, validate_instructions
from job_assistant.cv.privacy import build_context
from job_assistant.semantic.document_prompts import LETTER_USER, render_prompt
from job_assistant.semantic.settings import TaskSettings
from job_assistant.web import document_routes

NOTE = "Valoriser les projets opérationnels et la collaboration."
LETTER_NOTE = "Développer le lien avec les missions."
BODY = ["Votre offre correspond à mon projet.", "Mes travaux sont pertinents.", "Échangeons."]


def test_letter_schema_and_preferences(tmp_path):
    personal = sample_personal(tmp_path)
    assert LetterContent(paragraphs=BODY).paragraphs == BODY
    assert len(LetterContent(paragraphs=[*BODY, "Merci."]).paragraphs) == 4
    for n in (2, 6):
        with pytest.raises(ValidationError):
            LetterContent(paragraphs=["Une phrase."] * n)
    assert "300 à 380 mots" in LETTER_USER
    assert "Vous – Moi – Nous" in LETTER_USER
    assert validate_instructions("  " + NOTE + "\n", personal) == NOTE
    for invalid in (None, {}, 4, "x" * 4001, EMAIL, "https://example.com"):
        with pytest.raises(ValueError):
            validate_instructions(invalid, personal)


def test_cv_instructions_repair_and_density(monkeypatch, tmp_path):
    personal = sample_personal(tmp_path)
    context = build_context(sample_candidate(), sample_offer(), sample_analysis(), personal, "fr")
    context.payload[INSTRUCTIONS_KEY] = NOTE
    fake = FakeChat("not JSON", generation_data(), generation_data(), generation_data())
    monkeypatch.setattr(cvs, "chat", fake)
    content = asyncio.run(cvs.generate_cv_content(context, "fr", personal, settings=TaskSettings()))
    for density in ("shorter", "fuller"):
        asyncio.run(
            cvs.generate_cv_content(
                context,
                "fr",
                personal,
                settings=TaskSettings(),
                density=density,
                previous=content,
            )
        )
    assert len(fake.calls) == 4
    for call in fake.calls:
        assert NOTE in call["user"] and INSTRUCTIONS_KEY in call["system"]
        assert EMAIL not in call["user"]
    assert "problems" in fake.calls[1]["user"]


def test_letter_repair_and_condensation_keep_instructions(monkeypatch, tmp_path):
    personal = sample_personal(tmp_path)
    payload = letters.letter_context(
        sample_candidate(), sample_offer(), {}, personal, "fr", "letter"
    )
    payload[INSTRUCTIONS_KEY] = NOTE
    structured = letters.StructuredLetter(
        company_and_motivation=BODY[0],
        candidate_fit=BODY[1],
        additional_fit=None,
        future_collaboration="Je souhaite contribuer à vos projets.",
        conclusion=BODY[2],
    ).model_dump()
    fake = FakeChat({"paragraphs": ["Invalid."] * 5}, structured, structured)
    monkeypatch.setattr(letters, "chat", fake)
    content = asyncio.run(
        letters.generate_letter_content(payload, personal, TaskSettings(), kind="letter")
    )
    asyncio.run(
        letters.generate_letter_content(
            payload, personal, TaskSettings(), kind="letter", previous=content
        )
    )
    assert all(NOTE in call["user"] for call in fake.calls)
    assert "problems" in fake.calls[1]["user"]
    assert "Condense" in fake.calls[2]["user"]
    override = {"letter": {"system": "Préférences", "user": "{{context}}"}}
    system, user = render_prompt("letter", "letter", payload, override)
    assert INSTRUCTIONS_KEY in system and NOTE in user


def test_instructions_persist_clear_and_keep_on_recompile(storage, monkeypatch):  # noqa: F811
    http, app, seen, _ = storage
    cv = post(http, app, "/jobs/1/cv/generate", language="fr", additional_instructions=NOTE).json()
    assert cv[INSTRUCTIONS_KEY] == NOTE and seen[0][0].payload[INSTRUCTIONS_KEY] == NOTE
    assert doc(http, app, "open", kind="cv", language="fr").json()[INSTRUCTIONS_KEY] == NOTE
    assert doc(http, app).json()["documents"][0][INSTRUCTIONS_KEY] == NOTE
    assert post(
        http, app, "/jobs/1/cv/compile", language="fr", tex=cv["tex"], cv_content=cv["cv_content"]
    ).json()["conform"]
    assert doc(http, app, "open", kind="cv", language="fr").json()[INSTRUCTIONS_KEY] == NOTE
    # Un autre CV n'hérite pas automatiquement du texte côté serveur.
    en = post(http, app, "/jobs/1/cv/generate", language="en").json()
    assert en[INSTRUCTIONS_KEY] == "" and INSTRUCTIONS_KEY not in seen[-1][0].payload
    contexts = []

    async def fake(payload, personal, settings, *, kind, **kwargs):
        contexts.append(payload)
        if kind == "letter":
            return LetterContent(paragraphs=BODY)
        return MessageContent(text="Bonjour.")

    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    letter = post(
        http,
        app,
        "/jobs/1/letter/generate",
        kind="letter",
        language="fr",
        additional_instructions=LETTER_NOTE,
    ).json()
    assert letter[INSTRUCTIONS_KEY] == LETTER_NOTE
    assert contexts[-1][INSTRUCTIONS_KEY] == LETTER_NOTE
    assert contexts[-1]["previous_cv_content"] == cv["cv_content"]
    compiled = post(http, app, "/jobs/1/letter/compile", language="fr", tex=letter["tex"])
    assert compiled.json()["conform"]
    reopened = doc(http, app, "open", kind="letter", language="fr").json()
    assert reopened[INSTRUCTIONS_KEY] == LETTER_NOTE
    message = post(
        http,
        app,
        "/jobs/1/letter/generate",
        kind="message",
        language="fr",
        additional_instructions=NOTE,
        max_chars=500,
    ).json()
    assert message[INSTRUCTIONS_KEY] == NOTE
    assert contexts[-1]["max_chars"] == 500
    saved = doc(http, app, "save-message", kind="message", language="fr", text=message["text"])
    assert saved.status_code == 200
    assert doc(http, app, "open", kind="message", language="fr").json()[INSTRUCTIONS_KEY] == NOTE
    empty = post(
        http,
        app,
        "/jobs/1/letter/generate",
        kind="letter",
        language="fr",
        additional_instructions="",
    ).json()
    assert empty[INSTRUCTIONS_KEY] == "" and INSTRUCTIONS_KEY not in contexts[-1]
    assert doc(http, app, "open", kind="letter", language="fr").json()[INSTRUCTIONS_KEY] == ""
    app.state.cv_compiler.result = CompileResult(ok=False, errors=["LaTeX invalide"])
    post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex=cv["tex"],
        additional_instructions="Autre",
    )
    assert doc(http, app, "open", kind="cv", language="fr").json()[INSTRUCTIONS_KEY] == NOTE
    assert doc(http, app, job_id=999).status_code == 404


def test_instructions_validation_and_prompt_previews(generated, monkeypatch):  # noqa: F811
    http, app, seen = generated
    paths = ("cv/generate", "letter/generate", "documents/cv/prompts", "documents/letter/prompts")
    for path in paths:
        for invalid in (EMAIL, 123, "x" * 4001):
            response = post(
                http, app, f"/jobs/1/{path}", language="fr", additional_instructions=invalid
            )
            assert response.status_code == 422
    assert not seen
    for task in ("cv", "letter"):
        response = post(
            http,
            app,
            f"/jobs/1/documents/{task}/prompts",
            language="fr",
            additional_instructions=NOTE,
        )
        assert response.status_code == 200
        assert NOTE in response.json()["preview"]["user"]
    page = http.get("/jobs/1").text
    assert all(f'id="{kind}-instructions"' in page for kind in ("cv", "letter", "message"))
    annotation = (
        "Ces instructions complètent le profil et l’analyse de l’annonce pour cette génération "
        "uniquement."
    ).replace("’", "'")
    assert page.count(annotation) == 3


@pytest.mark.parametrize("language", ["fr", "en"])
def test_long_letter_fits_a4(language, tmp_path):
    """Un texte dans la nouvelle cible doit pouvoir tenir sans coupe automatique."""
    from job_assistant.cover_letter.latex import render_letter
    from job_assistant.cv.compiler import LocalCompiler

    personal = sample_personal(tmp_path)
    compiler = LocalCompiler()
    if compiler.unavailable_reason():
        pytest.skip(compiler.unavailable_reason())
    sentence = (
        "La coordination des équipes permet de clarifier les besoins, de structurer les travaux "
        "et de partager des résultats concrets à chaque étape du projet."
        if language == "fr"
        else "Coordinating the team helps clarify requirements, structure work, and communicate "
        "concrete results at each stage of the project to the people involved."
    )
    # Texte de test synthétique de longueur comparable à la cible, pas une lettre modèle.
    paragraphs = [" ".join([sentence] * n) for n in (3, 4, 4, 3)]
    assert 300 <= len(" ".join(paragraphs).split()) <= 380
    content = LetterContent(paragraphs=paragraphs)
    results = [
        compiler.compile_sync(render_letter(content, personal, sample_offer(), language, d), None)
        for d in (0, 1)
    ]
    assert any(result.ok and result.pages == 1 and result.a4 for result in results), results[
        -1
    ].log_excerpt
