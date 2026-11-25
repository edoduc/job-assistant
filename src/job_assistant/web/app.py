"""Tableau de bord local : lecture PostgreSQL et suivi manuel des annonces."""

import asyncio
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from job_assistant.connectors.source_config import load_sources
from job_assistant.connectors.source_inventory import inventory
from job_assistant.core.config import load_searches
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.duplicates import possible_cross_source_duplicates
from job_assistant.ingestion.filtering import Compatibility
from job_assistant.ingestion.manual_url import (
    ImportError as ManualImportError,
)
from job_assistant.ingestion.manual_url import (
    build_pasted_offer,
    read_offer_url,
)
from job_assistant.ingestion.summary import profile_analysis
from job_assistant.matching import rank_job
from job_assistant.persistence.collection_control import (
    active_task,
    automation_state,
    enqueue_manual,
    latest_task,
    set_automation,
)
from job_assistant.persistence.llm_analysis import (
    cache_key as semantic_key,
)
from job_assistant.persistence.llm_analysis import (
    enqueue as enqueue_semantic,
)
from job_assistant.persistence.llm_analysis import (
    lookup as lookup_semantic,
)
from job_assistant.persistence.llm_analysis import (
    retry_failed as retry_semantic,
)
from job_assistant.persistence.models import (
    CollectionRun,
    JobNotification,
    JobReview,
    SourceRun,
    StoredJob,
)
from job_assistant.persistence.notifications import mark_notification_read
from job_assistant.persistence.profile_store import current_profile
from job_assistant.persistence.repository import new_engine, save_manual_job
from job_assistant.persistence.reviews import ReviewStatus, set_review
from job_assistant.web.profile_routes import install_profile_routes

