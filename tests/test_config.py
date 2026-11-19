from pathlib import Path

import pytest

from job_assistant.core.config import ConfigurationError, load_profile, load_searches
from job_assistant.domain.models import RemotePolicy, SearchConfig

ROOT = Path(__file__).resolve().parents[1]


def test_search_configuration_valid() -> None:
    result = load_searches(ROOT / "config/searches.yaml")
    search = result.searches[0]
    assert search.country_codes == ["FR"]
    assert search.minimum_score == 60
    assert RemotePolicy.ONSITE not in search.remote_policies
    assert [value.value for value in search.contract_types] == ["CDI", "CDD"]
    assert search.seniority_levels[0].value == "JUNIOR"


def test_profile_example_valid() -> None:
    result = load_profile(ROOT / "config/profile.example.yaml")
    assert result.candidate.skills == []


def test_missing_yaml_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="Fichier absent"):
        load_searches(tmp_path / "missing.yaml")


def test_unknown_field_rejected() -> None:
    with pytest.raises(ValueError):
        SearchConfig.model_validate(
            {
                "searches": [
                    {
                        "id": "test",
                        "name": "Test",
                        "target_roles": ["AI Engineer"],
                        "country_codes": ["FR"],
                        "remote_policies": ["REMOTE"],
                        "contract_types": ["CDI"],
                        "seniority_levels": ["JUNIOR"],
                        "undefined_key": 123,
                    }
                ]
            }
        )


def test_duplicate_search_ids_rejected() -> None:
    one = {
        "id": "duplicated",
        "name": "Test",
        "target_roles": ["AI Engineer"],
        "country_codes": ["FR"],
        "remote_policies": ["REMOTE"],
        "contract_types": ["CDI"],
        "seniority_levels": ["JUNIOR"],
    }
    with pytest.raises(ValueError, match="uniques"):
        SearchConfig.model_validate({"searches": [one, one]})


def test_invalid_remote_policy_rejected() -> None:
    with pytest.raises(ValueError):
        SearchConfig.model_validate(
            {
                "searches": [
                    {
                        "id": "test",
                        "name": "Test",
                        "target_roles": ["AI Engineer"],
                        "country_codes": ["FR"],
                        "remote_policies": ["MAGIC"],
                        "contract_types": ["CDI"],
                        "seniority_levels": ["JUNIOR"],
                    }
                ]
            }
        )


def test_invalid_country_rejected() -> None:
    with pytest.raises(ValueError):
        SearchConfig.model_validate(
            {
                "searches": [
                    {
                        "id": "test",
                        "name": "Test",
                        "target_roles": ["AI Engineer"],
                        "country_codes": ["France"],
                        "remote_policies": ["REMOTE"],
                        "contract_types": ["CDI"],
                        "seniority_levels": ["JUNIOR"],
                    }
                ]
            }
        )
