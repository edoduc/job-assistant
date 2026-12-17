"""Prompts et compteurs des documents, génération et compilation des lettres."""

import json
import math
import secrets

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy.orm import Session

from job_assistant.cover_letter.generation import (
    LetterError,
    MessageLimitError,
    format_message,
    generate_letter_content,
    letter_context,
    output_schema,
)
from job_assistant.cover_letter.pipeline import build_letter
from job_assistant.cv.compiler import MAX_TEX_BYTES, CompilerUnavailable, default_compiler
from job_assistant.cv.instructions import INSTRUCTIONS_KEY, validate_instructions
from job_assistant.cv.latex import RenderError
from job_assistant.cv.personal import PersonalError, load_personal
from job_assistant.cv.pipeline import CvCancelled
from job_assistant.cv.privacy import PrivacyError, build_context
from job_assistant.cv.schema import CvGeneration
from job_assistant.domain.job import JobOffer
from job_assistant.persistence.llm_analysis import latest_for_job
from job_assistant.persistence.models import StoredJob
from job_assistant.semantic.document_prompts import (
    prompt_defaults,
    render_prompt,
    validate_overrides,
)
from job_assistant.semantic.llm_client import LlmError
from job_assistant.semantic.settings import load_settings, provider_of
from job_assistant.semantic.token_count import count_chat_tokens, count_many
from job_assistant.web.cv_routes import (
    _result_fields,
    _UnavailableCompiler,
    document_basename,
    safe_basename,
)
from job_assistant.web.pdf_preview import preview_fields
from job_assistant.web.saved_documents import latest_cv, persist_result

_NO_STORE = {"Cache-Control": "no-store"}


