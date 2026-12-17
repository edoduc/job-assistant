"""Conservation locale optionnelle des derniers documents de candidature."""

import base64
import hashlib
import json
import logging
import os
import secrets
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from job_assistant.persistence.models import StoredJob

LOG = logging.getLogger(__name__)
KINDS = ("cv", "letter", "message")
LANGUAGES = ("fr", "en")
NO_STORE = {"Cache-Control": "private, no-store"}
# Aucun prompt brut, journal de compilation ni URL d'aperçu éphémère sur disque.
_FIELDS = (
    "basename",
    "tex",
    "pdf_base64",
    "pages",
    "a4",
    "conform",
    "ok",
    "density",
    "cv_content",
    "text",
    "max_chars",
    "has_photo",
    "notices",
    "additional_instructions",
)


class DocumentStore:
    def __init__(self, root: Path):
        self.root = root

    @staticmethod
    def key(job: StoredJob) -> str:
        identity = [job.id, job.source_id, job.external_id, job.first_seen_at.isoformat()]
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def path(self, key: str, kind: str, language: str) -> Path:
        if kind not in KINDS or language not in LANGUAGES:
            raise ValueError("Type ou langue invalide")
        return self.root / f"{key}-{kind}-{language}.json"

    def get(self, key: str, kind: str, language: str) -> dict | None:
        path = self.path(key, kind, language)
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(record, dict):
                raise ValueError("Document local invalide")
            return record
        except FileNotFoundError:
            return None

    def list(self, key: str) -> list[dict]:
        records = [
            record
            for kind in KINDS
            for language in LANGUAGES
            if (record := self.get(key, kind, language)) is not None
        ]
        return sorted(records, key=lambda record: record["saved_at"], reverse=True)

    def put(self, key: str, kind: str, language: str, result: dict) -> None:
        previous = self.get(key, kind, language) or {}
        record = {field: result[field] for field in _FIELDS if field in result}
        if kind != "message" and not (record.get("conform") and record.get("pdf_base64")):
            return
        # Une recompilation conserve le contexte structuré de la génération d'origine.
        # Un nouveau contenu structuré remplace l'ancien, sans reprendre ses métriques.
        same_generation = kind != "cv" or record.get("cv_content") == previous.get("cv_content")
        metadata = result.get(
            "generation_metadata",
            previous.get("generation_metadata", {}) if same_generation else {},
        )
        record["generation_metadata"] = {
            name: value for name, value in metadata.items() if name != "debug_trace"
        }
        # Une recompilation ancienne peut omettre le champ ; une génération envoie
        # toujours une chaîne, y compris vide pour supprimer la préférence précédente.
        if "additional_instructions" not in record and "additional_instructions" in previous:
            record["additional_instructions"] = previous["additional_instructions"]
        record.update(kind=kind, language=language, saved_at=datetime.now(UTC).isoformat())
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Écriture atomique : une interruption ne détruit pas le document précédent.
        fd, tmp = tempfile.mkstemp(prefix=".document-", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                json.dump(record, file, ensure_ascii=False)
            os.replace(tmp, self.path(key, kind, language))
        finally:
            Path(tmp).unlink(missing_ok=True)

    def delete(self, key: str, kind: str, language: str) -> None:
        self.path(key, kind, language).unlink(missing_ok=True)

    def delete_all(self, key: str) -> None:
        for kind in KINDS:
            for language in LANGUAGES:
                self.delete(key, kind, language)


def job_key(app: FastAPI, job_id: int) -> str:
    with Session(app.state.engine) as session:
        job = session.get(StoredJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Annonce introuvable")
        return DocumentStore.key(job)


def persist_result(app: FastAPI, job_id: int, kind: str, language: str, result: dict) -> dict:
    if not app.state.features.document_storage:
        return result
    if kind != "message" and not result.get("conform"):
        return result
    try:
        app.state.document_store.put(job_key(app, job_id), kind, language, result)
    except (OSError, ValueError, HTTPException):
        LOG.warning("Impossible de conserver un document de candidature (annonce %s)", job_id)
        return {**result, "storage_warning": "Conservation locale impossible. Exporte le document."}
    return result


def latest_cv(app: FastAPI, job_id: int, language: str) -> dict | None:
    if not app.state.features.document_storage:
        return None
    try:
        store = app.state.document_store
        key = job_key(app, job_id)
        records = [record for lang in LANGUAGES if (record := store.get(key, "cv", lang))]
        records = [record for record in records if record.get("cv_content")]
        return max(
            records,
            key=lambda record: (record["language"] == language, record["saved_at"]),
            default=None,
        )
    except (OSError, ValueError, KeyError):
        raise HTTPException(status_code=503, detail="Documents locaux indisponibles") from None


def install_saved_documents(app: FastAPI) -> None:
    root = Path(os.getenv("APPLICATION_DOCUMENTS_DIR", "data/application-documents"))
    app.state.document_store = DocumentStore(root)

    @app.post("/jobs/{job_id}/saved-documents")
    async def documents(job_id: int, request: Request):
        if not app.state.features.document_storage:
            raise HTTPException(status_code=404, detail="Conservation des documents désactivée")
        try:
            data = await request.json()
        except ValueError:
            raise HTTPException(status_code=422, detail="Requête invalide") from None
        if not isinstance(data, dict):
            raise HTTPException(status_code=422, detail="Requête invalide")
        csrf = data.get("csrf_token")
        if not isinstance(csrf, str) or not secrets.compare_digest(csrf, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton invalide")
        key = job_key(app, job_id)
        store = app.state.document_store
        action = data.get("action", "list")
        try:
            if action == "list":
                fields = (
                    "kind",
                    "language",
                    "saved_at",
                    "basename",
                    "pages",
                    "a4",
                    "conform",
                    "additional_instructions",
                )
                return JSONResponse(
                    {"documents": [{k: r[k] for k in fields if k in r} for r in store.list(key)]},
                    headers=NO_STORE,
                )
            kind, language = data.get("kind"), data.get("language")
            if kind not in KINDS or language not in LANGUAGES:
                raise HTTPException(status_code=422, detail="Type ou langue invalide")
            record = store.get(key, kind, language)
            if record is None:
                raise HTTPException(status_code=404, detail="Document introuvable")
            if action == "delete":
                store.delete(key, kind, language)
                return JSONResponse({"ok": True}, headers=NO_STORE)
            if action == "open":
                if kind != "message":
                    pdf = base64.b64decode(record["pdf_base64"], validate=True)
                    record["preview_url"] = app.state.pdf_previews.add(pdf, record["basename"])
                return JSONResponse(record, headers=NO_STORE)
            if action == "save-message" and kind == "message":
                text = data.get("text")
                maximum = record.get("max_chars")
                if (
                    not isinstance(text, str)
                    or not text.strip()
                    or len(text) > 200000
                    or (maximum is not None and len(text) > maximum)
                ):
                    raise HTTPException(status_code=422, detail="Texte vide ou limite dépassée")
                store.put(key, kind, language, {**record, "text": text})
                return JSONResponse({"ok": True}, headers=NO_STORE)
            raise HTTPException(status_code=422, detail="Action inconnue")
        except (OSError, ValueError, KeyError):
            raise HTTPException(status_code=503, detail="Documents locaux indisponibles") from None
