"""Chargement sécurisé et validation des configurations YAML."""

from pathlib import Path
from typing import TypeVar

import yaml
from pydantic import BaseModel

from job_assistant.domain.models import ProfileConfig, SearchConfig

ModelT = TypeVar("ModelT", bound=BaseModel)


class ConfigurationError(Exception):
    """Fichier de configuration inexistant, invalide ou mal formé."""


def read_yaml(path: Path, model: type[ModelT]) -> ModelT:
    if not path.is_file():
        raise ConfigurationError(f"Fichier absent : {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
        return model.model_validate(data)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise ConfigurationError(f"Configuration invalide ({path}) : {exc}") from exc


def load_searches(path: Path) -> SearchConfig:
    return read_yaml(path, SearchConfig)


def load_profile(path: Path) -> ProfileConfig:
    return read_yaml(path, ProfileConfig)
