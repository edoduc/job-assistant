"""Routes du CV personnalisé : génération, recompilation et export, avec un compilateur simulé."""

import base64
import io
import json
import zipfile
from pathlib import Path

import pytest
from cv_support import EMAIL, JPEG, NAME, sample_analysis, sample_content, write_personal
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from test_semantic_ollama import candidate, search

from job_assistant.cv.compiler import CompileResult, CompilerUnavailable
from job_assistant.cv.generation import CvGenerationError
from job_assistant.domain.job import JobOffer
from job_assistant.persistence.llm_analysis import enqueue, finish
from job_assistant.persistence.models import Base, StoredJob
from job_assistant.semantic.llm_client import LlmError
from job_assistant.web import cv_routes
from job_assistant.web.app import create_app

ROOT = Path(__file__).resolve().parents[1]
PDF = b"%PDF-1.4 fake"


class FakeCompiler:
    def __init__(self, result: CompileResult | None = None) -> None:
        self.result = result or CompileResult(ok=True, pages=1, a4=True, pdf=PDF)
        self.calls: list[tuple[str, bytes | None]] = []

    async def compile(self, tex: str, photo: bytes | None) -> CompileResult:
        self.calls.append((tex, photo))
        return self.result


class MissingCompiler:
    async def compile(self, tex: str, photo: bytes | None) -> CompileResult:
        raise CompilerUnavailable("service arrêté")


@pytest.fixture
def env(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'cv.db'}")
    Base.metadata.create_all(engine)
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.demo.yaml"))
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(write_personal(tmp_path / "cfg")))
    offer = JobOffer(
        title="AI Engineer",
        company="Demo",
        description=f"Python et PyTorch. Contact : {EMAIL}",
        country_code="FR",
        remote_policy="HYBRID",
        contract_type="CDI",
        seniority="JUNIOR",
        source_id="demo",
        external_id="42",
        canonical_url="https://example.org/42",
    )
    with Session(engine) as session, session.begin():
        session.add(
            StoredJob(
                source_id="demo",
                external_id="42",
                title=offer.title,
                company=offer.company,
                canonical_url=offer.canonical_url,
                status="OPEN",
                fingerprint="a" * 64,
                payload=offer.model_dump(mode="json"),
                first_seen_at=offer.first_seen_at,
                last_seen_at=offer.last_seen_at,
                missing_successful_runs=0,
            )
        )
    app = create_app(engine=engine)
    app.state.cv_compiler = FakeCompiler()
    with TestClient(app) as http:
        yield http, app, engine
    engine.dispose()


def add_analysis(engine) -> None:
    task = enqueue(engine, 1, candidate(), search(), "qwen2.5:3b", force=True)
    finish(engine, task.id, result=sample_analysis())


@pytest.fixture
def generated(env, monkeypatch):
    """Environnement avec analyse et LLM simulé ; les contextes reçus sont conservés."""
    http, app, engine = env
    add_analysis(engine)
    seen = []

    async def fake_generate(context, language, personal, **kwargs):
        seen.append((context, language))
        trace = kwargs.get("trace")
        if trace is not None:
            trace["llm_attempts"] = trace.get("llm_attempts", 0) + 1
        return sample_content()

    monkeypatch.setattr(cv_routes, "generate_cv_content", fake_generate)
    return http, app, seen


def post(http, app, path: str, **payload):
    return http.post(path, json={"csrf_token": app.state.csrf_token, **payload})


def test_button_requires_a_successful_analysis(env) -> None:
    http, _, engine = env
    assert 'id="cv-open"' not in http.get("/jobs/1").text
    add_analysis(engine)
    page = http.get("/jobs/1").text
    assert 'id="cv-open"' in page
    assert "Français" in page and "English" in page
    for label in ("Recompiler", "Enregistrer le LaTeX", "Enregistrer le PDF", "Fermer"):
        assert label in page


def test_generate_returns_latex_and_pdf(generated) -> None:
    http, app, seen = generated
    response = post(http, app, "/jobs/1/cv/generate", language="fr")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["ok"] and data["conform"] and data["pages"] == 1 and data["a4"]
    assert data["basename"] == "CV_Jean_Dupont_Demo_ja"
    assert base64.b64decode(data["pdf_base64"]) == PDF
    assert r"\renewcommand{\cvName}{Jean Dupont}" in data["tex"]
    tex, photo = app.state.cv_compiler.calls[0]
    assert tex == data["tex"] and photo == JPEG
    assert data["has_photo"] is True
    metadata = data["generation_metadata"]
    assert metadata["prompt_version"] == "cv-v7-additional-instructions"
    assert metadata["schema_version"] == "cv-content-v6-four-projects"
    assert metadata["llm_attempts"] == 1 and metadata["repair_attempts"] == 0
    assert metadata["compile_attempts"] == 1 and metadata["one_page_a4"] is True
    assert metadata["candidature_cost_usd_estimate"] is None
    assert metadata["candidature_cost_complete"] is False
    assert len(metadata["profile_fingerprint"]) == 64
    assert len(metadata["offer_fingerprint"]) == 64
    assert len(metadata["analysis_fingerprint"]) == 64
    assert "debug_trace" not in data


