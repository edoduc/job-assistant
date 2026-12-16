"""Tableau de bord local : lecture PostgreSQL et suivi manuel des annonces."""

import asyncio
import os
import secrets
from hashlib import sha256
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from job_assistant import __version__
from job_assistant.connectors.source_config import load_sources
from job_assistant.connectors.source_inventory import inventory
from job_assistant.core.config import load_searches
from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.duplicates import possible_cross_source_duplicates
from job_assistant.ingestion.field_values import city_name, known_remote_days
from job_assistant.ingestion.filtering import Compatibility
from job_assistant.ingestion.manual_url import (
    ImportError as ManualImportError,
)
from job_assistant.ingestion.manual_url import (
    build_pasted_offer,
    read_offer_url_with_source,
)
from job_assistant.matching import rank_job
from job_assistant.persistence.collection_control import (
    active_task,
    automation_state,
    enqueue_manual,
    latest_task,
    set_automation,
)
from job_assistant.persistence.job_metadata import (
    display_offer_metadata,
    experience_form_values,
    field_metadata_for_offer,
)
from job_assistant.persistence.llm_analysis import (
    enqueue as enqueue_semantic,
)
from job_assistant.persistence.llm_analysis import (
    latest_for_job,
)
from job_assistant.persistence.models import (
    CollectionRun,
    JobNotification,
    LlmJobAnalysis,
    SourceRun,
    SourceSnapshot,
    StoredJob,
    now_utc,
)
from job_assistant.persistence.notifications import mark_notification_read
from job_assistant.persistence.profile_store import current_profile
from job_assistant.persistence.repository import (
    delete_job_permanently,
    fingerprint,
    initial_job_fields,
    new_engine,
    save_manual_job,
)
from job_assistant.semantic.ollama import (
    SYSTEM,
    ConciseAnalysis,
    _make_prompt,
    split_user_prompt,
)
from job_assistant.semantic.settings import load_settings, provider_of
from job_assistant.semantic.token_count import count_chat_tokens, count_many
from job_assistant.web.cv_routes import install_cv_routes
from job_assistant.web.document_routes import install_document_routes
from job_assistant.web.features import NAVIGATION, load_features
from job_assistant.web.profile_routes import install_profile_routes
from job_assistant.web.saved_documents import install_saved_documents, job_key
from job_assistant.web.settings_routes import install_settings_routes

_ASSETS = Path(__file__).resolve().parent
_TEMPLATES = Jinja2Templates(directory=str(_ASSETS / "templates"))
# Use the content, not the application version: patches can change CSS while
# keeping the same version number. A new URL avoids reusing stale browser CSS.
_CSS_REVISION = sha256((_ASSETS / "static" / "app.css").read_bytes()).hexdigest()[:16]
_PROFILE_JS_REVISION = sha256((_ASSETS / "static" / "profile.js").read_bytes()).hexdigest()[:16]
_TEMPLATES.env.globals.update(
    app_version=__version__,
    city_name=city_name,
    css_revision=_CSS_REVISION,
    profile_js_revision=_PROFILE_JS_REVISION,
    asset_revisions={
        file.name: sha256(file.read_bytes()).hexdigest()[:16]
        for file in (_ASSETS / "static").glob("*.js")
    },
)
_PAGE_SIZE = 25


def safe_external_url(url: str | None) -> str | None:
    """Ne jamais laisser une URL d'annonce injecter un schéma dangereux."""
    if not url:
        return None
    parts = urlsplit(url)
    if parts.scheme in {"https", "http"} and parts.hostname:
        return url
    return None


_TEMPLATES.env.filters["safe_external_url"] = safe_external_url


