"""Génération structurée, sans coordonnées personnelles dans les appels LLM."""

import json
import os
import re
from typing import Annotated, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from job_assistant.cv.personal import PersonalData
from job_assistant.cv.privacy import assert_clean, build_context, find_private_data, sanitize_value
from job_assistant.cv.schema import CvContent
from job_assistant.ingestion.llm import validate_ollama_url
from job_assistant.semantic.document_prompts import render_prompt
from job_assistant.semantic.llm_client import ChatReply, chat
from job_assistant.semantic.settings import TaskSettings, provider_of


class LetterError(RuntimeError):
    """La réponse du modèle n'est pas exploitable."""


class MessageLimitError(ValueError):
    """Limite de caractères invalide ou trop petite pour le format local."""


class LetterContent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    paragraphs: list[Annotated[str, Field(min_length=1, max_length=1600)]] = Field(
        min_length=3, max_length=5
    )

    @field_validator("paragraphs")
    @classmethod
    def nonempty(cls, values):
        if any(not value.strip() for value in values):
            raise ValueError("Paragraphe vide")
        return [" ".join(value.split()) for value in values]


Paragraph = Annotated[str, Field(min_length=1, max_length=1600)]


class StructuredLetter(BaseModel):
    """Contrat de génération : chaque paragraphe a une fonction distincte."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    company_and_motivation: Paragraph = Field(description="Vous : entreprise et motivation")
    candidate_fit: Paragraph = Field(description="Moi : adéquation démontrée")
    additional_fit: Paragraph | None = Field(description="Second paragraphe Moi ou null")
    future_collaboration: Paragraph = Field(description="Nous : contribution future")
    conclusion: Paragraph = Field(description="Disponibilité, mobilité et entretien")

    @field_validator(
        "company_and_motivation",
        "candidate_fit",
        "additional_fit",
        "future_collaboration",
        "conclusion",
    )
    @classmethod
    def single_paragraph(cls, value):
        if value is None:
            return None
        if not value.strip() or re.search(r"\n[ \t\r]*\n", value):
            raise ValueError("Un seul paragraphe non vide est attendu")
        return " ".join(value.split())

    @property
    def paragraphs(self) -> list[str]:
        return [
            value
            for value in (
                self.company_and_motivation,
                self.candidate_fit,
                self.additional_fit,
                self.future_collaboration,
                self.conclusion,
            )
            if value is not None
        ]


class MessageContent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1)


def letter_context(
    candidate, offer, analysis, personal, language, kind, cv_content=None, *, max_chars=None
):
    # Les analyses historiques utilisaient parfois une liste pour « missions ».
    current_analysis = analysis if isinstance(analysis, dict) else {}
    if not isinstance(current_analysis.get("technical_fit"), dict):
        current_analysis = {}
    context = build_context(candidate, offer, current_analysis, personal, language)
    # La référence généraliste est une référence de CV, pas de lettre.
    payload = {
        key: value
        for key, value in context.payload.items()
        if key in {"language", "candidate_profile", "job_offer", "job_analysis"}
    }
    payload["document_kind"] = kind
    if cv_content is not None:
        cv = CvContent.model_validate(cv_content)
        cleaned, _ = sanitize_value(cv.model_dump(mode="json"), personal)
        payload["previous_cv_content"] = cleaned
    if kind == "message" and max_chars is not None:
        if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars < 1:
            raise MessageLimitError("La limite de caractères doit être un entier positif.")
        # Le modèle ne reçoit que des longueurs : ni nom, ni signature.
        overhead = len(format_message(MessageContent(text="x"), personal, language)) - 1
        if max_chars <= overhead:
            raise MessageLimitError(
                f"La limite doit dépasser {overhead} caractères (salutations et signature)."
            )
        payload["max_chars"] = max_chars
        payload["message_body_max_chars"] = max_chars - overhead
    assert_clean(payload, personal)
    return payload


def output_schema(kind: str) -> type[StructuredLetter] | type[MessageContent]:
    return StructuredLetter if kind == "letter" else MessageContent


async def generate_letter_content(
    payload: dict,
    personal: PersonalData,
    settings: TaskSettings,
    *,
    kind: Literal["letter", "message"],
    overrides: dict | None = None,
    previous: LetterContent | StructuredLetter | None = None,
    usage: list[ChatReply] | None = None,
):
    """Un appel, une réparation bornée. Aucun texte tronqué ni LaTeX produit par le LLM."""
    schema = output_schema(kind)
    step = "shorter" if previous is not None else kind
    data = dict(payload)
    if previous is not None:
        data["previous_output"] = previous.model_dump(mode="json")
    assert_clean(data, personal)
    url = None
    if provider_of(settings.model) == "ollama":
        url = (
            validate_ollama_url(os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434"))
            + "/api/chat"
        )
    async with httpx.AsyncClient(timeout=settings.timeout_seconds, trust_env=False) as client:
        for _ in range(2):
            system, user = render_prompt("letter", step, data, overrides)
            if find_private_data(system + "\n" + user, personal):
                raise LetterError("Donnée personnelle détectée dans le prompt.")
            reply = await chat(
                client, settings, system, user, schema.model_json_schema(), ollama_url=url
            )
            if usage is not None:
                usage.append(reply)
            raw = reply.content or ""
            if find_private_data(raw, personal):
                problem = "La réponse contient une donnée personnelle."
            else:
                try:
                    parsed = schema.model_validate_json(raw)
                except (ValidationError, ValueError):
                    problem = "La réponse ne respecte pas le schéma JSON demandé."
                else:
                    decoded = json.dumps(parsed.model_dump(mode="json"), ensure_ascii=False)
                    if find_private_data(decoded, personal):
                        problem = "La réponse contient une donnée personnelle."
                    elif (
                        isinstance(parsed, MessageContent) and payload.get("max_chars") is not None
                    ):
                        language = payload["language"]
                        actual = len(format_message(parsed, personal, language))
                        maximum = payload["max_chars"]
                        if actual <= maximum:
                            return parsed
                        problem = (
                            f"Le message final fait {actual} caractères "
                            f"pour une limite de {maximum}. "
                            "Reformule le corps complet sans troncature."
                        )
                        data["previous_output"] = parsed.model_dump(mode="json")
                    else:
                        return parsed
            # Ne jamais renvoyer une réponse non validée (elle peut contenir des secrets).
            data = {**data, "problems": [problem], "requested_step": step}
            step = "repair"
    if kind == "message" and payload.get("max_chars") is not None:
        raise LetterError(
            "Le modèle n'a pas produit de message valide respectant la limite de caractères "
            "après réparation. Réessaie ou augmente la limite."
        )
    raise LetterError("Le modèle n'a pas produit de contenu valide après réparation.")


def format_message(content: MessageContent, personal: PersonalData, language: str):
    """Formate le message localement ; le comptage inclut les ajouts réels."""
    greeting = "Bonjour," if language == "fr" else "Hello,"
    closing = "Cordialement," if language == "fr" else "Kind regards,"
    return f"{greeting}\n\n{content.text}\n\n{closing}\n{personal.config.name}"
