"""Routes du CV personnalisé : JSON uniquement, aucune donnée personnelle journalisée ni stockée."""

import base64
import io
import logging
import re
import secrets
import unicodedata
import zipfile

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.cv.compiler import MAX_TEX_BYTES, CompilerUnavailable, default_compiler
from job_assistant.cv.generation import CvGenerationError, generate_cv_content
from job_assistant.cv.personal import PersonalData, PersonalError, load_personal
from job_assistant.cv.pipeline import CvBuild, CvCancelled, build_cv
from job_assistant.cv.privacy import PrivacyError, build_context
from job_assistant.domain.job import JobOffer
from job_assistant.persistence.llm_analysis import latest_for_job
from job_assistant.persistence.models import StoredJob
from job_assistant.semantic.llm_client import LlmError
from job_assistant.semantic.settings import load_settings

LOG = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}


class _UnavailableCompiler:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def compile(self, tex: str, photo: bytes | None):
        raise CompilerUnavailable(self.reason)


def safe_basename(job_id: int, offer: JobOffer, language: str) -> str:
    """Nom de fichier ASCII sûr, propre à l'offre et à la langue."""
    raw = f"{offer.company} {offer.title}"
    ascii_text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:40].strip("-")
    return f"cv-{job_id}-{slug or 'offre'}-{language}"


def _serialize(build: CvBuild, basename: str, personal: PersonalData) -> dict:
    result = build.result
    return {
        "ok": build.conform,
        "conform": build.conform,
        "error": build.error,
        "tex": build.tex,
        "language": build.language,
        "density": build.density,
        "basename": basename,
        "steps": build.steps,
        "has_photo": personal.photo is not None,
        "notices": personal.warnings,
        **_result_fields(result),
    }


def _result_fields(result) -> dict:
    if result is None:
        return {
            "pages": 0,
            "a4": False,
            "errors": [],
            "warnings": [],
            "log": "",
            "pdf_base64": None,
        }
    return {
        "pages": result.pages,
        "a4": result.a4,
        "errors": result.errors,
        "warnings": result.warnings,
        "log": result.log_excerpt,
        "pdf_base64": base64.b64encode(result.pdf).decode() if result.pdf else None,
    }


def install_cv_routes(app: FastAPI, engine: Engine, profile) -> None:
    app.state.cv_running = set()

    def csrf(value: object) -> None:
        if not isinstance(value, str) or not secrets.compare_digest(value, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")

    async def read_json(request: Request) -> dict:
        try:
            payload = await request.json()
        except ValueError:
            raise HTTPException(status_code=422, detail="Requête invalide") from None
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Requête invalide")
        csrf(payload.get("csrf_token"))
        return payload

    def compiler():
        override = getattr(app.state, "cv_compiler", None)
        if override is not None:
            return override
        try:
            return default_compiler()
        except CompilerUnavailable as error:
            return _UnavailableCompiler(str(error))

    def load_job(job_id: int) -> JobOffer:
        with Session(engine) as session:
            stored = session.get(StoredJob, job_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            return JobOffer.model_validate(stored.payload)

    def photo_or_none() -> bytes | None:
        try:
            return load_personal().photo
        except PersonalError:
            return None

    def tex_from(payload: dict) -> str:
        tex = payload.get("tex")
        if not isinstance(tex, str) or not tex.strip():
            raise HTTPException(status_code=422, detail="Code LaTeX manquant")
        if len(tex.encode("utf-8")) > MAX_TEX_BYTES:
            raise HTTPException(status_code=413, detail="Code LaTeX trop volumineux (200 Ko max)")
        return tex

    @app.post("/jobs/{job_id}/cv/generate")
    async def generate_cv(job_id: int, request: Request):
        payload = await read_json(request)
        language = payload.get("language")
        if language not in ("fr", "en"):
            raise HTTPException(status_code=422, detail="Choisir la langue du CV (fr ou en)")
        offer = load_job(job_id)
        success, _ = latest_for_job(engine, job_id)
        analysis = success.result if success else None
        if not analysis or not analysis.get("technical_fit"):
            raise HTTPException(
                status_code=409,
                detail="Une analyse réussie au format actuel est requise : relance l'analyse.",
            )
        if job_id in app.state.cv_running:
            raise HTTPException(status_code=409, detail="Une génération est déjà en cours")
        app.state.cv_running.add(job_id)
        try:
            try:
                personal = load_personal()
            except PersonalError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            try:
                context = build_context(profile(), offer, analysis, personal, language)
            except PrivacyError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            settings = load_settings().llm
            content = await generate_cv_content(context, language, personal, settings=settings)

            async def shorter(previous):
                return await generate_cv_content(
                    context,
                    language,
                    personal,
                    settings=settings,
                    density="shorter",
                    previous=previous,
                )

            build = await build_cv(
                content,
                personal,
                language,
                compiler(),
                shorten=shorter,
                cancelled=request.is_disconnected,
            )
        except CvCancelled:
            raise HTTPException(status_code=499, detail="Génération interrompue") from None
        except (CvGenerationError, LlmError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
        except httpx.HTTPError:
            raise HTTPException(
                status_code=502, detail="Le service du modèle LLM est inaccessible"
            ) from None
        finally:
            app.state.cv_running.discard(job_id)
        LOG.info("CV %s généré pour l'annonce %s : %s", language, job_id, build.steps)
        return JSONResponse(
            _serialize(build, safe_basename(job_id, offer, language), personal), headers=_NO_STORE
        )

    @app.post("/jobs/{job_id}/cv/compile")
    async def compile_cv(job_id: int, request: Request):
        payload = await read_json(request)
        tex = tex_from(payload)
        load_job(job_id)
        try:
            result = await compiler().compile(tex, photo_or_none())
        except CompilerUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        return JSONResponse(
            {"ok": result.ok, "conform": result.ok, "density": None, **_result_fields(result)},
            headers=_NO_STORE,
        )

    @app.post("/jobs/{job_id}/cv/zip")
    async def zip_cv(job_id: int, request: Request):
        payload = await read_json(request)
        tex = tex_from(payload)
        language = payload.get("language") if payload.get("language") in ("fr", "en") else "fr"
        base = safe_basename(job_id, load_job(job_id), language)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(f"{base}.tex", tex)
            photo = photo_or_none()
            if photo is not None:
                archive.writestr("photo.jpg", photo)
        return Response(
            buffer.getvalue(),
            media_type="application/zip",
            headers={**_NO_STORE, "Content-Disposition": f'attachment; filename="{base}.zip"'},
        )
