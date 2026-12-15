"""Worker: claims tasks, runs workflows, keeps its lease alive, records the outcome.

One task at a time per worker process; run more processes for more throughput.
All lease times use the database clock (`now()`), so machine clocks don't matter.
Lock order is always task row, then run row, to avoid deadlocks.
"""

import logging
import os
import socket
import threading
import uuid
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from aisre.db.config import database_url
from aisre.engine.context import Lease, LeaseLost, WaitingForSignal, WorkflowContext, assert_lease
from aisre.engine.registry import get_workflow

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkerConfig:
    lease_seconds: float = 30.0
    heartbeat_seconds: float = 10.0
    poll_seconds: float = 0.5
    backoff_base_seconds: float = 1.0
    backoff_max_seconds: float = 60.0


def backoff_seconds(attempt: int, base: float, cap: float) -> float:
    """Exponential backoff: base, 2*base, 4*base, ... capped at `cap`."""
    return float(min(cap, base * 2 ** (attempt - 1)))


# Claim one task: either queued and due, or running with an expired lease (its worker
# died). SKIP LOCKED makes concurrent workers skip rows another worker is claiming
# right now, so each task goes to exactly one worker without waiting on each other.
CLAIM_SQL = """
UPDATE tasks
SET status = 'running',
    lease_owner = %(owner)s,
    lease_expires_at = now() + %(lease)s * interval '1 second',
    attempts = attempts + 1,
    updated_at = now()
WHERE id = (
    SELECT id FROM tasks
    WHERE (status = 'queued' AND available_at <= now())
       OR (status = 'running' AND lease_expires_at < now())
    ORDER BY available_at
    LIMIT 1
    FOR UPDATE SKIP LOCKED
)
RETURNING id, run_id, attempts, max_attempts
"""


def claim_task(conn: psycopg.Connection[Any], owner: str, lease_seconds: float) -> Lease | None:
    with conn.transaction():
        row = conn.execute(CLAIM_SQL, {"owner": owner, "lease": lease_seconds}).fetchone()
        if row is None:
            return None
        task_id, run_id, attempt, max_attempts = row
        conn.execute(
            "UPDATE workflow_runs SET status = 'running', updated_at = now() WHERE id = %s",
            (run_id,),
        )
    return Lease(task_id, run_id, owner, attempt, max_attempts)


