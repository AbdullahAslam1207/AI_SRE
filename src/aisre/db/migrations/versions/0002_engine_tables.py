"""engine tables

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-15 10:00:00

Tables for the durable workflow engine (see docs/adr/0001).

workflow_runs.status:  pending -> running -> completed | failed
                       running -> waiting (for a signal) -> pending
tasks.status:          queued -> running -> done | dead
                       running -> queued (retry after a failure)
steps:   one row per COMPLETED step; a row's existence means "done, here is the result".
signals: named external events for a run (e.g. a human approval).
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE workflow_runs (
            id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            workflow_name text NOT NULL,
            input         jsonb NOT NULL,
            status        text NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'running', 'waiting',
                                            'completed', 'failed')),
            result        jsonb,
            error         text,
            created_at    timestamptz NOT NULL DEFAULT now(),
            updated_at    timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("""
        CREATE TABLE tasks (
            id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            run_id           uuid NOT NULL REFERENCES workflow_runs (id),
            status           text NOT NULL DEFAULT 'queued'
                             CHECK (status IN ('queued', 'running', 'done', 'dead')),
            attempts         int NOT NULL DEFAULT 0,
            max_attempts     int NOT NULL DEFAULT 5,
            available_at     timestamptz NOT NULL DEFAULT now(),
            lease_owner      text,
            lease_expires_at timestamptz,
            last_error       text,
            created_at       timestamptz NOT NULL DEFAULT now(),
            updated_at       timestamptz NOT NULL DEFAULT now()
        )
    """)
    # At most one active task per run: two workers can never advance the same run at once.
    op.execute("""
        CREATE UNIQUE INDEX tasks_one_active_per_run ON tasks (run_id)
        WHERE status IN ('queued', 'running')
    """)
    # Partial indexes keep the claim query fast: they only contain claimable rows.
    op.execute("CREATE INDEX tasks_queued ON tasks (available_at) WHERE status = 'queued'")
    op.execute("CREATE INDEX tasks_leased ON tasks (lease_expires_at) WHERE status = 'running'")
    op.execute("""
        CREATE TABLE steps (
            run_id      uuid NOT NULL REFERENCES workflow_runs (id),
            step_name   text NOT NULL,
            result      jsonb NOT NULL,
            started_at  timestamptz NOT NULL,
            finished_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (run_id, step_name)
        )
    """)
    op.execute("""
        CREATE TABLE signals (
            run_id     uuid NOT NULL REFERENCES workflow_runs (id),
            name       text NOT NULL,
            payload    jsonb NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (run_id, name)
        )
    """)


def downgrade() -> None:
    op.execute("DROP TABLE signals, steps, tasks, workflow_runs")
