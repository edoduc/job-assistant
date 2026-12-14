"""Base éditoriale locale et affichage bilingue, sans lecture des CV LaTeX privés."""

import hashlib
import json
import logging
import re
from pathlib import Path

from job_assistant.cv.personal import personal_path

logger = logging.getLogger(__name__)

# Noms exacts du profil courant, indépendants du libellé d'affichage du CV.
_SKILL_ALIASES = {
    "Azure": "Microsoft Azure",
    "unit testing": "tests unitaires",
    "Modélisation statistique": "modélisation statistique",
    "Statistical modelling": "modélisation statistique",
    "algorithms": "algorithmique",
    "numerical optimisation": "optimisation numérique",
    "gestion de projet": "gestion de projets R&D",
    "project management": "gestion de projets R&D",
}
_QUALITY_ALIASES = {
    "Esprit d'analyse et de synthèse": "Esprit d’analyse et de synthèse",
    "Analytical and synthesis skills": "Esprit d’analyse et de synthèse",
    "Rigueur": "rigueur méthodologique",
    "Rigour": "rigueur méthodologique",
    "Autonomie": "autonomie",
    "Autonomy": "autonomie",
    "Organisation": "organisation",
    "Apprentissage rapide": "capacité d’apprentissage rapide",
    "Fast learning": "capacité d’apprentissage rapide",
    "Curiosité scientifique": "curiosité scientifique et technique",
    "Scientific curiosity": "curiosité scientifique et technique",
}
_DISPLAY_EN = {
    "tests unitaires": "unit testing",
    "modélisation statistique": "statistical modelling",
    "algorithmique": "algorithms",
    "optimisation numérique": "numerical optimisation",
    "gestion de projets R&D": "R&D project management",
    "Esprit d’analyse et de synthèse": "Analytical and synthesis skills",
    "rigueur méthodologique": "Rigour",
    "autonomie": "Autonomy",
    "organisation": "Organisation",
    "capacité d’apprentissage rapide": "Fast learning",
    "curiosité scientifique et technique": "Scientific and technical curiosity",
    "détection d’anomalies": "anomaly detection",
    "traitement du signal": "signal processing",
    "séries temporelles": "time series",
    "maintenance prédictive": "predictive maintenance",
    "apprentissage supervisé": "supervised learning",
    "apprentissage non supervisé": "unsupervised learning",
    "analyse statistique d’essais mécaniques": "statistical analysis of mechanical tests",
    "simulation numérique": "numerical simulation",
    "modélisation physique": "physical modelling",
    "calcul par éléments finis (FEM)": "finite element analysis (FEM)",
    "analyse des besoins métier": "business needs analysis",
    "rédaction de spécifications techniques": "technical specifications",
    "coordination d’équipes multidisciplinaires": "multidisciplinary team coordination",
    "adaptabilité": "Adaptability",
    "travail en équipe": "Teamwork",
    "résolution de problèmes complexes": "Complex problem solving",
}


def display_label(text: str, language: str) -> str:
    """Traduit les libellés validés au rendu seulement, pas les identifiants LLM."""
    if language != "en":
        return text
    if text in _DISPLAY_EN:
        return _DISPLAY_EN[text]
    for name, translated in _DISPLAY_EN.items():
        if text.startswith(name + " ("):
            return translated + text[len(name) :]
    return text


