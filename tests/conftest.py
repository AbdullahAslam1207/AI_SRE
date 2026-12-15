"""Shared fixtures. DB tests run against a separate `aisre_test` database,
so running the suite never touches your dev data."""

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from psycopg import sql

from aisre.db.config import database_url

TEST_DB = "aisre_test"
ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


@pytest.fixture(scope="session")
def test_db_url() -> str:
    """Create (if missing) and migrate the test database; return its URL.

    Also sets POSTGRES_DB, so code under test and worker subprocesses use it too.
    """
    try:
        admin = psycopg.connect(database_url(), autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.fail(
            f"Cannot reach Postgres — is it running? Try `make db-up`.\n{exc}", pytrace=False
        )
    with admin:
        exists = admin.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (TEST_DB,)
        ).fetchone()
        if not exists:
            admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(TEST_DB)))
    os.environ["POSTGRES_DB"] = TEST_DB
    command.upgrade(Config(str(ALEMBIC_INI)), "head")
    return database_url()


@pytest.fixture
def conn(test_db_url: str) -> Iterator[psycopg.Connection]:
    """A connection to an empty test database."""
    with psycopg.connect(test_db_url, autocommit=True) as c:
        c.execute("TRUNCATE signals, steps, tasks, workflow_runs")
        yield c
