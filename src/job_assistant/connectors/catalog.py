"""Répertoire indicatif des employeurs demandés ; aucune source non validée n'est interrogée."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Employer:
    id: str
    name: str
    provider: str | None = None
    identifier: str | None = None
    note: str = "ATS et conditions d'accès à qualifier"


CATALOG = (
    Employer("air_liquide", "Air Liquide"),
    Employer("akkodis", "Akkodis"),
    Employer(
        "alten",
        "ALTEN",
        "smartrecruiters",
        "ALTEN",
        "Annonces ALTEN trouvées sur SmartRecruiters",
    ),
    Employer("apec", "Apec", note="Plateforme tierce : accès autorisé à déterminer"),
    Employer("capgemini", "Capgemini"),
    Employer("dassault_aviation", "Dassault Aviation"),
    Employer("dassault_systemes", "Dassault Systèmes"),
    Employer(
        "france_travail",
        "France Travail",
        note="API Offres d'emploi indisponible selon data.gouv.fr au 24/11/2026",
    ),
    Employer("ge_healthcare", "GE HealthCare"),
    Employer("ge_vernova", "GE Vernova"),
    Employer("groupe_sii", "Groupe SII"),
    Employer("mbda", "MBDA"),
    Employer("naval_group", "Naval Group"),
    Employer("randstad_digital", "Randstad Digital"),
    Employer("thales", "Thales"),
    Employer("safran", "Safran"),
)
