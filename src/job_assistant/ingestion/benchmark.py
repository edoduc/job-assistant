"""Comparaison reproductible ancienne règle / extraction contextualisée sur jeu annoté."""

import json
from pathlib import Path

from job_assistant.domain.enums import SeniorityLevel
from job_assistant.ingestion.experience import extract_experience, seniority_from_experience
from job_assistant.ingestion.extraction import seniority_from_requirements, seniority_from_title


def benchmark_cases(path: Path) -> dict[str, int]:
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not cases:
        raise ValueError("Jeu d'évaluation vide ou invalide")
    baseline_correct = 0
    improved_correct = 0
    for case in cases:
        title = str(case["title"])
        description = str(case["description"])
        expected = SeniorityLevel(case["expected"])
        from_title = seniority_from_title(title).value
        old = (
            from_title
            if from_title != SeniorityLevel.UNKNOWN
            else seniority_from_requirements(description).value
        )
        enhanced = (
            from_title
            if from_title != SeniorityLevel.UNKNOWN
            else seniority_from_experience(extract_experience(description))[0]
        )
        baseline_correct += old == expected
        improved_correct += enhanced == expected
    return {
        "cases": len(cases),
        "baseline_correct": baseline_correct,
        "contextual_correct": improved_correct,
    }
