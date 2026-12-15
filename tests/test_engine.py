"""Engine behaviour: replay, retries, backoff, idempotency keys, signals.
Leases and concurrency are in test_worker_leases.py."""

from collections import Counter
from collections.abc import Callable
from typing import Any

import psycopg
import pytest

from aisre.engine.client import describe_run, send_signal, start_workflow
from aisre.engine.context import WaitingForSignal, WorkflowContext
from aisre.engine.registry import workflow
from aisre.engine.worker import Worker, backoff_seconds
from tests.conftest import drain

calls: Counter[str] = Counter()


@pytest.fixture(autouse=True)
def reset_calls() -> None:
    calls.clear()


def record(name: str, value: Any) -> Any:
    calls[name] += 1
    return value


def run_state(conn: psycopg.Connection, run_id: Any) -> dict[str, Any]:
    run = describe_run(conn, run_id)
    assert run is not None
    return run


# ---------- workflows used by the tests ----------


@workflow("t-two-steps")
def two_steps(ctx: WorkflowContext, input: dict[str, Any]) -> dict[str, Any]:
    a = ctx.step("a", record, "a", input["start"])
    b = ctx.step("b", record, "b", a + 1)
    return {"sum": a + b}


@workflow("t-duplicate-name")
def duplicate_name(ctx: WorkflowContext, input: dict[str, Any]) -> None:
    ctx.step("same", record, "x", 1)
    ctx.step("same", record, "y", 2)


@workflow("t-flaky")
def flaky(ctx: WorkflowContext, input: dict[str, Any]) -> str:
    def call() -> str:
        calls["flaky"] += 1
        if calls["flaky"] <= input["failures"]:
            raise RuntimeError(f"boom {calls['flaky']}")
        return "ok"

    return ctx.step("flaky", call)


@workflow("t-effect")
def charge(ctx: WorkflowContext, input: dict[str, Any]) -> str:
    def charge_card(idempotency_key: str, amount: int) -> str:
        calls["charge"] += 1
        with psycopg.connect(input["db"], autocommit=True) as c:
            c.execute(
                "INSERT INTO test_effects (key, amount) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                (idempotency_key, amount),
            )
        if calls["charge"] == 1:
            raise RuntimeError("crash after the side effect, before the result was saved")
        return idempotency_key

    return ctx.effect("charge", charge_card, 100)


@workflow("t-approval")
def approval(ctx: WorkflowContext, input: dict[str, Any]) -> Any:
    ctx.step("before", record, "before", 1)
    decision = ctx.wait_for_signal("approval")
    ctx.step("after", record, "after", 2)
    return decision


# ---------- replay ----------


def test_workflow_runs_to_completion(conn: psycopg.Connection, make_worker: Callable[..., Worker]):
    run_id = start_workflow(conn, "t-two-steps", {"start": 1})
    drain(make_worker())

    run = run_state(conn, run_id)
    assert run["status"] == "completed"
    assert run["result"] == {"sum": 3}
    assert [s["step_name"] for s in run["steps"]] == ["a", "b"]
    assert calls == {"a": 1, "b": 1}


def test_replay_skips_completed_steps(conn: psycopg.Connection, make_worker: Callable[..., Worker]):
    run_id = start_workflow(conn, "t-two-steps", {"start": 1})
    # Pretend a previous worker finished step "a" (with result 41) and then crashed.
    conn.execute(
        "INSERT INTO steps (run_id, step_name, result, started_at) VALUES (%s, 'a', '41', now())",
        (run_id,),
    )
    drain(make_worker())

    assert run_state(conn, run_id)["result"] == {"sum": 83}  # 41 + 42: "a" was not re-run
    assert calls == {"b": 1}


def test_duplicate_step_name_fails_the_run(
    conn: psycopg.Connection, make_worker: Callable[..., Worker]
):
    run_id = start_workflow(conn, "t-duplicate-name", {}, max_attempts=1)
    drain(make_worker())

    run = run_state(conn, run_id)
    assert run["status"] == "failed"
    assert "used twice" in run["error"]


# ---------- retries ----------


