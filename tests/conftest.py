"""Sources de test stables, indépendantes de la configuration personnelle."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_sources_configuration(monkeypatch):
    monkeypatch.setenv(
        "SOURCES_CONFIG_PATH",
        str(Path(__file__).parent / "fixtures/sources.yaml"),
    )


@pytest.fixture(autouse=True)
def isolated_llm_configuration(monkeypatch, tmp_path):
    # Ni le modèle choisi dans config/llm.yaml ni le jeton réel ne doivent influencer les tests.
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm-default.yaml"))
    monkeypatch.delenv("HF_TOKEN", raising=False)
