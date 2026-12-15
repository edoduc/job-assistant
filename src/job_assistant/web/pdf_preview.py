"""Aperçus PDF nommés, temporaires et privés (aucune écriture sur disque)."""

import asyncio
import logging
import re
import secrets
from dataclasses import dataclass

from fastapi import FastAPI, Request
from fastapi.responses import Response

from job_assistant.cv.compiler import MAX_PDF_BYTES

_PREVIEW_TTL = 3600
_MAX_PREVIEWS = 16
_PREFIX = "/jobs/pdf-preview/"
_HEADERS = {
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Content-Type-Options": "nosniff",
}


@dataclass
class Preview:
    filename: str
    pdf: bytes
    expiry: asyncio.TimerHandle


class PdfPreviews:
    def __init__(self) -> None:
        self.entries: dict[str, Preview] = {}

    def discard(self, token: str) -> None:
        entry = self.entries.pop(token, None)
        if entry:
            entry.expiry.cancel()

    def add(self, pdf: bytes | None, basename: str) -> str | None:
        if not pdf or len(pdf) > MAX_PDF_BYTES:
            return None
        if not re.fullmatch(r"[A-Za-z0-9_]{1,250}", basename):
            raise ValueError("Nom de PDF invalide")
        while len(self.entries) >= _MAX_PREVIEWS:
            self.discard(next(iter(self.entries)))
        token = secrets.token_urlsafe(32)
        filename = f"{basename}.pdf"
        expiry = asyncio.get_running_loop().call_later(_PREVIEW_TTL, self.discard, token)
        self.entries[token] = Preview(filename, pdf, expiry)
        return f"{_PREFIX}{token}/{filename}"

    def response(self, token: str, filename: str) -> Response:
        entry = self.entries.get(token)
        if entry is None or filename != entry.filename:
            return Response(status_code=404, headers=_HEADERS)
        return Response(
            entry.pdf,
            media_type="application/pdf",
            headers={**_HEADERS, "Content-Disposition": f'inline; filename="{entry.filename}"'},
        )


def install_pdf_preview(app: FastAPI) -> None:
    previews = PdfPreviews()
    app.state.pdf_previews = previews

    @app.get(f"{_PREFIX}{{token}}/{{filename}}")
    async def preview(token: str, filename: str, request: Request):
        # Le jeton imprévisible est délivré uniquement par les routes POST protégées.
        if request.headers.get("sec-fetch-site") == "cross-site":
            return Response(status_code=404, headers=_HEADERS)
        return previews.response(token, filename)


def preview_fields(app: FastAPI, result, basename: str) -> dict:
    return {
        "preview_url": app.state.pdf_previews.add(result.pdf if result else None, basename),
    }


class PrivatePreviewAccessFilter(logging.Filter):
    """Ne pas journaliser les URL contenant le jeton et le nom du candidat."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Format d'accès Uvicorn : (client, méthode, chemin, version HTTP, statut).
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            path = args[2]
            if isinstance(path, str) and path.startswith(_PREFIX):
                return False
        return True
