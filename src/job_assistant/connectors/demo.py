"""Faux connecteur déterministe : permet de démontrer le contrat sans réseau."""

from job_assistant.connectors.base import RawJob


class DemoConnector:
    async def fetch_jobs(self) -> list[RawJob]:
        return [
            RawJob(
                source_id="demo_local",
                external_id="demo-ai-001",
                payload={
                    "title": "AI Engineer Junior (exemple fictif)",
                    "company": "Entreprise Démo",
                    "location": "France / hybride",
                    "description": "Développement Python et modèles ML. Offre fictive.",
                },
            )
        ]
