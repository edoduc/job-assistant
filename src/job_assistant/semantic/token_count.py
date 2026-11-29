"""Comptage par le tokenizer réellement chargé dans Ollama.

Aucune approximation par nombre de caractères : lorsque le modèle ne permet pas
un comptage non tronqué, le compteur reste indisponible.
"""

import asyncio
import os
from collections import OrderedDict
from hashlib import sha256

import httpx

from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.semantic.settings import TaskSettings, provider_of

_CACHE: OrderedDict[tuple[str, int, str], int] = OrderedDict()
_CACHE_LIMIT = 256


def _cached(model: str, ctx: int, text: str) -> int | None:
    key = (model, ctx, sha256(text.encode("utf-8")).hexdigest())
    value = _CACHE.get(key)
    if value is not None:
        _CACHE.move_to_end(key)
    return value


def _store(model: str, ctx: int, text: str, count: int) -> None:
    key = (model, ctx, sha256(text.encode("utf-8")).hexdigest())
    _CACHE[key] = count
    _CACHE.move_to_end(key)
    if len(_CACHE) > _CACHE_LIMIT:
        _CACHE.popitem(last=False)


async def count_tokens(text: str, settings: TaskSettings) -> int | None:
    """Compte le texte brut avec le tokenizer Ollama, sans estimation.

    ``prompt_eval_count`` est le comptage effectué par Ollama. On refuse un
    résultat à la limite du contexte qui pourrait avoir été tronqué.
    """
    if not text:
        return 0
    if provider_of(settings.model) != "ollama":
        return None
    cached = _cached(settings.model, settings.num_ctx, text)
    if cached is not None:
        return cached
    base = validate_ollama_url(os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"))
    async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
        response = await client.post(
            base + "/api/generate",
            json={
                "model": ("llama3.2" if settings.model == "llama3.2:3b" else settings.model),
                "prompt": text,
                "raw": True,
                "stream": False,
                "options": {
                    "num_ctx": settings.num_ctx,
                    "num_predict": 1,
                    "temperature": 0,
                },
            },
        )
        response.raise_for_status()
        count = response.json().get("prompt_eval_count")
        if not isinstance(count, int) or count <= 0 or count >= settings.num_ctx - 16:
            return None
        _store(settings.model, settings.num_ctx, text, count)
        return count


async def count_many(texts: dict[str, str], settings: TaskSettings) -> dict[str, int | None]:
    """Sérialise les petits comptages pour éviter de saturer une GPU 4 Go."""
    results = {}
    for key, text in texts.items():
        try:
            results[key] = await count_tokens(text, settings)
        except (httpx.HTTPError, ValueError, OSError):
            results[key] = None
        await asyncio.sleep(0)
    return results


async def count_chat_tokens(
    system: str, user: str, settings: TaskSettings, schema: dict
) -> int | None:
    """Compte le prompt CHAT complet, rôles et gabarit inclus, via Ollama.

    La requête ne génère qu'un token ; aucune sortie n'est enregistrée. On ne
    prétend jamais connaître le compte lorsqu'il pourrait avoir été tronqué.
    """
    combined = "\0".join((system, user, repr(schema)))
    if provider_of(settings.model) != "ollama":
        return None
    cached = _cached(settings.model, settings.num_ctx, combined)
    if cached is not None:
        return cached
    base = validate_ollama_url(os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"))
    async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
        response = await client.post(
            base + "/api/chat",
            json={
                "model": ("llama3.2" if settings.model == "llama3.2:3b" else settings.model),
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "format": schema,
                "stream": False,
                "options": {
                    "num_ctx": settings.num_ctx,
                    "num_predict": 1,
                    "temperature": 0,
                },
            },
        )
        response.raise_for_status()
        count = response.json().get("prompt_eval_count")
        if not isinstance(count, int) or count <= 0 or count >= settings.num_ctx - 16:
            return None
        _store(settings.model, settings.num_ctx, combined, count)
        return count
