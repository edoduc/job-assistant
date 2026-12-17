"""Données personnelles du CV : lues localement dans personal.yaml, jamais transmises au LLM."""

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

MAX_PHOTO_BYTES = 5 * 1024 * 1024
_EMAIL = re.compile(r"[^@\s{}\\%]+@[^@\s{}\\%]+\.[A-Za-z]{2,}")
_LOCK = RLock()


class PersonalError(ValueError):
    """Fichier personnel absent ou invalide ; le message ne reprend jamais les valeurs saisies."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Link(_Strict):
    url: str = Field(default="", max_length=300)
    label: str = Field(default="", max_length=60)

    @field_validator("url")
    @classmethod
    def https_only(cls, value: str) -> str:
        if value and not value.startswith("https://"):
            raise ValueError("une URL https:// est requise")
        return value


class _Location(_Strict):
    fr: str = Field(default="", max_length=120)
    en: str = Field(default="", max_length=120)


class _Contact(_Strict):
    phone_display: str = Field(default="", max_length=40)
    phone_uri: str = Field(default="", max_length=40)
    email: str = Field(default="", max_length=120)
    location: _Location = Field(default_factory=_Location)
    linkedin: _Link = Field(default_factory=_Link)
    github: _Link = Field(default_factory=_Link)

    @field_validator("phone_uri")
    @classmethod
    def tel_uri(cls, value: str) -> str:
        if value and not re.fullmatch(r"tel:\+?[0-9]{6,15}", value):
            raise ValueError("format attendu : tel:+33612345678")
        return value

    @field_validator("email")
    @classmethod
    def mail(cls, value: str) -> str:
        if value and not _EMAIL.fullmatch(value):
            raise ValueError("adresse e-mail invalide")
        return value


class _Interests(_Strict):
    fr: list[str] = Field(default_factory=list, max_length=8)
    en: list[str] = Field(default_factory=list, max_length=8)

    @field_validator("fr", "en")
    @classmethod
    def short_items(cls, values: list[str]) -> list[str]:
        if any(not isinstance(item, str) or len(item) > 40 for item in values):
            raise ValueError("40 caractères au plus par centre d'intérêt")
        return [item.strip() for item in values if item.strip()]


class MobilityPreferences(_Strict):
    """Local document-writing preferences; never part of the scoring profile."""

    residence_region: str | None = Field(default=None, max_length=120)
    residence_country: str | None = Field(default=None, max_length=120)
    open_to_relocation: bool | None = None

    @field_validator("residence_region", "residence_country", mode="before")
    @classmethod
    def empty_to_none(cls, value: object) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text or None


class _CvAttribution(_Strict):
    fr: str = Field(default="CV personnalisé avec Job Assistant", min_length=1, max_length=160)
    en: str = Field(default="Resume tailored with Job Assistant", min_length=1, max_length=160)
    url: str = Field(default="https://github.com/edoduc/job-assistant", max_length=300)

    @field_validator("url")
    @classmethod
    def https_only(cls, value: str) -> str:
        if not value.startswith("https://") or any(ord(char) <= 32 for char in value):
            raise ValueError("une URL https:// sans espace est requise")
        return value


class PersonalConfig(_Strict):
    name: str = Field(min_length=1, max_length=120)
    photo_path: str = Field(default="", max_length=260)
    contact: _Contact = Field(default_factory=_Contact)
    interests: _Interests = Field(default_factory=_Interests)
    mobility: MobilityPreferences = Field(default_factory=MobilityPreferences)
    cv_attribution: _CvAttribution = Field(default_factory=_CvAttribution)


@dataclass(frozen=True)
class PersonalData:
    config: PersonalConfig
    photo: bytes | None = None
    warnings: list[str] = field(default_factory=list)

    def location(self, language: str) -> str:
        location = self.config.contact.location
        return (location.fr or location.en) if language == "fr" else (location.en or location.fr)

    def interests(self, language: str) -> list[str]:
        interests = self.config.interests
        if language == "fr":
            return interests.fr or interests.en
        return interests.en or interests.fr

    def private_values(self) -> list[str]:
        """Valeurs qui ne doivent jamais apparaître dans une requête LLM."""
        contact = self.config.contact
        name = self.config.name
        values = [name, contact.phone_display, contact.phone_uri, contact.email]
        values += [contact.linkedin.url, contact.github.url]
        values += [part for part in re.split(r"[\s,;/-]+", name) if len(part) >= 3]
        if "@" in contact.email:
            values.append(contact.email.split("@", 1)[0])
        for link in (contact.linkedin.url, contact.github.url):
            handle = link.rstrip("/").rsplit("/", 1)[-1]
            if len(handle) >= 3:
                values.append(handle)
        for place in (contact.location.fr, contact.location.en):
            if re.search(r"\d", place):  # adresse postale : un nom de ville seul reste autorisé
                values.append(place)
        return [value for value in dict.fromkeys(values) if value]


def personal_path() -> Path:
    return Path(os.getenv("PERSONAL_CONFIG_PATH", "config/personal.yaml"))


def _describe(error: ValidationError) -> str:
    # Jamais de valeur saisie dans le message : seulement le champ et la règle.
    parts = []
    for item in error.errors():
        place = ".".join(str(step) for step in item["loc"]) or "fichier"
        parts.append(f"{place} : {item['msg']}")
    return "; ".join(parts[:5])


def _read_photo(config: PersonalConfig, base: Path) -> tuple[bytes | None, list[str]]:
    if not config.photo_path:
        return None, ["Aucune photo configurée : le modèle affiche un pictogramme."]
    candidate = (base / config.photo_path).resolve()
    if base.resolve() not in candidate.parents:
        raise PersonalError("photo_path doit désigner un fichier du dossier de configuration.")
    if not candidate.is_file():
        return None, ["Photo introuvable : le modèle affiche un pictogramme."]
    if candidate.stat().st_size > MAX_PHOTO_BYTES:
        raise PersonalError("La photo dépasse 5 Mo.")
    data = candidate.read_bytes()
    if not data.startswith(b"\xff\xd8\xff"):
        raise PersonalError("La photo doit être une image JPEG (converties en .jpg).")
    return data, []


def load_personal(path: Path | None = None, *, include_photo: bool = True) -> PersonalData:
    path = path or personal_path()
    if not path.is_file():
        raise PersonalError(
            "Fichier personnel introuvable : copier config/personal.example.yaml en "
            "config/personal.yaml puis le renseigner."
        )
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeDecodeError, OSError):
        raise PersonalError("personal.yaml n'est pas un YAML lisible.") from None
    if not isinstance(raw, dict):
        raise PersonalError("personal.yaml doit contenir un objet YAML.")
    try:
        config = PersonalConfig.model_validate(raw)
    except ValidationError as error:
        raise PersonalError(f"personal.yaml invalide — {_describe(error)}") from None
    photo, warnings = _read_photo(config, path.resolve().parent) if include_photo else (None, [])
    return PersonalData(config=config, photo=photo, warnings=warnings)


def save_personal_config(config: PersonalConfig, path: Path | None = None) -> Path:
    """Atomically save local personal settings while preserving all other fields."""
    path = path or personal_path()
    validated = PersonalConfig.model_validate(config.model_dump(mode="python"))
    content = yaml.safe_dump(
        validated.model_dump(mode="json"), allow_unicode=True, sort_keys=False, width=100
    )
    with _LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=path.parent,
                prefix=".personal-",
                suffix=".yaml.tmp",
                delete=False,
            ) as temporary:
                temporary_path = Path(temporary.name)
                temporary.write(content)
                temporary.flush()
                os.fsync(temporary.fileno())
            mode = (path.stat().st_mode & 0o777) if path.exists() else 0o600
            os.chmod(temporary_path, mode)
            PersonalConfig.model_validate(
                yaml.safe_load(temporary_path.read_text(encoding="utf-8"))
            )
            os.replace(temporary_path, path)
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
    return path
