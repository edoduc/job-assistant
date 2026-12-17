"""Structure argumentative et statistiques des lettres et messages."""

import json

import pytest
from cv_support import sample_analysis, sample_offer, sample_personal
from pydantic import ValidationError
from test_cv_routes import PDF, env, post  # noqa: F401
from test_semantic_ollama import candidate, search

from job_assistant.cover_letter import generation as letters
from job_assistant.cover_letter.latex import render_letter
from job_assistant.cv.compiler import CompileResult, LocalCompiler
from job_assistant.persistence.llm_analysis import enqueue, finish
from job_assistant.semantic.llm_client import ChatReply, openai_strict_schema
from job_assistant.web import document_routes
from job_assistant.web.features import WebFeatures

PARTS = {
    "company_and_motivation": "Votre réseau d'agences facilite le dialogue avec les métiers.",
    "candidate_fit": "Mon expérience de coordination permet de comprendre leurs besoins.",
    "additional_fit": "J'ai conçu un outil de préparation de données.",
    "future_collaboration": "Je souhaite contribuer à l'amélioration de vos processus.",
    "conclusion": "Disponible en janvier, je me tiens à votre disposition pour un entretien.",
}


def test_structured_contract_and_separate_conclusion(tmp_path):
    schema = letters.output_schema("letter")
    assert schema is letters.StructuredLetter
    strict = openai_strict_schema(schema.model_json_schema())
    assert set(strict["required"]) == set(PARTS)
    assert strict["properties"]["additional_fit"]["anyOf"][-1]["type"] == "null"
    content = schema.model_validate(PARTS)
    assert content.paragraphs == list(PARTS.values())
    assert len(schema.model_validate({**PARTS, "additional_fit": None}).paragraphs) == 4
    for missing in PARTS:
        with pytest.raises(ValidationError):
            schema.model_validate({key: value for key, value in PARTS.items() if key != missing})
    with pytest.raises(ValidationError):
        schema.model_validate({**PARTS, "conclusion": "  "})
    with pytest.raises(ValidationError):
        schema.model_validate({**PARTS, "conclusion": "Premier.\n \nSecond."})
    with pytest.raises(ValidationError):
        schema.model_validate({"paragraphs": list(PARTS.values())})
    offer = sample_offer().model_copy(update={"title": "Ingénieur IA H/F"})
    tex = render_letter(content, sample_personal(tmp_path), offer, "fr")
    assert "Candidature au poste d'\\textbf{Ingénieur IA H/F}" in tex
    assert "\n\\par\nDisponible en janvier" in tex
    assert "company_and_motivation" not in tex
    assert "future_collaboration" not in tex


@pytest.mark.parametrize("language", ["fr", "en"])
def test_five_paragraphs_fit_one_page(tmp_path, language):
    sentence = (
        "La coordination des équipes permet de clarifier les besoins, de structurer les travaux "
        "et de partager des résultats concrets à chaque étape du projet."
        if language == "fr"
        else "Coordinating the team helps clarify requirements, structure work, and communicate "
        "concrete results at each stage of the project to the people involved."
    )
    texts = [" ".join([sentence] * count) for count in (3, 4, 3, 3, 1)]
    assert 300 <= len(" ".join(texts).split()) <= 380
    content = letters.StructuredLetter.model_validate(dict(zip(PARTS, texts, strict=True)))
    compiler = LocalCompiler()
    if compiler.unavailable_reason():
        pytest.skip(compiler.unavailable_reason())
    personal = sample_personal(tmp_path)
    results = [
        compiler.compile_sync(render_letter(content, personal, sample_offer(), language, d), None)
        for d in (0, 1)
    ]
    assert any(result.ok and result.pages == 1 and result.a4 for result in results)


def test_missing_cost_is_not_zero():
    known = ChatReply(content="{}", prompt_tokens=100, completion_tokens=20, cost_usd_estimate=0.01)
    unknown = ChatReply(content="{}", prompt_tokens=50, completion_tokens=10)
    result = document_routes._usage_metadata([known, unknown], {}, True, 0.02)
    assert result["input_tokens"] == 150 and result["output_tokens"] == 30
    assert result["reasoning_tokens"] is None
    assert result["cost_usd_estimate"] == pytest.approx(0.01)
    assert result["candidature_cost_usd_estimate"] == pytest.approx(0.03)
    assert not result["cost_complete"] and not result["candidature_cost_complete"]
    none = document_routes._usage_metadata([unknown], {}, False, None)
    assert none["candidature_cost_usd_estimate"] is None
    partial_cv = document_routes._usage_metadata([known], {}, True, 0.02, False)
    assert not partial_cv["candidature_cost_complete"]
    assert document_routes._known_cost(float("nan")) is None
    assert document_routes._known_cost(True) is None


