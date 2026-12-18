"""Paramètres OpenAI indépendants par usage, avec lecture des fichiers V2."""

import os
import tempfile
from pathlib import Path
from threading import RLock
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

MODEL_LABELS = {
    "openai:gpt-6.2-sol": "OpenAI · GPT-6.2 Sol",
    "openai:gpt-6.2-astra": "OpenAI · GPT-6.2 Astra",
    "openai:gpt-6-luna": "OpenAI · GPT-6 Luna",
    "openai:gpt-6.1-terra": "OpenAI · GPT-6.1 Terra",
}
DEFAULT_MODEL = "openai:gpt-6.1-terra"
ReasoningEffort = Literal["low", "medium", "high", "xhigh", "max"]
Task = Literal["analysis", "cv", "letter"]
_LOCK = RLock()


def openai_model_id(model: str) -> str:
    return model.removeprefix("openai:")


class TaskSettings(BaseModel):
    # Les instantanés d'analyses V2 peuvent comporter des options obsolètes.
    model_config = ConfigDict(extra="ignore")
    model: str = DEFAULT_MODEL
    num_predict: int = Field(default=32768, ge=256, le=128000)
    timeout_seconds: int = Field(default=180, ge=30, le=1200)
    reasoning_effort: ReasoningEffort = "medium"

    @field_validator("model")
    @classmethod
    def allowed_model(cls, model: str) -> str:
        if model not in MODEL_LABELS:
            raise ValueError("Modèle OpenAI non autorisé")
        return model


class LlmSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analysis: TaskSettings = Field(default_factory=TaskSettings)
    cv: TaskSettings = Field(default_factory=TaskSettings)
    letter: TaskSettings = Field(default_factory=TaskSettings)

    def for_task(self, task: Task) -> TaskSettings:
        return getattr(self, task)


def settings_path() -> Path:
    return Path(os.getenv("LLM_CONFIG_PATH", "config/llm.yaml"))


def load_settings(path: Path | None = None) -> LlmSettings:
    path = path or settings_path()
    if not path.exists():
        return LlmSettings()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    # Convertir en mémoire uniquement : le fichier existant est préservé jusqu'à
    # l'enregistrement explicite dans Paramètres. Aucun modèle local n'est exécuté.
    if "llm" in data or "model_windows" in data or "analysis_model" in data:
        shared = data.get("llm") or {}
        converted = {}
        for task in ("analysis", "cv", "letter"):
            model = data.get(f"{task}_model") or shared.get("model")
            if model not in MODEL_LABELS:
                model = DEFAULT_MODEL
            tuning = data.get(f"{task}_parameters") or {}
            converted[task] = {
                "model": model,
                "num_predict": data.get(f"{task}_num_predict")
                or (shared.get("num_predict") if shared.get("model") == model else None)
                or 32768,
                "reasoning_effort": data.get(f"{task}_reasoning_effort")
                or shared.get("reasoning_effort")
                or "medium",
                "timeout_seconds": tuning.get("timeout_seconds")
                or shared.get("timeout_seconds")
                or 180,
            }
        data = converted
    return LlmSettings.model_validate(data)


def save_settings(settings: LlmSettings, path: Path | None = None) -> None:
    path = path or settings_path()
    settings = LlmSettings.model_validate(settings.model_dump())
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=".llm-",
                suffix=".yaml.tmp",
                delete=False,
            ) as temp:
                temp_name = temp.name
                yaml.safe_dump(settings.model_dump(), temp, allow_unicode=True, sort_keys=False)
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(temp_name, path)
        finally:
            if temp_name is not None:
                Path(temp_name).unlink(missing_ok=True)
