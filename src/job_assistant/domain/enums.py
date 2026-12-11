"""Énumérations canoniques, indépendantes des fournisseurs d'offres."""

from enum import StrEnum


class RemotePolicy(StrEnum):
    REMOTE = "REMOTE"
    HYBRID = "HYBRID"
    ONSITE = "ONSITE"
    UNKNOWN = "UNKNOWN"


class ContractType(StrEnum):
    CDI = "CDI"
    CDD = "CDD"
    INTERIM = "INTERIM"
    FREELANCE = "FREELANCE"
    INTERNSHIP = "INTERNSHIP"
    UNKNOWN = "UNKNOWN"


class SeniorityLevel(StrEnum):
    JUNIOR = "JUNIOR"
    MID = "MID"
    SENIOR = "SENIOR"
    UNKNOWN = "UNKNOWN"


class JobStatus(StrEnum):
    OPEN = "OPEN"
    POSSIBLY_CLOSED = "POSSIBLY_CLOSED"
    CLOSED = "CLOSED"


class SkillLevel(StrEnum):
    BEGINNER = "BEGINNER"
    INTERMEDIATE = "INTERMEDIATE"
    ADVANCED = "ADVANCED"
    EXPERT = "EXPERT"
