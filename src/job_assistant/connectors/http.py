"""Transport HTTP commun, respectueux des limites des API des ATS."""

import asyncio
import logging
from typing import Any

import httpx

LOG = logging.getLogger(__name__)


class SourceFetchError(Exception):
    """Une source n'a pu être lue ou a renvoyé une réponse invalide."""


async def get_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    params: dict[str, str | int] | None = None,
    max_attempts: int = 3,
) -> Any:
    """GET avec retries bornés sur 429/5xx et erreurs réseau temporaires."""
    for attempt in range(max_attempts):
        try:
            response = await client.get(url, params=params)
            if response.status_code == 429 or 500 <= response.status_code < 600:
                if attempt + 1 < max_attempts:
                    retry_after = response.headers.get("Retry-After", "")
                    delay = float(retry_after) if retry_after.isdecimal() else 2**attempt
                    await asyncio.sleep(min(delay, 15))
                    continue
            response.raise_for_status()
            return response.json()
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            if attempt + 1 < max_attempts:
                await asyncio.sleep(2**attempt)
                continue
            raise SourceFetchError("Connexion au fournisseur impossible après retries") from exc
        except (httpx.HTTPStatusError, ValueError) as exc:
            LOG.warning("Échec d'une réponse du fournisseur : %s", type(exc).__name__)
            raise SourceFetchError(f"Réponse fournisseur invalide : {type(exc).__name__}") from exc
    raise SourceFetchError("Nombre maximal de tentatives atteint")