def _known_cost(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _usage_metadata(replies, analysis, cv_used, cv_cost, cv_cost_complete=True):
    """Estimations de cette génération (y compris les révisions), pas une facture."""

    def total(attr):
        values = [getattr(reply, attr, None) for reply in replies]
        known = [
            value for value in values if isinstance(value, int) and not isinstance(value, bool)
        ]
        return sum(known) if known else None

    costs = [_known_cost(getattr(reply, "cost_usd_estimate", None)) for reply in replies]
    known_costs = [value for value in costs if value is not None]
    cost = sum(known_costs) if known_costs else None
    cost_complete = bool(costs) and len(known_costs) == len(costs)
    analysis_cost = _known_cost((analysis.get("analysis_metadata") or {}).get("cost_usd_estimate"))
    components = [cost]
    if analysis:
        components.append(analysis_cost)
    if cv_used:
        components.append(cv_cost)
    known = [value for value in components if value is not None]
    return {
        "input_tokens": total("prompt_tokens"),
        "cached_input_tokens": total("cached_prompt_tokens"),
        "output_tokens": total("completion_tokens"),
        "reasoning_tokens": total("reasoning_tokens"),
        "cost_usd_estimate": cost,
        "cost_complete": cost_complete,
        "analysis_cost_usd_estimate": analysis_cost,
        "cv_cost_usd_estimate": cv_cost if cv_used else None,
        "candidature_cost_usd_estimate": sum(known) if known else None,
        "candidature_cost_complete": (
            cost_complete
            and (not cv_used or cv_cost_complete)
            and all(value is not None for value in components)
        ),
    }


def install_document_routes(app: FastAPI, engine, profile) -> None:
    running: set[int] = set()

    def load(job_id):
        with Session(engine) as session:
            stored = session.get(StoredJob, job_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            offer = JobOffer.model_validate(stored.payload)
        success, _ = latest_for_job(engine, job_id)
        return offer, (success.result or {}) if success else {}

    async def read(request):
        try:
            value = await request.json()
        except ValueError:
            raise HTTPException(status_code=422, detail="Requête invalide") from None
        if not isinstance(value, dict):
            raise HTTPException(status_code=422, detail="Requête invalide")
        csrf = value.get("csrf_token")
        if not isinstance(csrf, str) or not secrets.compare_digest(csrf, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton invalide")
        return value

    def context(job_id, task, data):
        language = data.get("language", "fr")
        kind = data.get("kind", "letter")
        if language not in ("fr", "en") or kind not in ("letter", "message"):
            raise HTTPException(status_code=422, detail="Langue ou format invalide")
        offer, analysis = load(job_id)
        if task == "cv" and not (analysis or {}).get("technical_fit"):
            raise HTTPException(status_code=409, detail="Une analyse réussie est requise")
        personal = load_personal(include_photo=False)
        candidate = profile()
        if task == "cv":
            payload = build_context(candidate, offer, analysis, personal, language).payload
            payload = {**payload, "density_request": "standard"}
        else:
            cv = data.get("cv_content")
            if cv is None:
                saved_cv = latest_cv(app, job_id, language)
                cv = saved_cv.get("cv_content") if saved_cv else None
            if cv is not None and len(json.dumps(cv, ensure_ascii=False)) > 100000:
                raise ValueError("Contenu CV trop volumineux")
            try:
                payload = letter_context(
                    candidate,
                    offer,
                    analysis,
                    personal,
                    language,
                    kind,
                    cv,
                    max_chars=data.get("max_chars"),
                )
            except MessageLimitError as error:
                raise HTTPException(status_code=422, detail=str(error)) from None
        try:
            instructions = validate_instructions(data.get(INSTRUCTIONS_KEY, ""), personal)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        if instructions:
            payload[INSTRUCTIONS_KEY] = instructions
        overrides = validate_overrides(task, data.get("prompts"), personal)
        if overrides and not app.state.features.prompt_editor:
            raise HTTPException(status_code=404, detail="Éditeur de prompts désactivé")
        return offer, analysis, personal, payload, overrides

    def prepared(job_id, task, data):
        try:
            return context(job_id, task, data)
        except (ValueError, ValidationError, PersonalError, PrivacyError):
            raise HTTPException(status_code=422, detail="Contexte ou prompts invalides") from None

    def allowed_task(task):
        if task not in ("cv", "letter"):
            raise HTTPException(status_code=404, detail="Tâche inconnue")

    @app.post("/jobs/{job_id}/documents/{task}/prompts")
    async def prompts(job_id: int, task: str, request: Request):
        allowed_task(task)
        if not app.state.features.prompt_editor:
            raise HTTPException(status_code=404, detail="Éditeur de prompts désactivé")
        data = await read(request)
        _, _, _, payload, overrides = prepared(job_id, task, data)
        defaults = prompt_defaults(task)
        step = "standard" if task == "cv" else data.get("kind", "letter")
        system, user = render_prompt(task, step, payload, overrides)
        return JSONResponse(
            {
                "defaults": defaults,
                "preview": {"system": system, "user": user},
                "step": step,
            },
            headers=_NO_STORE,
        )

    @app.post("/jobs/{job_id}/documents/{task}/tokens")
    async def tokens(job_id: int, task: str, request: Request):
        allowed_task(task)
        if not app.state.features.token_counter:
            raise HTTPException(status_code=404, detail="Compteur désactivé")
        data = await read(request)
        settings = load_settings().for_task(task)
        if provider_of(settings.model) != "ollama":
            return JSONResponse({"unavailable": "Tokenizer indisponible"}, headers=_NO_STORE)
        _, _, _, payload, overrides = prepared(job_id, task, data)
        kind = data.get("kind", "letter")
        step = "standard" if task == "cv" else kind
        schema = CvGeneration if task == "cv" else output_schema(kind)
        system, user = render_prompt(task, step, payload, overrides)
        counts = {"Profil": None, "Annonce": None, "Instructions": None}
        total = None
        try:
            counts.update(
                await count_many(
                    {
                        "Profil": json.dumps(
                            payload["candidate_profile"], ensure_ascii=False, indent=2
                        ),
                        "Annonce": json.dumps(payload["job_offer"], ensure_ascii=False, indent=2),
                    },
                    settings,
                )
            )
            total = await count_chat_tokens(system, user, settings, schema.model_json_schema())
            if total is not None and all(
                isinstance(counts[key], int) for key in ("Profil", "Annonce")
            ):
                residual = total - counts["Profil"] - counts["Annonce"]
                counts["Instructions"] = residual if residual >= 0 else None
        except Exception:
            total = None
        return JSONResponse(
            {
                "model": settings.model,
                "max": settings.num_ctx,
                "parts": counts,
                "prompt_total": total,
                "reserved": settings.num_predict,
            },
            headers=_NO_STORE,
        )

    @app.post("/jobs/{job_id}/letter/generate")
    async def generate(job_id: int, request: Request):
        data = await read(request)
        offer, analysis, personal, payload, overrides = prepared(job_id, "letter", data)
        language, kind = data.get("language", "fr"), data.get("kind", "letter")
        if job_id in running:
            raise HTTPException(status_code=409, detail="Une génération est déjà en cours")
        running.add(job_id)
        try:
            settings = load_settings().for_task("letter")
            usage = []
            cv_used = "previous_cv_content" in payload
            cv_cost = None
            cv_cost_complete = True
            if cv_used:
                # Coût du CV affiché dans la page, ou du CV effectivement récupéré sur disque.
                # Il s'agit uniquement d'une estimation d'affichage, jamais d'un contexte LLM.
                if data.get("cv_content") is not None:
                    cv_cost = _known_cost(data.get("cv_cost_usd_estimate"))
                    cv_cost_complete = data.get("cv_cost_complete") is not False
                if cv_cost is None:
                    try:
                        saved_cv = latest_cv(app, job_id, language)
                    except HTTPException:
                        # Une statistique indisponible ne doit pas bloquer la génération.
                        saved_cv = None
                    if saved_cv and (
                        data.get("cv_content") is None
                        or data["cv_content"] == saved_cv.get("cv_content")
                    ):
                        cv_metadata = saved_cv.get("generation_metadata") or {}
                        cv_cost = _known_cost(cv_metadata.get("cost_usd_estimate"))
                        cv_cost_complete = cv_metadata.get("cost_complete") is not False
            content = await generate_letter_content(
                payload, personal, settings, kind=kind, overrides=overrides, usage=usage
            )
            metadata = {
                "model": settings.model,
                "provider": provider_of(settings.model),
                "reasoning_effort": settings.reasoning_effort,
                "num_ctx": settings.num_ctx,
                "cv_context_used": cv_used,
            }
            basename = (
                document_basename(personal.config.name, offer.company, letter=True)
                if kind == "letter"
                else safe_basename(job_id, offer, language).replace("cv-", "message-", 1)
            )
            result = {
                "kind": kind,
                "language": language,
                "basename": basename,
                "generation_metadata": metadata,
                INSTRUCTIONS_KEY: payload.get(INSTRUCTIONS_KEY, ""),
            }
            if kind == "message":
                metadata.update(
                    _usage_metadata(usage, analysis, cv_used, cv_cost, cv_cost_complete)
                )
                text = format_message(content, personal, language)
                maximum = payload.get("max_chars")
                if maximum is not None and len(text) > maximum:
                    raise LetterError("Le message dépasse la limite de caractères demandée.")
                return JSONResponse(
                    persist_result(
                        app,
                        job_id,
                        kind,
                        language,
                        {
                            **result,
                            "ok": True,
                            "text": text,
                            "max_chars": maximum,
                        },
                    ),
                    headers=_NO_STORE,
                )

            async def shorter(previous):
                revised = await generate_letter_content(
                    payload,
                    personal,
                    settings,
                    kind="letter",
                    overrides=overrides,
                    previous=previous,
                    usage=usage,
                )
                return revised

            try:
                compiler = getattr(app.state, "cv_compiler", None) or default_compiler()
            except CompilerUnavailable as error:
                compiler = _UnavailableCompiler(str(error))
            info = analysis.get("additional_information")
            reference = info.get("reference") if isinstance(info, dict) else None
            reference = reference if isinstance(reference, str) else None
            tex, compiled, steps = await build_letter(
                content,
                personal,
                offer,
                language,
                compiler,
                shorter=shorter,
                cancelled=request.is_disconnected,
                reference=reference,
            )
            metadata.update(_usage_metadata(usage, analysis, cv_used, cv_cost, cv_cost_complete))
            response = {
                **result,
                "tex": tex,
                "ok": compiled.ok,
                "conform": compiled.ok,
                "steps": steps,
                **_result_fields(compiled),
                **preview_fields(app, compiled, basename),
            }
            return JSONResponse(
                persist_result(app, job_id, kind, language, response), headers=_NO_STORE
            )
        except CvCancelled:
            raise HTTPException(status_code=499, detail="Génération interrompue") from None
        except (LetterError, LlmError) as error:
            raise HTTPException(status_code=502, detail=str(error)) from None
        except (httpx.HTTPError, PrivacyError):
            raise HTTPException(
                status_code=502, detail="Génération de la lettre impossible"
            ) from None
        except RenderError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        finally:
            running.discard(job_id)

    @app.post("/jobs/{job_id}/letter/compile")
    async def compile_letter(job_id: int, request: Request):
        data = await read(request)
        offer, _ = load(job_id)
        tex = data.get("tex")
        if not isinstance(tex, str) or not tex.strip():
            raise HTTPException(status_code=422, detail="Code LaTeX manquant")
        if len(tex.encode("utf-8")) > MAX_TEX_BYTES:
            raise HTTPException(status_code=413, detail="Code LaTeX trop volumineux")
        try:
            compiler = getattr(app.state, "cv_compiler", None) or default_compiler()
            result = await compiler.compile(tex, None)
        except CompilerUnavailable as error:
            raise HTTPException(status_code=503, detail=str(error)) from None
        try:
            name = load_personal(include_photo=False).config.name
        except PersonalError:
            name = "Candidat"
        basename = document_basename(name, offer.company, letter=True)
        response = {
            "ok": result.ok,
            "conform": result.ok,
            "basename": basename,
            **_result_fields(result),
            **preview_fields(app, result, basename),
        }
        language = data.get("language")
        if language in ("fr", "en"):
            record = {**response, "tex": tex}
            if INSTRUCTIONS_KEY in data:
                try:
                    record[INSTRUCTIONS_KEY] = validate_instructions(
                        data[INSTRUCTIONS_KEY], load_personal(include_photo=False)
                    )
                except (ValueError, PersonalError) as error:
                    raise HTTPException(status_code=422, detail=str(error)) from None
            response = persist_result(app, job_id, "letter", language, record)
        return JSONResponse(response, headers=_NO_STORE)
