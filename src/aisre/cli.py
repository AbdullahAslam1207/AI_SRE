"""Command-line entry point: `aisre ...`.

`api` and `chaos` subcommands are added in later phases.
"""

import utils.http_session
import utils.transport
import utils.session
import argparse
import logging
import signal
import threading
from importlib.metadata import version
from typing import Any
from uuid import UUID

import psycopg

# Importing a workflow module registers its workflows, so the worker can run them.
import aisre.engine.demo  # noqa: F401
from aisre.db.config import database_url
from aisre.engine.client import describe_run, start_workflow
from aisre.engine.worker import Worker, WorkerConfig


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aisre",
        description="AI Site Reliability Engineer built on a durable workflow engine.",
    )
    parser.add_argument("--version", action="version", version=f"aisre {version('aisre')}")
    commands = parser.add_subparsers(dest="command")

    worker = commands.add_parser("worker", help="run a workflow worker (Ctrl+C to stop)")
    defaults = WorkerConfig()
    worker.add_argument("--lease-seconds", type=float, default=defaults.lease_seconds)
    worker.add_argument("--heartbeat-seconds", type=float, default=defaults.heartbeat_seconds)
    worker.add_argument("--poll-seconds", type=float, default=defaults.poll_seconds)

    demo = commands.add_parser("demo", help="start the 5-step demo workflow")
    demo.add_argument("--step-seconds", type=float, default=3.0)
    demo.add_argument("--trace-file", help="append a line here every time a step runs")

    status = commands.add_parser("status", help="show a workflow run, its steps and tasks")
    status.add_argument("run_id", type=UUID)
    return parser


def run_worker(args: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = WorkerConfig(
        lease_seconds=args.lease_seconds,
        heartbeat_seconds=args.heartbeat_seconds,
        poll_seconds=args.poll_seconds,
    )
    stop = threading.Event()

    def request_stop(signum: int, frame: Any) -> None:
        logging.info("stopping after the current task...")
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    worker = Worker(config)
    try:
        worker.run_forever(stop)
    finally:
        worker.close()
    return 0


def run_demo(args: argparse.Namespace) -> int:
    workflow_input: dict[str, Any] = {"step_seconds": args.step_seconds}
    if args.trace_file:
        workflow_input["trace_file"] = args.trace_file
    with psycopg.connect(database_url(), autocommit=True) as conn:
        print(start_workflow(conn, "demo", workflow_input))
    return 0


def show_status(args: argparse.Namespace) -> int:
    with psycopg.connect(database_url(), autocommit=True) as conn:
        run = describe_run(conn, args.run_id)
    if run is None:
        print(f"no run {args.run_id}")
        return 1
    print(f"run {run['id']}  workflow={run['workflow_name']}  status={run['status']}")
    if run["result"] is not None:
        print(f"result: {run['result']}")
    if run["error"]:
        print(f"error: {run['error']}")
    print("steps:")
    for s in run["steps"]:
        took = (s["finished_at"] - s["started_at"]).total_seconds()
        finished = s["finished_at"].astimezone()  # DB returns UTC; show local time
        print(f"  {s['step_name']:<20} {took:6.2f}s  finished {finished:%H:%M:%S}")
    print("tasks:")
    for t in run["tasks"]:
        print(
            f"  #{t['id']} {t['status']:<8} attempt {t['attempts']}/{t['max_attempts']}"
            f"  owner={t['lease_owner'] or '-'}  last_error={t['last_error'] or '-'}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "worker":
        return run_worker(args)
    if args.command == "demo":
        return run_demo(args)
    if args.command == "status":
        return show_status(args)
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
