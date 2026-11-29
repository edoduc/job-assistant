"""Regression tests for the two-step local analysis pipeline."""

import asyncio
import json

import httpx

from job_assistant.domain.candidate import Candidate
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.job import JobOffer
from job_assistant.domain.search import SearchProfile
from job_assistant.semantic.ollama import analyze
from job_assistant.semantic.settings import TaskSettings

STAGED = TaskSettings(model="qwen2.5:3b", analysis_mode="staged")


def fixtures():
    offer = JobOffer(
        title="AI Engineer",
        company="Acme",
        source_id="manual",
        external_id="123",
        description="Build Python models and deliver pipelines.",
        country_code="FR",
        remote_policy=RemotePolicy.HYBRID,
        contract_type=ContractType.CDI,
        seniority=SeniorityLevel.JUNIOR,
    )
    candidate = Candidate(
        headline="AI Engineer", skills=["Python"], summary="I have built Python models at work."
    )
    search = SearchProfile(
        id="s",
        name="IA",
        target_roles=["AI Engineer"],
        country_codes=["FR"],
        remote_policies=[RemotePolicy.HYBRID],
        contract_types=[ContractType.CDI],
        seniority_levels=[SeniorityLevel.JUNIOR],
    )
    return offer, candidate, search


def facts_response():
    return {
        "city": None,
        "experience_years": None,
        "contract_label": None,
        "remote_label": None,
        "remote_days": None,
        "missions": ["Développer des modèles"],
        "skills": ["Python", "Kubernetes"],
        "comments": [],
    }


def skill_judgement(assessment, element="Projet Python"):
    return {
        "element_du_profil": element,
        "justification": "Le profil le démontre.",
        "assessment": assessment,
    }


def aspiration_judgement():
    return {
        "objectif_du_candidat": "Modèles Python",
        "justification": "Objectif identique.",
        "assessment": "MATCH",
    }


def reply(content):
    return httpx.Response(
        200,
        request=httpx.Request("POST", "http://localhost:11434/api/chat"),
        json={
            "done_reason": "stop",
            "eval_count": 300,
            "message": {"content": json.dumps(content)},
        },
    )


def test_facts_then_one_judgement_per_skill_and_mission(monkeypatch):
    calls = []
    answers = [
        facts_response(),
        skill_judgement("MATCH"),
        skill_judgement("UNKNOWN", element=""),
        aspiration_judgement(),
    ]

    async def fake_post(self, url, **kwargs):
        calls.append(kwargs["json"])
        return reply(answers[len(calls) - 1])

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            *fixtures(),
            model="qwen2.5:3b",
            base_url="http://localhost:11434",
            settings=STAGED,
        )
    )
    assert len(calls) == 4
    assert "skills" in calls[0]["format"]["properties"]
    assert "element_du_profil" in calls[1]["format"]["properties"]
    assert "objectif_du_candidat" in calls[3]["format"]["properties"]
    assert calls[1]["messages"][1]["content"].endswith("COMPÉTENCE À ÉVALUER : Python")
    assert calls[2]["messages"][1]["content"].endswith("COMPÉTENCE À ÉVALUER : Kubernetes")
    assert "PRÉSENTATION DU CANDIDAT" in calls[3]["messages"][1]["content"]
    assert result["matched"] == ["Python"]
    assert result["unverified"] == ["Kubernetes"]
    assert result["skills_score"] == 50
    assert result["aspirations_score"] == 100
    assert result["requirements"][0]["justification"].startswith("Profil : Projet Python.")
    assert result["diagnostics"]["stages"][0]["eval_count"] == 300


def test_model_stays_loaded_between_judgements(monkeypatch):
    calls = []
    answers = [
        facts_response(),
        skill_judgement("MATCH"),
        skill_judgement("MATCH"),
        aspiration_judgement(),
    ]

    async def fake_post(self, url, **kwargs):
        calls.append(kwargs["json"])
        return reply(answers[len(calls) - 1])

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    asyncio.run(
        analyze(
            *fixtures(),
            model="qwen2.5:3b",
            base_url="http://localhost:11434",
            settings=TaskSettings(model="qwen2.5:3b", keep_alive="0", analysis_mode="staged"),
        )
    )
    assert [call["keep_alive"] for call in calls] == ["5m", "5m", "5m", "0"]


def test_failed_judgement_is_kept_as_unknown_and_other_results_survive(monkeypatch):
    calls = []

    async def fake_post(self, url, **kwargs):
        calls.append(kwargs["json"])
        if len(calls) == 1:
            return reply(facts_response())
        if len(calls) == 2:
            return reply(skill_judgement("MATCH"))
        if len(calls) in (3, 4):
            return reply({"assessment": "bad"})
        return reply(aspiration_judgement())

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    result = asyncio.run(
        analyze(
            *fixtures(),
            model="qwen2.5:3b",
            base_url="http://localhost:11434",
            settings=STAGED,
        )
    )
    assert len(calls) == 5
    assert result["matched"] == ["Python"]
    assert result["unverified"] == ["Kubernetes"]
    assert result["requirements"][1]["justification"] == "Non évalué par le modèle."
    assert result["missions"] == ["Développer des modèles"]
    assert any(s.get("status") == "partial" for s in result["diagnostics"]["stages"])
    assert "incomplète" in result["caution"]
