"""Claiming, leases, heartbeats and fencing."""

import threading
import time
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from aisre.engine.client import describe_run, start_workflow
from aisre.engine.context import LeaseLost, WorkflowContext, assert_lease
from aisre.engine.registry import workflow
from aisre.engine.worker import Worker, claim_task


@workflow("t-noop")
def noop(ctx: WorkflowContext, input: dict[str, Any]) -> None:
    return None


@workflow("t-slow")
def slow(ctx: WorkflowContext, input: dict[str, Any]) -> str:
    def sleep() -> str:
        time.sleep(input["seconds"])
        return "slept"

    return ctx.step("sleep", sleep)


def test_each_task_is_claimed_by_exactly_one_worker(conn: psycopg.Connection, test_db_url: str):
    for _ in range(200):
        start_workflow(conn, "t-noop", {})
    claimed: list[int] = []
    lock = threading.Lock()

    def claim_until_empty() -> None:
        with psycopg.connect(test_db_url, autocommit=True) as c:
            while (lease := claim_task(c, threading.current_thread().name, 60)) is not None:
                with lock:
                    claimed.append(lease.task_id)

    threads = [threading.Thread(target=claim_until_empty, name=f"w{i}") for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(claimed) == 200
    assert len(set(claimed)) == 200  # no task was claimed twice


def test_expired_lease_is_reclaimed_and_old_owner_is_fenced_off(conn: psycopg.Connection):
    run_id = start_workflow(conn, "t-noop", {})
    old = claim_task(conn, "worker-a", lease_seconds=0.5)
    assert old is not None
    assert claim_task(conn, "worker-b", lease_seconds=0.5) is None  # lease still valid

    time.sleep(0.7)  # worker-a "hangs" and stops heart-beating
    new = claim_task(conn, "worker-b", lease_seconds=30)
    assert new is not None
    assert (new.task_id, new.attempt) == (old.task_id, 2)

    # worker-a wakes up and tries to save a step: the fencing check refuses.
    ctx = WorkflowContext(conn, old, threading.Event())
    with pytest.raises(LeaseLost):
        ctx.step("late-write", lambda: "stale")
    with pytest.raises(LeaseLost), conn.transaction():
        assert_lease(conn, old)
    run = describe_run(conn, run_id)
    assert run is not None
    assert run["steps"] == []


def test_heartbeat_keeps_a_long_step_leased(
    conn: psycopg.Connection, make_worker: Callable[..., Worker]
):
    run_id = start_workflow(conn, "t-slow", {"seconds": 2.5})
    worker = make_worker(lease_seconds=1.0, heartbeat_seconds=0.2)
    runner = threading.Thread(target=worker.run_once)
    runner.start()
    while conn.execute("SELECT 1 FROM tasks WHERE status = 'running'").fetchone() is None:
        time.sleep(0.05)  # wait until the worker has claimed the task

    # The step takes 2.5x the lease; without heartbeats another worker would steal it.
    while runner.is_alive():
        assert claim_task(conn, "thief", lease_seconds=30) is None
        time.sleep(0.2)
    runner.join()

    run = describe_run(conn, run_id)
    assert run is not None
    assert run["status"] == "completed"
    assert run["tasks"][0]["attempts"] == 1


def test_worker_dying_on_last_attempt_fails_the_run(
    conn: psycopg.Connection, make_worker: Callable[..., Worker]
):
    run_id = start_workflow(conn, "t-noop", {}, max_attempts=1)
    assert claim_task(conn, "dies", lease_seconds=0.3) is not None
    time.sleep(0.5)  # the claiming worker "died"

    assert make_worker().run_once()
    run = describe_run(conn, run_id)
    assert run is not None
    assert run["status"] == "failed"
    assert "died on the last attempt" in run["error"]
