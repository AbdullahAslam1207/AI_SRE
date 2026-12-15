"""Starting runs, sending signals and reading run state (used by the CLI, later the API)."""

from typing import Any
from uuid import UUID

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def start_workflow(
    conn: psycopg.Connection[Any], name: str, input: dict[str, Any], *, max_attempts: int = 5
) -> UUID:
    """Create a run and its first task in one transaction; return the run id."""
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO workflow_runs (workflow_name, input) VALUES (%s, %s) RETURNING id",
            (name, Jsonb(input)),
        ).fetchone()
        assert row is not None
        run_id: UUID = row[0]
        conn.execute(
            "INSERT INTO tasks (run_id, max_attempts) VALUES (%s, %s)", (run_id, max_attempts)
        )
    return run_id


def send_signal(
    conn: psycopg.Connection[Any], run_id: UUID, name: str, payload: dict[str, Any]
) -> None:
    """Store a signal for a run, and wake the run up if it is waiting.

    Locking the run row serialises this with a worker that is parking the run,
    so a signal can never slip in between "checked: not there" and "parked".
    """
    with conn.transaction():
        row = conn.execute(
            "SELECT status FROM workflow_runs WHERE id = %s FOR UPDATE", (run_id,)
        ).fetchone()
        if row is None:
            raise LookupError(f"no workflow run {run_id}")
        conn.execute(
            "INSERT INTO signals (run_id, name, payload) VALUES (%s, %s, %s)",
            (run_id, name, Jsonb(payload)),
        )
        if row[0] == "waiting":
            conn.execute(
                "UPDATE workflow_runs SET status = 'pending', updated_at = now() WHERE id = %s",
                (run_id,),
            )
            conn.execute(
                """
                INSERT INTO tasks (run_id, max_attempts)
                SELECT run_id, max_attempts FROM tasks
                WHERE run_id = %s ORDER BY id DESC LIMIT 1
                """,
                (run_id,),
            )


def describe_run(conn: psycopg.Connection[Any], run_id: UUID) -> dict[str, Any] | None:
    """Run row plus its steps and tasks, for `aisre status`."""
    with conn.cursor(row_factory=dict_row) as cur:
        run = cur.execute("SELECT * FROM workflow_runs WHERE id = %s", (run_id,)).fetchone()
        if run is None:
            return None
        run["steps"] = cur.execute(
            "SELECT step_name, started_at, finished_at FROM steps "
            "WHERE run_id = %s ORDER BY finished_at",
            (run_id,),
        ).fetchall()
        run["tasks"] = cur.execute(
            "SELECT id, status, attempts, max_attempts, lease_owner, last_error FROM tasks "
            "WHERE run_id = %s ORDER BY id",
            (run_id,),
        ).fetchall()
    return run
