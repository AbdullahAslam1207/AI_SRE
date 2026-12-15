# aisre — Build Plan

AI SRE on top of a durable workflow engine. Each phase gives you something that works, lists what to **study now**, and has a clear **done when**.
Work one phase at a time. Tick boxes as you go.

Rough pace at full-time effort: ~1 week per phase (Phase 1 and Phase 3 may take longer).

---

## Phase 0 — Project foundation
**Build**
- [x] Repo skeleton (layout as in CLAUDE.md), `pyproject.toml` with uv, ruff, mypy, pytest
- [x] `docker-compose.yml` with Postgres 16; `.env.example`; Makefile
- [x] Alembic set up; first empty migration runs
- [x] `aisre` CLI entry point with `--help`

**Study now:** uv basics, Docker Compose volumes and healthchecks, what a DB migration is.

**Done when:** `make setup && make db-up && make test` passes on a fresh clone. ✅ (verified 2026-11-28)

**Notes / changes:**
- Added pre-commit (ruff, mypy, basic file checks); `make setup` installs the hook.
- Alembic needs SQLAlchemy, but it is used only inside `db/migrations/env.py`. Migrations are plain SQL via `op.execute`; no ORM, no autogenerate.
- Make on Windows is GnuWin32 Make 3.81 (`winget install GnuWin32.Make`), so recipes stay shell-neutral.
- `make setup` creates `.env` from `.env.example` when it is missing, so a fresh clone works with no manual step.
- DB tests fail (not skip) when Postgres is down.

---

## Phase 1 — Durable workflow engine (system-design core)
**Build**
- [x] Tables: `workflow_runs`, `steps`, `tasks` (queue), with status state machines
- [x] Python API: define a workflow as a function; `ctx.step("name", fn, *args)` persists results
- [x] Workers claim tasks with `FOR UPDATE SKIP LOCKED`, hold a lease, send heartbeats
- [x] Reclaim expired leases; retries with exponential backoff + max attempts
- [x] Idempotency keys for side-effecting steps
- [x] Pause/resume a workflow while it waits on an external signal (needed later for human approval)
- [x] Tests: crash mid-step → resumes; two workers never run the same task; retries stop at the limit
- [x] `docs/adr/0001-build-own-engine-on-postgres.md` (why not Temporal/Celery)

**Study now:** Postgres transactions and row locks, at-least-once vs exactly-once delivery, idempotency, leases and heartbeats.

**Done when:** a demo workflow with 5 steps survives `kill -9` of its worker at any step and finishes correctly when a new worker starts. ✅ (verified 2026-12-15: `tests/test_crash_recovery.py`, kill at each of steps 1–5)

**Notes / changes:**
- Replay model: workflows re-run from the top; `ctx.step` returns stored results. Code outside steps must be deterministic.
- `steps` stores completed steps only (no per-step state machine); attempts and errors live on `tasks`.
- Added a `signals` table for pause/resume, and a partial unique index: at most one active task per run.
- Fencing token = (`lease_owner`, `attempts`); step writes check it in the same transaction.
- Side effects use `ctx.effect`, which passes a deterministic idempotency key `"{run_id}/{name}"`.
- Retries re-run the whole task; replay means only the failed step actually runs again.
- Workers poll (0.5 s); LISTEN/NOTIFY is a possible Phase 7 optimisation. No jitter on backoff yet.
- Tests run in a separate `aisre_test` database.

---

## Phase 2 — The cluster the agent will watch
**Build**
- [ ] Kind cluster config (`kind-aisre`, 1 control plane + 2 workers)
- [ ] Demo app: 3 small services (e.g. `frontend → orders → payments` + Redis) with `/metrics` endpoints and structured JSON logs
- [ ] Install kube-prometheus-stack and Loki (+ Promtail/Alloy) with Helm; values in `deploy/monitoring/`
- [ ] A Grafana dashboard for the demo app (latency, error rate, restarts)
- [ ] A few alert rules (high error rate, pod crash looping, high latency) sent to Alertmanager
- [ ] `make kind-up` / `make kind-down` builds everything from scratch

**Study now:** Pods, Deployments, Services, ConfigMaps, namespaces, rollouts; Helm install and values; Prometheus scraping, ServiceMonitor, PromQL (`rate`, `sum by`, `histogram_quantile`); Alertmanager routes.

**Done when:** you can break the demo app by hand and see the alert fire in Alertmanager and the spike in Grafana.

---

## Phase 3 — The agent: read-only investigation
**Build**
- [ ] `llm/` client wrapper (tool use, token counting, model from env)
- [ ] Read-only tools: `query_prometheus`, `query_loki`, `get_k8s_events`, `get_pod_status`, `get_recent_rollouts`, `describe_deployment`
- [ ] Agent loop: hypothesize → call tools → update hypothesis → finish with a structured `Diagnosis` (root cause, evidence, confidence, suggested action)
- [ ] The investigation runs **as a durable workflow**: every LLM call and tool call is a checkpointed step
- [ ] Budgets: max steps, max tokens, timeout
- [ ] `aisre investigate --alert sample.json` CLI for manual runs