def test_cv_debug_trace_is_opt_in_and_contains_pipeline_details(generated, monkeypatch) -> None:
    http, app, _ = generated
    monkeypatch.setenv("LLM_DEBUG", "1")
    response = post(http, app, "/jobs/1/cv/generate", language="fr")
    assert response.status_code == 200
    data = response.json()
    trace = data["generation_metadata"]["debug_trace"]
    assert trace["filtered_context"]["job_offer"]["title"] == "AI Engineer"
    assert trace["pipeline_steps"][0]["reason"] == "Rendu standard"
    assert trace["compilation"]["pages"] == 1 and trace["compilation"]["a4"] is True
    serialized = json.dumps(trace, ensure_ascii=False).lower()
    assert EMAIL not in serialized
    assert NAME.lower() not in serialized


def test_llm_never_receives_personal_data(generated) -> None:
    http, app, seen = generated
    assert post(http, app, "/jobs/1/cv/generate", language="en").status_code == 200
    context, language = seen[0]
    assert language == "en"
    serialized = json.dumps(context.payload, ensure_ascii=False)
    for secret in (NAME, "Dupont", EMAIL, "linkedin.com", "github.com", "photo"):
        assert secret.lower() not in serialized.lower()
    assert context.payload["job_offer"]["title"] == "AI Engineer"
    assert context.payload["job_analysis"]["technical_fit"]["matching_skills"] == ["Python"]


def test_generate_validation_and_security(generated) -> None:
    http, app, _ = generated
    assert http.post("/jobs/1/cv/generate", json={"language": "fr"}).status_code == 403
    assert http.post("/jobs/1/cv/generate", json={"csrf_token": "x"}).status_code == 403
    assert post(http, app, "/jobs/1/cv/generate", language="de").status_code == 422
    assert post(http, app, "/jobs/1/cv/generate").status_code == 422
    assert post(http, app, "/jobs/999/cv/generate", language="fr").status_code == 404
    assert http.post("/jobs/1/cv/generate", content="pas du json").status_code == 422
    assert http.post("/jobs/1/cv/generate", json=[1, 2]).status_code == 422


def test_generate_requires_an_analysis(env) -> None:
    http, app, _ = env
    response = post(http, app, "/jobs/1/cv/generate", language="fr")
    assert response.status_code == 409
    assert "analyse" in response.json()["detail"].lower()


def test_generate_requires_the_personal_file(generated, monkeypatch, tmp_path) -> None:
    http, app, _ = generated
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(tmp_path / "absent.yaml"))
    response = post(http, app, "/jobs/1/cv/generate", language="fr")
    assert response.status_code == 422
    assert "personal" in response.json()["detail"]


@pytest.mark.parametrize("error", [LlmError("Crédits épuisés"), CvGenerationError("JSON invalide")])
def test_model_failures_become_bad_gateway(generated, monkeypatch, error) -> None:
    http, app, _ = generated

    async def failing(*args, **kwargs):
        raise error

    monkeypatch.setattr(cv_routes, "generate_cv_content", failing)
    response = post(http, app, "/jobs/1/cv/generate", language="fr")
    assert response.status_code == 502
    assert str(error) in response.json()["detail"]
    assert app.state.cv_running == set()


def test_unavailable_compiler_still_returns_editable_latex(generated) -> None:
    http, app, _ = generated
    app.state.cv_compiler = MissingCompiler()
    data = post(http, app, "/jobs/1/cv/generate", language="fr").json()
    assert data["conform"] is False and data["pdf_base64"] is None
    assert "service arrêté" in data["error"]
    assert r"\begin{document}" in data["tex"]


def test_compile_uses_the_edited_latex(env) -> None:
    http, app, _ = env
    edited = "\\documentclass{article}\n% modifié par l'utilisateur\n"
    response = post(http, app, "/jobs/1/cv/compile", tex=edited)
    assert response.status_code == 200
    data = response.json()
    assert data["conform"] and base64.b64decode(data["pdf_base64"]) == PDF
    assert app.state.cv_compiler.calls == [(edited, JPEG)]


def test_compile_reports_latex_errors(env) -> None:
    http, app, _ = env
    app.state.cv_compiler = FakeCompiler(CompileResult(ok=False, errors=["cv.tex:3: erreur"]))
    data = post(http, app, "/jobs/1/cv/compile", tex="x").json()
    assert data["conform"] is False and data["pdf_base64"] is None
    assert data["errors"] == ["cv.tex:3: erreur"]


