"""Gestion web du profil YAML et import CV éphémère par Ollama."""

import os
import secrets
from pathlib import Path
from typing import Annotated

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy.engine import Engine

from job_assistant.domain.candidate import (
    OTHER_SKILL_CATEGORY,
    Candidate,
    Education,
    Experience,
    Language,
    ProfessionalLink,
    Project,
    skill_category_key,
    skill_category_sort_key,
)
from job_assistant.domain.skills import Skill
from job_assistant.persistence.profile_store import current_profile, save_profile
from job_assistant.profile_cv import MAX_CV_BYTES, CvExtractionError, extract_cv_text
from job_assistant.semantic.cv_import import CvImportPrivacyError, analyze_cv
from job_assistant.semantic.ollama import profile_fragments, profile_text
from job_assistant.semantic.profile_tokens import profile_token_info
from job_assistant.semantic.settings import load_settings, provider_of
from job_assistant.semantic.token_count import count_many

_FIELDS = {
    "experiences": (
        Experience,
        (
            "id",
            "job_title",
            "organization",
            "url",
            "start_date",
            "end_date",
            "description",
            "mandatory",
            "include_by_default",
            "experience_type",
            "parent_experience",
            "cv_priority",
            "cv_highlights",
            "cv_highlights_en",
        ),
    ),
    "education": (
        Education,
        (
            "id",
            "qualification",
            "qualification_en",
            "institution",
            "institution_en",
            "url",
            "field_of_study",
            "field_of_study_en",
            "start_date",
            "end_date",
            "description",
            "description_en",
            "status",
            "cv_priority",
        ),
    ),
    "projects": (Project, ("id", "name", "name_en", "url", "description", "cv_priority")),
    "languages": (
        Language,
        (
            "name",
            "name_en",
            "level",
            "level_en",
            "description",
            "description_en",
            "certification_name",
            "certification_score",
            "certification_max_score",
        ),
    ),
    "skills": (Skill, ("name", "category")),
    "qualities": (str, ("name",)),
    "urls": (ProfessionalLink, ("title", "url")),
}
_CV_IMPORT_FIELDS = {
    "experiences": ("job_title", "organization", "url", "start_date", "end_date", "description"),
    "education": (
        "qualification",
        "institution",
        "url",
        "field_of_study",
        "start_date",
        "end_date",
        "description",
    ),
    "projects": ("name", "url", "description"),
    "languages": ("name", "level", "description"),
    "skills": ("name",),
    "qualities": ("name",),
    "urls": ("title", "url"),
}


def _item(kind: str, data: dict[str, str], *, profile_fields: bool = True):
    model, profile_field_names = _FIELDS[kind]
    fields = profile_field_names if profile_fields else _CV_IMPORT_FIELDS[kind]
    cleaned = {}
    for key in fields:
        raw = data.get(key)
        if key == "cv_highlights":
            cleaned[key] = [line.strip() for line in (raw or "").splitlines() if line.strip()]
        elif key == "cv_highlights_en":
            cleaned[key] = [line.strip() for line in (raw or "").splitlines() if line.strip()]
        elif key in {"mandatory", "include_by_default"}:
            cleaned[key] = raw is not None and raw.casefold() in {"true", "1", "on", "yes"}
        elif key in {"certification_score", "certification_max_score"}:
            try:
                cleaned[key] = int(raw) if raw else None
            except ValueError as exc:
                raise ValueError("Score de certification invalide") from exc
        elif key == "cv_priority":
            cleaned[key] = (raw or "medium").strip()
        elif key == "experience_type":
            cleaned[key] = (raw or "employment").strip()
        elif key == "status":
            cleaned[key] = raw.strip() if raw else None
        else:
            cleaned[key] = (
                (raw or "").strip() or None
                if key
                in {
                    "id",
                    "parent_experience",
                    "qualification_en",
                    "institution_en",
                    "name_en",
                    "level_en",
                    "certification_name",
                }
                else (raw or "").strip()
            )
    if model is str:
        if not cleaned["name"]:
            raise ValueError("Une qualité ne peut pas être vide")
        return cleaned["name"]
    if model is Skill:
        return Skill(name=cleaned["name"], category=cleaned.get("category") or None)
    return model.model_validate(cleaned)