**Study now:** how alerts map to PromQL and log queries, `kubectl describe` and events, LLM tool-use and prompting for structured output.

**Done when:** a manually broken service (e.g. bad env var → crash loop) is diagnosed correctly with evidence, and killing the worker mid-investigation doesn't lose progress or repeat LLM calls.

---

## Phase 4 — Alert intake and incidents API
**Build**
- [ ] FastAPI: `POST /alerts` (Alertmanager webhook), `GET /incidents`, `GET /incidents/{id}`
- [ ] Deduplicate and group alerts into incidents (fingerprint + time window)
- [ ] Each new incident starts an investigation workflow
- [ ] A minimal read-only incident page (server-rendered HTML is fine) showing the timeline of agent steps

**Study now:** Alertmanager webhook payload, grouping and inhibition, API design basics.

**Done when:** breaking the demo app automatically produces one incident with a full investigation timeline, with no manual steps.

---

## Phase 5 — Remediation with approval gates
**Build**
- [ ] Allowlisted actions: `rollback_deployment`, `restart_deployment`, `scale_deployment`
- [ ] Each action: validate → dry-run (server-side dry-run in k8s) → wait for approval (engine signal) → execute → verify (did the alert resolve?)
- [ ] Approve or reject via API + incident page; Slack approval is optional
- [ ] Audit log table: who approved what, when, and the outcome
- [ ] Context guard: refuse anything that isn't `kind-aisre`

**Study now:** Deployment rollout history and `rollout undo`, server-side dry-run, RBAC (a ServiceAccount for aisre with minimal permissions).

**Done when:** a bad deploy is detected, diagnosed, a rollback is proposed, you approve it, and the alert resolves, all recorded in the audit log.

---

## Phase 6 — Chaos harness + benchmark (the standout part)
**Build**
- [ ] Scenario format (YAML): inject → expected root cause → cleanup
- [ ] 10+ scenarios: OOMKill, bad image tag, wrong env/config, dependency down (Redis), CPU throttling, failing readiness probe, latency injection, bad rollout, disk/log flood, network policy blocking
- [ ] `aisre chaos run --all`: injects each scenario, waits for the incident, scores the diagnosis (correct root cause? time to diagnose? tokens/cost?)
- [ ] Results saved to `evals/results/` + a summary table in the README
- [ ] Compare 2 models or 2 prompt versions

**Study now:** Kubernetes resource limits and probes, NetworkPolicy, why evals matter for agents.

**Done when:** one command produces a benchmark table such as "8/10 correct, median 94 s, $0.12 per incident".

---

## Phase 7 — Production-grade platform
**Build**
- [ ] OpenTelemetry tracing for aisre itself (API → workflow → steps → LLM/tool calls); traces in Grafana Tempo or Jaeger
- [ ] Prometheus metrics for the engine (queue depth, step latency, retries, lease expiries) + a Grafana dashboard
- [ ] Dockerfile (multi-stage, non-root) for aisre
- [ ] Helm chart `deploy/helm/aisre` (api + worker deployments, migrations job, ServiceAccount/RBAC)
- [ ] aisre runs **inside** the Kind cluster
- [ ] GitHub Actions: lint, type-check, tests with a Postgres service, image build
- [ ] Load test the engine: N workers, M concurrent workflows; record throughput and recovery time

**Study now:** writing Helm charts, multi-stage Docker builds, Jobs, CI pipelines, OpenTelemetry concepts (spans, traces, context).

**Done when:** `make kind-up && helm install aisre ...` runs the whole system in-cluster, CI is green, and the engine dashboard shows live data.

---

## Phase 8 — Terraform, docs and launch
**Build**
- [ ] Terraform: provision the full local stack (kind cluster + Helm releases) using the kind and helm providers. Optional: a small cloud setup (e.g. EKS or GKE) with a cost warning in the README
- [ ] `docs/DESIGN.md`: requirements, architecture diagram, engine design, failure modes, trade-offs, scaling limits
- [ ] README: problem, 60-second demo GIF/video, architecture diagram, quickstart, benchmark results
- [ ] Blog post / LinkedIn write-up: what broke and what you learned

**Study now:** Terraform state, providers, modules, plan/apply.

**Done when:** a stranger can clone the repo, run one command, and watch the agent fix an injected failure.

---

## Stretch ideas (after v1)
- Agent proposes Terraform/Helm changes as PRs instead of live actions
- Postmortem generator from the incident timeline
- Memory of past incidents (similar-incident lookup)
- Multi-cluster support
