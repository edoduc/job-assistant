"""Champs affichables extraits avec preuve et règles d'expérience conservatrices."""

import re


def required_years(evidence: str) -> int | None:
    """3–5 ans => 3 ; 5 ans dont 3 spécialisés => 5."""
    text = evidence.casefold().replace("années", "ans").replace("année", "an")
    ranges = re.findall(r"(?<!\d)(\d{1,2})\s*[-–à]\s*(\d{1,2})\s*ans?\b", text)
    if ranges:
        return min(int(first) for first, _ in ranges)
    amounts = [int(x) for x in re.findall(r"(?<!\d)(\d{1,2})\s*ans?\b", text)]
    if not amounts:
        return None
    return max(amounts) if "dont" in text else amounts[0]


def extract_fields(parsed, description: str) -> dict:
    """Ne conserver aucune valeur dont la citation n'apparaît pas dans l'offre."""
    from job_assistant.semantic.ollama import evidence_present

    result: dict = {}
    if evidence_present(parsed.city_evidence, description) and parsed.city:
        city = parsed.city.strip()
        if 0 < len(city) <= 150:
            result["city"] = city
    if evidence_present(parsed.experience_evidence, description):
        years = required_years(parsed.experience_evidence)
        if years is not None:
            result["experience_years"] = years
    if evidence_present(parsed.contract_evidence, description):
        value = (parsed.contract_label or "").upper()
        if value in {"CDI", "CDD", "FREELANCE", "INTERNSHIP"}:
            result["contract_label"] = value
    if evidence_present(parsed.remote_evidence, description):
        value = (parsed.remote_label or "").upper()
        if value in {"REMOTE", "HYBRID", "ONSITE"}:
            result["remote_label"] = value
        if (
            parsed.remote_days is not None
            and re.search(
                r"télétravail|teletravail|remote|distance|home.office",
                parsed.remote_evidence.casefold(),
            )
            and re.search(
                r"(?<!\d)" + str(parsed.remote_days) + r"\s*(?:jours?|j)\b",
                parsed.remote_evidence.casefold(),
            )
        ):
            result["remote_days"] = parsed.remote_days
    return result
