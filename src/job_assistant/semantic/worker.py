"""Worker Ollama séparé ; aucune donnée CV envoyée à un service cloud."""

import argparse
import asyncio
import logging
import os

from sqlalchemy.orm import Session

from job_assistant.persistence.llm_analysis import claim, finish, recover
from job_assistant.persistence.models import LlmJobAnalysis
from job_assistant.persistence.repository import new_engine
from job_assistant.semantic.ollama import analyze
from job_assistant.semantic.settings import TaskSettings, load_settings

LOG = logging.getLogger(__name__)


async def _run_task(engine, task) -> None:
    request_id, offer, candidate, search = task
    try:
        # Le modèle et ses paramètres sont figés à la création de la demande.
        with Session(engine) as session:
            record = session.get(LlmJobAnalysis, request_id)
            model = record.model
            snapshot = (record.result or {}).get("_settings")
            prompts = (record.result or {}).get("_prompts") or {}
            settings = (
                TaskSettings.model_validate(snapshot)
                if snapshot
                else load_settings().for_task("analysis").model_copy(update={"model": model})
            )
        result = await analyze(
            offer,
            candidate,
            search,
            model=model,
            base_url=os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"),
            settings=settings,
            system_override=prompts.get("system"),
            prompt_override=prompts.get("user"),
        )
        finish(engine, request_id, result=result)
        LOG.info("Analyse %s terminée", request_id)
    except Exception as exc:
        LOG.exception("Échec analyse %s", request_id)
        finish(engine, request_id, error=f"{type(exc).__name__}: {exc}")


async def serve(engine, *, once: bool = False, poll_seconds: int = 5) -> None:
    if poll_seconds < 1:
        raise ValueError("poll_seconds doit être positif")
    recover(engine)
    active: set[asyncio.Task] = set()
    while True:
        active = {task for task in active if not task.done()}
        # Cette limite contrôle uniquement les requêtes du worker d'annonces.
        # Les imports CV sont déclenchés depuis le service web.
        parallel = 1 if once else load_settings().for_task("analysis").parallel
        if len(active) < parallel:
            task = claim(engine)
            if task is not None:
                running = asyncio.create_task(_run_task(engine, task))
                active.add(running)
                if once:
                    await running
                    return
                continue
        if once:
            return
        if active:
            await asyncio.wait(active, timeout=poll_seconds, return_when=asyncio.FIRST_COMPLETED)
        else:
            await asyncio.sleep(poll_seconds)


def main() -> None:
    parser = argparse.ArgumentParser(description="Worker local Ollama")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-seconds", type=int, default=5)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        parser.error("DATABASE_URL manquant")
    asyncio.run(serve(new_engine(database_url), once=args.once, poll_seconds=args.poll_seconds))


if __name__ == "__main__":
    main()
