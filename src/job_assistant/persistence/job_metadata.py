"""Provenance et protection des six champs métier d'une annonce."""

from copy import deepcopy

from job_assistant.domain.enums import ContractType, RemotePolicy
from job_assistant.domain.job import JobOffer
from job_assistant.ingestion.field_values import (
    city_name,
    experience_minimum,
    known_remote_days,
    weekly_days_for_offer,
)

_FIELD_ATTRIBUTES = {
    "title": "title",
    "company": "company",
    "location": "location_text",
    "experience": "experience_requirements",
    "contract": "contract_type",
    "telework": "remote_policy",
}


def field_metadata_for_offer(offer: JobOffer, previous: dict | None = None) -> dict[str, dict]:
    requirements = offer.experience_requirements
    contract_known = offer.contract_type != ContractType.UNKNOWN
    telework_known = offer.remote_policy != RemotePolicy.UNKNOWN
    extracted = offer.extraction_evidence
    title_known = offer.title.casefold() not in {"intitulé non renseigné", "titre à vérifier", "-"}
    company_known = offer.company.casefold() not in {
        "entreprise à vérifier",
        "entreprise non renseignée",
        "-",
    }
    manual_input = offer.extraction_method == "manual_paste"
    values = {
        "title": (
            offer.title if title_known else None,
            "manual" if manual_input and title_known else "source" if title_known else "unknown",
            offer.title if title_known else None,
        ),
        "company": (
            offer.company if company_known else None,
            "manual"
            if manual_input and company_known
            else "source"
            if company_known
            else "unknown",
            offer.company if company_known else None,
        ),
        "location": (city_name(offer.location_text), "source", offer.location_text),
        "experience": (
            requirements or None,
            "extracted" if requirements else "unknown",
            "; ".join(str(item.get("evidence")) for item in requirements if item.get("evidence"))
            or None,
        ),
        "contract": (
            offer.contract_type.value if contract_known else None,
            "extracted" if contract_known else "unknown",
            extracted.get("contract"),
        ),
        "telework": (
            offer.remote_policy.value if telework_known else None,
            "extracted" if telework_known else "unknown",
            extracted.get("remote"),
        ),
    }
    metadata = {
        field: {
            "provenance": provenance,
            "status": "known" if value else "unknown",
            "evidence": evidence,
            "manual_override": False,
        }
        for field, (value, provenance, evidence) in values.items()
    }
    for field, state in (previous or {}).items():
        if field not in metadata or not isinstance(state, dict):
            continue
        if state.get("manual_override"):
            metadata[field] = deepcopy(state)
        elif (
            isinstance(state.get("conflict"), dict)
            and state["conflict"].get("source_value") == values[field][0]
        ):
            metadata[field]["conflict"] = deepcopy(state["conflict"])
    return metadata


def preserve_manual_fields(
    offer: JobOffer, previous_payload: dict, metadata: dict | None
) -> JobOffer:
    if not metadata or not any(
        isinstance(metadata.get(field), dict) and metadata[field].get("manual_override")
        for field in _FIELD_ATTRIBUTES
    ):
        return offer
    previous = JobOffer.model_validate(previous_payload)
    updates = {
        attribute: getattr(previous, attribute)
        for field, attribute in _FIELD_ATTRIBUTES.items()
        if isinstance(metadata.get(field), dict) and metadata[field].get("manual_override")
    }
    return offer.model_copy(update=updates)


