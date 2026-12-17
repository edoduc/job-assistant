"""Routes du CV personnalisé : génération, conservation optionnelle et export des documents."""

import base64
import io
import logging
import os
import re
import secrets
import time
import unicodedata
import zipfile
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.cv.compiler import MAX_TEX_BYTES, CompilerUnavailable, default_compiler
from job_assistant.cv.generation import CvGenerationError, generate_cv_content
from job_assistant.cv.instructions import INSTRUCTIONS_KEY, validate_instructions
from job_assistant.cv.latex import RenderError, set_cv_attribution
from job_assistant.cv.personal import PersonalData, PersonalError, load_personal
from job_assistant.cv.pipeline import CvBuild, CvCancelled, build_cv
from job_assistant.cv.privacy import (
    PrivacyError,
    build_context,
    find_private_data,
    sanitize_text,
    sanitize_value,
)
from job_assistant.cv.prompts import CV_SYSTEM
from job_assistant.cv.schema import CvContent
from job_assistant.cv.versions import CV_PROMPT_VERSION, CV_SCHEMA_VERSION
from job_assistant.domain.job import JobOffer
from job_assistant.persistence.llm_analysis import digest, latest_for_job
from job_assistant.persistence.models import StoredJob
from job_assistant.semantic.document_prompts import validate_overrides
from job_assistant.semantic.llm_client import LlmError
from job_assistant.semantic.settings import load_settings, provider_of
from job_assistant.web.pdf_preview import install_pdf_preview, preview_fields
from job_assistant.web.saved_documents import persist_result

LOG = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}


class _UnavailableCompiler:
    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def compile(self, tex: str, photo: bytes | None):
        raise CompilerUnavailable(self.reason)


def safe_basename(job_id: int, offer: JobOffer, language: str) -> str:
    """Ancien format conservé pour les messages au recruteur."""
    raw = f"{offer.company} {offer.title}"
    ascii_text = unicodedata.normalize("NFKD", raw).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")[:40].strip("-")
    return f"cv-{job_id}-{slug or 'offre'}-{language}"


def document_basename(name: str, company: str, *, letter: bool = False) -> str:
    """Nom d'export sûr pour Windows et les archives ZIP, construit localement."""

    def component(value: str, limit: int, fallback: str) -> str:
        ascii_text = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
        return re.sub(r"[^A-Za-z0-9]+", "_", ascii_text).strip("_")[:limit].rstrip("_") or fallback

    prefix = "Lettre_motivation" if letter else "CV"
    return f"{prefix}_{component(name, 120, 'Candidat')}_{component(company, 90, 'Entreprise')}_ja"


def _serialize(
    build: CvBuild, basename: str, personal: PersonalData, metadata: dict | None = None
) -> dict:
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
        "generation_metadata": metadata or {},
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
            "overfull_vbox_pt": 0.0,
        }
    return {
        "pages": result.pages,
        "a4": result.a4,
        "errors": result.errors,
        "warnings": result.warnings,
        "log": result.log_excerpt,
        "overfull_vbox_pt": result.overfull_vbox_pt,
        "pdf_base64": base64.b64encode(result.pdf).decode() if result.pdf else None,
    }


