"""Paramètres du modèle LLM et détection des modèles locaux installés."""

import os
import secrets

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.semantic.llm_client import hf_token, openai_api_key
from job_assistant.semantic.settings import (
    MODEL_LABELS,
    TaskSettings,
    TaskTuning,
    load_settings,
    provider_of,
    save_settings,
)


async def installed_models() -> set[str]:
    base = validate_ollama_url(os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"))
    async with httpx.AsyncClient(timeout=6, trust_env=False) as client:
        response = await client.get(base + "/api/tags")
        response.raise_for_status()
        models = response.json().get("models", [])
        result = {item.get("name", "") for item in models if isinstance(item, dict)}
        if "llama3.2:latest" in result or "llama3.2" in result:
            result.add("llama3.2:3b")
        if "phi3:latest" in result or "phi3" in result:
            result.add("phi3:3.8b")
        return result


def install_settings_routes(app: FastAPI, render) -> None:
    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        try:
            installed = await installed_models()
            connected = True
        except (httpx.HTTPError, ValueError, KeyError):
            installed, connected = set(), False
        return render(
            request,
            "settings.html",
            title="Paramètres",
            settings=load_settings(),
            model_contexts=load_settings().model_windows,
            model_labels=MODEL_LABELS,
            installed=installed,
            ollama_connected=connected,
            online_available=hf_token() is not None,
            openai_available=openai_api_key() is not None,
            provider_of=provider_of,
        )

    @app.post("/settings")
    async def update_settings(request: Request):
        form = await request.form()
        if not secrets.compare_digest(str(form.get("csrf_token", "")), app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton invalide")
        try:
            incoming = TaskSettings.model_validate(
                {
                    "model": str(form.get("model", "")),
                    "num_ctx": form.get("num_ctx"),
                    "temperature": form.get("temperature"),
                    "num_predict": form.get("num_predict"),
                    "keep_alive": str(form.get("keep_alive", "")),
                    "timeout_seconds": form.get("timeout_seconds"),
                    "parallel": form.get("parallel"),
                }
            )
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        provider = provider_of(incoming.model)
        if provider == "huggingface":
            if hf_token() is None:
                raise HTTPException(
                    status_code=422,
                    detail="HF_TOKEN absent : définis le jeton Hugging Face pour ce modèle",
                )
        elif provider == "openai":
            if openai_api_key() is None:
                raise HTTPException(
                    status_code=422,
                    detail="OPENAI_API_KEY absent : définis la clé OpenAI dans .env",
                )
        else:
            try:
                installed = await installed_models()
            except (httpx.HTTPError, ValueError) as exc:
                raise HTTPException(status_code=503, detail="Ollama inaccessible") from exc
            if incoming.model not in installed:
                raise HTTPException(
                    status_code=422, detail="Modèle non installé : ollama pull " + incoming.model
                )
        config = load_settings()
        save_settings(config.model_copy(update={"llm": incoming}))
        return RedirectResponse("/settings", status_code=303)

    @app.post("/settings/task")
    async def update_task_settings(request: Request):
        form = await request.form()
        if not secrets.compare_digest(str(form.get("csrf_token", "")), app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton invalide")
        task = str(form.get("task", ""))
        if task not in {"analysis", "cv"}:
            raise HTTPException(status_code=422, detail="Tâche LLM inconnue")
        model = str(form.get("model", ""))
        config = load_settings()
        previous = config.for_task(task)
        provider = provider_of(model)
        try:
            windows = config.model_windows[model]
            # Ne jamais interpréter les paramètres sans effet pour ce fournisseur.
            if provider == "ollama":
                default_context = previous.num_ctx if previous.num_ctx in windows else windows[-1]
                context = int(str(form.get("num_ctx", default_context)))
                if context not in windows:
                    raise ValueError("Fenêtre de contexte incompatible")
            else:
                context = windows[-1]
            default_output = (
                previous.num_predict
                if model == previous.model
                else min(32768 if provider == "openai" else 4096, context)
            )
            num_predict = int(str(form.get("num_predict", default_output)))
            effort = (
                str(form.get("reasoning_effort", previous.reasoning_effort))
                if provider == "openai"
                else previous.reasoning_effort
            )
            incoming = TaskSettings.model_validate(
                {
                    **previous.model_dump(),
                    "model": model,
                    "num_ctx": context,
                    "num_predict": num_predict,
                    "reasoning_effort": effort,
                    "temperature": (
                        form.get("temperature", previous.temperature)
                        if provider != "openai"
                        else previous.temperature
                    ),
                    "keep_alive": (
                        form.get("keep_alive", previous.keep_alive)
                        if provider == "ollama"
                        else previous.keep_alive
                    ),
                    "timeout_seconds": form.get("timeout_seconds", previous.timeout_seconds),
                    "parallel": (
                        form.get("parallel", previous.parallel)
                        if task == "analysis"
                        else previous.parallel
                    ),
                }
            )
        except KeyError as exc:
            raise HTTPException(status_code=422, detail="Modèle inconnu") from exc
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        provider = provider_of(model)
        if provider == "huggingface" and hf_token() is None:
            raise HTTPException(status_code=422, detail="HF_TOKEN absent")
        if provider == "openai" and openai_api_key() is None:
            raise HTTPException(status_code=422, detail="OPENAI_API_KEY absent")
        if provider == "ollama":
            try:
                installed = await installed_models()
            except (httpx.HTTPError, ValueError) as exc:
                raise HTTPException(status_code=503, detail="Ollama inaccessible") from exc
            if model not in installed:
                raise HTTPException(
                    status_code=422, detail="Modèle non installé : ollama pull " + model
                )
        # Préserver les réglages locaux lors du choix temporaire d'un modèle distant.
        previous_tuning = config.analysis_parameters if task == "analysis" else config.cv_parameters
        tuning = TaskTuning.model_validate(
            {
                **previous_tuning.model_dump(),
                **(
                    {"num_ctx": incoming.num_ctx, "keep_alive": incoming.keep_alive}
                    if provider == "ollama"
                    else {}
                ),
                **({"temperature": incoming.temperature} if provider != "openai" else {}),
                "timeout_seconds": incoming.timeout_seconds,
                **({"parallel": incoming.parallel} if task == "analysis" else {}),
            }
        )
        changes = {
            f"{task}_model": model,
            f"{task}_reasoning_effort": incoming.reasoning_effort,
            f"{task}_num_predict": incoming.num_predict,
            f"{task}_parameters": tuning,
        }
        save_settings(config.model_copy(update=changes))
        return RedirectResponse("/settings", status_code=303)
