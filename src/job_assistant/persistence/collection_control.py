"""Interrupteur automatique, file des collectes web et suivi d'avancement."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from job_assistant.persistence.models import AutomationControl, CollectionTask


@dataclass(frozen=True)
class AutomationState:
    enabled: bool
    worker_seen_at: datetime | None

    def worker_online(self, *, now: datetime | None = None, max_age_seconds: int = 180) -> bool:
        if self.worker_seen_at is None:
            return False
        stamp = self.worker_seen_at
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=UTC)
        return (now or datetime.now(UTC)) - stamp < timedelta(seconds=max_age_seconds)


def automation_state(engine: Engine) -> AutomationState:
    with Session(engine) as session:
        control = session.get(AutomationControl, 1)
        if control is None:
            return AutomationState(enabled=False, worker_seen_at=None)
        return AutomationState(control.enabled, control.worker_seen_at)


def _ensure_control(session: Session) -> AutomationControl:
    """Créer la ligne unique sans course entre le worker et la requête web."""
    session.execute(
        text(
            "INSERT INTO automation_control (id, enabled, updated_at) "
            "VALUES (1, false, :now) ON CONFLICT (id) DO NOTHING"
        ),
        {"now": datetime.now(UTC)},
    )
    control = session.get(AutomationControl, 1, with_for_update=True)
    if control is None:
        raise RuntimeError("État d'automatisation absent")
    return control


def set_automation(engine: Engine, enabled: bool) -> None:
    with Session(engine) as session, session.begin():
        control = _ensure_control(session)
        control.enabled = enabled
        control.updated_at = datetime.now(UTC)


def heartbeat(engine: Engine) -> None:
    with Session(engine) as session, session.begin():
        control = _ensure_control(session)
        control.worker_seen_at = datetime.now(UTC)


def active_task(engine: Engine) -> CollectionTask | None:
    with Session(engine) as session:
        return session.scalar(select(CollectionTask).where(CollectionTask.active_slot == 1))


def latest_task(engine: Engine) -> CollectionTask | None:
    with Session(engine) as session:
        return session.scalar(select(CollectionTask).order_by(CollectionTask.id.desc()).limit(1))


def enqueue_task(engine: Engine, *, kind: str) -> int | None:
    """Une seule tâche en attente/en cours, même entre deux processus."""
    if kind not in {"MANUAL", "AUTO"}:
        raise ValueError("Type de tâche invalide")
    with Session(engine) as session:
        task = CollectionTask(
            status="PENDING",
            kind=kind,
            active_slot=1,
            requested_at=datetime.now(UTC),
            source_total=0,
            source_done=0,
            notification_count=0,
        )
        session.add(task)
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            return None
        return task.id


def enqueue_manual(engine: Engine) -> int | None:
    return enqueue_task(engine, kind="MANUAL")


def claim_pending(engine: Engine) -> int | None:
    with Session(engine) as session, session.begin():
        task = session.scalar(
            select(CollectionTask)
            .where(CollectionTask.status == "PENDING", CollectionTask.active_slot == 1)
            .order_by(CollectionTask.id)
            .with_for_update(skip_locked=True)
        )
        if task is None:
            return None
        task.status = "RUNNING"
        task.started_at = datetime.now(UTC)
        return task.id


def update_task(engine: Engine, task_id: int, **changes: object) -> None:
    allowed = {
        "source_total",
        "source_done",
        "current_source",
        "status",
        "run_id",
        "notification_count",
        "error",
        "finished_at",
        "active_slot",
    }
    if set(changes) - allowed:
        raise ValueError("Champ de suivi interdit")
    with Session(engine) as session, session.begin():
        task = session.get(CollectionTask, task_id)
        if task is None:
            raise ValueError("Collecte manuelle introuvable")
        for name, value in changes.items():
            setattr(task, name, value)


def finish_task(
    engine: Engine,
    task_id: int,
    *,
    status: str,
    run_id: int | None = None,
    notification_count: int = 0,
    error: str | None = None,
) -> None:
    if status not in {"SUCCESS", "PARTIAL", "FAILED"}:
        raise ValueError("Statut final invalide")
    update_task(
        engine,
        task_id,
        status=status,
        active_slot=None,
        current_source=None,
        finished_at=datetime.now(UTC),
        run_id=run_id,
        notification_count=notification_count,
        error=error[:2000] if error else None,
    )


def recover_abandoned_tasks(engine: Engine) -> int:
    """À exécuter au démarrage du worker, sous le verrou inter-processus."""
    with Session(engine) as session, session.begin():
        tasks = session.scalars(
            select(CollectionTask).where(CollectionTask.status == "RUNNING")
        ).all()
        for task in tasks:
            task.status = "FAILED"
            task.active_slot = None
            task.current_source = None
            task.finished_at = datetime.now(UTC)
            task.error = "Worker interrompu pendant la collecte"
        return len(tasks)