def install_cv_routes(app: FastAPI, engine: Engine, profile) -> None:
    app.state.cv_running = set()
    install_pdf_preview(app)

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
        include_attribution = payload.get("include_attribution", False)
        if not isinstance(include_attribution, bool):
            raise HTTPException(status_code=422, detail="Choix de mention du CV invalide")
        if include_attribution and not app.state.features.cv_attribution:
            raise HTTPException(status_code=404, detail="Mention Job Assistant désactivée")
        generation_started_at = datetime.now(UTC)
        generation_started = time.perf_counter()
        debug_enabled = os.getenv("LLM_DEBUG", "0").strip() == "1"
        debug_steps: list[dict] = []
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
                candidate = profile()
                context = build_context(candidate, offer, analysis, personal, language)
            except PrivacyError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            try:
                instructions = validate_instructions(payload.get(INSTRUCTIONS_KEY, ""), personal)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            if instructions:
                context.payload[INSTRUCTIONS_KEY] = instructions
            try:
                overrides = validate_overrides("cv", payload.get("prompts"), personal)
            except (ValueError, PrivacyError):
                raise HTTPException(status_code=422, detail="Prompts invalides") from None
            if overrides and not app.state.features.prompt_editor:
                raise HTTPException(status_code=404, detail="Éditeur de prompts désactivé")
            settings = load_settings().for_task("cv")
            prompt_kwargs = {"prompt_overrides": overrides} if overrides else {}
            generation_trace: dict[str, object] = {}
            content = await generate_cv_content(
                context,
                language,
                personal,
                settings=settings,
                trace=generation_trace,
                **prompt_kwargs,
            )

            async def shorter(previous):
                return await generate_cv_content(
                    context,
                    language,
                    personal,
                    settings=settings,
                    density="shorter",
                    previous=previous,
                    trace=generation_trace,
                    **prompt_kwargs,
                )

            async def fuller(previous):
                return await generate_cv_content(
                    context,
                    language,
                    personal,
                    settings=settings,
                    density="fuller",
                    previous=previous,
                    trace=generation_trace,
                    **prompt_kwargs,
                )

            protected_bullets = {
                ref_id: reference.protected_facts
                for ref_id, reference in context.refs.items()
                if reference.kind == "experience" and reference.protected_facts
            }
            build = await build_cv(
                content,
                personal,
                language,
                compiler(),
                shorten=shorter,
                expand=fuller,
                cancelled=request.is_disconnected,
                protected_bullets=protected_bullets,
                debug_steps=debug_steps if debug_enabled else None,
                include_attribution=include_attribution,
            )
        except CvCancelled:
            raise HTTPException(status_code=499, detail="Génération interrompue") from None
        except (CvGenerationError, LlmError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
        except RenderError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        except httpx.HTTPError:
            raise HTTPException(
                status_code=502, detail="Le service du modèle LLM est inaccessible"
            ) from None
        finally:
            app.state.cv_running.discard(job_id)
        LOG.info("CV %s généré pour l'annonce %s : %s", language, job_id, build.steps)
        llm_calls = generation_trace.get("llm_calls", [])
        if not isinstance(llm_calls, list):
            llm_calls = []

        def metric_total(key: str):
            values = [
                call.get(key)
                for call in llm_calls
                if isinstance(call, dict) and isinstance(call.get(key), (int, float))
            ]
            return sum(values) if values else None

        cv_cost = metric_total("cost_usd_estimate")
        cv_cost_complete = bool(llm_calls) and all(
            isinstance(call, dict) and isinstance(call.get("cost_usd_estimate"), (int, float))
            for call in llm_calls
        )
        analysis_cost = (analysis.get("analysis_metadata") or {}).get("cost_usd_estimate")
        known_costs = [
            value for value in (analysis_cost, cv_cost) if isinstance(value, (int, float))
        ]
        metadata = {
            "job_id": job_id,
            "analysis_id": success.id,
            "model": settings.model,
            "prompt_version": CV_PROMPT_VERSION,
            "schema_version": CV_SCHEMA_VERSION,
            "prompt_fingerprint": digest({"system": CV_SYSTEM, "overrides": overrides})
            if overrides
            else digest(CV_SYSTEM),
            "generated_at": generation_started_at.isoformat(),
            "generation_seconds": round(time.perf_counter() - generation_started, 1),
            "llm_attempts": generation_trace.get("llm_attempts", 0),
            "api_attempts": generation_trace.get("api_attempts", 0),
            "repair_attempts": generation_trace.get("repair_attempts", 0),
            "compile_attempts": sum(
                not step.startswith("Compilation impossible") for step in build.steps
            ),
            "profile_fingerprint": digest(context.payload["candidate_profile"]),
            "generalist_reference_used": "generalist_cv_reference" in context.payload,
            "generalist_reference_fingerprint": (
                digest(context.payload["generalist_cv_reference"])
                if "generalist_cv_reference" in context.payload
                else None
            ),
            "offer_fingerprint": digest(context.payload["job_offer"]),
            "analysis_fingerprint": digest(context.payload["job_analysis"]),
            "provider": provider_of(settings.model),
            "reasoning_effort": settings.reasoning_effort
            if provider_of(settings.model) == "openai"
            else None,
            "input_tokens": metric_total("prompt_tokens"),
            "cached_input_tokens": metric_total("cached_prompt_tokens"),
            "output_tokens": metric_total("output_tokens"),
            "reasoning_tokens": metric_total("reasoning_tokens"),
            "cost_usd_estimate": cv_cost,
            "cost_complete": cv_cost_complete,
            "analysis_cost_usd_estimate": analysis_cost,
            "candidature_cost_usd_estimate": sum(known_costs) if known_costs else None,
            "candidature_cost_complete": cv_cost_complete and len(known_costs) == 2,
            "content_validation": "passed",
            "privacy_validation": "passed",
            "one_page_a4": build.conform,
            "remaining_vertical_pt": build.result.remaining_vertical_pt if build.result else None,
        }
        if debug_enabled:
            compiler_result = build.result
            compile_log = compiler_result.log_excerpt if compiler_result else ""
            if compile_log:
                if find_private_data(compile_log, personal):
                    compile_log = "[masqué : donnée personnelle détectée dans le journal]"
                else:
                    compile_log = sanitize_text(compile_log, personal)[0]
            safe_content, _ = sanitize_value(build.content.model_dump(mode="json"), personal)
            errors = compiler_result.errors if compiler_result else []
            warnings = compiler_result.warnings if compiler_result else []
            safe_errors = [sanitize_text(item, personal)[0] for item in errors]
            safe_warnings = [sanitize_text(item, personal)[0] for item in warnings]
            metadata["debug_trace"] = {
                "filtered_context": context.payload,
                "llm_calls": generation_trace.get("debug_calls", []),
                "optional_selection_reasons": generation_trace.get(
                    "optional_selection_reasons", {}
                ),
                "parsed_and_normalized_json": generation_trace.get("normalized_json"),
                "final_content": safe_content,
                "pipeline_steps": debug_steps,
                "compilation": {
                    "pages": compiler_result.pages if compiler_result else 0,
                    "a4": compiler_result.a4 if compiler_result else False,
                    "remaining_vertical_pt": (
                        compiler_result.remaining_vertical_pt if compiler_result else None
                    ),
                    "errors": safe_errors,
                    "warnings": safe_warnings,
                    "log_excerpt": compile_log,
                },
            }
        basename = document_basename(personal.config.name, offer.company)
        result = {
            **_serialize(build, basename, personal, metadata),
            **preview_fields(app, build.result, basename),
            "cv_content": sanitize_value(build.content.model_dump(mode="json"), personal)[0],
            INSTRUCTIONS_KEY: instructions,
        }
        return JSONResponse(persist_result(app, job_id, "cv", language, result), headers=_NO_STORE)

    @app.post("/jobs/{job_id}/cv/compile")
    async def compile_cv(job_id: int, request: Request):
        payload = await read_json(request)
        tex = tex_from(payload)
        offer = load_job(job_id)
        language = payload.get("language")
        if "include_attribution" in payload:
            enabled = payload["include_attribution"]
            if not app.state.features.cv_attribution:
                raise HTTPException(status_code=404, detail="Mention Job Assistant désactivée")
            if not isinstance(enabled, bool) or language not in ("fr", "en"):
                raise HTTPException(status_code=422, detail="Choix de mention du CV invalide")
            try:
                personal = load_personal(include_photo=False)
                tex = set_cv_attribution(tex, personal, language, enabled)
            except (PersonalError, RenderError) as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
            if len(tex.encode("utf-8")) > MAX_TEX_BYTES:
                raise HTTPException(
                    status_code=413, detail="Code LaTeX trop volumineux (200 Ko max)"
                )
        try:
            result = await compiler().compile(tex, photo_or_none())
        except CompilerUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        try:
            name = load_personal(include_photo=False).config.name
        except PersonalError:
            name = "Candidat"
        basename = document_basename(name, offer.company)
        response = {
            "ok": result.ok,
            "conform": result.ok,
            "density": None,
            "basename": basename,
            **_result_fields(result),
            **preview_fields(app, result, basename),
        }
        if "include_attribution" in payload:
            response["tex"] = tex
        if language in ("fr", "en") and app.state.features.document_storage:
            cv_content = payload.get("cv_content")
            cleaned = None
            if cv_content is not None:
                try:
                    content = CvContent.model_validate(cv_content)
                    personal = load_personal(include_photo=False)
                    cleaned, _ = sanitize_value(content.model_dump(mode="json"), personal)
                except (ValidationError, PersonalError, PrivacyError):
                    raise HTTPException(status_code=422, detail="Contexte CV invalide") from None
            record = {**response, "tex": tex, "cv_content": cleaned}
            if INSTRUCTIONS_KEY in payload:
                try:
                    record[INSTRUCTIONS_KEY] = validate_instructions(
                        payload[INSTRUCTIONS_KEY], load_personal(include_photo=False)
                    )
                except (ValueError, PersonalError) as error:
                    raise HTTPException(status_code=422, detail=str(error)) from None
            response = persist_result(app, job_id, "cv", language, record)
        return JSONResponse(response, headers=_NO_STORE)

    @app.post("/jobs/{job_id}/cv/zip")
    async def zip_cv(job_id: int, request: Request):
        payload = await read_json(request)
        tex = tex_from(payload)
        offer = load_job(job_id)
        try:
            name = load_personal(include_photo=False).config.name
        except PersonalError:
            name = "Candidat"
        base = document_basename(name, offer.company)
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