def merge_analysis_fields(
    offer: JobOffer, metadata: dict | None, result: dict
) -> tuple[JobOffer, dict[str, dict]]:
    metadata = field_metadata_for_offer(offer, metadata)
    proposals = result.get("metadata_proposals")
    if isinstance(proposals, dict):
        offer = _merge_explicit_proposals(offer, metadata, proposals)

    updates = {}
    legacy = {
        "location": ("location_text", result.get("city")),
        "contract": ("contract_type", result.get("contract_label")),
        "telework": ("remote_policy", result.get("remote_label")),
    }
    for field, (attribute, value) in legacy.items():
        proposal = proposals.get(field, {}) if isinstance(proposals, dict) else {}
        if isinstance(proposal, dict) and proposal.get("status") not in {None, "unknown"}:
            continue
        state = metadata[field]
        if state.get("manual_override") or (
            state.get("provenance") in {"source", "manual"} and state.get("status") == "known"
        ):
            continue
        if not isinstance(value, str) or not value:
            continue
        if field == "contract":
            try:
                value = ContractType(value)
            except ValueError:
                continue
        elif field == "telework":
            try:
                value = RemotePolicy(value)
            except ValueError:
                continue
        elif field == "location" and city_name(offer.location_text):
            continue
        updates[attribute] = value
        state.update(provenance="llm", status="known")

    experience_proposal = proposals.get("experience", {}) if isinstance(proposals, dict) else {}
    if (
        (
            not isinstance(experience_proposal, dict)
            or experience_proposal.get("status") in {None, "unknown"}
        )
        and not metadata["experience"].get("manual_override")
        and not offer.experience_requirements
        and isinstance(result.get("experience_years"), int)
    ):
        years = result["experience_years"]
        from job_assistant.ingestion.experience import extract_experience

        extracted = extract_experience(offer.description)
        updates["experience_requirements"] = (
            [
                {
                    "min_years": item.min_years,
                    "max_years": item.max_years,
                    "mandatory": item.mandatory,
                    "evidence": item.evidence,
                }
                for item in extracted
            ]
            if extracted
            else [
                {
                    "min_years": years,
                    "max_years": None,
                    "mandatory": True,
                    "evidence": (result.get("metadata_evidence") or {}).get("experience"),
                }
            ]
        )
        metadata["experience"].update(
            provenance="llm",
            status="known",
            evidence=(result.get("metadata_evidence") or {}).get("experience"),
        )
    return (offer.model_copy(update=updates) if updates else offer), metadata


def _merge_explicit_proposals(
    offer: JobOffer, metadata: dict[str, dict], proposals: dict
) -> JobOffer:
    updates = {}
    field_attributes = {
        "title": "title",
        "company": "company",
        "location": "location_text",
        "contract": "contract_type",
        "telework": "remote_policy",
    }
    for field, proposal in proposals.items():
        if field not in metadata or not isinstance(proposal, dict):
            continue
        state = metadata[field]
        if state.get("manual_override"):
            continue
        status = proposal.get("status")
        evidence = proposal.get("evidence")
        if status == "invalidated" and proposal.get("invalidates_existing"):
            if state.get("provenance") in {"source", "manual"}:
                continue
            if field == "experience":
                updates["experience_requirements"] = []
            elif field == "contract":
                updates["contract_type"] = ContractType.UNKNOWN
            elif field == "telework":
                updates["remote_policy"] = RemotePolicy.UNKNOWN
            else:
                continue
            state.update(provenance="llm", status="invalidated", evidence=evidence)
            continue
        if status != "identified" or (
            state.get("provenance") in {"source", "manual"} and state.get("status") == "known"
        ):
            if (
                status == "identified"
                and state.get("provenance") == "source"
                and state.get("status") == "known"
                and proposal.get("confidence") in {"medium", "high"}
                and _proposal_conflicts(field, proposal.get("value"), offer)
            ):
                state["conflict"] = {
                    "source_value": _current_field_value(field, offer),
                    "proposed_value": proposal.get("value"),
                    "evidence": evidence,
                    "confidence": proposal.get("confidence"),
                }
            if status == "ambiguous" and state.get("provenance") != "source":
                state.update(provenance="llm", status="ambiguous", evidence=evidence)
            continue
        value = proposal.get("value")
        if field == "experience":
            from job_assistant.ingestion.experience import extract_experience

            requirements = extract_experience(evidence or "")
            if requirements:
                proposed_min = max(item.min_years for item in requirements)
                existing_min = experience_minimum(offer.experience_requirements)
                if existing_min is not None and existing_min >= proposed_min:
                    continue
                updates["experience_requirements"] = [
                    {
                        "min_years": item.min_years,
                        "max_years": item.max_years,
                        "mandatory": item.mandatory,
                        "evidence": item.evidence,
                    }
                    for item in requirements
                ]
            elif isinstance(value, str) and value and not offer.experience_requirements:
                updates["experience_requirements"] = [
                    {
                        "min_years": None,
                        "max_years": None,
                        "mandatory": True,
                        "evidence": evidence,
                        "qualitative": value,
                    }
                ]
            else:
                continue
        elif field in field_attributes:
            if field in {"title", "company", "location"}:
                if not isinstance(value, str) or not value:
                    continue
            if field == "location":
                value = city_name(value)
                if value is None:
                    continue
            elif field == "contract":
                try:
                    value = ContractType(value)
                except ValueError:
                    continue
            elif field == "telework":
                try:
                    value = RemotePolicy(value)
                except ValueError:
                    continue
            updates[field_attributes[field]] = value
        else:
            continue
        state.update(
            provenance="llm",
            status="known",
            evidence=evidence,
            confidence=proposal.get("confidence"),
        )
    return offer.model_copy(update=updates) if updates else offer


