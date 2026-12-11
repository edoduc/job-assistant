"""Extraction prudente d'exigences d'expérience avec preuve textuelle.

Les indications préférentielles ne constituent pas une exigence bloquante.
La séniorité déduite des années est indicative et conservatrice.
"""

import re
from dataclasses import dataclass

from job_assistant.domain.enums import SeniorityLevel

# Ne pas interpréter un chiffre isolé comme une durée d'expérience.
_YEAR = (
    r"(?P<min>(?<!\d)\d{1,2})(?!\d)"
    r"(?:\s*(?:[-–]|to|and|et|à)\s*(?P<max>\d{1,2})(?!\d))?"
    r"\s*\+?\s*(?:years?|années?|ans?)(?!\w)"
    r"(?:\s*(?:or\s+more|ou\s+plus))?"
)
_EXPERIENCE = (
    r"(?:(?:of|de)\s+|d[’']\s*)?"
    r"(?:(?:professional|relevant|work|industry)\s+)?exp[ée]rience"
)
_EXPLICIT = re.compile(
    rf"(?P<before>(?:at least|minimum(?: of| de)?|min\.?|between|from|entre|de|"
    rf"au moins|require[ds]?|required|you (?:have|bring|need)|"
    rf"must have|exige(?:ons|e|es)?|avec|"
    rf"(?:une )?experience (?:de|d.au moins))\s*)"
    rf"(?P<years>{_YEAR})(?:\s+{_EXPERIENCE})?",
    re.IGNORECASE,
)
_REVERSED = re.compile(
    rf"(?P<before>(?:experience|expérience)\s+(?:(?:of|d[e’']|de)\s*|"
    rf"(?:between|from|entre)\s+)"
    rf"(?:(?:at least|minimum|au moins)\s*)?)(?P<years>{_YEAR})",
    re.IGNORECASE,
)
_BARE = re.compile(rf"(?P<years>{_YEAR})\s+{_EXPERIENCE}", re.IGNORECASE)
_PREFERENCE = re.compile(
    r"\b(?:ideally|preferred|preferably|nice to have|bonus|souhait[ée]e?|"
    r"id[ée]alement|serait un plus|appr[ée]ci[ée])\b",
    re.IGNORECASE,
)
_MANDATORY = re.compile(
    r"\b(?:minimum|at least|requires?|required|must|need|"
    r"exig[ée]s?|exigeons|requis(?:e|es)?|requise|"
    r"obligatoire|au moins|demand[ée]s?|you have|you bring|you need|must have)\b",
    re.IGNORECASE,
)
_RANGE_INTRO = re.compile(r"\b(?:between|from|entre|de)\b", re.IGNORECASE)
_EMPLOYER_HISTORY = re.compile(
    r"\b(?:our|the|notre)\s+(?:company|team|business|organization|organisation|"
    r"entreprise|société|équipe|groupe)\b|"
    r"\b(?:company|team|business|organization|organisation|entreprise|société|"
    r"équipe|groupe)\s+(?:has|have|with|of|possesses?|counts?|a|compte|totalise)\b|"
    r"\b(?:fort(?:e)?s?\s+de|depuis|founded|established)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ExperienceRequirement:
    min_years: int
    max_years: int | None
    mandatory: bool
    evidence: str


def extract_experience(text: str) -> list[ExperienceRequirement]:
    """Extrait les durées liées à l'expérience; n'analyse pas les dates calendaires."""
    results: list[ExperienceRequirement] = []
    seen: set[tuple[int, int]] = set()
    # L'exigence ou la préférence doit être proche du nombre (même clause courte).
    for clause in re.split(r"[.;!?\n]+", text):
        for pattern in (_EXPLICIT, _REVERSED, _BARE):
            for match in pattern.finditer(clause):
                span = match.span("years")
                if span in seen:
                    continue
                prefix = clause[max(0, match.start() - 75) : match.start()]
                suffix = clause[match.end() : match.end() + 70]
                context = prefix + clause[match.start() : match.end()] + suffix
                # Un nombre d'années de garantie, de contrat ou de congé n'est
                # pas une exigence d'expérience, même avec « au moins ».
                if re.match(
                    r"\s*(?:(?:de|of)\s+|d[’']\s*)?(?:garantie|warranty|contract|contrat|cong[ée]s?|leave)\b",
                    suffix,
                    re.IGNORECASE,
                ):
                    continue
                preferred = bool(_PREFERENCE.search(context))
                if _EMPLOYER_HISTORY.search(clause) and not _MANDATORY.search(context):
                    continue
                before = match.groupdict().get("before") or ""
                mandatory = not preferred and (
                    bool(_MANDATORY.search(context))
                    or bool(_RANGE_INTRO.search(before))
                )
                # Pour une assertion « 3 years of experience » sans qualificatif,
                # conserver l'indice mais ne pas inférer une exigence bloquante.
                minimum = int(match.group("min"))
                maximum = int(match.group("max")) if match.group("max") else None
                if maximum is not None and maximum < minimum:
                    continue
                results.append(
                    ExperienceRequirement(
                        min_years=minimum,
                        max_years=maximum,
                        mandatory=mandatory,
                        evidence=match.group(0).strip(),
                    )
                )
                seen.add(span)
        seen.clear()
    return results


def seniority_from_experience(
    requirements: list[ExperienceRequirement],
) -> tuple[SeniorityLevel, str]:
    """Une préférence et une formulation sans obligation n'excluent jamais un junior."""
    mandatory = [item for item in requirements if item.mandatory]
    if not mandatory:
        return SeniorityLevel.UNKNOWN, "expérience : aucun minimum obligatoire établi"
    threshold = max(item.min_years for item in mandatory)
    if threshold >= 5:
        return SeniorityLevel.SENIOR, f"exigence : {threshold} ans minimum"
    if threshold >= 3:
        return SeniorityLevel.MID, f"exigence : {threshold} ans minimum"
    # Une exigence explicite de 0 à 2 ans correspond à un poste JUNIOR.
    return SeniorityLevel.JUNIOR, f"exigence : {threshold} ans minimum (junior)"
