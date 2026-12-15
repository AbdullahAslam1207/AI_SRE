# CLAUDE.md

Behavioral guidelines to reduce common LLM coding mistakes, plus project-specific instructions for **aisre**.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

---

## Project: aisre

An **AI Site Reliability Engineer** built on a **custom durable workflow engine**.

- Alerts come in from Alertmanager → become incidents → an investigation runs as a **durable workflow**.
- The agent (LLM with tool use) queries Prometheus, Loki, Kubernetes events and deploy history, forms a root-cause hypothesis, and proposes a remediation.
- Remediations are **allowlisted actions** (rollback, restart, scale) that run only after human approval.
- A chaos harness injects known failures into a local Kind cluster and scores the agent's diagnoses (the benchmark).

The full roadmap is in `docs/PLAN.md`. **Read it before starting any task** and work only on the current phase unless told otherwise.

### Owner context (important)
- The owner is **learning DevOps through this project**. Knows Docker, a little Kubernetes, and only basics of Prometheus, Grafana and Terraform.
- Strong in Python. Building on a local PC (32 GB RAM, i7-10th gen) with a Kind cluster.

### Learning mode
- When you introduce a DevOps tool or concept for the first time (a k8s object, a PromQL function, a Helm feature, a Terraform resource), explain in 2–4 sentences **what it is and why we need it here**.
- After finishing a step, list the commands the owner should run themselves to see it working (e.g. `kubectl get pods -n demo`, a PromQL query in Grafana).
- Prefer clear, readable code over clever code. The owner must be able to explain every file in an interview.
- If the owner asks to write something themselves, give guidance and review instead of writing it.

### Tech stack (don't add to this without asking)
- **Python 3.12**, managed with **uv**. Lint/format: **ruff**. Types: **mypy** (strict on `engine/`). Tests: **pytest**.
- **FastAPI** for the HTTP API (alert webhook, approvals, incident views).
- **PostgreSQL 16** for all state: workflow engine, incidents, audit log. **psycopg 3** + plain SQL in the engine; **Alembic** for migrations.
- **LLM:** paid API through one thin client module (`src/aisre/llm/`). Provider and model come from env vars. No LangChain/LangGraph — the agent loop is our own code.
- **Kubernetes:** Kind locally, official `kubernetes` Python client. Helm for installing third-party charts.
- **Observability:** kube-prometheus-stack (Prometheus, Alertmanager, Grafana), Loki for logs, OpenTelemetry for tracing aisre itself.
- Later phases: GitHub Actions (CI), Helm chart for aisre, Terraform.

### Repository layout
```
src/aisre/
  engine/     # durable workflow engine (queue, workers, leases, retries, checkpoints)
  agent/      # agent loop, prompts, investigation workflow
  tools/      # read-only tools: prometheus, loki, k8s, deploys
  actions/    # remediation actions (allowlisted, approval-gated)
  llm/        # thin LLM client wrapper
  api/        # FastAPI app
  db/         # connection, migrations
  cli.py      # entry points: `aisre api`, `aisre worker`, `aisre chaos ...`
deploy/
  kind/       # kind cluster config
  demo-app/   # small microservices the agent watches (k8s manifests)
  monitoring/ # helm values for prometheus/loki/grafana
  helm/aisre/ # aisre's own chart (later phase)
chaos/        # failure scenarios + injector
evals/        # benchmark runner and results
tests/
docs/         # PLAN.md, DESIGN.md, adr/
```

### Safety rules (non-negotiable)
- The agent **never** runs arbitrary shell or `kubectl` commands. It can only call functions registered in `tools/` (read-only) or `actions/` (write).
- Every write action: allowlisted, dry-run first, needs a recorded human approval, and writes to the audit log.
- Before any k8s write, check that the current context is `kind-aisre`. Refuse anything else.
- Secrets (API keys, DB passwords) go in `.env`, which stays git-ignored. Commit `.env.example` only. Never print secrets in logs.
- Cap tokens and tool calls per investigation (config values). Cost has a budget.

### Engine invariants (system-design core — protect these)
- A step's result is persisted **before** the workflow moves on. A crash at any point must resume from the last completed step.
- Workers claim tasks with `SELECT ... FOR UPDATE SKIP LOCKED` and hold a **lease** with a heartbeat. Expired leases get reclaimed.
- Steps with side effects need an **idempotency key**. Re-running a completed step must not repeat its side effect.
- LLM calls and tool calls are steps, so they are checkpointed too.
- Any change to the engine needs a test, including a "kill the worker mid-step" test where relevant.

### Commands
Keep this section up to date as commands are added (prefer `make` targets).
```
make setup        # uv sync, pre-commit install, create .env from .env.example if missing
make db-up        # docker compose up postgres, wait until healthy
make db-down      # stop postgres (data kept in the pgdata volume)
make migrate      # alembic upgrade head
make test         # pytest (needs db-up)
make lint         # ruff check + ruff format --check + mypy
make fmt          # ruff format + ruff check --fix
make worker       # aisre worker: run a workflow worker (Ctrl+C stops after the current task)
make demo         # aisre demo: start the 5-step demo workflow, prints the run id
                  # aisre status <run_id>: show a run, its steps and tasks
make kind-up      # (Phase 2) create kind cluster + install monitoring + demo app
make kind-down    # (Phase 2)
```
Running a tool directly with DB settings: `uv run --env-file .env <cmd>` (e.g. `alembic current`).
Make on Windows is GnuWin32 Make 3.81; keep recipes to plain `uv`/`docker` commands so they work under both `sh` and `cmd.exe`.
Tests use a separate `aisre_test` database (created and migrated by `tests/conftest.py`); they never touch dev data.

### Workflow conventions
- Small, focused commits with conventional messages (`feat(engine): ...`, `fix(tools): ...`).
- Record significant design decisions as short ADRs in `docs/adr/NNNN-title.md` (context, decision, alternatives, consequences).
- When a phase is done, tick it off in `docs/PLAN.md` and note anything that changed.

---

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.
