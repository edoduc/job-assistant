"""Appel de chat avec sortie JSON contrainte : Ollama local ou Hugging Face (en ligne)."""

import json
import os
import re
from dataclasses import dataclass

import httpx

from job_assistant.semantic.settings import TaskSettings, hf_model_id, provider_of

# URL fixe : le jeton HF_TOKEN n'est jamais envoyé à un autre hôte.
HF_CHAT_URL = "https://router.huggingface.co/v1/chat/completions"

_JSON_RULE = "Réponds uniquement avec un objet JSON valide conforme à ce schéma JSON :"

_HF_ERRORS = {
    401: "Jeton Hugging Face refusé : vérifie HF_TOKEN (permission « Inference Providers »).",
    402: "Crédits Hugging Face épuisés : ajoute des crédits ou choisis un modèle Ollama.",
    403: "Jeton Hugging Face refusé : vérifie HF_TOKEN (permission « Inference Providers »).",
    404: "Modèle introuvable chez Hugging Face.",
    429: "Limite de débit Hugging Face atteinte : réessaie plus tard.",
}


class LlmError(RuntimeError):
    """Accès, crédits ou débit : inutile de réessayer immédiatement."""


@dataclass(frozen=True)
class ChatReply:
    content: str | None
    done_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    duration_ns: int | None = None


def hf_token() -> str | None:
    return os.getenv("HF_TOKEN", "").strip() or None


def ollama_model_name(model: str) -> str:
    """Nom explicite dans l'UI ; tag réellement accepté par Ollama pour Llama 3B."""
    return "llama3.2" if model == "llama3.2:3b" else model


def _clean(content: object) -> str | None:
    """Retire un éventuel bloc de réflexion ou une clôture Markdown autour du JSON."""
    if not isinstance(content, str):
        return None
    text = re.sub(r"^\s*<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL)
    return fenced.group(1) if fenced else text


def _hf_failure(response: httpx.Response) -> LlmError:
    known = _HF_ERRORS.get(response.status_code)
    if known:
        return LlmError(known)
    return LlmError(f"Hugging Face a répondu HTTP {response.status_code} : {response.text[:200]}")


async def _chat_ollama(
    client: httpx.AsyncClient,
    settings: TaskSettings,
    system: str,
    user: str,
    schema: dict,
    url: str,
    keep_alive: str,
) -> ChatReply:
    response = await client.post(
        url,
        json={
            "model": ollama_model_name(settings.model),
            "stream": False,
            "keep_alive": keep_alive,
            "format": schema,
            "options": {
                "temperature": settings.temperature,
                "num_ctx": settings.num_ctx,
                "num_predict": settings.num_predict,
            },
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        },
    )
    response.raise_for_status()
    payload = response.json()
    message = payload.get("message")
    return ChatReply(
        content=message.get("content") if isinstance(message, dict) else None,
        done_reason=payload.get("done_reason"),
        prompt_tokens=payload.get("prompt_eval_count"),
        completion_tokens=payload.get("eval_count"),
        duration_ns=payload.get("total_duration"),
    )


async def _chat_huggingface(
    client: httpx.AsyncClient,
    settings: TaskSettings,
    system: str,
    user: str,
    schema: dict,
) -> ChatReply:
    token = hf_token()
    if token is None:
        raise LlmError(
            "HF_TOKEN absent : définis-le dans .env puis recrée les conteneurs web et llm-worker."
        )
    # Certains fournisseurs refusent le schéma strict : repli sur le mode JSON libre.
    attempts = (
        (
            {
                "type": "json_schema",
                "json_schema": {"name": "reponse", "schema": schema, "strict": True},
            },
            system,
        ),
        (
            {"type": "json_object"},
            f"{system}\n\n{_JSON_RULE}\n{json.dumps(schema, ensure_ascii=False)}",
        ),
    )
    for index, (response_format, system_text) in enumerate(attempts):
        response = await client.post(
            HF_CHAT_URL,
            headers={"Authorization": f"Bearer {token}"},
            json={
                "model": hf_model_id(settings.model),
                "stream": False,
                "temperature": settings.temperature,
                "max_tokens": settings.num_predict,
                "response_format": response_format,
                "messages": [
                    {"role": "system", "content": system_text},
                    {"role": "user", "content": user},
                ],
            },
        )
        if response.status_code in (400, 422) and index == 0:
            continue
        if response.status_code >= 400:
            raise _hf_failure(response)
        break
    payload = response.json()
    choices = payload.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else {}
    message = choice.get("message") if isinstance(choice, dict) else None
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    return ChatReply(
        content=_clean(message.get("content") if isinstance(message, dict) else None),
        done_reason=choice.get("finish_reason") if isinstance(choice, dict) else None,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
    )


async def chat(
    client: httpx.AsyncClient,
    settings: TaskSettings,
    system: str,
    user: str,
    schema: dict,
    *,
    ollama_url: str | None = None,
    keep_alive: str | None = None,
) -> ChatReply:
    """Une requête de chat ; le fournisseur dépend du modèle choisi dans les paramètres."""
    if provider_of(settings.model) == "huggingface":
        return await _chat_huggingface(client, settings, system, user, schema)
    if ollama_url is None:
        raise ValueError("URL Ollama manquante")
    return await _chat_ollama(
        client, settings, system, user, schema, ollama_url, keep_alive or settings.keep_alive
    )
