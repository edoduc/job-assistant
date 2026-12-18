"""Conservation privée des documents, sans fournisseur LLM réel."""

import base64
import json

import pytest
from fastapi.testclient import TestClient
from test_cv_routes import PDF, env, generated, post  # noqa: F401

from job_assistant.cover_letter.generation import LetterContent, MessageContent
from job_assistant.cv.compiler import CompileResult
from job_assistant.semantic.settings import LlmSettings, TaskSettings, save_settings
from job_assistant.web import document_routes
from job_assistant.web.app import create_app
from job_assistant.web.features import WebFeatures
from job_assistant.web.saved_documents import DocumentStore


@pytest.fixture
def storage(generated, tmp_path, monkeypatch):  # noqa: F811
    http, app, seen = generated
    root = tmp_path / "private-docs"
    monkeypatch.setenv("APPLICATION_DOCUMENTS_DIR", str(root))
    app.state.document_store = DocumentStore(root)
    app.state.features = WebFeatures(document_storage=True)
    return http, app, seen, root


def doc(http, app, action="list", job_id=1, **fields):
    return post(http, app, f"/jobs/{job_id}/saved-documents", action=action, **fields)


def test_persistence_reload_language_and_recompile(storage):
    http, app, seen, root = storage
    fr = post(http, app, "/jobs/1/cv/generate", language="fr").json()
    en = post(http, app, "/jobs/1/cv/generate", language="en").json()
    assert fr["conform"] and en["conform"]
    assert len(list(root.glob("*.json"))) == 2
    assert "Documents de candidature" in http.get("/jobs/1").text
    restarted = create_app(engine=app.state.engine)
    restarted.state.features = app.state.features
    with TestClient(restarted) as client:
        opened = doc(client, restarted, "open", kind="cv", language="fr").json()
        assert opened["tex"] == fr["tex"]
        assert opened["cv_content"] == fr["cv_content"]
        assert base64.b64decode(opened["pdf_base64"]) == PDF
        assert client.get(opened["preview_url"]).content == PDF
        assert len(seen) == 2
    edited = fr["tex"] + "\n% edited"
    result = post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex=edited,
        cv_content=fr["cv_content"],
    )
    assert result.json()["conform"]
    reopened = doc(http, app, "open", kind="cv", language="fr").json()
    assert reopened["tex"] == edited
    assert reopened["cv_content"] == fr["cv_content"]
    assert reopened["generation_metadata"] == fr["generation_metadata"]
    assert len(list(root.glob("*.json"))) == 2
    assert doc(http, app, "open", kind="cv", language="en").json()["tex"] == en["tex"]
    app.state.cv_compiler.result = CompileResult(ok=False, errors=["Erreur LaTeX"])
    assert not post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex="bad",
    ).json()["conform"]
    assert doc(http, app, "open", kind="cv", language="fr").json()["tex"] == edited
    for path in root.glob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        assert "preview_url" not in record and "log" not in record
        assert "debug_trace" not in record["generation_metadata"]
        assert http.get(f"/static/{path.name}").status_code == 404


def test_letters_messages_use_saved_cv(storage, monkeypatch):
    http, app, seen, root = storage
    fr = post(http, app, "/jobs/1/cv/generate", language="fr").json()
    post(http, app, "/jobs/1/cv/generate", language="en")
    contexts = []

    async def fake(payload, personal, settings, *, kind, **kwargs):
        contexts.append(payload)
        if kind == "letter":
            return LetterContent(paragraphs=["Une phrase de test."] * 4)
        return MessageContent(text="Je souhaite contribuer à votre équipe.")

    monkeypatch.setattr(document_routes, "generate_letter_content", fake)
    letter = post(http, app, "/jobs/1/letter/generate", language="fr", kind="letter").json()
    assert letter["conform"] and letter["generation_metadata"]["cv_context_used"]
    assert contexts[-1]["previous_cv_content"] == fr["cv_content"]
    assert "Jean Dupont" not in json.dumps(contexts[-1], ensure_ascii=False)
    message = post(
        http,
        app,
        "/jobs/1/letter/generate",
        language="en",
        kind="message",
        max_chars=500,
    ).json()
    assert len(list(root.glob("*.json"))) == 4
    text = message["text"] + "\nThank you."
    assert (
        doc(
            http,
            app,
            "save-message",
            kind="message",
            language="en",
            text=text,
        ).status_code
        == 200
    )
    assert doc(http, app, "open", kind="message", language="en").json()["text"] == text
    assert (
        doc(
            http,
            app,
            "save-message",
            kind="message",
            language="en",
            text="x" * 501,
        ).status_code
        == 422
    )
    assert len(contexts) == 2 and len(seen) == 2
    edited = letter["tex"] + "\n% changed"
    assert post(http, app, "/jobs/1/letter/compile", language="fr", tex=edited).json()["conform"]
    opened = doc(http, app, "open", kind="letter", language="fr").json()
    assert opened["tex"] == edited and base64.b64decode(opened["pdf_base64"]) == PDF
    assert doc(http, app, "delete", kind="letter", language="fr").status_code == 200
    assert doc(http, app, "open", kind="letter", language="fr").status_code == 404
    assert len(doc(http, app).json()["documents"]) == 3


