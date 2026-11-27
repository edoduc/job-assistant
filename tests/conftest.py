"""Sources de test stables, indépendantes de la configuration personnelle."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_sources_configuration(monkeypatch):
    monkeypatch.setenv(
        "SOURCES_CONFIG_PATH",
        str(Path(__file__).parent / "fixtures/sources.yaml"),
    )
