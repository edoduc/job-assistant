"""Paramètres du modèle LLM et détection des modèles locaux installés."""

import os
import secrets

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.semantic.settings import (
    MODEL_LABELS,
    TaskSettings,
    load_settings,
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
