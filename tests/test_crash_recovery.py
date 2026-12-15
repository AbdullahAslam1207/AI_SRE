"""Phase 1 "done when": the 5-step demo survives a hard kill of its worker at any step.

Workers run as real subprocesses (`python -m aisre.cli worker`) and are killed with
Popen.kill() — SIGKILL on Linux, TerminateProcess on Windows: no cleanup code runs.
"""

import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import psycopg
import pytest

from aisre.engine.client import describe_run, start_workflow

LEASE_SECONDS = 2


def wait_until(condition: Callable[[], bool], timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError("condition not met in time")
        time.sleep(0.05)


@pytest.fixture
def spawn_worker(
    tmp_path: Path, test_db_url: str
) -> Iterator[Callable[[], subprocess.Popen[bytes]]]:
    procs: list[subprocess.Popen[bytes]] = []

    def spawn() -> subprocess.Popen[bytes]:
        log = open(tmp_path / f"worker-{len(procs)}.log", "wb")  # noqa: SIM115
        proc = subprocess.Popen(
            [sys.executable, "-m", "aisre.cli", "worker",
             "--lease-seconds", str(LEASE_SECONDS),
             "--heartbeat-seconds", "0.5",
             "--poll-seconds", "0.1"],
            stdout=log,
            stderr=subprocess.STDOUT,
        )  # fmt: skip
        procs.append(proc)
        return proc

    yield spawn
    for proc in procs:
        proc.kill()
        proc.wait()


@pytest.mark.parametrize("kill_at_step", [1, 2, 3, 4, 5])
def test_demo_survives_worker_kill(
    kill_at_step: int,
    conn: psycopg.Connection,
    spawn_worker: Callable[[], subprocess.Popen[bytes]],
    tmp_path: Path,
):
    trace = tmp_path / "trace.txt"
    trace.touch()
    run_id = start_workflow(conn, "demo", {"step_seconds": 0.8, "trace_file": str(trace)})

    def executions() -> list[str]:
        return trace.read_text().splitlines()

    def completed_steps() -> int:
        row = conn.execute("SELECT count(*) FROM steps WHERE run_id = %s", (run_id,)).fetchone()
        assert row is not None
        return int(row[0])

    first = spawn_worker()
    wait_until(lambda: f"step-{kill_at_step}" in executions())  # step k has started...
    first.kill()  # ...kill -9 the worker in the middle of it
    first.wait()
    assert completed_steps() == kill_at_step - 1  # step k never finished

    spawn_worker()  # a fresh worker reclaims the task once the old lease expires
    wait_until(lambda: (describe_run(conn, run_id) or {})["status"] == "completed")

    run = describe_run(conn, run_id)
    assert run is not None
    assert run["result"] == {"total": 150}
    assert completed_steps() == 5
    expected = [f"step-{i}" for i in range(1, kill_at_step + 1)]
    expected += [f"step-{i}" for i in range(kill_at_step, 6)]
    assert executions() == expected  # only the interrupted step ran twice
    assert run["tasks"][0]["attempts"] == 2