class Worker:
    def __init__(self, config: WorkerConfig | None = None, conninfo: str | None = None) -> None:
        self.config = config or WorkerConfig()
        self.worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        url = conninfo or database_url()
        self._conn = psycopg.connect(url, autocommit=True)
        self._heartbeat_conn = psycopg.connect(url, autocommit=True)

    def close(self) -> None:
        self._conn.close()
        self._heartbeat_conn.close()

    def run_forever(self, stop: threading.Event) -> None:
        log.info("worker %s started", self.worker_id)
        while not stop.is_set():
            if not self.run_once():
                stop.wait(self.config.poll_seconds)
        log.info("worker %s stopped", self.worker_id)

    def run_once(self) -> bool:
        """Claim and run one task. Returns False if there was nothing to do."""
        lease = claim_task(self._conn, self.worker_id, self.config.lease_seconds)
        if lease is None:
            return False
        log.info("claimed task %s (run %s, attempt %s)", lease.task_id, lease.run_id, lease.attempt)

        lease_lost = threading.Event()
        done = threading.Event()
        heartbeat = threading.Thread(
            target=self._heartbeat, args=(lease, lease_lost, done), daemon=True
        )
        heartbeat.start()
        try:
            self._run(lease, lease_lost)
        except LeaseLost as exc:
            log.warning("stopped task %s without saving: %s", lease.task_id, exc)
        finally:
            done.set()
            heartbeat.join()
        return True

    def _run(self, lease: Lease, lease_lost: threading.Event) -> None:
        if lease.attempt > lease.max_attempts:
            # Reclaimed after the worker died on its last allowed attempt.
            self._mark_dead(lease, "worker died on the last attempt (lease expired)")
            return

        row = self._conn.execute(
            "SELECT workflow_name, input FROM workflow_runs WHERE id = %s", (lease.run_id,)
        ).fetchone()
        assert row is not None
        name, workflow_input = row
        ctx = WorkflowContext(self._conn, lease, lease_lost)
        try:
            result = get_workflow(name)(ctx, workflow_input)
        except WaitingForSignal as wait:
            self._park(lease, wait.signal_name)
        except Exception as exc:
            log.exception("task %s failed on attempt %s", lease.task_id, lease.attempt)
            self._retry_or_fail(lease, f"{type(exc).__name__}: {exc}")
        else:
            self._complete(lease, result)

    def _complete(self, lease: Lease, result: Any) -> None:
        with self._conn.transaction():
            assert_lease(self._conn, lease)
            self._finish_task(lease, "done")
            self._conn.execute(
                "UPDATE workflow_runs SET status = 'completed', result = %s, updated_at = now() "
                "WHERE id = %s",
                (Jsonb(result), lease.run_id),
            )
        log.info("run %s completed", lease.run_id)

    def _retry_or_fail(self, lease: Lease, error: str) -> None:
        if lease.attempt >= lease.max_attempts:
            self._mark_dead(lease, error)
            return
        delay = backoff_seconds(
            lease.attempt, self.config.backoff_base_seconds, self.config.backoff_max_seconds
        )
        with self._conn.transaction():
            assert_lease(self._conn, lease)
            self._conn.execute(
                """
                UPDATE tasks
                SET status = 'queued', available_at = now() + %s * interval '1 second',
                    last_error = %s, lease_owner = NULL, lease_expires_at = NULL,
                    updated_at = now()
                WHERE id = %s
                """,
                (delay, error, lease.task_id),
            )
            self._set_run_status(lease, "pending")
        log.info("task %s will retry in %.1fs", lease.task_id, delay)

    def _mark_dead(self, lease: Lease, error: str) -> None:
        with self._conn.transaction():
            assert_lease(self._conn, lease)
            self._finish_task(lease, "dead", error)
            self._conn.execute(
                "UPDATE workflow_runs SET status = 'failed', error = %s, updated_at = now() "
                "WHERE id = %s",
                (error, lease.run_id),
            )
        log.error("run %s failed: %s", lease.run_id, error)

    def _park(self, lease: Lease, signal_name: str) -> None:
        """Pause the run until `signal_name` arrives (see client.send_signal)."""
        with self._conn.transaction():
            assert_lease(self._conn, lease)
            self._conn.execute(
                "SELECT 1 FROM workflow_runs WHERE id = %s FOR UPDATE", (lease.run_id,)
            )
            arrived = self._conn.execute(
                "SELECT 1 FROM signals WHERE run_id = %s AND name = %s",
                (lease.run_id, signal_name),
            ).fetchone()
            if arrived:
                # Sent after the workflow looked for it: run again right away.
                self._conn.execute(
                    """
                    UPDATE tasks SET status = 'queued', available_at = now(),
                        lease_owner = NULL, lease_expires_at = NULL, updated_at = now()
                    WHERE id = %s
                    """,
                    (lease.task_id,),
                )
                self._set_run_status(lease, "pending")
            else:
                self._finish_task(lease, "done")
                self._set_run_status(lease, "waiting")
        log.info("run %s waiting for signal %r", lease.run_id, signal_name)

    def _finish_task(self, lease: Lease, status: str, error: str | None = None) -> None:
        self._conn.execute(
            """
            UPDATE tasks SET status = %s, last_error = coalesce(%s, last_error),
                lease_owner = NULL, lease_expires_at = NULL, updated_at = now()
            WHERE id = %s
            """,
            (status, error, lease.task_id),
        )

    def _set_run_status(self, lease: Lease, status: str) -> None:
        self._conn.execute(
            "UPDATE workflow_runs SET status = %s, updated_at = now() WHERE id = %s",
            (status, lease.run_id),
        )

    def _heartbeat(self, lease: Lease, lease_lost: threading.Event, done: threading.Event) -> None:
        """Extend the lease every `heartbeat_seconds` until the task is done."""
        while not done.wait(self.config.heartbeat_seconds):
            try:
                cur = self._heartbeat_conn.execute(
                    """
                    UPDATE tasks SET lease_expires_at = now() + %s * interval '1 second'
                    WHERE id = %s AND lease_owner = %s AND attempts = %s AND status = 'running'
                    """,
                    (self.config.lease_seconds, lease.task_id, lease.owner, lease.attempt),
                )
            except psycopg.Error:
                log.exception("heartbeat for task %s failed", lease.task_id)
                lease_lost.set()
                return
            if cur.rowcount == 0:
                log.warning("lease on task %s was lost", lease.task_id)
                lease_lost.set()
                return
