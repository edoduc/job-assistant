"""Confidentialité du CV : fichier personnel local et charge utile envoyée au LLM."""

import json

import pytest
from cv_support import (
    EMAIL,
    GITHUB,
    JPEG,
    LINKEDIN,
    NAME,
    PHONE,
    sample_analysis,
    sample_candidate,
    sample_offer,
    sample_personal,
    write_personal,
)

from job_assistant.cv.personal import PersonalError, load_personal
from job_assistant.cv.privacy import PrivacyError, assert_clean, build_context, sanitize_text


def test_load_personal_reads_values_and_photo(tmp_path) -> None:
    personal = sample_personal(tmp_path)
    assert personal.config.name == NAME
    assert personal.photo == JPEG
    assert personal.location("fr") == "Lyon, France"
    assert personal.interests("en") == ["Tennis", "Music"]
    assert personal.warnings == []


def test_missing_photo_is_a_warning(tmp_path) -> None:
    personal = sample_personal(tmp_path, photo=None)
    assert personal.photo is None
    assert personal.warnings


def test_missing_file_and_invalid_content(tmp_path) -> None:
    with pytest.raises(PersonalError):
        load_personal(tmp_path / "absent.yaml")
    path = write_personal(tmp_path)
    path.write_text("- liste\n- invalide", encoding="utf-8")
    with pytest.raises(PersonalError):
        load_personal(path)
    path.write_text("name: X\nchamp_inconnu: 1", encoding="utf-8")
    with pytest.raises(PersonalError):
        load_personal(path)


def test_errors_never_repeat_private_values(tmp_path) -> None:
    path = write_personal(tmp_path)
    path.write_text(
        'name: "Secret Person"\ncontact:\n  email: "secret-value@@x"\n', encoding="utf-8"
    )
    with pytest.raises(PersonalError) as error:
        load_personal(path)
    assert "secret" not in str(error.value).lower()


def test_links_must_be_https(tmp_path) -> None:
    path = write_personal(tmp_path)
    path.write_text(
        'name: "A B"\ncontact:\n  linkedin:\n    url: "javascript:alert(1)"\n', encoding="utf-8"
    )
    with pytest.raises(PersonalError):
        load_personal(path)


def test_photo_must_be_a_jpeg_inside_the_config_folder(tmp_path) -> None:
    folder = tmp_path / "config"
    path = write_personal(folder, photo=b"\x89PNG\r\n\x1a\n")
    with pytest.raises(PersonalError):
        load_personal(path)
    path.write_text('name: "A B"\nphoto_path: "../outside.jpg"\n', encoding="utf-8")
    (tmp_path / "outside.jpg").write_bytes(JPEG)
    with pytest.raises(PersonalError):
        load_personal(path)


def test_sanitize_removes_every_personal_value(tmp_path) -> None:
    personal = sample_personal(tmp_path)
    text = f"Python. Contact : {NAME}, {EMAIL}, {PHONE}, {LINKEDIN}, {GITHUB}. PyTorch."
    cleaned, hits = sanitize_text(text, personal)
    assert hits >= 5
    assert "Python" in cleaned and "PyTorch" in cleaned
    for value in (NAME, "Dupont", EMAIL, PHONE, LINKEDIN, GITHUB, "jdupont"):
        assert value.lower() not in cleaned.lower()


def test_context_is_professional_only(tmp_path) -> None:
    personal = sample_personal(tmp_path)
    candidate = sample_candidate(f"Développeur IA. Me joindre : {EMAIL} ou {PHONE}.")
    offer = sample_offer(f"Python. Candidature à {EMAIL}, voir {LINKEDIN}.")
    context = build_context(candidate, offer, sample_analysis(), personal, "fr")
    serialized = json.dumps(context.payload, ensure_ascii=False).lower()
    assert context.removed >= 4
    for value in (NAME, "dupont", "jean", EMAIL, PHONE, LINKEDIN, GITHUB, "jdupont", "photo"):
        assert value.lower() not in serialized
    assert set(context.payload) == {
        "language",
        "candidate_profile",
        "required_source_refs",
        "optional_source_refs",
        "project_selection_target",
        "skill_category_target",
        "job_offer",
        "job_analysis",
    }
    assert context.payload["required_source_refs"] == []
    assert set(context.refs) == {"exp1", "edu1", "proj1"}
    assert context.payload["candidate_profile"]["experiences"][0]["ref"] == "exp1"
    assert context.payload["job_analysis"]["technical_fit"]["missing_skills"] == ["Kubernetes"]


def test_assert_clean_blocks_leaks(tmp_path) -> None:
    personal = sample_personal(tmp_path)
    assert_clean({"texte": "Python et PyTorch"}, personal)
    for leak in (NAME, EMAIL, "https://example.org/profil", "06 12 34 56 78", "contact@x.fr"):
        with pytest.raises(PrivacyError):
            assert_clean({"texte": f"Voir {leak}"}, personal)


def test_generic_privacy_detection_works_without_personal_yaml() -> None:
    from job_assistant.cv.privacy import find_private_data

    assert find_private_data("Écrire à jane@example.org ou appeler 06 12 34 56 78") == [
        "e-mail",
        "téléphone",
    ]
    assert find_private_data("Profil: https://example.org/candidate") == ["URL"]
