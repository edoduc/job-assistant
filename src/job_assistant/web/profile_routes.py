"""Edition du profil maître, propositions d'import CV, historique et restauration."""

import hashlib
import os
import re
import secrets
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from job_assistant.domain.candidate import Candidate, Education, Experience, Project
from job_assistant.domain.skills import Skill
from job_assistant.persistence.models import CvDocument, now_utc
from job_assistant.persistence.profile_store import (
    current_profile,
    latest_profile,
    list_documents,
    list_versions,
    restore_version,
    save_profile,
)
from job_assistant.profile_cv import (
    MAX_CV_BYTES,
    CvExtractionError,
    extract_cv_text,
    propose_cv_data,
)


def _lines(value: str) -> list[str]:
    return [line.strip(" -•\t") for line in value.splitlines() if line.strip(" -•\t")]


def _comma(value: str) -> list[str]:
    return [part.strip() for part in re.split(r"[,;\n]+", value) if part.strip()]


def _parse_item(kind: str, form: dict[str, str]):
    if kind == "skills":
        return Skill.model_validate(
            {
                "name": form.get("name", "").strip(),
                "category": form.get("category") or None,
                "level": form.get("level") or None,
                "years_practice": form.get("years_practice") or None,
                "evidence": form.get("evidence") or None,
            }
        )
    if kind == "experiences":
        return Experience.model_validate(
            {
                "job_title": form.get("job_title", "").strip(),
                "organization": form.get("organization", "").strip(),
                "start_date": form.get("start_date") or None,
                "end_date": form.get("end_date") or None,
                "description": form.get("description") or None,
                "responsibilities": _lines(form.get("responsibilities", "")),
                "achievements": _lines(form.get("achievements", "")),
                "technologies": _comma(form.get("technologies", "")),
            }
        )
    if kind == "projects":
        return Project.model_validate(
            {
                "name": form.get("name", "").strip(),
                "role": form.get("role") or None,
                "description": form.get("description") or None,
                "challenges": form.get("challenges") or None,
                "technologies": _comma(form.get("technologies", "")),
                "achievements": _lines(form.get("achievements", "")),
                "url": form.get("url") or None,
            }
        )
    if kind == "education":
        return Education.model_validate(
            {
                "institution": form.get("institution", "").strip(),
                "qualification": form.get("qualification", "").strip(),
                "field_of_study": form.get("field_of_study") or None,
                "start_date": form.get("start_date") or None,
                "end_date": form.get("end_date") or None,
                "description": form.get("description") or None,
            }
        )
    raise ValueError("Section inconnue")


