"""What a running workflow sees: `ctx.step`, `ctx.effect` and `ctx.wait_for_signal`.

Replay model: a workflow function always runs from the top. `ctx.step` returns the
stored result for steps that already completed, and only runs the ones that didn't.
So code outside steps must be deterministic (no random, time or I/O there).
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Concatenate, ParamSpec, TypeVar, cast
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

P = ParamSpec("P")
T = TypeVar("T")


@dataclass(frozen=True)
class Lease:
    """A worker's claim on a task.

    `attempt` is also the fencing token: it goes up on every claim, so a worker that
    lost its lease (and was replaced) can never match the task row again.
    """

    task_id: int
    run_id: UUID
    owner: str
    attempt: int
    max_attempts: int


# These derive from BaseException (like KeyboardInterrupt), so a workflow's own
# `except Exception:` can't swallow them by accident.
class LeaseLost(BaseException):
    """This worker no longer owns the task; stop without writing anything."""


class WaitingForSignal(BaseException):
    """The workflow needs a signal that hasn't arrived; park the run."""

    def __init__(self, signal_name: str) -> None:
        super().__init__(signal_name)
        self.signal_name = signal_name


def assert_lease(conn: psycopg.Connection[Any], lease: Lease) -> None:
    """Fencing check. Call inside a transaction, before writing anything for this task.

    Locks our task row and checks we still own it, so a "zombie" worker whose lease
    expired and was reclaimed can't write stale results.
    """
    row = conn.execute(
        """
        SELECT 1 FROM tasks
        WHERE id = %s AND lease_owner = %s AND attempts = %s AND status = 'running'
        FOR UPDATE
        """,
        (lease.task_id, lease.owner, lease.attempt),
    ).fetchone()
    if row is None:
        raise LeaseLost(f"task {lease.task_id} is no longer owned by {lease.owner}")


class WorkflowContext:
    def __init__(
        self, conn: psycopg.Connection[Any], lease: Lease, lease_lost: threading.Event
    ) -> None:
        self.run_id = lease.run_id
        self._conn = conn
        self._lease = lease
        self._lease_lost = lease_lost
        self._seen_names: set[str] = set()

    def step(self, name: str, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        """Run `fn(*args, **kwargs)` once per run and persist its (JSON) result.

        On replay the stored result is returned and `fn` is not called.
        Step names must be unique within a run (use e.g. f"llm-{i}" in loops).
        """
        self._use_name(name)
        row = self._conn.execute(
            "SELECT result FROM steps WHERE run_id = %s AND step_name = %s", (self.run_id, name)
        ).fetchone()
        if row is not None:
            return cast(T, row[0])

        if self._lease_lost.is_set():
            raise LeaseLost(f"lease lost before step {name!r}")
        started_at = datetime.now(UTC)
        result = fn(*args, **kwargs)  # runs outside any DB transaction: it may take minutes

        with self._conn.transaction():
            assert_lease(self._conn, self._lease)
            saved = self._conn.execute(
                """
                INSERT INTO steps (run_id, step_name, result, started_at)
                VALUES (%s, %s, %s, %s)
                RETURNING result
                """,
                (self.run_id, name, Jsonb(result), started_at),
            ).fetchone()
        # Return the stored (JSON round-tripped) value, so the first run and a replay
        # see exactly the same thing (e.g. a tuple becomes a list in both).
        assert saved is not None
        return cast(T, saved[0])

    def effect(
        self,
        name: str,
        fn: Callable[Concatenate[str, P], T],
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> T:
        """Like `step`, for side effects: calls `fn(idempotency_key, *args, **kwargs)`.

        A crash after the side effect but before its result is saved runs the step
        again (at-least-once). The key is the same on every retry, so the target can
        recognise and ignore the duplicate.
        """
        key = f"{self.run_id}/{name}"

        def call() -> T:
            return fn(key, *args, **kwargs)

        return self.step(name, call)

    def wait_for_signal(self, name: str) -> Any:
        """Return the payload of signal `name`, or pause the run until it is sent."""
        self._use_name(f"signal:{name}")
        row = self._conn.execute(
            "SELECT payload FROM signals WHERE run_id = %s AND name = %s", (self.run_id, name)
        ).fetchone()
        if row is None:
            raise WaitingForSignal(name)
        return row[0]

    def _use_name(self, name: str) -> None:
        if name in self._seen_names:
            raise ValueError(f"step name {name!r} used twice in one run; names must be unique")
        self._seen_names.add(name)