def education_fingerprint(item: dict) -> str:
    """Lie le résumé éditorial aux faits de formation effectivement approuvés."""
    fields = (
        "qualification",
        "qualification_en",
        "institution",
        "institution_en",
        "field_of_study",
        "field_of_study_en",
        "start_date",
        "end_date",
        "status",
        "description",
        "description_en",
    )
    canonical = {key: item.get(key) for key in fields}
    return hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def generalist_reference(profile: dict, language: str, folder: Path | None = None) -> dict | None:
    """Charge uniquement le JSON éditorial du parcours actif, jamais le .tex."""
    if language not in ("fr", "en"):
        return None
    folder = folder or personal_path().parent / "cv_examples"
    try:
        french = json.loads((folder / "cv_generaliste_fr.json").read_text(encoding="utf-8"))
        reference = (
            french
            if language == "fr"
            else json.loads((folder / "cv_generaliste_en.json").read_text(encoding="utf-8"))
        )
        experiences = {item["ref"]: item for item in profile.get("experiences", [])}
        # Empêche de transmettre un autre parcours lors d'un changement de profil.
        if not french["experiences"]:
            return None
        for item in french["experiences"]:
            current = experiences.get(item["source_ref"], {})
            if (current.get("job_title"), current.get("organization")) != (
                item["role"],
                item["company"],
            ):
                return None
        if {item["source_ref"] for item in reference["experiences"]} != {
            item["source_ref"] for item in french["experiences"]
        }:
            return None
        available = {item["ref"] for item in profile.get("projects", [])}
        skill_names = {item["name"] for item in profile.get("skills", [])}
        qualities = set(profile.get("qualities", []))
        groups = []
        for group in reference["skills"]:
            items = [_SKILL_ALIASES.get(name, name) for name in group["items"]]
            items = list(dict.fromkeys(name for name in items if name in skill_names))
            if items:
                groups.append({"category": group["category"], "items": items})
        education = {item["ref"]: item for item in profile.get("education", [])}
        summaries = [
            {key: item[key] for key in ("source_ref", "degree", "institution", "details")}
            for item in reference.get("education", [])
            if item["source_ref"] in education
            and item["source_fingerprint"] == education_fingerprint(education[item["source_ref"]])
        ]
        return {
            "title": reference["title"],
            "subtitle": reference["subtitle"],
            "profile": reference["profile"],
            "experiences": [
                {key: item[key] for key in ("source_ref", "role", "company", "bullets")}
                for item in reference["experiences"]
            ],
            "education": summaries,
            "skills": groups,
            "projects": [
                {key: item[key] for key in ("source_ref", "description")}
                for item in reference["projects"]
                if item["source_ref"] in available
            ],
            "qualities": list(
                dict.fromkeys(
                    canonical
                    for name in reference["qualities"]
                    if (canonical := _QUALITY_ALIASES.get(name, name)) in qualities
                )
            ),
        }
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("Base CV généraliste invalide : génération depuis le profil seul.")
        return None


# Traductions des deux réalisations validées ; correspondance exacte avec le
# profil courant, pas de remplacement d'une réalisation ayant été modifiée.
_HIGHLIGHTS_EN = {
    (
        "Réduction du temps de préparation des géométries de 2 jours à moins de 2 heures."
    ): "Reduced geometry preparation time from 2 days to under 2 hours.",
    (
        "Amélioration de la mAP50 de 1,9 % à 19,1 % pour les objets de moins de 10 pixels."
    ): "Improved mAP50 from 1.9% to 19.1% for objects smaller than 10 pixels.",
}


def localize_highlight(fact: str, language: str) -> str:
    return _HIGHLIGHTS_EN.get(fact, fact) if language == "en" else fact


def fact_in_bullet(fact: str, bullet: str) -> bool:
    """Tolère la ponctuation, les espaces et les formulations FEM validées."""

    def normalize(text: str) -> str:
        return " ".join(text.casefold().replace("’", "'").split()).replace(" %", "%")

    expected = normalize(fact).rstrip(". ")
    actual = normalize(bullet)
    # Variantes présentes dans les deux CV généralistes, sans modifier le résultat.
    if expected in {normalize(item).rstrip(". ") for item in _HIGHLIGHTS_EN} | {
        normalize(item).rstrip(". ") for item in _HIGHLIGHTS_EN.values()
    }:
        actual = actual.replace("géométries pour simulation fem", "géométries")
        actual = actual.replace("preparation time for fem simulation", "preparation time")
    return bool(expected and re.search(r"(?<!\w)" + re.escape(expected) + r"(?!\w)", actual))
