import json
import tomllib
from pathlib import Path

from job_assistant import __version__
from job_assistant.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_version() -> None:
    with (ROOT / "pyproject.toml").open("rb") as file:
        project = tomllib.load(file)

    assert __version__ == project["project"]["version"]


def test_config_ok(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setenv("PROFILE_CONFIG_PATH", str(ROOT / "config/profile.example.yaml"))
    assert main(["config", "check"]) == 0
    assert "Configuration OK" in capsys.readouterr().out


def test_config_failure(monkeypatch, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(tmp_path / "absent.yaml"))
    assert main(["config", "check"]) == 1
    assert "ERREUR" in capsys.readouterr().err


def test_missing_database_url(monkeypatch, capsys) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert main(["db", "check"]) == 1
    assert "DATABASE_URL est absent" in capsys.readouterr().err


def test_llm_compare_requires_confirmation_for_online_models(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    output = tmp_path / "comparison.json"

    result = main(
        [
            "llm",
            "compare",
            "fixture",
            "offer-1",
            "--model",
            "openai:gpt-6.2-sol",
            "--model",
            "qwen2.5:3b",
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert "--confirm-online" in capsys.readouterr().err
    assert not output.exists()


def test_llm_compare_does_not_overwrite_existing_report(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    output = tmp_path / "comparison.json"
    output.write_text("keep this report", encoding="utf-8")

    result = main(
        [
            "llm",
            "compare",
            "fixture",
            "offer-1",
            "--model",
            "qwen2.5:3b",
            "--model",
            "mistral:7b",
            "--output",
            str(output),
        ]
    )

    assert result == 1
    assert "--overwrite" in capsys.readouterr().err
    assert output.read_text(encoding="utf-8") == "keep this report"


def test_llm_compare_uses_read_only_inputs_and_writes_json(monkeypatch, tmp_path, capsys):
    from job_assistant import cli as cli_module
    from job_assistant.domain.candidate import Candidate
    from job_assistant.domain.job import JobOffer
    from job_assistant.semantic import comparison as comparison_module
    from job_assistant.semantic import settings as settings_module
    from job_assistant.semantic.settings import LlmSettings

    class FakeEngine:
        disposed = False

        def dispose(self):
            self.disposed = True

    engine = FakeEngine()
    candidate = Candidate(presentation="Expérience en Python.")
    offer = JobOffer(
        title="Data Scientist",
        company="Example",
        description="Développer des modèles.",
        source_id="fixture",
        external_id="offer-1",
    )
    captured = {}
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")
    monkeypatch.setenv("LLM_CONFIG_PATH", str(tmp_path / "llm.yaml"))
    monkeypatch.setenv("SEARCH_CONFIG_PATH", str(ROOT / "tests/fixtures/searches.yaml"))
    monkeypatch.setattr(cli_module, "new_engine", lambda _: engine)
    monkeypatch.setattr(cli_module, "load_open_offers", lambda _: [(7, offer)])
    monkeypatch.setattr(cli_module, "current_profile", lambda *_: candidate)
    monkeypatch.setattr(settings_module, "load_settings", lambda: LlmSettings())

    async def fake_compare(**kwargs):
        captured.update(kwargs)
        return {"format_version": 1, "runs": {"analysis": [{"status": "passed"}]}}

    monkeypatch.setattr(comparison_module, "run_model_comparison", fake_compare)
    output = tmp_path / "comparison.json"
    result = main(
        [
            "llm",
            "compare",
            "fixture",
            "offer-1",
            "--model",
            "qwen2.5:3b",
            "--model",
            "mistral:7b",
            "--task",
            "analysis",
            "--search",
            "ai_data_france",
            "--output",
            str(output),
        ]
    )

    assert result == 0
    assert engine.disposed
    assert captured["offer"] is offer
    assert captured["candidate"] is candidate
    assert captured["search"].id == "ai_data_france"
    assert captured["models"] == ["qwen2.5:3b", "mistral:7b"]
    assert json.loads(output.read_text(encoding="utf-8"))["format_version"] == 1
    assert "COMPARAISON analysis: 1/1 modèles validés" in capsys.readouterr().out
