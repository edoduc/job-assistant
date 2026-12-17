"""Configuration de l'interface uniquement ; aucun effet sur les services métier."""

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool

NAVIGATION = (
    ("dashboard", "/", "Tableau de bord"),
    ("profile", "/profile", "Profil"),
    ("jobs", "/jobs", "Annonces"),
    ("duplicates", "/duplicates", "Doublons"),
    ("ranking", "/ranking", "Classement"),
    ("notifications", "/notifications", "Notifications"),
    ("runs", "/runs", "Collectes"),
    ("settings", "/settings", "Paramètres"),
)


class Tabs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dashboard: StrictBool = True
    profile: StrictBool = True
    jobs: StrictBool = True
    duplicates: StrictBool = True
    ranking: StrictBool = True
    notifications: StrictBool = True
    runs: StrictBool = True
    settings: StrictBool = True


class WebFeatures(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tabs: Tabs = Field(default_factory=Tabs)
    prompt_editor: StrictBool = True
    token_counter: StrictBool = True
    llm_metadata: StrictBool = True
    document_storage: StrictBool = False
    cv_attribution: StrictBool = False

    @property
    def home(self) -> str | None:
        if self.tabs.dashboard:
            return "/"
        if self.tabs.jobs:
            return "/jobs"
        return next((url for key, url, _ in NAVIGATION if getattr(self.tabs, key)), None)

    def allows(self, path: str) -> bool:
        path = path.rstrip("/") or "/"
        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[0] == "jobs":
            if parts[2] == "prompt" and not self.prompt_editor:
                return False
            if parts[2] == "tokens" and not self.token_counter:
                return False
        if path.rstrip("/") in ("/profile/tokens", "/profile/fragment-tokens"):
            if not self.token_counter:
                return False
        for key, url, _ in NAVIGATION:
            if url != "/" and (path == url or path.startswith(url + "/")):
                return getattr(self.tabs, key)
        return True


def load_features(path: Path | None = None) -> WebFeatures:
    path = path or Path(os.getenv("WEB_FEATURES_PATH", "config/web_features.yaml"))
    if not path.exists():
        return WebFeatures()
    return WebFeatures.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