def install_profile_routes(app: FastAPI, engine: Engine, render) -> None:
    fallback = Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
    directory = Path(os.getenv("CV_STORAGE_DIR", "/data/profile-documents"))

    def csrf(value: str):
        if not secrets.compare_digest(value, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")

    def updated(candidate: Candidate, **changes) -> Candidate:
        try:
            return Candidate.model_validate({**candidate.model_dump(mode="json"), **changes})
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @app.get("/profile", response_class=HTMLResponse)
    def profile_page(request: Request):
        profile = current_profile(engine, fallback)
        return render(
            request,
            "profile.html",
            title="Mon profil",
            candidate=profile,
            revision=latest_profile(engine),
            documents=list_documents(engine),
            versions=list_versions(engine),
            message=request.query_params.get("message", ""),
        )

    @app.post("/profile/details")
    def update_details(
        csrf_token: str = Form(...),
        headline: str = Form(default=""),
        summary: str = Form(default=""),
        years_experience: str = Form(default=""),
        location: str = Form(default=""),
        portfolio_url: str = Form(default=""),
        languages: str = Form(default=""),
        qualities: str = Form(default=""),
    ):
        csrf(csrf_token)
        if len(summary) > 12000 or len(headline) > 300 or len(location) > 300:
            raise HTTPException(status_code=422, detail="Champ trop long")
        base = current_profile(engine, fallback)
        candidate = updated(
            base,
            headline=headline.strip() or None,
            summary=summary.strip() or None,
            years_experience=years_experience or None,
            location=location.strip() or None,
            portfolio_url=portfolio_url.strip() or None,
            languages=_comma(languages),
            qualities=_comma(qualities),
        )
        save_profile(engine, candidate, reason="Informations générales")
        return RedirectResponse("/profile", status_code=303)

    @app.post("/profile/{kind}/save")
    async def save_item(request: Request, kind: str):
        if kind not in {"experiences", "projects", "education", "skills"}:
            raise HTTPException(status_code=404, detail="Section inconnue")
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        if sum(len(str(value)) for value in form.values()) > 100000:
            raise HTTPException(status_code=422, detail="Formulaire trop long")
        try:
            index = int(str(form.get("index", "-1")))
            item = _parse_item(kind, {str(key): str(value) for key, value in form.items()})
            candidate = current_profile(engine, fallback)
            values = list(getattr(candidate, kind))
            if index == -1:
                values.append(item)
            elif 0 <= index < len(values):
                values[index] = item
            else:
                raise HTTPException(status_code=404, detail="Élément introuvable")
            save_profile(engine, updated(candidate, **{kind: values}), reason=f"Edition {kind}")
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse(f"/profile#{kind}", status_code=303)

    @app.post("/profile/{kind}/delete")
    def delete_item(kind: str, csrf_token: str = Form(...), index: int = Form(...)):
        csrf(csrf_token)
        if kind not in {"experiences", "projects", "education", "skills"}:
            raise HTTPException(status_code=404, detail="Section inconnue")
        candidate = current_profile(engine, fallback)
        values = list(getattr(candidate, kind))
        if index < 0 or index >= len(values):
            raise HTTPException(status_code=404, detail="Élément introuvable")
        values.pop(index)
        save_profile(engine, updated(candidate, **{kind: values}), reason=f"Suppression {kind}")
        return RedirectResponse(f"/profile#{kind}", status_code=303)

    @app.post("/profile/cv/upload")
    async def upload_cv(
        csrf_token: Annotated[str, Form()],
        cv: Annotated[UploadFile, File()],
    ):
        csrf(csrf_token)
        filename = Path((cv.filename or "").replace("\\", "/")).name
        if len(filename) > 255 or Path(filename).suffix.lower() not in {".pdf", ".docx"}:
            raise HTTPException(status_code=422, detail="Extension CV non acceptée")
        data = await cv.read(MAX_CV_BYTES + 1)
        await cv.close()
        try:
            text = extract_cv_text(filename, data)
        except CvExtractionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # Fichiers locaux non exposés via StaticFiles, identifiant aléatoire.
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = uuid4().hex + Path(filename).suffix.lower()
        target = directory / name
        try:
            with target.open("xb") as output:
                output.write(data)
            target.chmod(0o600)
            with Session(engine) as session, session.begin():
                document = CvDocument(
                    filename=filename,
                    stored_name=name,
                    content_sha256=hashlib.sha256(data).hexdigest(),
                    extracted_text=text,
                    proposed_data=propose_cv_data(text),
                    created_at=now_utc(),
                )
                session.add(document)
                session.flush()
                doc_id = document.id
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return RedirectResponse(f"/profile/cv/{doc_id}", status_code=303)

    @app.get("/profile/cv/{document_id}", response_class=HTMLResponse)
    def review_cv(request: Request, document_id: int):
        with Session(engine) as session:
            doc = session.get(CvDocument, document_id)
            if doc is None:
                raise HTTPException(status_code=404, detail="Document introuvable")
            return render(request, "profile_cv.html", title="Analyser le CV", document=doc)

    @app.post("/profile/cv/{document_id}/accept")
    def accept_cv(
        document_id: int,
        csrf_token: Annotated[str, Form()],
        selected_skills: Annotated[list[str] | None, Form()] = None,
    ):
        selected_skills = selected_skills or []
        csrf(csrf_token)
        with Session(engine) as session, session.begin():
            doc = session.get(CvDocument, document_id)
            if doc is None:
                raise HTTPException(status_code=404, detail="Document introuvable")
            allowed = set(doc.proposed_data.get("skills", []))
            if not set(selected_skills) <= allowed:
                raise HTTPException(status_code=422, detail="Compétences proposées invalides")
            base = current_profile(engine, fallback)
            present = {skill.name.casefold() for skill in base.skills}
            skills = list(base.skills)
            for name in selected_skills:
                if name.casefold() not in present:
                    skills.append(Skill(name=name, evidence=f"CV importé : {doc.filename}"))
                    present.add(name.casefold())
            save_profile(
                engine, updated(base, skills=skills), reason=f"Validation CV {document_id}"
            )
            doc.accepted_at = now_utc()
        return RedirectResponse("/profile#skills", status_code=303)

    @app.post("/profile/versions/{version_id}/restore")
    def restore(version_id: int, csrf_token: str = Form(...)):
        csrf(csrf_token)
        if restore_version(engine, version_id) is None:
            raise HTTPException(status_code=404, detail="Version introuvable")
        return RedirectResponse("/profile", status_code=303)
