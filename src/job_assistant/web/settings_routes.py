"""Édition des paramètres OpenAI par tâche."""

import secrets

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError

from job_assistant.semantic.llm_client import openai_api_key
from job_assistant.semantic.settings import MODEL_LABELS, TaskSettings, load_settings, save_settings


def install_settings_routes(app: FastAPI, render) -> None:
    @app.get("/settings", response_class=HTMLResponse)
    async def settings_page(request: Request):
        return render(
            request,
            "settings.html",
            title="Paramètres",
            settings=load_settings(),
            model_labels=MODEL_LABELS,
            openai_available=openai_api_key() is not None,
        )

    @app.post("/settings/task")
    async def update_task_settings(request: Request):
        form = await request.form()
        if not secrets.compare_digest(str(form.get("csrf_token", "")), app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton invalide")
        task = str(form.get("task", ""))
        if task not in {"analysis", "cv", "letter"}:
            raise HTTPException(status_code=422, detail="Tâche LLM inconnue")
        try:
            current = load_settings()
            previous = current.for_task(task)
            incoming = TaskSettings.model_validate(
                {key: form.get(key, value) for key, value in previous.model_dump().items()}
            )
            save_settings(current.model_copy(update={task: incoming}))
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse("/settings", status_code=303)
