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

LOG = logging.getLogger(__name__)


async def serve(engine, *, once: bool = False, poll_seconds: int = 5) -> None:
    if poll_seconds < 1:
        raise ValueError("poll_seconds doit être positif")
    # Déployer exactement un worker : la récupération évite de bloquer une tâche
    # laissée RUNNING après arrêt brutal.
    recover(engine)
    while True:
        task = claim(engine)
        if task is None:
            if once:
                return
            await asyncio.sleep(poll_seconds)
            continue
        request_id, offer, candidate, search = task
        try:
            # Le modèle du job est figé dans la file, pas dans la configuration
            # mutable du worker.
            with Session(engine) as session:
                record = session.get(LlmJobAnalysis, request_id)
                model = record.model
            result = await analyze(
                offer,
                candidate,
                search,
                model=model,
                base_url=os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"),
            )
            finish(engine, request_id, result=result)
            LOG.info("Analyse %s terminée", request_id)
        except Exception as exc:
            LOG.exception("Échec analyse %s", request_id)
            finish(engine, request_id, error=f"{type(exc).__name__}: {exc}")
        if once:
            return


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
