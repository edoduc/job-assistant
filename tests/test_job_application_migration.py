"""Migration 0011: existing jobs and CV timestamps must survive unchanged."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import MetaData, Table, create_engine, inspect, select
from sqlalchemy.orm import Session

from job_assistant.persistence.models import StoredJob, now_utc

ROOT = Path(__file__).resolve().parents[1]


def test_application_migration_preserves_existing_jobs(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    config = Config()
    config.set_main_option("script_location", str(ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    command.upgrade(config, "0010")
    engine = create_engine(url)
    try:
        table = Table("job_offers", MetaData(), autoload_with=engine)
        stamp = now_utc()
        with engine.begin() as conn:
            conn.execute(
                table.insert().values(
                    id=1,
                    source_id="manual",
                    external_id="migration-test",
                    title="Existing job",
                    company="Example",
                    status="REJECTED",
                    fingerprint="a" * 64,
                    payload={"test": "preserved"},
                    first_seen_at=stamp,
                    last_seen_at=stamp,
                    missing_successful_runs=0,
                    favorite=True,
                    cv_generated_at=stamp,
                )
            )
            before = conn.execute(select(table)).mappings().one()
        command.upgrade(config, "head")
        with Session(engine) as session, session.begin():
            job = session.get(StoredJob, 1)
            assert job.applied_at is None
            assert job.status == "REJECTED"
            assert job.favorite is True
            assert job.cv_generated_at == before["cv_generated_at"]
            assert job.payload == before["payload"]
            job.applied_at = stamp
        command.upgrade(config, "head")
        with Session(engine) as session:
            assert session.get(StoredJob, 1).applied_at is not None
        columns = inspect(engine).get_columns("job_offers")
        assert "applied_at" in {col["name"] for col in columns}
        assert "missing_successful_runs" not in {col["name"] for col in columns}
        assert "collection_runs" not in inspect(engine).get_table_names()
        with pytest.raises(RuntimeError, match="sauvegarde PostgreSQL"):
            command.downgrade(config, "0010")
    finally:
        engine.dispose()
