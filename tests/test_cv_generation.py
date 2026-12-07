"""Génération du contenu du CV : appel LLM dédié, validation stricte, faits du profil."""

import asyncio
import json
from datetime import date

import pytest
from cv_support import (
    EMAIL,
    NAME,
    content_data,
    sample_analysis,
    sample_candidate,
    sample_content,
    sample_offer,
    sample_personal,
)

from job_assistant.cv import generation
from job_assistant.cv.generation import (
    CvGenerationError,
    apply_source_facts,
    format_period,
    generate_cv_content,
)
from job_assistant.cv.privacy import CvContext, PrivacyError, SourceRef, build_context
from job_assistant.cv.prompts import CV_SHORTER_INSTRUCTION, CV_SYSTEM
from job_assistant.cv.schema import CvContent
from job_assistant.semantic.llm_client import ChatReply
from job_assistant.semantic.settings import TaskSettings


class FakeChat:
    def __init__(self, *replies: dict | str) -> None:
        self.replies = list(replies)
        self.calls: list[dict] = []

    async def __call__(self, client, settings, system, user, schema, **kwargs) -> ChatReply:
        self.calls.append(
            {"system": system, "user": user, "schema": schema, "url": kwargs.get("ollama_url")}
        )
        reply = self.replies.pop(0)
        return ChatReply(content=reply if isinstance(reply, str) else json.dumps(reply))


@pytest.fixture
def personal(tmp_path):
    return sample_personal(tmp_path)


@pytest.fixture
def context(personal) -> CvContext:
    return build_context(sample_candidate(), sample_offer(), sample_analysis(), personal, "fr")


def run(context, personal, language="fr", **kwargs):
    return asyncio.run(
        generate_cv_content(
            context,
            language,
            personal,
            settings=TaskSettings(),
            base_url="http://localhost:11434",
            **kwargs,
        )
    )


def test_generation_uses_dedicated_prompt_and_schema(monkeypatch, context, personal) -> None:
    fake = FakeChat(content_data())
    monkeypatch.setattr(generation, "chat", fake)
    content = run(context, personal)
    call = fake.calls[0]
    assert call["system"] == CV_SYSTEM
    assert call["schema"] == CvContent.model_json_schema()
    assert call["url"] == "http://localhost:11434/api/chat"
    assert "AI Engineer" in call["user"]
    assert "Kubernetes" in call["user"]
    for secret in (NAME, EMAIL, "Dupont", "06 12", "linkedin.com"):
        assert secret not in call["user"]
    assert isinstance(content, CvContent)


def test_profile_facts_override_model_facts(monkeypatch, context, personal) -> None:
    monkeypatch.setattr(generation, "chat", FakeChat(content_data()))
    content = run(context, personal)
    assert content.experiences[0].company == "Entreprise de démonstration"
    assert content.experiences[0].dates == "Févr. 2025 – Juil. 2025"
    assert content.education[0].institution == "Établissement fictif"
    assert content.education[0].dates == "Sept. 2023 – Sept. 2025"


def test_english_dates(monkeypatch, context, personal) -> None:
    monkeypatch.setattr(generation, "chat", FakeChat(content_data()))
    content = run(context, personal, language="en")
    assert content.experiences[0].dates == "Feb 2025 – Jul 2025"


def test_format_period_cases() -> None:
    today = date(2026, 1, 15)
    current = SourceRef("experience", "X", "2025-02", None, True)
    assert format_period(current, "fr", today) == "Févr. 2025 – Présent"
    assert format_period(current, "en", today) == "Feb 2025 – Present"
    pending = SourceRef("education", "X", "2025-09", "2026-06")
    assert format_period(pending, "fr", today) == "Sept. 2025 – Juin 2026 (en cours)"
    assert format_period(SourceRef("education", "X"), "fr", today) == ""


def test_entries_follow_reverse_chronological_order() -> None:
    data = content_data()
    first = {**data["experiences"][0], "source_ref": "exp1", "role": "Ancien"}
    second = {**data["experiences"][0], "source_ref": "exp2", "role": "Récent"}
    content = sample_content(experiences=[first, second])
    refs = {
        "exp1": SourceRef("experience", "A", "2020-01", "2021-01"),
        "exp2": SourceRef("experience", "B", "2022-01", None, True),
    }
    ordered = apply_source_facts(content, refs, "fr")
    assert [item.role for item in ordered.experiences] == ["Récent", "Ancien"]
    unknown = apply_source_facts(
        sample_content(experiences=[{**first, "source_ref": None}, second]), refs, "fr"
    )
    assert [item.role for item in unknown.experiences] == ["Ancien", "Récent"]


def test_invalid_json_triggers_one_repair(monkeypatch, context, personal) -> None:
    fake = FakeChat("{pas du json", content_data())
    monkeypatch.setattr(generation, "chat", fake)
    assert run(context, personal).title == "Ingénieur IA"
    assert len(fake.calls) == 2
    assert "problems" in fake.calls[1]["user"]


def test_schema_violations_are_rejected(monkeypatch, context, personal) -> None:
    too_long = {**content_data(), "title": "x" * 200}
    extra = {**content_data(), "photo": "ignored"}
    fake = FakeChat(too_long, extra)
    monkeypatch.setattr(generation, "chat", fake)
    with pytest.raises(CvGenerationError):
        run(context, personal)
    assert len(fake.calls) == 2


def test_unknown_source_reference_is_rejected(monkeypatch, context, personal) -> None:
    data = content_data()
    data["experiences"][0]["source_ref"] = "exp9"
    fake = FakeChat(data, content_data())
    monkeypatch.setattr(generation, "chat", fake)
    assert run(context, personal).experiences[0].source_ref == "exp1"
    assert "source_ref" in fake.calls[1]["user"]


def test_model_cannot_return_personal_data(monkeypatch, context, personal) -> None:
    leaking = content_data()
    leaking["profile"] = f"Écrire à {EMAIL}"
    fake = FakeChat(leaking, content_data())
    monkeypatch.setattr(generation, "chat", fake)
    content = run(context, personal)
    assert EMAIL not in content.profile
    # La demande de correction ne renvoie pas la valeur privée au modèle.
    assert EMAIL not in fake.calls[1]["user"]
    persistent = FakeChat(leaking, leaking)
    monkeypatch.setattr(generation, "chat", persistent)
    with pytest.raises(CvGenerationError):
        run(context, personal)


def test_markup_added_by_the_model_is_removed(monkeypatch, context, personal) -> None:
    data = content_data()
    data["experiences"][0]["bullets"] = ["- **Prototype** d'analyse", "`Python` en production"]
    monkeypatch.setattr(generation, "chat", FakeChat(data))
    bullets = run(context, personal).experiences[0].bullets
    assert bullets == ["Prototype d'analyse", "Python en production"]


def test_shorter_request_sends_previous_content(monkeypatch, context, personal) -> None:
    fake = FakeChat(content_data())
    monkeypatch.setattr(generation, "chat", fake)
    run(context, personal, density="shorter", previous=sample_content())
    user = fake.calls[0]["user"]
    assert CV_SHORTER_INSTRUCTION in user
    assert "previous_cv_content" in user


def test_unsupported_language_and_blocked_payload(monkeypatch, context, personal) -> None:
    fake = FakeChat(content_data())
    monkeypatch.setattr(generation, "chat", fake)
    with pytest.raises(CvGenerationError):
        run(context, personal, language="de")
    leaking = CvContext(payload={"texte": NAME}, refs={}, removed=0)
    with pytest.raises(PrivacyError):
        run(leaking, personal)
    assert fake.calls == []
