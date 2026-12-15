"""Configuration LLM unique en YAML (aucune écriture SQL)."""

import os
import tempfile
from pathlib import Path
from threading import RLock
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

# Plafonds pratiques (pas les contextes théoriques des modèles).
# Une fenêtre étendue augmente fortement la consommation RAM/VRAM.
MODEL_CONTEXTS = {
    "llama3.2:1b": [2048, 4096, 8192, 16384],
    "qwen2.5:3b": [2048, 4096, 8192, 16384, 32768],
    "mistral:7b": [2048, 4096, 8192, 16384, 32768],
    "gemma3:4b": [2048, 4096, 8192, 16384, 32768],
    "llama3.2:3b": [2048, 4096, 8192, 16384, 32768],
    "phi3:3.8b": [2048, 4096, 8192, 16384],
}
# Modèles en ligne (Hugging Face Inference Providers) : identifiant préfixé par « hf: ».
# La fenêtre n'est pas envoyée au service ; elle sert aux contrôles et à l'affichage.
HF_PREFIX = "hf:"
OPENAI_PREFIX = "openai:"
MODEL_CONTEXTS.update(
    {
        "hf:Qwen/Qwen3-235B-A22B-Instruct-2507": [131072],
        "hf:meta-llama/Llama-3.3-70B-Instruct": [131072],
        "hf:google/gemma-3-27b-it": [131072],
        "hf:deepseek-ai/DeepSeek-V3.2": [131072],
        "hf:openai/gpt-oss-120b": [131072],
        "hf:Qwen/Qwen2.5-72B-Instruct": [32768],
        "openai:gpt-6.2-sol": [1050000],
        "openai:gpt-6.2-astra": [1050000],
        "openai:gpt-6-luna": [1050000],
        "openai:gpt-6.1-terra": [1050000],
    }
)
MODEL_LABELS = {
    "llama3.2:1b": "Meta · Llama 3.2 1B",
    "qwen2.5:3b": "Alibaba · Qwen 2.5 3B",
    "mistral:7b": "Mistral AI · Mistral 7B",
    "gemma3:4b": "Google · Gemma 3 4B",
    "llama3.2:3b": "Meta · Llama 3.2 3B",
    "phi3:3.8b": "Microsoft · Phi-3 3.8B",
    "hf:Qwen/Qwen3-235B-A22B-Instruct-2507": "Alibaba · Qwen3 235B A22B Instruct",
    "hf:meta-llama/Llama-3.3-70B-Instruct": "Meta · Llama 3.3 70B Instruct",
    "hf:google/gemma-3-27b-it": "Google · Gemma 3 27B",
    "hf:deepseek-ai/DeepSeek-V3.2": "DeepSeek · DeepSeek V3.2",
    "hf:openai/gpt-oss-120b": "OpenAI · gpt-oss 120B",
    "hf:Qwen/Qwen2.5-72B-Instruct": "Alibaba · Qwen 2.5 72B Instruct",
    "openai:gpt-6.2-sol": "OpenAI · GPT-6.2 Sol",
    "openai:gpt-6.2-astra": "OpenAI · GPT-6.2 Astra",
    "openai:gpt-6-luna": "OpenAI · GPT-6 Luna",
    "openai:gpt-6.1-terra": "OpenAI · GPT-6.1 Terra",
}


ReasoningEffort = Literal["low", "medium", "high", "xhigh", "max"]


def provider_of(model: str) -> Literal["ollama", "huggingface", "openai"]:
    if model.startswith(HF_PREFIX):
        return "huggingface"
    if model.startswith(OPENAI_PREFIX):
        return "openai"
    return "ollama"


def hf_model_id(model: str) -> str:
    return model.removeprefix(HF_PREFIX)


def openai_model_id(model: str) -> str:
    return model.removeprefix(OPENAI_PREFIX)


_LOCK = RLock()


class TaskSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = "qwen2.5:3b"
    num_ctx: int = 16384
    temperature: float = Field(default=0.2, ge=0, le=1)
    num_predict: int = Field(default=2048, ge=256, le=128000)
    keep_alive: str = "5m"
    timeout_seconds: int = Field(default=180, ge=30, le=1200)
    parallel: int = Field(default=1, ge=1, le=2)
    reasoning_effort: ReasoningEffort = "medium"

    @model_validator(mode="before")
    @classmethod
    def drop_removed_analysis_mode(cls, data):
        # L'ancien réglage « une ou trois étapes » reste présent dans llm.yaml et en base.
        if isinstance(data, dict) and "analysis_mode" in data:
            return {key: value for key, value in data.items() if key != "analysis_mode"}
        return data

    @model_validator(mode="after")
    def valid_parameters(self):
        if self.model not in MODEL_CONTEXTS:
            raise ValueError("Modèle non autorisé")
        if self.num_ctx not in MODEL_CONTEXTS[self.model]:
            raise ValueError("Fenêtre de contexte non compatible avec le modèle")
        if self.keep_alive not in {"0", "5m", "15m", "30m"}:
            raise ValueError("Durée de conservation invalide")
        if self.num_predict > self.num_ctx:
            raise ValueError("La réponse maximale dépasse la fenêtre de contexte")
        return self


