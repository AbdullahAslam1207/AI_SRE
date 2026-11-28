"""Database connection settings, read from environment variables.

The variables are listed in .env.example. Locally, `uv run --env-file .env ...`
(which the Makefile uses) loads them from .env.
"""

import os
from urllib.parse import quote

_REQUIRED = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "POSTGRES_HOST", "POSTGRES_PORT")


def database_url() -> str:
    """Return a `postgresql://` URL usable by psycopg 3.

    Never log the result: it contains the password.
    """
    missing = [name for name in _REQUIRED if not os.environ.get(name)]
    if missing:
        raise RuntimeError(
            f"Missing database settings: {', '.join(missing)}. "
            "Copy .env.example to .env and run commands through `make` or `uv run --env-file .env`."
        )
    user = quote(os.environ["POSTGRES_USER"], safe="")
    password = quote(os.environ["POSTGRES_PASSWORD"], safe="")
    host = os.environ["POSTGRES_HOST"]
    port = os.environ["POSTGRES_PORT"]
    db = os.environ["POSTGRES_DB"]
    return f"postgresql://{user}:{password}@{host}:{port}/{db}"