def test_letter_usage_repair_condensation_and_reopen(env, monkeypatch):  # noqa: F811
    http, app, engine = env
    task = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b", force=True)
    finish(
        engine,
        task.id,
        result={
            **sample_analysis(),
            "analysis_metadata": {
                "cost_usd_estimate": 0.02,
            },
        },
    )
    app.state.features = WebFeatures(document_storage=True)
    seen = []

    async def fake_chat(_client, _settings, _system, user, schema, **_kwargs):
        seen.append((user, schema))
        raw = {"paragraphs": []} if len(seen) == 1 else PARTS
        return ChatReply(
            content=json.dumps(raw),
            prompt_tokens=100,
            cached_prompt_tokens=10,
            completion_tokens=25,
            reasoning_tokens=5,
            cost_usd_estimate=0.01,
        )

    class Compiler:
        count = 0

        async def compile(self, tex, photo):
            self.count += 1
            if self.count <= 2:
                return CompileResult(ok=False, pages=2, a4=True, pdf=PDF)
            return CompileResult(ok=True, pages=1, a4=True, pdf=PDF)

    monkeypatch.setattr(letters, "chat", fake_chat)
    app.state.cv_compiler = Compiler()
    response = post(
        http,
        app,
        "/jobs/1/letter/generate",
        kind="letter",
        language="fr",
        additional_instructions="Valoriser la collaboration.",
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["conform"] and len(seen) == 3
    assert "problems" in seen[1][0] and "Condense" in seen[2][0]
    assert all("Valoriser la collaboration." in call[0] for call in seen)
    assert all("conclusion" in call[1]["properties"] for call in seen)
    metrics = result["generation_metadata"]
    assert metrics["input_tokens"] == 300 and metrics["cached_input_tokens"] == 30
    assert metrics["output_tokens"] == 75 and metrics["reasoning_tokens"] == 15
    assert metrics["cost_usd_estimate"] == pytest.approx(0.03)
    assert metrics["candidature_cost_usd_estimate"] == pytest.approx(0.05)
    assert metrics["candidature_cost_complete"]
    compiled = post(http, app, "/jobs/1/letter/compile", tex=result["tex"], language="fr")
    assert compiled.status_code == 200
    opened = post(http, app, "/jobs/1/saved-documents", action="open", kind="letter", language="fr")
    assert opened.json()["generation_metadata"] == metrics and len(seen) == 3


def test_message_usage_and_cv_cost(env, monkeypatch):  # noqa: F811
    from cv_support import sample_content

    http, app, _ = env
    app.state.features = WebFeatures(document_storage=True)
    seen = []

    async def fake_chat(_client, _settings, _system, user, schema, **_kwargs):
        seen.append(user)
        assert set(schema["properties"]) == {"text"}
        return ChatReply(
            content='{"text":"Je souhaite rejoindre votre équipe."}',
            prompt_tokens=200,
            completion_tokens=30,
            cost_usd_estimate=0.02,
        )

    monkeypatch.setattr(letters, "chat", fake_chat)
    response = post(
        http,
        app,
        "/jobs/1/letter/generate",
        kind="message",
        language="fr",
        cv_content=sample_content().model_dump(mode="json"),
        cv_cost_usd_estimate=0.04,
        max_chars=500,
    )
    assert response.status_code == 200, response.text
    metrics = response.json()["generation_metadata"]
    assert metrics["cv_context_used"] and metrics["candidature_cost_complete"]
    assert metrics["candidature_cost_usd_estimate"] == pytest.approx(0.06)
    assert "cv_cost_usd_estimate" not in seen[0]
    opened = post(
        http, app, "/jobs/1/saved-documents", action="open", kind="message", language="fr"
    )
    assert opened.json()["generation_metadata"] == metrics
    assert len(app.state.cv_compiler.calls) == 0
