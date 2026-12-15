"""Base de rédaction locale : adaptation, confidentialité, repli et rendu bilingue."""

import json
from pathlib import Path

from cv_support import sample_candidate, sample_content, sample_offer, sample_personal

from job_assistant.cv.latex import render_cv
from job_assistant.cv.privacy import build_context
from job_assistant.cv.reference import fact_in_bullet, generalist_reference


def _reference(folder: Path, role: str, language: str) -> None:
    data = {
        "title": "Base française" if language == "fr" else "English baseline",
        "subtitle": "Python, ML",
        "profile": "Profil de référence, contact: private@example.org",
        "experiences": [
            {
                "source_ref": "exp1",
                "role": role,
                "company": "Entreprise de démonstration",
                "bullets": ["Prototype"],
            }
        ],
        "skills": [{"category": "Software", "items": ["Python", "Outil absent"]}],
        "projects": [
            {"source_ref": "proj1", "description": "Projet documenté"},
            {"source_ref": "absent", "description": "Projet retiré"},
        ],
        "qualities": ["Rigueur", "Qualité absente"],
    }
    folder.mkdir(exist_ok=True)
    (folder / f"cv_generaliste_{language}.json").write_text(json.dumps(data), encoding="utf-8")


def test_reference_is_language_specific_filtered_and_sanitized(tmp_path, monkeypatch):
    personal = sample_personal(tmp_path)
    monkeypatch.setenv("PERSONAL_CONFIG_PATH", str(tmp_path / "personal.yaml"))
    folder = tmp_path / "cv_examples"
    _reference(folder, "Stagiaire développement", "fr")
    _reference(folder, "Software Engineer", "en")
    # Même un LaTeX inutilisable ne doit jamais être lu ni transmis.
    (folder / "cv_generaliste_en.tex").write_text("NEVER_SEND_RAW_TEX", encoding="utf-8")
    candidate = sample_candidate()
    fr = build_context(candidate, sample_offer(), {}, personal, "fr")
    en = build_context(candidate, sample_offer(), {}, personal, "en")
    assert fr.payload["generalist_cv_reference"]["title"] == "Base française"
    assert en.payload["generalist_cv_reference"]["title"] == "English baseline"
    assert en.refs["exp1"].source_title_en == "Software Engineer"
    ref = en.payload["generalist_cv_reference"]
    assert ref["skills"][0]["items"] == ["Python"]
    assert [item["source_ref"] for item in ref["projects"]] == ["proj1"]
    assert "private@example.org" not in json.dumps(en.payload)
    assert "NEVER_SEND_RAW_TEX" not in json.dumps(en.payload)
    assert "AI Engineer" in json.dumps(en.payload["job_offer"])
    assert "candidate_profile" in en.payload


def test_reference_absent_invalid_or_unrelated(tmp_path):
    profile = {"experiences": [], "projects": [], "skills": [], "qualities": []}
    assert generalist_reference(profile, "fr", tmp_path) is None
    _reference(tmp_path, "Another person's role", "fr")
    assert generalist_reference(profile, "fr", tmp_path) is None
    (tmp_path / "cv_generaliste_fr.json").write_text("{", encoding="utf-8")
    assert generalist_reference(profile, "fr", tmp_path) is None


def test_protected_facts_use_aligned_language_values_and_legacy_fallback():
    candidate = sample_candidate()
    fact_fr = "Temps de préparation réduit de 6 heures à moins d'une heure."
    fact_en = "Preparation time reduced from 6 hours to under one hour."
    first = candidate.experiences[0].model_copy(
        update={"cv_highlights": [fact_fr], "cv_highlights_en": [fact_en]}
    )
    candidate = candidate.model_copy(update={"experiences": [first]})

    from job_assistant.cv.privacy import _profile_projection

    profile_fr, refs_fr = _profile_projection(candidate, "fr")
    profile_en, refs_en = _profile_projection(candidate, "en")
    assert profile_fr["experiences"][0]["cv_highlights"] == [fact_fr]
    assert profile_en["experiences"][0]["cv_highlights"] == [fact_en]
    assert refs_fr["exp1"].protected_facts == (fact_fr,)
    assert refs_en["exp1"].protected_facts == (fact_en,)
    assert fact_in_bullet(
        fact_fr, "Prototype ; temps de préparation réduit de 6 heures à moins d'une heure."
    )
    assert fact_in_bullet(
        fact_en, "Preparation time reduced from 6 hours to under one hour with automation."
    )
    assert not fact_in_bullet(fact_en, "Preparation time reduced from 6 hours to under ten hours.")

    legacy = candidate.experiences[0].model_copy(update={"cv_highlights_en": []})
    legacy_candidate = candidate.model_copy(update={"experiences": [legacy]})
    legacy_en, legacy_refs = _profile_projection(legacy_candidate, "en")
    assert legacy_en["experiences"][0]["cv_highlights"] == [fact_fr]
    assert legacy_refs["exp1"].protected_facts == (fact_fr,)


def test_profile_justified_and_known_labels_translated(tmp_path):
    content = sample_content(
        qualities=["autonomie"], skills=[{"category": "Software", "items": ["tests unitaires"]}]
    )
    for language in ("fr", "en"):
        tex = render_cv(content, sample_personal(tmp_path), language)
        assert r"\usepackage{ragged2e}" in tex
        assert r"{\justifying\setlength{\parindent}{0pt}" in tex
        assert ("unit testing" if language == "en" else "tests unitaires") in tex
        assert ("Autonomy" if language == "en" else "autonomie") in tex


def test_approved_education_summary_is_bound_to_source(tmp_path):
    from job_assistant.cv.privacy import _profile_projection
    from job_assistant.cv.reference import education_fingerprint

    profile, _ = _profile_projection(sample_candidate())
    _reference(tmp_path, "Stagiaire développement", "fr")
    path = tmp_path / "cv_generaliste_fr.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["education"] = [
        {
            "source_ref": "edu1",
            "source_fingerprint": education_fingerprint(profile["education"][0]),
            "degree": "Master IA",
            "institution": "Établissement fictif",
            "details": "Résumé validé",
        }
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert (
        generalist_reference(profile, "fr", tmp_path)["education"][0]["details"] == "Résumé validé"
    )
    profile["education"][0]["description"] = "Description mise à jour."
    assert generalist_reference(profile, "fr", tmp_path)["education"] == []
