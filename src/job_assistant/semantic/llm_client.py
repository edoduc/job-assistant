"""Appel OpenAI avec sortie JSON contrainte."""

import asyncio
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
    openai_model_id,
)

OPENAI_KEY_ENV = "OPENAI_API_KEY"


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


def openai_api_key() -> str | None:
    return os.getenv(OPENAI_KEY_ENV, "").strip() or None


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
) -> ChatReply:
    """Appel OpenAI Responses avec sortie JSON structurée."""
    return await _chat_openai(client, settings, system, user, schema)
