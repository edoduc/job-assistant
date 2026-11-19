"""Sonde de connectivité PostgreSQL sans initialiser de schéma."""

from sqlalchemy import create_engine, text


def check_database(database_url: str) -> None:
    engine = create_engine(database_url, connect_args={"connect_timeout": 5})
    try:
        with engine.connect() as connection:
            result = connection.execute(text("SELECT 1")).scalar_one()
            if result != 1:
                raise RuntimeError("La base n'a pas retourné le résultat attendu")
    finally:
        engine.dispose()
