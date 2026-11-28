"""Alembic migration environment.

Migrations are plain SQL (`op.execute(...)`); we do not use SQLAlchemy models,
so there is no metadata and no autogenerate. SQLAlchemy is only used here
because Alembic needs it to talk to the database.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from aisre.db.config import database_url

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def _sqlalchemy_url() -> str:
    # Tell SQLAlchemy to use the psycopg 3 driver (its default would be psycopg2).
    return database_url().replace("postgresql://", "postgresql+psycopg://", 1)


def run_migrations_offline() -> None:
    """Print the SQL instead of running it (`alembic upgrade head --sql`)."""
    context.configure(url=_sqlalchemy_url(), target_metadata=None, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Connect to the database and apply migrations."""
    engine = create_engine(_sqlalchemy_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=None)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