class TaskTuning(BaseModel):
    """Réglages propres à une tâche ; None hérite du réglage partagé historique."""

    model_config = ConfigDict(extra="forbid")
    num_ctx: int | None = None
    temperature: float | None = Field(default=None, ge=0, le=1)
    keep_alive: Literal["0", "5m", "15m", "30m"] | None = None
    timeout_seconds: int | None = Field(default=None, ge=30, le=1200)
    parallel: int | None = Field(default=None, ge=1, le=2)


class LlmSettings(BaseModel):
    """Paramètres partagés avec des modèles optionnels par tâche."""

    model_config = ConfigDict(extra="forbid")
    model_windows: dict[str, list[int]] = Field(
        default_factory=lambda: {name: list(values) for name, values in MODEL_CONTEXTS.items()}
    )
    llm: TaskSettings = Field(default_factory=TaskSettings)
    analysis_model: str | None = None
    analysis_reasoning_effort: ReasoningEffort = "medium"
    cv_model: str | None = None
    cv_reasoning_effort: ReasoningEffort = "medium"
    analysis_num_predict: int | None = Field(default=None, ge=256, le=128000)
    cv_num_predict: int | None = Field(default=None, ge=256, le=128000)
    analysis_parameters: TaskTuning = Field(default_factory=TaskTuning)
    cv_parameters: TaskTuning = Field(default_factory=TaskTuning)

    letter_model: str | None = None
    letter_reasoning_effort: ReasoningEffort = "medium"
    letter_num_predict: int | None = Field(default=None, ge=256, le=128000)
    letter_parameters: TaskTuning = Field(default_factory=TaskTuning)

    def for_task(self, task: Literal["analysis", "cv", "letter"]) -> TaskSettings:
        model = getattr(self, f"{task}_model")
        effort = getattr(self, f"{task}_reasoning_effort")
        task_num_predict = getattr(self, f"{task}_num_predict")
        model = model or self.llm.model
        windows = self.model_windows[model]
        if model == self.llm.model:
            context = self.llm.num_ctx
        elif provider_of(model) == "ollama":
            context = next(
                (window for window in windows if window >= self.llm.num_ctx), windows[-1]
            )
        else:
            context = windows[-1]
        tuning = getattr(self, f"{task}_parameters")
        provider = provider_of(model)
        if provider == "ollama" and tuning.num_ctx in windows:
            context = tuning.num_ctx
        if provider != "ollama":
            context = windows[-1]
        if task_num_predict is not None:
            num_predict = task_num_predict
        elif provider_of(model) == "openai" and model != self.llm.model:
            num_predict = 32768
        else:
            num_predict = self.llm.num_predict
        return TaskSettings.model_validate(
            {
                **self.llm.model_dump(),
                **tuning.model_dump(exclude_none=True, exclude={"num_ctx"}),
                "model": model,
                "num_ctx": context,
                "num_predict": min(num_predict, context, 128000),
                "reasoning_effort": effort,
            }
        )

    @model_validator(mode="after")
    def valid_windows(self):
        # Le llm.yaml existant peut ne contenir que les trois modèles historiques.
        # Compléter le catalogue en mémoire, sans modifier la configuration personnelle.
        unknown = set(self.model_windows) - set(MODEL_CONTEXTS)
        if unknown:
            raise ValueError("Catalogue de modèles inconnu")
        task_models = (self.analysis_model, self.cv_model, self.letter_model)
        if any(model is not None and model not in MODEL_CONTEXTS for model in task_models):
            raise ValueError("Modèle de tâche non autorisé")
        for name, defaults in MODEL_CONTEXTS.items():
            self.model_windows.setdefault(name, list(defaults))
        for name, windows in self.model_windows.items():
            if (
                not windows
                or len(windows) != len(set(windows))
                or any(win not in MODEL_CONTEXTS[name] for win in windows)
            ):
                raise ValueError("Paliers de contexte invalides")
            if windows != sorted(windows):
                raise ValueError("Les fenêtres doivent être croissantes")
        if self.llm.num_ctx not in self.model_windows[self.llm.model]:
            raise ValueError("Fenêtre de contexte absente du catalogue")
        return self


def settings_path() -> Path:
    return Path(os.getenv("LLM_CONFIG_PATH", "config/llm.yaml"))


def load_settings(path: Path | None = None) -> LlmSettings:
    path = path or settings_path()
    if not path.exists():
        return LlmSettings()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    # Compatibilité avec les configurations à trois usages : priorité à l'analyse
    # d'annonces, puis à l'analyse de CV, génération et anciens documents.
    # Le fichier existant n'est réécrit que lors d'un enregistrement explicite.
    if "llm" not in data:
        for legacy_name in ("analysis", "cv_analysis", "generation", "documents"):
            if legacy_name in data:
                data["llm"] = data[legacy_name]
                break
    for legacy_name in ("analysis", "cv_analysis", "generation", "documents"):
        data.pop(legacy_name, None)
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
            load_settings(Path(temp_name))
            os.replace(temp_name, path)
        finally:
            if temp_name is not None:
                Path(temp_name).unlink(missing_ok=True)
