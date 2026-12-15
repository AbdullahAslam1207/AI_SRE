# 0001 — Build our own durable workflow engine on Postgres

**Status:** accepted · **Date:** 2026-12-15

## Context
An investigation is a long, multi-step process: many LLM calls and tool calls,
and later a pause of minutes or hours while a human approves a remediation.
Workers will crash, get redeployed or be killed. We need:

- progress that survives a crash (resume from the last completed step, never redo
  a finished LLM call — they cost money and are not deterministic),
- safe concurrency (two workers never run the same work),
- retries with backoff, and a way to pause until an external signal arrives,
- something small enough to understand completely and explain in an interview.

Postgres is already in the stack for incidents and the audit log.

## Decision
Build a small engine on Postgres using the **replay** model:

- A workflow is a plain Python function. Each unit of work goes through
  `ctx.step(name, fn, *args)`, whose result is stored in a `steps` table before
  the workflow continues.
- On every (re)start the function runs from the top; completed steps return their
  stored result instead of running again. Workflow code outside steps must be
  deterministic.
- A `tasks` table is the queue. Workers claim with `SELECT ... FOR UPDATE SKIP LOCKED`,
  hold a time-limited **lease** renewed by a heartbeat, and expired leases are reclaimed.
- Step results are written only while the worker still owns the lease (fencing).
- Side-effecting steps get a deterministic idempotency key (`ctx.effect`).

## Alternatives considered
- **Temporal:** the industry standard for durable execution, and the model we copy.
  But it is a separate cluster (server + its own DB) to run and learn, and it hides the
  exact system design this project exists to demonstrate.
- **Celery (+ Redis/RabbitMQ):** a task queue, not a workflow engine. No built-in
  durable multi-step state, so we would build checkpoints ourselves anyway, plus run a
  broker we don't otherwise need.
- **LangGraph checkpointing:** ties the engine to an agent framework we decided not
  to use, and does not cover leases, retries or the approval queue.
- **DBOS / similar Postgres libraries:** closest to this design, but adopting one means
  explaining someone else's internals instead of our own.

## Consequences
- + One dependency (Postgres) for all state; everything inspectable with SQL.
- + Crash recovery, fencing and retries are covered by our own tests.
- − Throughput is limited by Postgres polling. Fine for incident volumes (tens per
  hour); revisit with LISTEN/NOTIFY or batching if Phase 7 load tests show a problem.
- − Delivery is **at-least-once**: a crash after a side effect but before its result is
  saved repeats the step. Side-effecting steps must use their idempotency key.
- − Workflow authors must keep code deterministic outside steps.