_ASSETS = Path(__file__).resolve().parent
_TEMPLATES = Jinja2Templates(directory=str(_ASSETS / "templates"))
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
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"]
    )
    app.state.engine = engine
    app.state.csrf_token = secrets.token_urlsafe(32)
    app.mount("/static", StaticFiles(directory=str(_ASSETS / "static")), name="static")

    def render(request: Request, name: str, **context: object) -> HTMLResponse:
        return _TEMPLATES.TemplateResponse(
            request=request,
            name=name,
            context={"csrf_token": app.state.csrf_token, **context},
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
            saved = (
                session.scalar(
                    select(func.count())
                    .select_from(JobReview)
                    .where(JobReview.status == ReviewStatus.SAVED.value)
                )
                or 0
            )
            applied = (
                session.scalar(
                    select(func.count())
                    .select_from(JobReview)
                    .where(JobReview.status == ReviewStatus.APPLIED.value)
                )
                or 0
            )
            unread = (
                session.scalar(
                    select(func.count())
                    .select_from(JobNotification)
                    .where(JobNotification.read_at.is_(None))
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
                saved=saved,
                applied=applied,
                runs=runs,
                unread=unread,
            )

    @app.get("/jobs", response_class=HTMLResponse)
    def jobs(
        request: Request,
        q: str = Query(default="", max_length=150),
        status: str = Query(default="OPEN"),
        review: str = Query(default=""),
        page: int = Query(default=1, ge=1, le=100000),
    ):
        if status not in {"OPEN", "POSSIBLY_CLOSED", "ALL"}:
            raise HTTPException(status_code=422, detail="Statut inconnu")
        if review not in {"", *(item.value for item in ReviewStatus), "NONE"}:
            raise HTTPException(status_code=422, detail="Suivi inconnu")
        with Session(engine) as session:
            stmt = select(StoredJob, JobReview).outerjoin(
                JobReview, JobReview.job_id == StoredJob.id
            )
            if status != "ALL":
                stmt = stmt.where(StoredJob.status == status)
            if q.strip():
                pattern = f"%{q.strip()}%"
                stmt = stmt.where(
                    or_(StoredJob.title.ilike(pattern), StoredJob.company.ilike(pattern))
                )
            if review == "NONE":
                stmt = stmt.where(JobReview.job_id.is_(None))
            elif review:
                stmt = stmt.where(JobReview.status == review)
            total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            rows = session.execute(
                stmt.order_by(StoredJob.last_seen_at.desc(), StoredJob.id.desc())
                .offset((page - 1) * _PAGE_SIZE)
                .limit(_PAGE_SIZE)
            ).all()
            return render(
                request,
                "jobs.html",
                title="Annonces",
                rows=rows,
                q=q,
                status=status,
                review=review,
                page=page,
                count=total,
                last_page=max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE),
                import_error=request.query_params.get("import_error", ""),
            )

    @app.post("/jobs/import")
    def import_job(
        request: Request,
        csrf_token: str = Form(...),
        url: str = Form(...),
    ):
        """Importer une fiche volontaire, même si son titre n'est pas ciblé."""
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        if len(url) > 2048:
            raise HTTPException(status_code=422, detail="URL trop longue")
        try:
            offer = asyncio.run(read_offer_url(url.strip()))
        except ManualImportError as exc:
            # Montrer un message lisible sans journaliser de texte personnel.
            from urllib.parse import quote

            return RedirectResponse(
                url="/jobs?import_error=" + quote(str(exc), safe=""),
                status_code=303,
            )
        job_id, _created = save_manual_job(engine, offer)
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/import/paste")
    def import_pasted_job(
        csrf_token: str = Form(...),
        url: str = Form(...),
        title: str = Form(...),
        company: str = Form(...),
        description: str = Form(...),
        location: str = Form(default=""),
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
                location=location,
            )
        except ManualImportError as exc:
            from urllib.parse import quote

            return RedirectResponse(
                url="/jobs?import_error=" + quote(str(exc), safe=""),
                status_code=303,
            )
        job_id, _created = save_manual_job(engine, offer)
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.get("/jobs/{job_id}", response_class=HTMLResponse)
    def job_detail(request: Request, job_id: int):
        with Session(engine) as session:
            row = session.execute(
                select(StoredJob, JobReview)
                .outerjoin(JobReview, JobReview.job_id == StoredJob.id)
                .where(StoredJob.id == job_id)
            ).first()
            if row is None:
                raise HTTPException(status_code=404, detail="Offre introuvable")
            stored, review = row
            offer = JobOffer.model_validate(stored.payload)
            # La recherche par défaut est utilisée pour une synthèse locale.
            # Pour un import manuel hors cible, le score reste consultable.
            current, _available = selected_search(None)
            profile_candidate = current_profile(
                engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
            )
            analysis = profile_analysis(
                offer, rank_job(offer, profile_candidate, current), profile_candidate
            )
            model_name = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
            semantic = lookup_semantic(
                engine, job_id, semantic_key(offer, profile_candidate, current, model_name)
            )
            return render(
                request,
                "detail.html",
                title=stored.title,
                stored=stored,
                review=review,
                offer=offer,
                analysis=analysis,
                semantic=semantic,
            )

    @app.post("/jobs/{job_id}/analyze")
    def request_semantic_analysis(job_id: int, csrf_token: str = Form(...)):
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        current, _ = selected_search(None)
        candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )
        try:
            enqueue_semantic(
                engine,
                job_id,
                candidate,
                current,
                os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/analyze/retry")
    def retry_semantic_analysis(job_id: int, csrf_token: str = Form(...)):
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        current, _ = selected_search(None)
        candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )
        with Session(engine) as session:
            record = session.get(StoredJob, job_id)
            if record is None:
                raise HTTPException(status_code=404, detail="Offre introuvable")
            offer = JobOffer.model_validate(record.payload)
        retry_semantic(
            engine,
            job_id,
            semantic_key(offer, candidate, current, os.getenv("OLLAMA_MODEL", "qwen2.5:3b")),
        )
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

    @app.post("/jobs/{job_id}/review")
    def update_review(
        job_id: int,
        request: Request,
        csrf_token: str = Form(...),
        status: str = Form(...),
        note: str = Form(default=""),
    ):
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        try:
            state = ReviewStatus(status)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Statut invalide") from exc
        if len(note) > 2000:
            raise HTTPException(status_code=422, detail="Note trop longue (2000 max)")
        with Session(engine) as session:
            job = session.get(StoredJob, job_id)
            if job is None:
                raise HTTPException(status_code=404, detail="Offre introuvable")
            source_id, external_id = job.source_id, job.external_id
        set_review(engine, source_id, external_id, state, note=note)
        return RedirectResponse(url=f"/jobs/{job_id}", status_code=303)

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
        search: str = Query(default="", max_length=100),
        min_score: int | None = Query(default=None, ge=0, le=100),
        include_incompatible: bool = False,
        limit: int = Query(default=50, ge=1, le=200),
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
                semantic = lookup_semantic(
                    engine,
                    stored.id,
                    semantic_key(
                        entry.job,
                        profile_candidate,
                        current,
                        os.getenv("OLLAMA_MODEL", "qwen2.5:3b"),
                    ),
                )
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
    def queue_semantic_batch(csrf_token: str = Form(...), search: str = Form(default="")):
        """Préparer au plus dix analyses par clic, sans requête Ollama dans FastAPI."""
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        current, _ = selected_search(search or None)
        candidate = current_profile(
            engine, Path(os.getenv("PROFILE_CONFIG_PATH", "config/profile.yaml"))
        )
        model = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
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
            enqueue_semantic(engine, job_id, candidate, current, model)
        return RedirectResponse(url=f"/ranking?search={current.id}", status_code=303)

    @app.get("/notifications", response_class=HTMLResponse)
    def notifications(request: Request, unread_only: bool = False):
        with Session(engine) as session:
            stmt = select(JobNotification, StoredJob).join(
                StoredJob, StoredJob.id == JobNotification.job_id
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
    def read_notification(notification_id: int, csrf_token: str = Form(...)):
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")
        if not mark_notification_read(engine, notification_id):
            raise HTTPException(status_code=404, detail="Notification introuvable")
        return RedirectResponse(url="/notifications", status_code=303)

    def verify_csrf(csrf_token: str) -> None:
        if not secrets.compare_digest(csrf_token, app.state.csrf_token):
            raise HTTPException(status_code=403, detail="Jeton de formulaire invalide")

    @app.post("/runs/automation")
    def toggle_automation(csrf_token: str = Form(...), enabled: str = Form(...)):
        verify_csrf(csrf_token)
        if enabled not in {"true", "false"}:
            raise HTTPException(status_code=422, detail="Valeur d'activation invalide")
        set_automation(engine, enabled == "true")
        return RedirectResponse(url="/runs", status_code=303)

    @app.post("/runs/manual")
    def queue_manual(csrf_token: str = Form(...)):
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
    return app
