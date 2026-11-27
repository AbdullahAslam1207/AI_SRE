# aisre

An AI Site Reliability Engineer built on a custom durable workflow engine.
See [docs/PLAN.md](docs/PLAN.md) for the roadmap.

## Quickstart

Requires: [uv](https://docs.astral.sh/uv/), Docker, GNU Make.

```
make setup    # install deps, git hooks, create .env from .env.example
make db-up    # start Postgres 16 and wait until it is healthy
make test     # run migrations + tests
```
