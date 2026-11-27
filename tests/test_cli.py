from pathlib import Path

from job_assistant import __version__
from job_assistant.cli import main

ROOT = Path(__file__).resolve().parents[1]


def test_version(capsys) -> None:  # type: ignore[no-untyped-def]
    assert __version__ == "1.1.0"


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
