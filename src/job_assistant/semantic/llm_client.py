"""Appel de chat avec sortie JSON contrainte : Ollama local ou Hugging Face (en ligne)."""

import asyncio
import json
import os
import re
import time
from dataclasses import dataclass

import httpx
from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    AuthenticationError,
    OpenAIError,
    RateLimitError,
)

from job_assistant.semantic.pricing import estimate_openai_cost
from job_assistant.semantic.settings import (
    TaskSettings,
    hf_model_id,
    openai_model_id,
    provider_of,
)

# URL fixe : le jeton HF_TOKEN n'est jamais envoyé à un autre hôte.
HF_CHAT_URL = "https://router.huggingface.co/v1/chat/completions"
OPENAI_KEY_ENV = "OPENAI_API_KEY"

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
    provider: str | None = None
    cached_prompt_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd_estimate: float | None = None
    api_attempts: int = 1


def hf_token() -> str | None:
    return os.getenv("HF_TOKEN", "").strip() or None


def openai_api_key() -> str | None:
    return os.getenv(OPENAI_KEY_ENV, "").strip() or None


def ollama_model_name(model: str) -> str:
    """Nom explicite dans l'UI ; tag réellement accepté par Ollama pour Llama 3B."""
    return "llama3.2" if model == "llama3.2:3b" else model


def openai_strict_schema(schema: dict) -> dict:
    """Adapt a Pydantic schema to Structured Outputs' strict object requirements."""

    def convert(value):
        if isinstance(value, list):
            return [convert(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {
            key: convert(item)
            for key, item in value.items()
            if key not in {"title", "default", "$schema", "required", "additionalProperties"}
        }
        properties = value.get("properties")
        if isinstance(properties, dict):
            result["properties"] = {key: convert(item) for key, item in properties.items()}
            result["required"] = list(properties)
            result["additionalProperties"] = False
        return result

    return convert(schema)


def _schema_name(schema: dict) -> str:
    title = schema.get("title") or "structured_response"
    return re.sub(r"[^a-zA-Z0-9_-]", "_", title).lower()[:64] or "structured_response"


def _openai_error_message(error: OpenAIError) -> str:
    if isinstance(error, AuthenticationError):
        return "Clé OpenAI refusée : vérifie OPENAI_API_KEY et les droits du projet."
    if isinstance(error, RateLimitError):
        body = getattr(error, "body", None)
        code = body.get("code") if isinstance(body, dict) else None
        if code == "insufficient_quota":
            return "Quota OpenAI insuffisant : vérifie la facturation du projet."
        return "Limite de débit OpenAI atteinte : réessaie plus tard."
    if isinstance(error, APITimeoutError):
        return "Le délai de réponse OpenAI est dépassé."
    if isinstance(error, APIConnectionError):
        return "Le service OpenAI est inaccessible : vérifie la connexion réseau."
    if isinstance(error, APIStatusError):
        if error.status_code == 402:
            return "Quota OpenAI insuffisant : vérifie la facturation du projet."
        if error.status_code == 404:
            return "Modèle OpenAI introuvable ou inaccessible avec ce compte."
        if error.status_code == 400:
            return "OpenAI a refusé les paramètres ou le schéma JSON de la requête."
        if error.status_code >= 500:
            return "Le service OpenAI rencontre une erreur temporaire."
        return f"La requête OpenAI a échoué (HTTP {error.status_code})."
    return "La requête OpenAI a échoué."


def _openai_transient(error: OpenAIError) -> bool:
    if isinstance(error, (APITimeoutError, APIConnectionError)):
        return True
    if isinstance(error, RateLimitError):
        body = getattr(error, "body", None)
        return not (isinstance(body, dict) and body.get("code") == "insufficient_quota")
    return isinstance(error, APIStatusError) and error.status_code >= 500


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
        provider="ollama",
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
        provider="huggingface",
        api_attempts=index + 1,
    )


async def _chat_openai(
    client: httpx.AsyncClient,
    settings: TaskSettings,
    system: str,
    user: str,
    schema: dict,
) -> ChatReply:
    token = openai_api_key()
    if token is None:
        raise LlmError(
            "OPENAI_API_KEY absent : définis-le dans .env puis recrée web et llm-worker."
        )
    sdk = AsyncOpenAI(
        api_key=token,
        http_client=client,
        timeout=settings.timeout_seconds,
        max_retries=0,
    )
    started = time.perf_counter()
    response = None
    for attempt in range(2):
        try:
            response = await sdk.responses.create(
                model=openai_model_id(settings.model),
                input=[
                    {"role": "developer", "content": system},
                    {"role": "user", "content": user},
                ],
                reasoning={"effort": settings.reasoning_effort},
                max_output_tokens=settings.num_predict,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": _schema_name(schema),
                        "strict": True,
                        "schema": openai_strict_schema(schema),
                    }
                },
                store=False,
            )
            break
        except OpenAIError as error:
            if attempt == 0 and _openai_transient(error):
                await asyncio.sleep(0.5)
                continue
            raise LlmError(_openai_error_message(error)) from None
    if response is None:
        raise LlmError("OpenAI n'a retourné aucune réponse.")
    status = getattr(response, "status", None)
    if status != "completed":
        details = getattr(response, "incomplete_details", None)
        reason = getattr(details, "reason", None) if details is not None else None
        if status == "incomplete":
            raise LlmError(
                "Réponse OpenAI incomplète"
                + (f" ({reason})" if reason else "")
                + " : augmente la limite de tokens de sortie."
            )
        raise LlmError(f"La réponse OpenAI s'est terminée avec le statut {status or 'inconnu'}.")
    for output in getattr(response, "output", []) or []:
        if getattr(output, "type", None) != "message":
            continue
        for part in getattr(output, "content", []) or []:
            if getattr(part, "type", None) == "refusal":
                raise LlmError("Le modèle OpenAI a refusé cette demande.")
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "input_tokens", None) if usage else None
    output_tokens = getattr(usage, "output_tokens", None) if usage else None
    input_details = getattr(usage, "input_tokens_details", None) if usage else None
    output_details = getattr(usage, "output_tokens_details", None) if usage else None
    cached_tokens = getattr(input_details, "cached_tokens", None) if input_details else None
    reasoning_tokens = getattr(output_details, "reasoning_tokens", None) if output_details else None
    content = _clean(getattr(response, "output_text", None))
    if content is None:
        raise LlmError("OpenAI n'a retourné aucun contenu JSON.")
    return ChatReply(
        content=content,
        done_reason="completed",
        prompt_tokens=input_tokens,
        completion_tokens=output_tokens,
        duration_ns=int((time.perf_counter() - started) * 1_000_000_000),
        provider="openai",
        cached_prompt_tokens=cached_tokens,
        reasoning_tokens=reasoning_tokens,
        cost_usd_estimate=estimate_openai_cost(
            settings.model, input_tokens, cached_tokens, output_tokens
        ),
        api_attempts=attempt + 1,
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
    if provider_of(settings.model) == "openai":
        return await _chat_openai(client, settings, system, user, schema)
    if ollama_url is None:
        raise ValueError("URL Ollama manquante")
    return await _chat_ollama(
        client, settings, system, user, schema, ollama_url, keep_alive or settings.keep_alive
    )
