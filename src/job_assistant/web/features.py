"""Options locales de présentation et de conservation des documents."""

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, StrictBool

NAVIGATION = (
    ("profile", "/profile", "Profil"),
    ("jobs", "/jobs", "Annonces"),
    ("settings", "/settings", "Paramètres"),
)


class WebFeatures(BaseModel):
    # Ignorer les anciennes options V2, sans réécrire le fichier de l'utilisateur.
    model_config = ConfigDict(extra="ignore")
    prompt_editor: StrictBool = True
    llm_metadata: StrictBool = True
    document_storage: StrictBool = False
    cv_attribution: StrictBool = False

    def allows(self, path: str) -> bool:
        parts = path.strip("/").split("/")
        return not (
            len(parts) >= 3 and parts[0] == "jobs"
            and parts[2] == "prompt" and not self.prompt_editor
        )


def load_features(path: Path | None = None) -> WebFeatures:
    path = path or Path(os.getenv("WEB_FEATURES_PATH", "config/web_features.yaml"))
    if not path.exists():
        return WebFeatures()
    return WebFeatures.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