def create_app(*, engine: Engine | None = None) -> FastAPI:
    """Fabrique injectable pour tester l'interface sans PostgreSQL réel."""
    if engine is None:
        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            raise RuntimeError("DATABASE_URL est requis pour démarrer l'interface web")
        engine = new_engine(database_url)

    app = FastAPI(title="Job Assistant", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine
    app.state.csrf_token = secrets.token_urlsafe(32)
    app.mount("/static", StaticFiles(directory=str(_ASSETS / "static")), name="static")

    app.state.features = load_features()

    @app.middleware("http")
    async def enforce_web_features(request: Request, call_next):
        features = app.state.features
        path = request.url.path
        if path == "/" and not features.tabs.dashboard:
            if features.home is not None:
                return RedirectResponse(features.home, status_code=302)
            return HTMLResponse("Tous les onglets sont désactivés.", status_code=404)
        if not features.allows(path):
            return JSONResponse({"detail": "Fonctionnalité désactivée"}, status_code=404)
        return await call_next(request)

    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )

    def render(request: Request, name: str, **context: object) -> HTMLResponse:
        return _TEMPLATES.TemplateResponse(
            request=request,
            name=name,
            context={
                "csrf_token": app.state.csrf_token,
                "features": app.state.features,
                "navigation": NAVIGATION,
                **context,
            },
        )

    def selected_search(search_id: str | None):
        config = load_searches(Path(os.getenv("SEARCH_CONFIG_PATH", "config/searches.yaml")))
        enabled = [search for search in config.searches if search.enabled]
        if search_id:
            for search in enabled:
                if search.id == search_id:
                    return search, enabled
            raise HTTPException(status_code=404, detail="Recherche introuvable")
        if not enabled:
            raise HTTPException(status_code=503, detail="Aucune recherche active")
        return enabled[0], enabled

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request):
        with Session(engine) as session:
            total = session.scalar(select(func.count()).select_from(StoredJob)) or 0
            open_count = (
                session.scalar(
                    select(func.count()).select_from(StoredJob).where(StoredJob.status == "OPEN")
                )
                or 0
            )
            favorites = (
                session.scalar(
                    select(func.count())
                    .select_from(StoredJob)
                    .where(StoredJob.favorite.is_(True), StoredJob.status != "REJECTED")
                )
                or 0
            )
            rejected = (
                session.scalar(
                    select(func.count())
                    .select_from(StoredJob)
                    .where(StoredJob.status == "REJECTED")
                )
                or 0
            )
            unread = (
                session.scalar(
                    select(func.count())
                    .select_from(JobNotification)
                    .join(StoredJob, StoredJob.id == JobNotification.job_id)
                    .where(JobNotification.read_at.is_(None), StoredJob.status != "REJECTED")
                )
                or 0
            )
            runs = session.scalars(
                select(CollectionRun).order_by(CollectionRun.id.desc()).limit(5)
            ).all()
            return render(
                request,
                "dashboard.html",
                title="Vue d'ensemble",
                total=total,
                open_count=open_count,
                favorites=favorites,
                rejected=rejected,
                runs=runs,
                unread=unread,
            )

    def queue_analysis(
        job_id: int, *, force: bool = False, prompts: dict[str, str] | None = None
    ) -> None:
        current, _ = selected_search(None)
        candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )
        params = load_settings().for_task("analysis")
        if prompts is None:
            with Session(engine) as session:
                stored = session.get(StoredJob, job_id)
                if stored is None:
                    raise LookupError("Annonce introuvable")
                prompts = stored.analysis_prompts
        enqueue_semantic(
            engine,
            job_id,
            candidate,
            current,
            params.model,
            force=force,
            settings=params.model_dump(),
            prompts=prompts,
        )

    def verify_csrf(csrf_token: str) -> None:
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")

    @app.get("/jobs", response_class=HTMLResponse)
    def jobs(
        request: Request,
        rejected: bool = False,
        page: Annotated[int, Query(ge=1, le=100000)] = 1,
        page_size: Annotated[int, Query()] = 25,
        favorite: bool = False,
        title: Annotated[str, Query(max_length=150)] = "",
        company: Annotated[str, Query(max_length=150)] = "",
        city: Annotated[str, Query(max_length=150)] = "",
        contract: Annotated[str, Query(max_length=40)] = "",
        remote: Annotated[str, Query(max_length=40)] = "",
        sort: Annotated[str, Query()] = "recent",
    ):
        if page_size not in {10, 25, 50, 100}:
            raise HTTPException(status_code=422, detail="Pagination invalide")
        if sort not in {"recent", "skills", "aspirations", "applied"}:
            raise HTTPException(status_code=422, detail="Tri inconnu")
        with Session(engine) as session:
            stmt = select(StoredJob)
            stmt = stmt.where(
                StoredJob.status == "REJECTED" if rejected else StoredJob.status != "REJECTED"
            )
            if favorite:
                stmt = stmt.where(StoredJob.favorite.is_(True))
            for field, query in ((StoredJob.title, title), (StoredJob.company, company)):
                if query.strip():
                    stmt = stmt.where(field.ilike(f"%{query.strip()}%"))
            records = session.scalars(stmt).all()
            ids = [job.id for job in records]
            last_success: dict[int, dict] = {}
            if ids:
                successes = session.scalars(
                    select(LlmJobAnalysis)
                    .where(
                        LlmJobAnalysis.job_id.in_(ids),
                        LlmJobAnalysis.status == "SUCCESS",
                    )
                    .order_by(LlmJobAnalysis.id.desc())
                ).all()
                for analysis in successes:
                    last_success.setdefault(analysis.job_id, analysis.result or {})
            rows = []
            for job in records:
                offer = JobOffer.model_validate(job.payload)
                field_metadata = job.field_metadata or field_metadata_for_offer(offer)
                row = {
                    "stored": job,
                    "result": last_success.get(job.id, {}),
                    "offer": offer,
                    "metadata_display": display_offer_metadata(
                        offer, field_metadata, job.remote_days
                    ),
                }
                if (
                    city.strip()
                    and city.casefold() not in row["metadata_display"]["location"].casefold()
                ):
                    continue
                if contract and offer.contract_type.value != contract:
                    continue
                if remote:
                    if remote in {str(n) for n in range(6)}:
                        days = int(remote)
                        label = f"{days} {'jour' if days == 1 else 'jours'}/semaine"
                        if row["metadata_display"]["telework"] != label:
                            continue
                    elif offer.remote_policy.value != remote:
                        continue
                rows.append(row)
            if sort in {"skills", "aspirations"}:
                key = "skills_score" if sort == "skills" else "aspirations_score"
                rows.sort(
                    key=lambda row: (
                        row["result"].get(key) is None,
                        -(row["result"].get(key) or 0),
                        -row["stored"].id,
                    )
                )
            elif sort == "applied":
                rows.sort(
                    key=lambda row: (
                        row["stored"].applied_at is not None,
                        row["stored"].last_seen_at,
                        row["stored"].id,
                    ),
                    reverse=True,
                )
            else:
                rows.sort(
                    key=lambda row: (row["stored"].last_seen_at, row["stored"].id), reverse=True
                )
            total = len(rows)
            rows = rows[(page - 1) * page_size : page * page_size]
            return render(
                request,
                "jobs.html",
                title="Annonces",
                rows=rows,
                rejected=rejected,
                page=page,
                count=total,
                page_size=page_size,
                favorite=favorite,
                title_filter=title,
                company_filter=company,
                city_filter=city,
                contract=contract,
                remote=remote,
                sort=sort,
                last_page=max(1, (total + page_size - 1) // page_size),
                import_error=request.query_params.get("import_error", ""),
            )

    def _apply_manual_metadata(offer: JobOffer, city: str, contract: str) -> JobOffer:
        city = city.strip()
        if city == "-":
            city = ""
        if len(city) > 150:
            raise HTTPException(status_code=422, detail="Ville trop longue")
        if contract not in {"", "CDI", "CDD", "INTERIM", "FREELANCE", "INTERNSHIP"}:
            raise HTTPException(status_code=422, detail="Contrat invalide")
        updates = {}
        if city:
            updates["location_text"] = city_name(city) or city
        if contract:
            updates["contract_type"] = ContractType(contract)
        return offer.model_copy(update=updates) if updates else offer

    def _save_manual_city(job_id: int, created: bool, city: str) -> None:
        # La ville explicitement saisie est une donnée utilisateur fiable,
        # disponible dans le tableau avant la première réponse du LLM.
        if created and city.strip() and city.strip() != "-":
            with Session(engine) as session, session.begin():
                stored = session.get(StoredJob, job_id)
                if stored is not None:
                    stored.city = city_name(city)

    @app.post("/jobs/import")
    def import_job(
        request: Request,
        csrf_token: Annotated[str, Form()],
        url: Annotated[str, Form()],
        city: Annotated[str, Form(max_length=150)] = "",
        contract: Annotated[str, Form()] = "",
    ):
        """Importer une fiche volontaire, même si son titre n'est pas ciblé."""
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        if len(url) > 2048:
            raise HTTPException(status_code=422, detail="URL trop longue")
        try:
            imported = asyncio.run(read_offer_url_with_source(url.strip()))
        except ManualImportError as exc:
            # Montrer un message lisible sans journaliser de texte personnel.
            from urllib.parse import quote

            return RedirectResponse(
                url="/jobs?import_error=" + quote(str(exc), safe=""),
                status_code=303,
            )
        offer = _apply_manual_metadata(imported.offer, city, contract)
        job_id, created = save_manual_job(
            engine,
            offer,
            source_payload=imported.source_payload,
            source_payload_kind=imported.source_payload_kind,
            manual_fields={
                **({"location": city.strip()} if city.strip() and city.strip() != "-" else {}),
                **({"contract": contract} if contract else {}),
            },
        )
        _save_manual_city(job_id, created, city)
        if created:
            queue_analysis(job_id)
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/import/paste")
    def import_pasted_job(
        csrf_token: Annotated[str, Form()],
        url: Annotated[str, Form()],
        description: Annotated[str, Form()],
        title: Annotated[str, Form()] = "",
        company: Annotated[str, Form()] = "",
        city: Annotated[str, Form(max_length=150)] = "",
        contract: Annotated[str, Form()] = "",
    ):
        """Solution de secours explicite lorsque l'extraction HTTP échoue."""
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        if len(url) > 2048 or len(description) > 30000 or len(title) > 500 or len(company) > 300:
            raise HTTPException(status_code=422, detail="Champ trop long")
        try:
            offer = build_pasted_offer(
                url.strip(),
                title=title,
                company=company,
                description=description,
                location=city,
            )
            offer = _apply_manual_metadata(offer, city, contract)
        except ManualImportError as exc:
            from urllib.parse import quote

            return RedirectResponse(
                url="/jobs?import_error=" + quote(str(exc), safe=""),
                status_code=303,
            )
        job_id, created = save_manual_job(
            engine,
            offer,
            source_payload={
                "title": title,
                "company": company,
                "location": city,
                "description": description,
            },
            source_payload_kind="manual-form",
            manual_fields={
                **({"title": title.strip()} if title.strip() not in {"", "-"} else {}),
                **({"company": company.strip()} if company.strip() not in {"", "-"} else {}),
                **({"location": city.strip()} if city.strip() and city.strip() != "-" else {}),
                **({"contract": contract} if contract else {}),
            },
        )
        _save_manual_city(job_id, created, city)
        if created:
            queue_analysis(job_id)
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    def _candidate():
        return current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )

    def _prompt_for(offer: JobOffer) -> tuple[str, str]:
        return SYSTEM, _make_prompt(offer, _candidate(), retry=False)

    async def _job_token_counts(
        job_id: int,
        system_override: str | None = None,
        user_override: str | None = None,
    ) -> JSONResponse:
        with Session(engine) as session:
            job = session.get(StoredJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            offer = JobOffer.model_validate(job.payload)
        candidate = _candidate()
        settings = load_settings().for_task("analysis")
        if provider_of(settings.model) != "ollama":
            return JSONResponse(
                {
                    "model": settings.model,
                    "max": settings.num_ctx,
                    "parts": {"Profil": None, "Annonce": None, "Instructions": None},
                    "prompt_total": None,
                    "reserved": settings.num_predict,
                    "unavailable": (
                        "Comptage des tokens indisponible pour ce modèle en ligne : "
                        "le service n'expose pas son tokenizer."
                    ),
                },
                headers={"Cache-Control": "no-store"},
            )
        saved = job.analysis_prompts or {}
        system = system_override if system_override is not None else saved.get("system", SYSTEM)
        user = (
            user_override
            if user_override is not None
            else saved.get("user") or _make_prompt(offer, candidate, retry=False)
        )
        if len(system) > 16000 or len(user) > 100000:
            raise HTTPException(status_code=422, detail="Prompt trop long")
        try:
            # Un prompt libre sans les balises du modèle ne permet pas une répartition fiable.
            blocks = split_user_prompt(user)
            fragments = (
                {"Profil": blocks[0], "Annonce": blocks[1], "Instructions": system}
                if blocks
                else None
            )
            counts = (
                await count_many(fragments, settings)
                if fragments is not None
                else {name: None for name in ("Profil", "Annonce", "Instructions")}
            )
            chat_total = await count_chat_tokens(
                system, user, settings, ConciseAnalysis.model_json_schema()
            )
            # Le nombre exact du CHAT inclut le gabarit du modèle et les
            # frontières entre fragments. On affecte ce surcoût à Instructions.
            if chat_total is not None and all(
                isinstance(counts.get(key), int) for key in ("Profil", "Annonce")
            ):
                residual = chat_total - counts["Profil"] - counts["Annonce"]
                counts["Instructions"] = residual if residual >= 0 else None
        except Exception:
            counts = {name: None for name in ("Profil", "Annonce", "Instructions")}
            chat_total = None
        return JSONResponse(
            {
                "model": settings.model,
                "max": settings.num_ctx,
                "parts": counts,
                "prompt_total": chat_total,
                "reserved": settings.num_predict,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/jobs/{job_id}/tokens")
    async def job_tokens(job_id: int):
        return await _job_token_counts(job_id)

    @app.post("/jobs/{job_id}/tokens")
    async def edited_job_tokens(job_id: int, request: Request):
        if not app.state.features.prompt_editor:
            raise HTTPException(status_code=404, detail="Éditeur de prompts désactivé")
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="Prompt invalide")
        verify_csrf(str(payload.get("csrf_token", "")))
        system = payload.get("system_prompt")
        user = payload.get("user_prompt")
        if not isinstance(system, str) or not isinstance(user, str) or not system or not user:
            raise HTTPException(status_code=422, detail="Prompt invalide")
        return await _job_token_counts(job_id, system, user)

    @app.get("/jobs/{job_id}/analysis-status")
    def analysis_status(job_id: int):
        with Session(engine) as session:
            if session.get(StoredJob, job_id) is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
        success, activity = latest_for_job(engine, job_id)
        state = activity.status if activity else "SUCCESS" if success else "NONE"
        return JSONResponse(
            {
                "status": state,
                "analysis_id": success.id if success else None,
                "error": activity.error if activity and state == "FAILED" else None,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_detail(request: Request, job_id: int):
        with Session(engine) as session:
            stored = session.get(StoredJob, job_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Offre introuvable")
            if stored.opened_at is None:
                stored.opened_at = now_utc()
                session.commit()
            offer = JobOffer.model_validate(stored.payload)
            source_snapshot = (
                session.get(SourceSnapshot, stored.source_snapshot_id)
                if stored.source_snapshot_id is not None
                else None
            )
            source_payload = source_snapshot.payload if source_snapshot else stored.source_payload
            field_metadata = stored.field_metadata or field_metadata_for_offer(offer)
            metadata_display = display_offer_metadata(offer, field_metadata, stored.remote_days)
            semantic, semantic_activity = latest_for_job(engine, job_id)
            if semantic is None and semantic_activity is None and stored.status != "REJECTED":
                queue_analysis(job_id)
                semantic, semantic_activity = latest_for_job(engine, job_id)
            configuration = load_settings()
            llm_settings = configuration.for_task("analysis")
            task_settings = {
                task: configuration.for_task(task) for task in ("analysis", "cv", "letter")
            }
            default_system, default_user = (
                _prompt_for(offer) if app.state.features.prompt_editor else ("", "")
            )
            return render(
                request,
                "detail.html",
                title=metadata_display["title"],
                stored=stored,
                offer=offer,
                field_metadata=field_metadata,
                metadata_display=metadata_display,
                source_payload=source_payload,
                source_payload_kind=stored.source_payload_kind,
                experience_form=experience_form_values(offer, field_metadata),
                remote_days_form=(
                    metadata_display["telework"].split()[0]
                    if metadata_display["telework"] != "-"
                    else ""
                ),
                analysis_stale=request.query_params.get("metadata_updated") == "1",
                semantic=semantic,
                semantic_activity=semantic_activity,
                model_settings=llm_settings,
                task_settings=task_settings,
                provider_of=provider_of,
                default_system_prompt=default_system,
                default_user_prompt=default_user,
                show_token_counter=(
                    app.state.features.token_counter and provider_of(llm_settings.model) == "ollama"
                ),
                saved_system_prompt=(stored.analysis_prompts or {}).get("system"),
                saved_user_prompt=(stored.analysis_prompts or {}).get("user"),
                analysis_schema=ConciseAnalysis.model_json_schema(),
            )

    @app.post("/jobs/{job_id}/metadata")
    def update_job_metadata(
        job_id: int,
        csrf_token: Annotated[str, Form()],
        title: Annotated[str, Form(max_length=500)] = "",
        company: Annotated[str, Form(max_length=300)] = "",
        location: Annotated[str, Form(max_length=300)] = "",
        metadata_format: Annotated[str, Form()] = "",
        experience_years: Annotated[str | None, Form()] = None,
        remote_days: Annotated[str | None, Form()] = None,
        experience_mode: Annotated[str, Form()] = "unknown",
        experience_min: Annotated[str, Form()] = "",
        experience_max: Annotated[str, Form()] = "",
        experience_text: Annotated[str, Form(max_length=300)] = "",
        contract: Annotated[str, Form()] = "UNKNOWN",
        telework: Annotated[str, Form()] = "UNKNOWN",
    ):
        verify_csrf(csrf_token)
        # Le formulaire simplifié conserve les données et provenances des champs inchangés.
        simple = (
            metadata_format == "simple" or experience_years is not None or remote_days is not None
        )

        def clean(value: str) -> str:
            value = value.strip()
            return "" if value == "-" else value

        def number(value: str, maximum: int, field: str) -> int | None:
            value = clean(value)
            if not value:
                return None
            try:
                parsed = int(value)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=f"{field} invalide") from exc
            if not 0 <= parsed <= maximum:
                raise HTTPException(status_code=422, detail=f"{field} : entre 0 et {maximum}")
            return parsed

        title, company, location = map(clean, (title, company, location))
        contract = clean(contract) or "UNKNOWN"
        allowed_contracts = (
            {"CDI", "CDD", "INTERIM", "UNKNOWN"}
            if simple
            else {item.value for item in ContractType}
        )
        if contract not in allowed_contracts:
            raise HTTPException(status_code=422, detail="Type de contrat invalide")
        if simple:
            minimum = number(experience_years or "", 60, "Expérience")
            maximum = None
            days = number(remote_days or "", 5, "Télétravail")
            telework = (
                "UNKNOWN"
                if days is None
                else "ONSITE"
                if days == 0
                else "REMOTE"
                if days == 5
                else "HYBRID"
            )
            requirements = (
                []
                if minimum is None
                else [
                    {
                        "min_years": minimum,
                        "max_years": None,
                        "mandatory": True,
                        "evidence": "Correction manuelle",
                    }
                ]
            )
        else:
            # Compatibilité avec les anciens formulaires et appels locaux.
            if experience_mode not in {"unknown", "range", "qualitative"}:
                raise HTTPException(status_code=422, detail="Type d'expérience invalide")
            if telework not in {item.value for item in RemotePolicy}:
                raise HTTPException(status_code=422, detail="Modalité de télétravail invalide")
            requirements = []
            if experience_mode == "range":
                minimum = number(experience_min, 60, "Expérience")
                maximum = number(experience_max, 60, "Expérience")
                if (minimum is None and maximum is None) or (
                    minimum is not None and maximum is not None and maximum < minimum
                ):
                    raise HTTPException(status_code=422, detail="Bornes d'expérience invalides")
                requirements = [
                    {
                        "min_years": minimum,
                        "max_years": maximum,
                        "mandatory": True,
                        "evidence": "Correction manuelle",
                    }
                ]
            elif experience_mode == "qualitative":
                if not experience_text.strip():
                    raise HTTPException(status_code=422, detail="Préciser l'expérience qualitative")
                requirements = [
                    {
                        "min_years": None,
                        "max_years": None,
                        "mandatory": True,
                        "evidence": experience_text,
                        "qualitative": experience_text,
                    }
                ]
            days = known_remote_days(RemotePolicy(telework), None)

        with Session(engine) as session, session.begin():
            stored = session.get(StoredJob, job_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            offer = JobOffer.model_validate(stored.payload)
            metadata = dict(stored.field_metadata or field_metadata_for_offer(offer))
            before = display_offer_metadata(offer, metadata, stored.remote_days)
            updated = offer.model_copy(
                update={
                    "title": title or "Intitulé non renseigné",
                    "company": company or "Entreprise non renseignée",
                    "location_text": city_name(location) or None,
                    "experience_requirements": requirements,
                    "contract_type": ContractType(contract),
                    "remote_policy": RemotePolicy(telework),
                }
            )
            proposed_metadata = field_metadata_for_offer(updated)
            proposed_metadata["telework"]["manual_override"] = True
            proposed_metadata["telework"]["status"] = "known" if days is not None else "unknown"
            after = display_offer_metadata(updated, proposed_metadata, days)
            if not location:
                after["location"] = "-"
            # Une valeur effacée explicitement depuis une valeur connue reste protégée.
            fields = {
                "title": "title",
                "company": "company",
                "location": "location_text",
                "experience": "experience_requirements",
                "contract": "contract_type",
                "telework": "remote_policy",
            }
            changed = (
                set(fields) if not simple else {key for key in fields if before[key] != after[key]}
            )
            if simple and not location and before["location"] != "-":
                changed.add("location")
            updates = {fields[key]: getattr(updated, fields[key]) for key in changed}
            updated = offer.model_copy(update=updates)
            for field in changed:
                metadata[field] = {
                    "provenance": "manual",
                    "status": (
                        "known"
                        if after[field] != "-"
                        or (not simple and field == "experience" and requirements)
                        else "invalidated"
                    ),
                    "evidence": None,
                    "manual_override": True,
                }
            stored.payload = updated.model_dump(mode="json")
            stored.field_metadata = metadata
            stored.title, stored.company = updated.title, updated.company
            derived = initial_job_fields(updated)
            for field, attr in (
                ("location", "city"),
                ("experience", "experience_years"),
                ("contract", "contract_label"),
                ("telework", "remote_label"),
            ):
                if field in changed:
                    setattr(stored, attr, derived[attr])
            if "telework" in changed:
                stored.remote_days = days
            stored.fingerprint = fingerprint(updated)
        return RedirectResponse(
            url=f"/jobs/{job_id}" + ("?metadata_updated=1" if changed else ""),
            status_code=303,
        )

    @app.post("/jobs/{job_id}/prompt")
    def save_job_prompt(
        job_id: int,
        csrf_token: Annotated[str, Form()],
        system_prompt: Annotated[str, Form()],
        user_prompt: Annotated[str, Form()],
    ):
        verify_csrf(csrf_token)
        if not (system_prompt.strip() and user_prompt.strip()):
            raise HTTPException(status_code=422, detail="Prompt incomplet")
        if len(system_prompt) > 16000 or len(user_prompt) > 100000:
            raise HTTPException(status_code=422, detail="Prompt trop long")
        with Session(engine) as session, session.begin():
            stored = session.get(StoredJob, job_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            offer = JobOffer.model_validate(stored.payload)
            default_system, default_user = _prompt_for(offer)
            if system_prompt == default_system and user_prompt == default_user:
                stored.analysis_prompts = None
            else:
                stored.analysis_prompts = {
                    "system": system_prompt,
                    "user": user_prompt,
                }
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/prompt/reset")
    def reset_job_prompt(job_id: int, csrf_token: Annotated[str, Form()]):
        verify_csrf(csrf_token)
        with Session(engine) as session, session.begin():
            stored = session.get(StoredJob, job_id)
            if stored is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            stored.analysis_prompts = None
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/analyze")
    def request_semantic_analysis(
        job_id: int,
        csrf_token: Annotated[str, Form()],
        system_prompt: Annotated[str | None, Form()] = None,
        user_prompt: Annotated[str | None, Form()] = None,
    ):
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        prompts = None
        if system_prompt is not None or user_prompt is not None:
            if not app.state.features.prompt_editor:
                raise HTTPException(status_code=404, detail="Éditeur de prompts désactivé")
            if not system_prompt or not user_prompt:
                raise HTTPException(status_code=422, detail="Prompt incomplet")
            if len(system_prompt) > 16000 or len(user_prompt) > 100000:
                raise HTTPException(status_code=422, detail="Prompt trop long")
            prompts = {"system": system_prompt, "user": user_prompt}
        try:
            queue_analysis(job_id, force=True, prompts=prompts)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/analyze/retry")
    def retry_semantic_analysis(job_id: int, csrf_token: Annotated[str, Form()]):
        # Une nouvelle analyse est toujours possible, même après un succès.
        return request_semantic_analysis(job_id, csrf_token)

    @app.post("/jobs/{job_id}/favorite")
    def toggle_favorite(job_id: int, csrf_token: Annotated[str, Form()], request: Request):
        verify_csrf(csrf_token)
        with Session(engine) as session, session.begin():
            job = session.get(StoredJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            job.favorite = not job.favorite
            is_favorite = job.favorite
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            return JSONResponse({"favorite": is_favorite})
        return RedirectResponse(url="/jobs", status_code=303)

    @app.post("/jobs/{job_id}/applied")
    def set_applied(
        job_id: int,
        csrf_token: Annotated[str, Form()],
        applied: Annotated[bool, Form()],
    ):
        verify_csrf(csrf_token)
        with Session(engine) as session, session.begin():
            job = session.get(StoredJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            if applied and job.applied_at is None:
                job.applied_at = now_utc()
            elif not applied:
                job.applied_at = None
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/reject")
    def reject_job(job_id: int, csrf_token: Annotated[str, Form()]):
        verify_csrf(csrf_token)
        with Session(engine) as session, session.begin():
            job = session.get(StoredJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            job.status = "REJECTED"
        return RedirectResponse(url="/jobs", status_code=303)

    @app.post("/jobs/{job_id}/delete")
    def delete_job(
        job_id: int,
        csrf_token: Annotated[str, Form()],
        confirm_delete: Annotated[str, Form()] = "",
    ):
        verify_csrf(csrf_token)
        if confirm_delete != "yes":
            raise HTTPException(status_code=422, detail="Confirmation de suppression requise")
        try:
            key = job_key(app, job_id)
            delete_job_permanently(engine, job_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            app.state.document_store.delete_all(key)
        except OSError:
            raise HTTPException(
                status_code=503,
                detail="Annonce supprimée ; nettoyage des documents locaux impossible.",
            ) from None
        return RedirectResponse(url="/jobs", status_code=303)

    @app.post("/jobs/{job_id}/restore")
    def restore_job(job_id: int, csrf_token: Annotated[str, Form()]):
        verify_csrf(csrf_token)
        with Session(engine) as session, session.begin():
            job = session.get(StoredJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Annonce introuvable")
            if job.status == "REJECTED":
                job.status = "OPEN"
        return RedirectResponse(url="/jobs?rejected=true", status_code=303)

    @app.get("/duplicates", response_class=HTMLResponse)
    def duplicates(request: Request):
        """Rapprochements conservateurs ; aucune ligne n'est effacée ou fusionnée."""
        with Session(engine) as session:
            records = session.scalars(
                select(StoredJob)
                .where(StoredJob.status == "OPEN")
                .order_by(StoredJob.id.desc())
                .limit(5000)
            ).all()
            offers = []
            by_identity = {}
            for stored in records:
                offer = JobOffer.model_validate(stored.payload)
                offers.append(offer)
                by_identity[(offer.source_id, offer.external_id)] = stored.id
            groups = possible_cross_source_duplicates(offers)
            matched = [
                [(by_identity[(offer.source_id, offer.external_id)], offer) for offer in group]
                for group in groups[:50]
            ]
            return render(
                request,
                "duplicates.html",
                title="Doublons possibles",
                groups=matched,
                scanned=len(records),
            )

    @app.get("/ranking", response_class=HTMLResponse)
    def ranking(
        request: Request,
        search: Annotated[str, Query(max_length=100)] = "",
        min_score: Annotated[int | None, Query(ge=0, le=100)] = None,
        include_incompatible: bool = False,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ):
        current, available = selected_search(search or None)
        profile_candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )
        threshold = current.minimum_score if min_score is None else min_score
        with Session(engine) as session:
            records = session.scalars(
                select(StoredJob).where(StoredJob.status == "OPEN").order_by(StoredJob.id)
            ).all()
            ranked = []
            for stored in records:
                entry = rank_job(
                    JobOffer.model_validate(stored.payload), profile_candidate, current
                )
                semantic, _activity = latest_for_job(engine, stored.id)
                if semantic and semantic.status == "SUCCESS" and semantic.result:
                    from dataclasses import replace

                    entry = replace(
                        entry,
                        score=int(semantic.result["score"]),
                        compatibility=Compatibility(semantic.result["compatibility"]),
                    )
                if entry.score < threshold:
                    continue
                if not include_incompatible and entry.compatibility == Compatibility.INCOMPATIBLE:
                    continue
                ranked.append((stored.id, entry))
            ranked.sort(key=lambda item: (-item[1].score, item[0]))
            return render(
                request,
                "ranking.html",
                title="Classement",
                results=ranked[:limit],
                total=len(ranked),
                searches=available,
                selected=current,
                min_score=threshold,
                include_incompatible=include_incompatible,
                limit=limit,
            )

    @app.post("/ranking/analyze-batch")
    def queue_semantic_batch(
        csrf_token: Annotated[str, Form()], search: Annotated[str, Form()] = ""
    ):
        """Préparer au plus dix analyses par clic, sans requête Ollama dans FastAPI."""
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        current, _ = selected_search(search or None)
        candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )
        settings = load_settings().for_task("analysis")
        with Session(engine) as session:
            records = session.scalars(
                select(StoredJob)
                .where(StoredJob.status == "OPEN")
                .order_by(StoredJob.id.desc())
                .limit(500)
            ).all()
            ranked = [
                (record.id, rank_job(JobOffer.model_validate(record.payload), candidate, current))
                for record in records
            ]
        ranked = sorted(
            (pair for pair in ranked if pair[1].compatibility != Compatibility.INCOMPATIBLE),
            key=lambda pair: -pair[1].score,
        )
        for job_id, _entry in ranked[:10]:
            enqueue_semantic(
                engine,
                job_id,
                candidate,
                current,
                settings.model,
                force=True,
                settings=settings.model_dump(),
            )
        return RedirectResponse(url=f"/ranking?search={current.id}", status_code=303)

    @app.get("/notifications", response_class=HTMLResponse)
    def notifications(request: Request, unread_only: bool = False):
        with Session(engine) as session:
            stmt = (
                select(JobNotification, StoredJob)
                .join(StoredJob, StoredJob.id == JobNotification.job_id)
                .where(StoredJob.status != "REJECTED")
            )
            if unread_only:
                stmt = stmt.where(JobNotification.read_at.is_(None))
            rows = session.execute(stmt.order_by(JobNotification.id.desc()).limit(100)).all()
            return render(
                request,
                "notifications.html",
                title="Notifications",
                rows=rows,
                unread_only=unread_only,
            )

    @app.post("/notifications/{notification_id}/read")
    def read_notification(notification_id: int, csrf_token: Annotated[str, Form()]):
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        if not mark_notification_read(engine, notification_id):
            raise HTTPException(status_code=404, detail="Notification introuvable")
        return RedirectResponse(url="/notifications", status_code=303)

    @app.post("/runs/automation")
    def toggle_automation(csrf_token: Annotated[str, Form()], enabled: Annotated[str, Form()]):
        verify_csrf(csrf_token)
        if enabled not in {"true", "false"}:
            raise HTTPException(status_code=422, detail="Valeur d'activation invalide")
        set_automation(engine, enabled == "true")
        return RedirectResponse(url="/runs", status_code=303)

    @app.post("/runs/manual")
    def queue_manual(csrf_token: Annotated[str, Form()]):
        verify_csrf(csrf_token)
        # Une tâche en attente ou en cours empêche la création d'un doublon.
        enqueue_manual(engine)
        return RedirectResponse(url="/runs", status_code=303)

    @app.get("/runs/status", response_class=JSONResponse)
    def run_status():
        control = automation_state(engine)
        task = active_task(engine) or latest_task(engine)
        payload = {
            "automation_enabled": control.enabled,
            "worker_online": control.worker_online(),
            "task": None
            if task is None
            else {
                "id": task.id,
                "status": task.status,
                "kind": task.kind,
                "source_total": task.source_total,
                "source_done": task.source_done,
                "current_source": task.current_source,
                "run_id": task.run_id,
                "notification_count": task.notification_count,
                "error": task.error,
            },
        }
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.get("/runs", response_class=HTMLResponse)
    def runs(request: Request):
        with Session(engine) as session:
            records = session.scalars(
                select(CollectionRun).order_by(CollectionRun.id.desc()).limit(50)
            ).all()
            failures = (
                session.execute(
                    select(SourceRun)
                    .where(SourceRun.success.is_(False))
                    .order_by(SourceRun.id.desc())
                    .limit(20)
                )
                .scalars()
                .all()
            )
            return render(
                request,
                "runs.html",
                title="Collectes",
                runs=records,
                failures=failures,
                automation=automation_state(engine),
                task=active_task(engine) or latest_task(engine),
                sources_inventory=inventory(
                    engine,
                    load_sources(Path(os.getenv("SOURCES_CONFIG_PATH", "config/sources.yaml"))),
                ),
            )

    install_profile_routes(app, engine, render)
    install_saved_documents(app)
    install_cv_routes(app, engine, _candidate)
    install_document_routes(app, engine, _candidate)
    install_settings_routes(app, render)
    return app