def install_profile_routes(app: FastAPI, engine: Engine, render) -> None:
    path = Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))

    def csrf(value: str) -> None:
        if not secrets.compare_digest(value, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")

    def profile() -> Candidate:
        return current_profile(engine, path)

    def persist(candidate: Candidate, **changes) -> None:
        new = Candidate.model_validate({**candidate.model_dump(mode="python"), **changes})
        save_profile(engine, new)

    @app.get("/profile", response_class=HTMLResponse)
    def profile_page(request: Request):
        candidate = profile()
        groups = {name: [] for name in candidate.skill_categories}
        groups[OTHER_SKILL_CATEGORY] = []
        for index, skill in enumerate(candidate.skills):
            groups[skill.category or OTHER_SKILL_CATEGORY].append((index, skill))
        # Keep the original indices for POST save/delete; sort only the view.
        for entries in groups.values():
            entries.sort(key=lambda entry: skill_category_sort_key(entry[1].name))
        if not groups[OTHER_SKILL_CATEGORY]:
            del groups[OTHER_SKILL_CATEGORY]
        return render(
            request,
            "profile.html",
            title="Mon profil",
            candidate=candidate,
            skill_groups=groups,
            cv_model_name=load_settings().for_task("cv").model,
            show_token_counter=(
                app.state.features.token_counter
                and provider_of(load_settings().for_task("analysis").model) == "ollama"
            ),
        )

    @app.post("/profile/presentation")
    async def update_presentation(request: Request):
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        presentation = str(form.get("presentation", ""))
        if len(presentation) > 100000:
            raise HTTPException(status_code=422, detail="Présentation trop longue")
        persist(profile(), presentation=presentation)
        return RedirectResponse("/profile#presentation", status_code=303)

    @app.post("/profile/{kind}/bulk")
    async def save_text_list(request: Request, kind: str):
        if kind not in ("skills", "qualities"):
            raise HTTPException(status_code=404, detail="Section inconnue")
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        raw = str(form.get("entries", ""))
        if len(raw) > 100000:
            raise HTTPException(status_code=422, detail="Formulaire trop long")
        names = [value.strip() for value in raw.split(",") if value.strip()]
        # Supprime les doublons insensibles à la casse, en gardant l'ordre et le texte.
        unique_names: list[str] = []
        seen: set[str] = set()
        for name in names:
            key = name.casefold()
            if key not in seen:
                unique_names.append(name)
                seen.add(key)
        try:
            if kind == "skills":
                existing = {item.name.casefold(): item for item in profile().skills}
                values = [
                    existing[name.casefold()].model_copy(update={"name": name})
                    if name.casefold() in existing
                    else Skill(name=name)
                    for name in unique_names
                ]
            else:
                values = unique_names
            persist(profile(), **{kind: values})
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse(f"/profile#{kind}", status_code=303)

    @app.post("/profile/skill_categories/save")
    async def add_skill_category(request: Request):
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        name = str(form.get("name", "")).strip()
        key = skill_category_key(name)
        if not name or len(name) > 160 or any(ord(char) < 32 for char in name):
            raise HTTPException(status_code=422, detail="Nom de catégorie invalide")
        if key == skill_category_key(OTHER_SKILL_CATEGORY):
            raise HTTPException(status_code=422, detail="La catégorie Autre est réservée")
        candidate = profile()
        if key in {skill_category_key(value) for value in candidate.skill_categories}:
            raise HTTPException(status_code=409, detail="Cette catégorie existe déjà")
        persist(candidate, skill_categories=[*candidate.skill_categories, name])
        return RedirectResponse("/profile#skills", status_code=303)

    @app.post("/profile/skill_categories/delete")
    async def delete_skill_category(request: Request):
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        key = skill_category_key(str(form.get("name", "")))
        if key == skill_category_key(OTHER_SKILL_CATEGORY):
            raise HTTPException(
                status_code=422, detail="La catégorie Autre ne peut pas être supprimée"
            )
        candidate = profile()
        if key not in {skill_category_key(value) for value in candidate.skill_categories}:
            raise HTTPException(status_code=404, detail="Catégorie introuvable")
        if any(skill_category_key(skill.category) == key for skill in candidate.skills):
            raise HTTPException(status_code=409, detail="La catégorie contient des compétences")
        persist(
            candidate,
            skill_categories=[
                name for name in candidate.skill_categories if skill_category_key(name) != key
            ],
        )
        return RedirectResponse("/profile#skills", status_code=303)

    @app.post("/profile/{kind}/save")
    async def save_item(request: Request, kind: str):
        if kind not in _FIELDS:
            raise HTTPException(status_code=404, detail="Section inconnue")
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        data = {str(key): str(value) for key, value in form.items()}
        if sum(map(len, data.values())) > 100000:
            raise HTTPException(status_code=422, detail="Formulaire trop long")
        try:
            index = int(data.get("index", "-1"))
            item = _item(kind, data)
            candidate = profile()
            if kind == "skills":
                key = skill_category_key(item.category)
                names = {skill_category_key(name): name for name in candidate.skill_categories}
                if key and key != skill_category_key(OTHER_SKILL_CATEGORY) and key not in names:
                    raise HTTPException(status_code=422, detail="Catégorie inconnue")
                item = item.model_copy(update={"category": names.get(key)})
            values = list(getattr(candidate, kind))
            if index == -1:
                values.append(item)
            elif 0 <= index < len(values):
                if kind == "skills":
                    # Keep stable IDs and historical facts not exposed in the form.
                    item = values[index].model_copy(
                        update={"name": item.name, "category": item.category}
                    )
                values[index] = item
            else:
                raise HTTPException(status_code=404, detail="Élément introuvable")
            persist(candidate, **{kind: values})
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse(f"/profile#{kind}", status_code=303)

    @app.post("/profile/{kind}/delete")
    async def delete_item(request: Request, kind: str):
        if kind not in _FIELDS:
            raise HTTPException(status_code=404, detail="Section inconnue")
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        try:
            index = int(str(form.get("index", "-1")))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Indice invalide") from exc
        candidate = profile()
        values = list(getattr(candidate, kind))
        if not 0 <= index < len(values):
            raise HTTPException(status_code=404, detail="Élément introuvable")
        values.pop(index)
        persist(candidate, **{kind: values})
        return RedirectResponse(f"/profile#{kind}", status_code=303)

    @app.get("/profile/tokens")
    async def token_count():
        # Mesure uniquement après sauvegarde : lit le YAML, jamais les brouillons.
        saved_text = profile_text(profile())
        configured = load_settings().for_task("analysis")
        try:
            result = await profile_token_info(saved_text)
        except (httpx.HTTPError, ValueError, OSError, TypeError, AttributeError):
            result = {
                "model": configured.model,
                "context_used": configured.num_ctx,
                "tokens": None,
                "method": "indisponible",
            }
        return JSONResponse(result)

    @app.get("/profile/fragment-tokens")
    async def profile_fragment_tokens():
        # Uniquement les données enregistrées dans profile.yaml.
        fragments = profile_fragments(profile())
        for group in ("experiences", "education", "projects", "languages", "urls"):
            items = [text for key, text in fragments.items() if key.startswith(group + ":")]
            fragments[group] = "\n".join(items)
        counts = await count_many(fragments, load_settings().for_task("analysis"))
        return JSONResponse({"counts": counts}, headers={"Cache-Control": "no-store"})

    @app.post("/profile/cv/upload", response_class=HTMLResponse)
    async def upload_cv(
        request: Request, csrf_token: Annotated[str, Form()], cv: Annotated[UploadFile, File()]
    ):
        csrf(csrf_token)
        filename = Path((cv.filename or "").replace("\\", "/")).name
        if Path(filename).suffix.lower() not in (".pdf", ".docx"):
            raise HTTPException(status_code=422, detail="Fichier PDF ou DOCX requis")
        content = await cv.read(MAX_CV_BYTES + 1)
        await cv.close()
        try:
            text = extract_cv_text(filename, content)
        except CvExtractionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        del content  # aucun fichier, texte ou analyse stocké sur disque / en BDD
        try:
            suggestions = await analyze_cv(text)
        except CvImportPrivacyError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=(
                    "Analyse du CV impossible avec le modèle LLM ; "
                    "vérifie les paramètres et réessaie"
                ),
            ) from exc
        existing = profile()
        for item in suggestions:
            item["duplicate"] = None
            kind = item["kind"]
            data = item["fields"]
            try:
                name = _item(kind, data)
                values = list(getattr(existing, kind))
                item["duplicate"] = next(
                    (i for i, entry in enumerate(values) if _same_entry(kind, entry, name)), None
                )
            except (ValueError, ValidationError):
                item["invalid"] = True
        return render(
            request,
            "profile_cv.html",
            title="Importer un CV",
            suggestions=suggestions,
            candidate=existing,
            kind_fields=_CV_IMPORT_FIELDS,
        )

    @app.post("/profile/cv/accept")
    async def accept_cv(request: Request):
        form = await request.form()
        csrf(str(form.get("csrf_token", "")))
        selected = set(form.getlist("selected"))
        if len(selected) > 60:
            raise HTTPException(status_code=422, detail="Trop de suggestions")
        candidate = profile()
        # Garder les objets Pydantic durant la détection et la fusion des doublons.
        # model_dump() convertirait ces entrées en dict, incompatibles avec _same_entry.
        data = {kind: list(getattr(candidate, kind)) for kind in _FIELDS}
        try:
            for key in sorted(selected, key=int):
                index = int(key)
                if not 0 <= index < 60:
                    raise ValueError("Sélection invalide")
                kind = str(form.get(f"kind_{index}", ""))
                if kind not in _FIELDS:
                    raise ValueError("Catégorie invalide")
                obj = _item(
                    kind,
                    {
                        field: str(form.get(f"{index}_{field}", ""))
                        for field in _CV_IMPORT_FIELDS[kind]
                    },
                    profile_fields=False,
                )
                values = list(data[kind])
                existing = next(
                    (i for i, entry in enumerate(values) if _same_entry(kind, entry, obj)), None
                )
                if existing is None:
                    values.append(obj)
                else:
                    # Ne jamais écraser une description déjà validée.
                    if kind not in ("experiences", "education", "projects", "languages"):
                        continue
                    old = values[existing]
                    merged = old.model_dump(mode="python")
                    for field in _CV_IMPORT_FIELDS[kind]:
                        incoming = getattr(obj, field)
                        existing_value = getattr(old, field)
                        if field == "description":
                            if incoming and incoming not in (existing_value or ""):
                                merged[field] = "\n\n".join(
                                    filter(None, [existing_value, incoming])
                                )
                        elif not existing_value and incoming:
                            merged[field] = incoming
                    values[existing] = type(old).model_validate(merged)
                data[kind] = values
            persist(candidate, **{kind: data[kind] for kind in _FIELDS})
        except (ValueError, ValidationError, KeyError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse("/profile", status_code=303)


def _same_entry(kind: str, original, incoming) -> bool:
    if kind in ("skills", "qualities"):
        a = original if isinstance(original, str) else original.name
        b = incoming if isinstance(incoming, str) else incoming.name
        return a.casefold() == b.casefold()
    if kind == "urls":
        return original.url == incoming.url
    if kind == "experiences":
        return (
            original.job_title.casefold() == incoming.job_title.casefold()
            and original.organization.casefold() == incoming.organization.casefold()
        )
    if kind == "education":
        return (
            original.qualification.casefold() == incoming.qualification.casefold()
            and original.institution.casefold() == incoming.institution.casefold()
        )
    if kind in ("projects", "languages"):
        return original.name.casefold() == incoming.name.casefold()
    return False
