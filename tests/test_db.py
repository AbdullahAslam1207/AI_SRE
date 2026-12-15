"""Database tests. These need Postgres running (`make db-up`) and fail if it isn't."""

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from aisre.db.config import database_url
from tests.conftest import ALEMBIC_INI


def test_postgres_is_version_16(conn: psycopg.Connection) -> None:
    version = conn.execute("SHOW server_version_num").fetchone()
    assert version is not None
    assert int(version[0]) // 10000 == 16


def test_migrations_round_trip(test_db_url: str) -> None:
    config = Config(str(ALEMBIC_INI))
    head = ScriptDirectory.from_config(config).get_current_head()
    command.downgrade(config, "base")
    command.upgrade(config, "head")
    with psycopg.connect(test_db_url) as c:
        row = c.execute("SELECT version_num FROM alembic_version").fetchone()
    assert row == (head,)


def test_missing_settings_give_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="POSTGRES_PASSWORD"):
        database_url()
