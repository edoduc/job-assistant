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


@pytest.fixture(autouse=True)
def isolated_web_features_configuration(monkeypatch, tmp_path):
    # Les tests fonctionnels démarrent avec toutes les fonctionnalités actives.
    # Les tests de désactivation peuvent définir WEB_FEATURES_PATH eux-mêmes.
    path = tmp_path / "web-features-default.yaml"
    path.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("WEB_FEATURES_PATH", str(path))


@pytest.fixture(autouse=True)
def isolated_document_storage(monkeypatch, tmp_path):
    monkeypatch.setenv("APPLICATION_DOCUMENTS_DIR", str(tmp_path / "application-documents"))