def test_security_and_cleanup(storage):
    http, app, _, root = storage
    post(http, app, "/jobs/1/cv/generate", language="fr")
    assert http.post("/jobs/1/saved-documents", json={}).status_code == 403
    assert doc(http, app, job_id=999).status_code == 404
    assert doc(http, app, "open", kind="../../config", language="fr").status_code == 422
    response = http.post(
        "/jobs/1/delete",
        data={"csrf_token": app.state.csrf_token, "confirm_delete": "yes"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert not list(root.glob("*.json"))
    assert doc(http, app).status_code == 404


def test_opt_in_and_io_failure(generated, tmp_path, monkeypatch):  # noqa: F811
    http, app, _ = generated
    root = tmp_path / "docs"
    app.state.document_store = DocumentStore(root)
    assert post(http, app, "/jobs/1/cv/generate", language="fr").json()["conform"]
    assert not root.exists()
    assert doc(http, app).status_code == 404
    app.state.features = WebFeatures(document_storage=True)

    def fail(*args):
        raise OSError("test")

    monkeypatch.setattr(app.state.document_store, "put", fail)
    result = post(http, app, "/jobs/1/cv/generate", language="fr").json()
    assert result["conform"] and result["storage_warning"]
    assert base64.b64decode(result["pdf_base64"]) == PDF


def test_metadata_switch_is_independent(storage):
    http, app, _, _ = storage
    save_settings(
        LlmSettings(
            analysis=TaskSettings(model="openai:gpt-6.1-terra"),
            cv=TaskSettings(model="openai:gpt-6-luna"),
        )
    )
    app.state.features = WebFeatures(llm_metadata=False, prompt_editor=True)
    page = http.get("/jobs/1").text
    assert "Modèle :" not in page and "openai:gpt-6-luna" not in page
    assert 'id="analysis-context"' not in page and 'id="analysis-prompt-open"' in page
    assert 'data-llm-metadata="false"' in page
    assert "Compatibilité technique" in page
    profile = http.get("/profile").text
    assert "Modèle LLM :" not in profile and 'id="profile-llm-model"' not in profile


def test_saved_cv_retains_attribution_and_recompile(storage):
    http, app, seen, _ = storage
    app.state.features.cv_attribution = True
    created = post(http, app, "/jobs/1/cv/generate", language="fr").json()
    assert created["conform"] and "CV personnalisé avec Job Assistant" not in created["tex"]
    opened = doc(http, app, "open", kind="cv", language="fr").json()
    edited = opened["tex"] + "\n% edited"
    enabled = post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex=edited,
        cv_content=opened["cv_content"],
        include_attribution=True,
    ).json()
    assert enabled["conform"] and "CV personnalisé avec Job Assistant" in enabled["tex"]
    opened = doc(http, app, "open", kind="cv", language="fr").json()
    assert opened["tex"] == enabled["tex"] and opened["cv_content"] == created["cv_content"]
    compiler = app.state.cv_compiler
    original = compiler.result
    compiler.result = CompileResult(ok=False, pages=2, a4=True, pdf=PDF)
    failed = post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex=opened["tex"],
        cv_content=opened["cv_content"],
        include_attribution=False,
    ).json()
    assert not failed["conform"]
    assert doc(http, app, "open", kind="cv", language="fr").json()["tex"] == enabled["tex"]
    compiler.result = original
    disabled = post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex=opened["tex"],
        cv_content=opened["cv_content"],
        include_attribution=False,
    ).json()
    assert disabled["tex"] == edited
    assert doc(http, app, "open", kind="cv", language="fr").json()["tex"] == edited
    assert len(seen) == 1
    # La désactivation globale ne retire pas rétroactivement une mention enregistrée.
    legacy = enabled["tex"]
    assert post(
        http,
        app,
        "/jobs/1/cv/compile",
        language="fr",
        tex=legacy,
        cv_content=opened["cv_content"],
    ).json()["conform"]
    app.state.features.cv_attribution = False
    assert 'id="cv-include-attribution"' not in http.get("/jobs/1").text
    assert doc(http, app, "open", kind="cv", language="fr").json()["tex"] == legacy