def test_compile_validation(env) -> None:
    http, app, _ = env
    assert http.post("/jobs/1/cv/compile", json={"tex": "x"}).status_code == 403
    assert post(http, app, "/jobs/1/cv/compile").status_code == 422
    assert post(http, app, "/jobs/1/cv/compile", tex="   ").status_code == 422
    assert post(http, app, "/jobs/1/cv/compile", tex=12).status_code == 422
    assert post(http, app, "/jobs/1/cv/compile", tex="x" * 200_001).status_code == 413
    assert post(http, app, "/jobs/999/cv/compile", tex="x").status_code == 404
    app.state.cv_compiler = MissingCompiler()
    assert post(http, app, "/jobs/1/cv/compile", tex="x").status_code == 503


def test_zip_contains_latex_and_photo(env) -> None:
    http, app, _ = env
    response = post(http, app, "/jobs/1/cv/zip", tex="\\documentclass{article}", language="en")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert 'filename="CV_Jean_Dupont_Demo_ja.zip"' in response.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert sorted(archive.namelist()) == ["CV_Jean_Dupont_Demo_ja.tex", "photo.jpg"]
        assert archive.read("CV_Jean_Dupont_Demo_ja.tex") == b"\\documentclass{article}"
        assert archive.read("photo.jpg") == JPEG
    assert post(http, app, "/jobs/1/cv/zip", tex="x", language="zz").status_code == 200
    assert http.post("/jobs/1/cv/zip", json={"tex": "x"}).status_code == 403


def test_safe_basename_is_ascii_only() -> None:
    offer = JobOffer(
        title="Ingénieur IA / ../../etc",
        company="Société \u00e9t\u00e9 & Cie",
        description="x",
        country_code="FR",
        remote_policy="HYBRID",
        contract_type="CDI",
        seniority="JUNIOR",
        source_id="demo",
        external_id="1",
        canonical_url="https://example.org/1",
    )
    name = cv_routes.safe_basename(7, offer, "fr")
    assert name.startswith("cv-7-") and name.endswith("-fr")
    assert name.isascii() and "/" not in name and ".." not in name and " " not in name


def test_generation_still_works_with_profile_tab_disabled(generated):
    http, app, seen = generated
    app.state.features.tabs.profile = False
    assert http.get("/profile").status_code == 404
    result = post(http, app, "/jobs/1/cv/generate", language="fr")
    assert result.status_code == 200 and result.json()["conform"]
    assert seen


@pytest.mark.parametrize(
    ("language", "label"),
    [("fr", "CV personnalisé avec Job Assistant"), ("en", "Resume tailored with Job Assistant")],
)
def test_cv_attribution_in_preview(generated, language, label) -> None:
    http, app, seen = generated
    assert 'id="cv-include-attribution"' not in http.get("/jobs/1").text
    app.state.features.cv_attribution = True
    page = http.get("/jobs/1").text
    assert 'id="cv-include-attribution"' not in page.split('id="cv-dialog"')[0]
    assert 'id="cv-include-attribution"' in page.split('id="cv-save-pdf"')[1]
    off = post(http, app, "/jobs/1/cv/generate", language=language).json()
    edited = off["tex"].replace(r"\begin{document}", "% manual edit\n" + r"\begin{document}")
    on = post(
        http,
        app,
        "/jobs/1/cv/compile",
        language=language,
        tex=edited,
        cv_content=off["cv_content"],
        include_attribution=True,
    ).json()
    assert off["conform"] and on["conform"]
    assert label not in off["tex"] and label in on["tex"]
    assert "% manual edit" in on["tex"]
    removed = post(
        http,
        app,
        "/jobs/1/cv/compile",
        language=language,
        tex=on["tex"],
        cv_content=off["cv_content"],
        include_attribution=False,
    ).json()
    assert removed["tex"] == edited
    assert len(seen) == 1
    assert "github.com/edoduc/job-assistant" not in json.dumps(seen[0][0].payload)
    assert (
        post(
            http,
            app,
            "/jobs/1/cv/compile",
            language=language,
            tex=edited,
            include_attribution="false",
        ).status_code
        == 422
    )
    app.state.features.cv_attribution = False
    assert (
        post(
            http,
            app,
            "/jobs/1/cv/compile",
            language=language,
            tex=edited,
            include_attribution=True,
        ).status_code
        == 404
    )
    assert (
        post(
            http,
            app,
            "/jobs/1/cv/generate",
            language=language,
            include_attribution=True,
        ).status_code
        == 404
    )
    assert len(seen) == 1
