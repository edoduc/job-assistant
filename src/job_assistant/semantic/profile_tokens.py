"""Mesure des tokens réellement encodés pour le texte du profil par Ollama."""

import os

import httpx

from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.semantic.settings import load_settings, provider_of


async def profile_token_info(text: str) -> dict:
    configured = load_settings().for_task("analysis")
    model = configured.model
    info = {
        "model": model,
        "context_used": configured.num_ctx,
        "context_max": None,
        "tokens": None,
        "method": "indisponible",
    }
    if provider_of(model) != "ollama":
        info["method"] = "indisponible pour un modèle en ligne"
        return info
    base = validate_ollama_url(os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"))
    async with httpx.AsyncClient(timeout=40, trust_env=False) as client:
        response = await client.post(base + "/api/show", json={"model": model})
        response.raise_for_status()
        details = response.json()
        model_info = details.get("model_info", {})
        if isinstance(model_info, dict):
            for key, value in model_info.items():
                if key.endswith(".context_length") and isinstance(value, int):
                    info["context_max"] = value
                    break
        # raw=True : pas de template de conversation, mesure du texte tel qu'envoyé.
        response = await client.post(
            base + "/api/generate",
            json={
                "model": model,
                "prompt": text or " ",
                "raw": True,
                "stream": False,
                "options": {"num_predict": 1, "num_ctx": configured.num_ctx, "temperature": 0},
            },
        )
        response.raise_for_status()
        count = response.json().get("prompt_eval_count")
        if isinstance(count, int) and count >= 0:
            info["tokens"] = count
            info["method"] = "limite de contexte" if count >= configured.num_ctx - 16 else "exacte"
    return info