def test_failed_step_is_retried_until_it_succeeds(
    conn: psycopg.Connection, make_worker: Callable[..., Worker]
):
    run_id = start_workflow(conn, "t-flaky", {"failures": 2}, max_attempts=5)
    drain(make_worker())

    run = run_state(conn, run_id)
    assert run["status"] == "completed"
    assert run["tasks"][0]["attempts"] == 3
    assert "boom 2" in run["tasks"][0]["last_error"]


def test_retries_stop_at_max_attempts(conn: psycopg.Connection, make_worker: Callable[..., Worker]):
    run_id = start_workflow(conn, "t-flaky", {"failures": 99}, max_attempts=3)
    drain(make_worker())

    run = run_state(conn, run_id)
    assert run["status"] == "failed"
    assert run["tasks"][0]["status"] == "dead"
    assert run["tasks"][0]["attempts"] == 3
    assert calls["flaky"] == 3
    assert "boom 3" in run["error"]


def test_backoff_doubles_and_is_capped() -> None:
    assert [backoff_seconds(n, base=1, cap=10) for n in range(1, 7)] == [1, 2, 4, 8, 10, 10]


def test_retry_waits_for_backoff(conn: psycopg.Connection, make_worker: Callable[..., Worker]):
    run_id = start_workflow(conn, "t-flaky", {"failures": 1})
    worker = make_worker(backoff_base_seconds=30.0)

    assert worker.run_once()  # attempt 1 fails
    assert not worker.run_once()  # retry is not due yet
    delay = conn.execute(
        "SELECT extract(epoch FROM available_at - now()) FROM tasks WHERE run_id = %s", (run_id,)
    ).fetchone()
    assert delay is not None
    assert 25 < float(delay[0]) <= 30


# ---------- idempotency keys ----------


def test_effect_passes_a_stable_idempotency_key(
    conn: psycopg.Connection, make_worker: Callable[..., Worker], test_db_url: str
):
    conn.execute("CREATE TABLE IF NOT EXISTS test_effects (key text PRIMARY KEY, amount int)")
    conn.execute("TRUNCATE test_effects")
    run_id = start_workflow(conn, "t-effect", {"db": test_db_url})
    drain(make_worker())

    assert run_state(conn, run_id)["result"] == f"{run_id}/charge"
    assert calls["charge"] == 2  # ran twice (at-least-once) ...
    effects = conn.execute("SELECT key, amount FROM test_effects").fetchall()
    assert effects == [(f"{run_id}/charge", 100)]  # ... but the effect landed once


# ---------- signals ----------


def test_workflow_pauses_until_signal(conn: psycopg.Connection, make_worker: Callable[..., Worker]):
    run_id = start_workflow(conn, "t-approval", {})
    worker = make_worker()
    drain(worker)
    assert run_state(conn, run_id)["status"] == "waiting"
    assert not worker.run_once()  # nothing to do while waiting

    send_signal(conn, run_id, "approval", {"approved": True, "by": "alice"})
    drain(worker)

    run = run_state(conn, run_id)
    assert run["status"] == "completed"
    assert run["result"] == {"approved": True, "by": "alice"}
    assert calls == {"before": 1, "after": 1}  # "before" was replayed, not re-run


def test_signal_sent_before_the_wait(conn: psycopg.Connection, make_worker: Callable[..., Worker]):
    run_id = start_workflow(conn, "t-approval", {})
    send_signal(conn, run_id, "approval", {"approved": False})
    drain(make_worker())

    assert run_state(conn, run_id)["result"] == {"approved": False}


def test_signal_arriving_while_parking_is_not_lost(
    conn: psycopg.Connection,
    make_worker: Callable[..., Worker],
    test_db_url: str,
    monkeypatch: pytest.MonkeyPatch,
):
    """The signal lands after the workflow checked for it but before the run is parked."""
    original = WorkflowContext.wait_for_signal

    def racy_wait(self: WorkflowContext, name: str) -> Any:
        if calls["racy"] == 0:
            calls["racy"] += 1
            self._use_name(f"signal:{name}")
            with psycopg.connect(test_db_url, autocommit=True) as other:
                send_signal(other, self.run_id, name, {"approved": True})
            raise WaitingForSignal(name)
        return original(self, name)

    monkeypatch.setattr(WorkflowContext, "wait_for_signal", racy_wait)
    run_id = start_workflow(conn, "t-approval", {})
    drain(make_worker())

    assert run_state(conn, run_id)["status"] == "completed"
