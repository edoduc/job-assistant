"""Import de compatibilité LOT 0 ; préférer les modules spécialisés."""

from job_assistant.domain.base import StrictModel
from job_assistant.domain.candidate import Candidate, ProfileConfig
from job_assistant.domain.enums import ContractType, RemotePolicy, SeniorityLevel
from job_assistant.domain.search import SearchConfig, SearchProfile

__all__ = [
    "StrictModel",
    "Candidate",
    "ProfileConfig",
    "ContractType",
    "RemotePolicy",
    "SeniorityLevel",
    "SearchConfig",
    "SearchProfile",
]