def _current_field_value(field: str, offer: JobOffer):
    return {
        "title": offer.title,
        "company": offer.company,
        "location": offer.location_text,
        "contract": offer.contract_type.value,
        "telework": offer.remote_policy.value,
        "experience": offer.experience_requirements,
    }.get(field)


def _proposal_conflicts(field: str, value: object, offer: JobOffer) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    current = _current_field_value(field, offer)
    if not isinstance(current, str) or not current:
        return False
    normalized_value = " ".join(value.casefold().split())
    normalized_current = " ".join(current.casefold().split())
    if field in {"title", "company", "location"}:
        return normalized_value not in normalized_current
    return normalized_value != normalized_current


def _known(metadata: dict, field: str, fallback: bool) -> bool:
    state = metadata.get(field)
    if not isinstance(state, dict):
        return fallback
    return state.get("status") == "known"


def format_experience(offer: JobOffer) -> str:
    years = experience_minimum(offer.experience_requirements)
    return f"{years} {'an' if years == 1 else 'ans'}" if years is not None else "-"


def display_offer_metadata(
    offer: JobOffer, metadata: dict | None = None, remote_days: int | None = None
) -> dict[str, str]:
    """Six valeurs affichées ; les détails et conflits restent dans la provenance."""
    metadata = metadata or field_metadata_for_offer(offer)
    if metadata.get("telework", {}).get("manual_override"):
        days = known_remote_days(offer.remote_policy, remote_days)
    else:
        days = weekly_days_for_offer(offer, remote_days)
    values = {
        "title": offer.title,
        "company": offer.company,
        "location": city_name(offer.location_text),
        "experience": format_experience(offer),
        "contract": {
            ContractType.CDI: "CDI",
            ContractType.CDD: "CDD",
            ContractType.INTERIM: "Intérim",
        }.get(offer.contract_type),
        "telework": f"{days} {'jour' if days == 1 else 'jours'}/semaine"
        if days is not None
        else None,
    }
    result = {}
    for field, value in values.items():
        state = metadata.get(field, {})
        known = _known(metadata, field, bool(value))
        # Un nombre explicite peut préciser une modalité générique inconnue.
        if (
            field == "telework"
            and days is not None
            and not state.get("manual_override")
            and state.get("status") == "unknown"
        ):
            known = True
        result[field] = str(value) if known and value else "-"
    return result


def experience_form_values(offer: JobOffer, metadata: dict | None = None) -> dict[str, str]:
    value = display_offer_metadata(offer, metadata)["experience"]
    return {"minimum": value.split()[0] if value != "-" else ""}
