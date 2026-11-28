"""Database tests. These need Postgres running (`make db-up`) and fail if it isn't."""

from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from aisre.db.config import database_url

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def connect() -> psycopg.Connection:
    try:
        return psycopg.connect(database_url(), connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.fail(
            f"Cannot reach Postgres — is it running? Try `make db-up`.\n{exc}", pytrace=False
        )


def test_postgres_is_version_16() -> None:
    with connect() as conn:
        version = conn.execute("SHOW server_version_num").fetchone()
    assert version is not None
    assert int(version[0]) // 10000 == 16


def test_migrations_upgrade_to_head() -> None:
    connect().close()  # clear failure message if the DB is down
    command.upgrade(Config(str(ALEMBIC_INI)), "head")
    with connect() as conn:
        row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    assert row == ("0001",)


def test_missing_settings_give_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD"):
        database_url()
